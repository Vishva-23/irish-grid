"""Encrypted Irish Grid capture branch and offline replay. See CLOUD.md."""
import argparse
import gzip
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization as ser
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from cloud_collect import MAX_RECORDS, collect

ROOT = Path(__file__).resolve().parent
PRIVATE = Path.home()/".irish-grid"/"collector.pem"
PUBLIC = ROOT/"collector-public.pem"
REPO = "Vishva-23/irish-grid"
BRANCH = "refs/heads/captures"
HEADER = b"GridCapture1"
OAEP = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=HEADER)


def keys(private=PRIVATE):
    private.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not private.exists():
        key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        with os.fdopen(os.open(private, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as file:
            file.write(key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
    key = ser.load_pem_private_key(private.read_bytes(), password=None)
    return key.public_key().public_bytes(ser.Encoding.PEM, ser.PublicFormat.SubjectPublicKeyInfo)


def seal(doc, pem, name):
    key = ser.load_pem_public_key(pem)
    if not isinstance(key, rsa.RSAPublicKey) or key.key_size != 3072:
        raise ValueError("Invalid archive recipient")
    secret = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    header = HEADER + key.encrypt(secret, OAEP) + nonce
    data = gzip.compress(json.dumps(doc, separators=(",", ":"), allow_nan=False).encode(), mtime=0)
    return header + AESGCM(secret).encrypt(nonce, data, header+name.encode())


def unseal(blob, key, name):
    end = len(HEADER) + key.key_size//8
    if not blob.startswith(HEADER) or not end+28 <= len(blob) <= 6_000_000:
        raise ValueError("Invalid capture envelope")
    secret = key.decrypt(blob[len(HEADER):end], OAEP)
    packed = AESGCM(secret).decrypt(blob[end:end+12], blob[end+12:], blob[:end+12]+name.encode())
    import io
    with gzip.GzipFile(fileobj=io.BytesIO(packed)) as file:
        data = file.read(8_000_001)
    if len(data) > 8_000_000:
        raise ValueError("Oversized capture")
    doc = json.loads(data)
    if doc["version"] != 1 or len(doc["records"]) > MAX_RECORDS:
        raise ValueError("Invalid capture schema")
    return doc


def git(*args, binary=False, stdin=None, env=None):
    data = subprocess.run(["git", *args], input=stdin, cwd=ROOT, env=env,
                          stdout=subprocess.PIPE, check=True).stdout
    return data if binary else data.decode().strip()


def head():
    remote = git("ls-remote", "--heads", "origin", BRANCH)
    if not remote:
        return None
    filtering = ["--filter=blob:none"] if os.getenv("GITHUB_ACTIONS") == "true" else []
    git("fetch", "--quiet", "--no-tags", "--depth=1", *filtering, "origin", BRANCH)
    return git("rev-parse", "FETCH_HEAD")


def publish(parent, doc, state, run, pem):
    if not re.fullmatch(r"[0-9]+-[0-9]+", run):
        raise ValueError("Invalid workflow ID")
    name = "polls/" + doc["started"][:10] + "/" + run + ".bin"
    blob = seal(doc, pem, name)
    receipt = dict(last_poll=doc["started"], archive=name, wind=sum(r["feed"] == "eirgrid"
                   for r in doc["records"]), prices=sum(r["feed"] == "semo" for r in doc["records"]),
                   warnings=len(doc["warnings"]), published=state,
                   gap_seconds=doc.get("gap_seconds"), outstanding=doc.get("outstanding"))
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp)/"index"),
                   GIT_AUTHOR_NAME="github-actions[bot]", GIT_COMMITTER_NAME="github-actions[bot]",
                   GIT_AUTHOR_EMAIL="41898282+github-actions[bot]@users.noreply.github.com",
                   GIT_COMMITTER_EMAIL="41898282+github-actions[bot]@users.noreply.github.com")
        if parent:
            git("read-tree", parent, env=env)
        else:
            git("read-tree", "--empty", env=env)
        for path, body in [(name, blob), ("status.json", (json.dumps(receipt, sort_keys=True)+"\n").encode())]:
            sha = git("hash-object", "-w", "--stdin", stdin=body, env=env)
            git("update-index", "--add", "--cacheinfo", "100644", sha, path, env=env)
        tree = git("write-tree", env=env)
        commit = git("commit-tree", tree, *(["-p", parent] if parent else []),
                     "-m", "Record UTC capture "+doc["started"], env=env)
        git("push", "origin", commit+":"+BRANCH, env=env)
    return receipt


def poll():
    if (os.getenv("GITHUB_REPOSITORY") != REPO or os.getenv("GITHUB_REF") != "refs/heads/main"
            or os.getenv("GITHUB_ACTIONS") != "true"):
        raise ValueError("Run this job on the standalone main branch")
    parent = head()
    prior = json.loads(git("show", parent+":status.json")) if parent else {}
    doc, state = collect(prior.get("published", {}), last_poll=prior.get("last_poll"))
    if not doc["records"]:
        raise RuntimeError("No usable observations from either source")
    run = os.environ["GITHUB_RUN_ID"]+"-"+os.environ["GITHUB_RUN_ATTEMPT"]
    receipt = publish(parent, doc, state, run, PUBLIC.read_bytes())
    print({k:v for k,v in receipt.items() if k != "published"})
    for warning in doc["warnings"]:
        print("::warning::"+warning)
    if not receipt["wind"] or any(w.startswith("Catalogue") for w in doc["warnings"]):
        raise RuntimeError("Partial capture saved. Review feed availability.")


def pull():
    import cloud_replay
    key = ser.load_pem_private_key(PRIVATE.read_bytes(), password=None)
    if keys() != PUBLIC.read_bytes().replace(b"\r\n", b"\n"):
        raise ValueError("Wrong local key for this collector")
    parent = head()
    if not parent:
        raise ValueError("Waiting for the first successful cloud poll")
    folder = cloud_replay.BASE / "encrypted"
    names = git("ls-tree", "-r", "--name-only", parent, "--", "polls").splitlines()
    if not all(re.fullmatch(r"polls/[0-9]{4}-[0-9]{2}-[0-9]{2}/[0-9]+-[0-9]+\.bin", n) for n in names):
        raise ValueError("Unexpected archive path")
    for name in names:
        path = folder / name
        if not path.exists():
            blob = git("show", parent+":"+name, binary=True)
            unseal(blob, key, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.with_suffix(".tmp").write_bytes(blob)
            path.with_suffix(".tmp").replace(path)
    def observations():
        for name in sorted(names, key=lambda n: (n.split("/")[1], tuple(map(int, Path(n).stem.split("-"))))):
            yield from unseal((folder/name).read_bytes(), key, name)["records"]
    result = cloud_replay.replay(observations())
    from datetime import UTC, datetime
    stamp = datetime.fromisoformat(result["last_capture_utc"])
    age = int((datetime.now(UTC)-stamp).total_seconds()//60)
    print(len(names), "polls, latest UTC capture", result["last_capture_utc"])
    if age > 30:
        print(f"WARNING: Latest cloud observation is {age} minutes old. Check the Actions schedule.")
    print(cloud_replay.BASE/"summary.json")


if __name__ == "__main__":
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument("command", choices=["poll", "pull"])
    args = cmd.parse_args()
    (poll if args.command == "poll" else pull)()

"""Build a read-only, append-only Delta sample archive from three fixed daily exports.

Only used to package a new offline example. All mutable warehouse writes use delta-rs.
"""
import json
from datetime import datetime
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

import lakehouse as lake


def package(archive):
    import pyarrow as pa
    import pyarrow.parquet as pq

    batches = [lake.validated_rows(s) for s in lake.snapshots()]
    days = [b[0]["delivery_day"] for b in batches]
    if not batches or days != sorted(set(days)):
        raise ValueError("Reference days must be distinct and ordered")
    schema = lake.schema()
    types = {pa.timestamp("us", tz="UTC"): "timestamp", pa.date32(): "date",
             pa.string(): "string", pa.float64(): "double"}
    fields = [{"name": f.name, "type": types[f.type], "nullable": True, "metadata": {}}
              for f in schema]
    first = [
        {"protocol": {"minReaderVersion": 1, "minWriterVersion": 2}},
        {"metaData": {"id": str(uuid4()), "format": {"provider": "parquet", "options": {}},
                      "schemaString": json.dumps({"type": "struct", "fields": fields}),
                      "partitionColumns": [], "configuration": {}}}
    ]
    with ZipFile(archive, "x", compression=ZIP_DEFLATED) as z:
        for version, rows in enumerate(batches):
            day = days[version].isoformat()
            file = f"intervals-{day}.parquet"
            output = pa.BufferOutputStream()
            pq.write_table(pa.Table.from_pylist(rows, schema=schema), output, compression="snappy")
            data = output.getvalue().to_pybytes()
            z.writestr(file, data)
            now = int(datetime.now().timestamp() * 1000)
            actions = [
                {"commitInfo": {"timestamp": now, "operation": "WRITE",
                                "operationParameters": {"mode": "Append", "partitionBy": "[]"},
                                "userMetadata": f"Verified delivery day {day}"}},
                *(first if version == 0 else []),
                {"add": {"path": file, "partitionValues": {}, "size": len(data),
                         "modificationTime": now, "dataChange": True,
                         "stats": json.dumps({"numRecords": len(rows)})}},
            ]
            z.writestr(f"_delta_log/{version:020d}.json",
                       "".join(json.dumps(action) + "\n" for action in actions))


def check_archive(archive):
    """Check all actions in this specific static archive. Not a general Delta reader."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    batches = [lake.validated_rows(s) for s in lake.snapshots()]
    with ZipFile(archive) as z:
        if z.testzip() is not None or len(z.namelist()) != len(batches)*2:
            raise ValueError("Unexpected archive contents")
        for version, batch in enumerate(batches):
            log = z.read(f"_delta_log/{version:020d}.json").splitlines()
            actions = [json.loads(line) for line in log]
            if version == 0:
                fields = json.loads(actions[2]["metaData"]["schemaString"])["fields"]
                if [f["name"] for f in fields] != lake.schema().names:
                    raise ValueError("Inconsistent schema")
            add = actions[-1]["add"]
            data = z.read(add["path"])
            table = pq.ParquetFile(pa.BufferReader(data)).read()
            if len(data) != add["size"] or table.to_pylist() != batch or table.schema != lake.schema():
                raise ValueError("Parquet read-back differs from verified input")
    return lake.summary([row for batch in batches for row in batch])


if __name__ == "__main__":
    target = lake.STORE / "IrishGrid-Delta.zip"
    target.parent.mkdir(exist_ok=True, parents=True)
    package(target)
    print(target)
    print(check_archive(target))

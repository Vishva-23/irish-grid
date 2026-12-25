# Irish Grid cloud capture

[Workflow runs](https://github.com/Vishva-23/irish-grid/actions/workflows/collect.yml) · [Last capture receipt](https://github.com/Vishva-23/irish-grid/blob/captures/status.json)

The standalone public repository runs a small Python collector on a standard GitHub-hosted Ubuntu runner. It starts on deployment, on manual dispatch from main, and at minutes 07, 22, 37 and 52 UTC. GitHub may delay or drop runs and can disable public schedules after 60 days of inactivity. Check the actual UTC receipt and the workflow history. The job skips private repositories and forks. There are no larger runners, Actions artifacts, caches, cloud accounts or paid services in this workflow.

Each run samples EirGrid all-island wind readings, checks the SEMO BM-026 catalogue for today and yesterday, and downloads up to 64 new or revised price files with a five-minute collection budget. Missing and invalid responses stay missing. A partial failure preserves usable readings. After a delay over 30 minutes the collector also checks the previous Dublin wind day. Two recent prices are prioritised, followed by the oldest listed reports. The receipt gives the interval between runs in gap_seconds and counts listed prices still pending in outstanding. Reports missing from the source catalogue are excluded from that count. A long gap cannot be repaired for forecasts that were never observed. UTC capture times are recorded after each response. They are distinct from source publication times. No scheduled timestamp is substituted for a late reading.

## Access and storage

Only a public encryption key goes to main. The separate captures branch stores compressed, encrypted data and a public receipt with timestamps, counts and recent price publication times. It adds one small commit for each successful or partial poll. No forecasts, prices or local files are included in the receipt. Public Git history persists. Trust only runs from the intended workflow and branch. The encryption protects data confidentiality and detects changes to individual encrypted files, but anyone with the public key can construct a new file.

Keep a secure offline backup of the private key in your home folder under .irish-grid/collector.pem. Never commit or share it. Losing that key makes existing cloud captures unreadable. The job never needs the private key. The collector uses the built-in GitHub Actions token with repository contents write permission, scoped by the workflow to the capture job.

## Read the data on Windows

Use Python 3.11 or newer, Git, cryptography and tzdata in the standalone checkout. From PowerShell run

```powershell
Set-Location "$HOME\irish-grid"
python grid_cloud.py pull
Get-Content .\warehouse\cloud\summary.json
```

This downloads the encrypted branch, authenticates the files and replays the feeds through the existing warehouse code. A second pull reuses cached files and deduplicates observations. Daily reports appear in warehouse/cloud/Warehouse/YYYY-MM-DD/index.html. The cloud database and local Docker warehouse are separate. A missing run cannot recreate an earlier forecast. Check the pre_delivery_matches count before using a day in a backtest.

To pause collection, open Actions, choose Irish Grid cloud capture and use Disable workflow. Re-enable it from the same page. This preserves existing captures. The ingestion schedule runs independently of the laptop. Local Airflow, Grafana and Power BI still require the local machine.

## Tests

Run `python -m unittest -v cloud_tests` for offline tests. The workflow never uploads test fixtures, private keys or local database files.

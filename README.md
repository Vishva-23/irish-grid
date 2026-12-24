# Irish Grid Intelligence

[Open the dashboard](https://vishva-23.github.io/irish-grid/) | [Power BI project](power-bi/IrishGrid.zip) | [Delta dataset](sample/IrishGrid-Delta.zip)

**When did all-island wind generation fall furthest below forecast, and what was the settlement price then?**

Open [the dashboard](index.html) locally. Use the date picker to compare the 20 December replay with three verified Docker warehouse snapshots. Select the largest shortfall and highest price cards, then click an amber block to investigate missing data. Export CSV follows the selected day. All four examples work offline.

## What the four days show

| December 2026 UTC | Matched / closed | Mean price below forecast | Mean price at or above forecast | Forecast captured before delivery, matched only |
| --- | ---: | ---: | ---: | ---: |
| 20 | 44 / 48 | €66.44 | €227.39 | 0 / 44 |
| 21 | 48 / 48 | €237.03 | €223.29 | 0 / 48 |
| 22 | 48 / 48 | €93.16 | €183.76 | 23 / 48 |
| 23 | 42 / 44 | €142.11 | No observations | 13 / 42 |

Prices are in €/MWh. Each matched half-hour has equal weight. On 20 December, the mean price was lower during wind shortfalls. The comparison reversed on 21 December. Only three matched intervals on 22 December have a shortfall. On 23 December all 42 matched intervals have a shortfall, leaving no comparison group. At 22:19:55 UTC the 21:00 and 21:30 settlement prices were still unavailable. These observations cannot establish a causal effect.

The three warehouse snapshots in `history.js` come from EirGrid and SEMO captures in the Docker warehouse. The 21 December snapshot was exported on 22 December at 22:15:57 UTC. The 22 and 23 December snapshots were exported on 23 December at 22:20:22 and 22:19:55 UTC respectively. Record IDs refer to the Docker captures volume. The replay in `data.js` has its own IDs. Each daily export includes all 48 UTC slots, including open and future ones.

## Check and recover a local deployment

From the `irish-grid` directory, use `python review.py --build` for the latest Windows captures. The report opens from `warehouse/review/index.html`. This operation works offline and leaves both databases unchanged.

For an existing Docker installation with its original `.env` and named volumes, start Docker Desktop and run the following in PowerShell.

```powershell
python finish_grid.py --finish
```

The command checks the services and analytics views, runs the upgrade below when required and retries incomplete or stale days across today and the previous two UTC dates. A fresh setup may ask for a local viewer password and wait for the first scheduled run. It checks Airflow health, recent scheduled runs, calendar coverage and daily totals against the PostgreSQL source. Read `warehouse/grid-status.txt` for the result. A review flag identifies unresolved gaps or unhealthy services. Open `warehouse/docker-review/index.html` for the successfully retrieved container snapshots. It is separate from the Windows report and the fixed dashboard examples.

Use `python finish_grid.py` without flags to inspect the stack without an upgrade or refresh. For a new installation, start with the Docker setup below.

## Settlement review · 20 December 2026

| UTC interval start | Mean actual MW | Mean forecast MW | Forecast − actual MW | Settlement €/MWh |
| --- | ---: | ---: | ---: | ---: |
| 05:00 | 3,757 | 4,956 | +1,199 | 7.23 |
| 12:30 | 3,601.5 | 3,470 | −131.5 | 479.15 |

The largest shortfall and highest observed price occur 7½ hours apart. Four missing prices limit the comparison to 44 matched intervals. This single-day comparison measures co-occurrence. Forecast issue times are unknown, so historical gaps cannot establish what traders knew in advance.

### Evidence and provenance

- [EirGrid all-island wind export](https://www.vargen.smartgriddashboard.com/api/export/202612200000/202612202359/ALL/WIND?FORMAT=JSON) supplies 96 pairs of quarter-hour MW readings. The sample preserves the values and normalises JSON whitespace.
- [SEMO catalogue](https://reports.sem-o.com/api/v1/documents/static-reports?ResourceName=PUB_30MinAvgImbalPrc_20261220&page_size=100) lists 46 BM-026 reports on retrieval on 21 December 2026. 08:00 and 09:00 are absent. [08:30](https://reports.sem-o.com/documents/PUB_30MinAvgImbalPrc_202612200830.xml) and [10:00](https://reports.sem-o.com/documents/PUB_30MinAvgImbalPrc_202612201000.xml) have an envelope without a price row. The [05:00 report](https://reports.sem-o.com/documents/PUB_30MinAvgImbalPrc_202612200500.xml) illustrates a populated record.
- The sample CSV is a field extract of start time, price and publication time. Empty reports use the interval from the filename. The demo reconstructs minimal XML envelopes and assigns all captures a fixed replay clock of 21 December 2026 at 13:00 UTC. Live sync stores original response bytes. Published reports can change or expire.

## Run locally

Use Python 3.11+ with SQLite 3.30+ and the Europe/Dublin timezone database. Install the timezone and test dependencies with `python -m pip install tzdata python-dateutil`. From the repository root in PowerShell, run

```powershell
python grid.py demo
python -m unittest -v
node --test test_dashboard.cjs
Start-Process .\warehouse\Sample\2026-12-20\index.html
```

| Command | Result |
| --- | --- |
| `python grid.py sync` | Fetch yesterday in UTC and write a dated snapshot under `warehouse/Warehouse`. |
| `python grid.py sync --day 2026-12-14 --days 7` | Backfill seven days, subject to report retention. |
| `python grid.py sync --day 2026-12-20 --refresh` | Recheck even cached valid price documents for silent revisions. |
| `python grid.py watch` | Poll yesterday and today, waiting 15 minutes between cycles. Stop with Ctrl+C. |
| `python grid.py replay --day 2026-12-20 --as-of 2026-12-21T14:00:00Z --output warehouse/audit` | Rebuild from local captures available at the cutoff. Use a cutoff after the first capture. |
| `python grid.py replay --demo-db --as-of 2026-12-21T13:00:00Z` | Replay the separate sample database after the demo. |
| `python grid.py demo --output .` | Regenerate the sample CSV and dashboard data. |

The GitHub workflow verifies tests, JavaScript syntax and sample reproducibility on relevant pushes and pull requests. A manual run also downloads a chosen UTC day and stores the report as a workflow artifact. Each hosted runner starts fresh. Use persistent storage for longitudinal collection. Source availability and outbound HTTPS are required for sync.

## Data flow and contracts

```mermaid
flowchart TD
    W["EirGrid wind JSON"] --> B["Bronze · response bytes"]
    P["SEMO catalogue and XML"] --> B
    B --> V["Validate timestamps and measures"]
    V --> Q["Quarantine"]
    V --> S["Silver · versioned observations"]
    S --> G["Gold · half-hour comparison"]
    D["UTC calendar"] --> G
    G --> R["Dashboard and CSV"]
    R --> F["Fabric Delta and Power BI"]
```

| Object | Grain and behaviour |
| --- | --- |
| `runs` | One execution per requested day. Inspect status and detail for failure, partial coverage or completion. |
| `bronze` | A resource version with retrieval time, digest and body. A repeated identical latest payload is skipped. Changed content is retained for audit. |
| `silver` | One measurement per payload, metric and UTC start. Wind actual and forecast use MW. Prices use €/MWh and may be negative. |
| `quarantine` | Invalid rows or documents keyed to Bronze with reason and expected time where available. |
| `dim_interval` | 48 half-hour starts per UTC day. Each has a second quarter-hour key. |
| `gold.sql` | A parameterised SQL mart. Rank versions before aggregation and preserve all calendar slots with left joins. |
| `intervals.csv` | Dashboard delivery contract. Includes five Bronze row references and observation timestamps. IDs are local to the originating database. |

EirGrid labels are interpreted as Dublin wall time at interval start. Ambiguous or nonexistent times are quarantined. SEMO filename and XML timestamps are interpreted as UTC. UTC days can span two Irish calendar dates. Summer and DST behaviour should be checked against additional live exports. Wind uses the arithmetic mean of both quarter-hour readings. A missing quarter makes its half-hour measure null. A positive gap means lower wind than forecast.

The query prefers the most recent forecast captured strictly before the **start of the half-hour** for each quarter. Both must qualify for the pre-delivery flag. Where either quarter lacks an early capture, the gap is retrospective. Later revisions to actuals and prices remain visible at later cutoffs. Publication time takes precedence over retrieval time for price corrections. A malformed revision leaves the last valid measurement available, with the rejection in quarantine. The dashboard shows publication lag relative to settlement end. The sample clock cannot measure network latency.

## Recovery walkthrough

1. Run the demo twice. Verify 47 Bronze payloads, 236 Silver measurements, two quarantined envelopes and 48 Gold periods. The sample excludes the directory response.
2. Run `python -m unittest -v test_grid.WarehouseTests.test_late_price_and_as_of`. A simulated late 08:00 price fills exactly one slot. An earlier cutoff still shows the gap.
3. Run `python -m unittest -v test_grid.WarehouseTests.test_correction_and_older_publication`. A later correction wins even when an older publication arrives again. These tests run in memory and leave the historical sample intact.
4. For a live network error, inspect the run detail, then retry the affected day. Successfully received resources remain in Bronze. A failed transfer returns a nonzero exit code and skips dashboard replacement. Valid partial days retain explicit gaps.

Inspect the following in `warehouse/sample.db` or `warehouse/grid.db` to trace a rejected record.

```sql
SELECT q.start_utc, q.reason, b.resource, b.captured_utc, CAST(b.payload AS TEXT) AS original
FROM quarantine q JOIN bronze b ON b.id = q.raw_id
ORDER BY b.id DESC LIMIT 10;
```

## Docker analytics pipeline

Start Docker Desktop in Linux container mode. For an existing installation, let active jobs finish before upgrading. Keep the existing .env and named volumes. From this directory run

```powershell
powershell.exe -NoProfile -File .\upgrade.ps1
```

The script first checks the existing `irish-grid-pipeline:latest` image in a temporary container without network access. If its runtime is compatible, `compose.cached.yaml` mounts the current code, models and dashboard assets read-only. Keep the checkout in place while these containers are running. The warehouse, PostgreSQL and Airflow volumes retain their data. This route can start without Docker Hub when `postgres:16-alpine` is also present. Live ingestion still needs both data feeds.

When the runtime is missing or incompatible, the script tries the normal build up to three times. To force a fresh build after changing dependencies, run `powershell.exe -NoProfile -File .\upgrade.ps1 -Rebuild`. If Docker Hub remains unreachable and no compatible image exists, the upgrade stops before shutting down the scheduler.

After runtime selection, the script briefly stops scheduling, runs the offline demo, verifies 48 periods, 44 matches and two empty reports, starts the scheduler and webserver and checks both health signals. When prompted choose a password for the read-only **gridviewer** account. Open [Airflow](http://127.0.0.1:18080) and select **irish_grid → Grid** for task duration, retries and logs. PostgreSQL listens on localhost port 55432 with database and user grid. The separate airflow-db service has an internal PostgreSQL volume. Keep generated credentials in the ignored .env file.

The scheduler starts with a fresh Airflow metadata database. During the demo, the pipeline reads the previous SQLite task summaries from the existing metadata volume into **analytics.fact_pipeline_run** with trigger_type = 'legacy'. SQLite recovers a temporary copy of the stopped database and any rollback journal or write-ahead log before reading the task summaries. The original airflow.db and logs remain in that volume. The new Airflow UI tracks runs from the upgrade onward. Previous run summaries are available via SQL. Individual retry logs and historical user accounts stay in the old metadata store.

For diagnostics or manual backfill use these commands. The date range is inclusive in UTC. Source retention limits apply. A failed daily fetch is reported at the end so you can retry it with sync.

```powershell
docker compose ps
docker compose exec pipeline airflow dags list-runs -d irish_grid
docker compose exec pipeline bash /opt/grid/run.sh backfill 2026-12-15 2026-12-21
docker compose exec pipeline bash /opt/grid/run.sh sync 2026-12-20
docker compose exec postgres psql -U grid -d grid -c "select * from analytics.daily_market order by delivery_day desc limit 8"
```

Airflow uses LocalExecutor with one worker and schedules today and yesterday every 15 minutes. A separate manually triggered DAG, irish_grid_backfill, accepts first_day and last_day. A scheduler-triggered backfill occupies that worker for the range. For long ranges use the CLI above so scheduled tasks can acquire the writer lock between days. Stop the Windows watch loop with Ctrl+C to avoid double polling. Docker has separate captures from the Windows run. Use `docker compose down` to stop services and retain named volumes. To restart existing stopped containers, run `docker compose start`. After `docker compose down`, rerun the upgrade script to select the correct image and mounts. If setup fails, inspect `docker compose logs --tail 60 pipeline monitor airflow-db` and retry the upgrade after correcting the reported issue.

The Python warehouse handles ingestion and point-in-time selection. PySpark reads the resulting snapshot, computes successive wind ramps and a rolling two-hour mean price requiring four valid values, resetting each UTC day. PostgreSQL replaces one dataset and day in a transaction, skipping equal or older snapshots. dbt builds and tests the daily market view. Query `public.intervals` for half-hour detail. Filter dataset to Warehouse for live data or Sample for the offline extract.

## PostgreSQL analytics schema

| dbt view | Grain and use |
| --- | --- |
| dim_date | One delivery date. Weekday, season and [Republic of Ireland holiday rules](https://www.workplacerelations.ie/en/what_you_should_know/public-holidays) for modern dates. Holiday labels use calendar dates and exclude exceptional one-offs. |
| dim_time | One UTC half-hour. The evening analysis window is defined here as 17:00–19:00 UTC. |
| dim_region | ALL, ROI and NI reference codes. All current facts cover ALL. |
| dim_source | EirGrid, SEMO and the combined pipeline. |
| fact_wind_generation | One dataset, region and half-hour. MW, gap, ramp and forecast basis. |
| fact_market_price | Same grain. Settlement price, two-hour average and source status. |
| fact_data_quality | One feed per dataset, region and half-hour. Open and future periods are distinguishable from gaps in closed intervals. |
| fact_pipeline_run | One daily processing attempt, with stage, status, elapsed seconds and match count. Legacy entries summarise scheduler tasks. |

Join the wind and market facts on **dataset, region_key and start_utc**. Join dimensions through date_key, time_key, region_key and source_key where present. The daily_market view includes all 48 UTC slots, while the dashboard uses closed slots for intraday coverage. Inspect operational health in PostgreSQL with

```sql
SELECT date_key, source_key, quality_status, count(*) AS periods
FROM analytics.fact_data_quality
WHERE dataset = 'Warehouse' AND period_state = 'closed' AND quality_status <> 'complete'
GROUP BY date_key, source_key, quality_status
ORDER BY date_key DESC;

SELECT started_utc, date_key, trigger_type, task_name, status, stage, matched, duration_seconds
FROM analytics.fact_pipeline_run
ORDER BY started_utc DESC LIMIT 20;
```

## Local Delta Lake

The local Delta table is a downstream copy of verified warehouse exports. PostgreSQL still serves the Airflow pipeline and Power BI. A Delta load does not restart containers, modify the Airflow schedule or update PostgreSQL.

Run the following from the project directory in PowerShell with Python 3.11–3.13 installed.

```powershell
powershell.exe -NoProfile -File .\run_delta.ps1
```

The runner installs pinned packages into `warehouse/delta-env`, checks that both libraries import, runs the Delta tests, loads the three bundled operational days, syncs any local Docker review export and exercises a disposable recovery table. See `warehouse/delta-status.txt` for the results. The fixed reference covers 144 slots, 140 closed, 138 matched and 36 matched with pre-delivery forecasts. A newer Docker snapshot can change these totals.

### Operating the table

| Command from the project directory | Effect |
| --- | --- |
| `python lakehouse.py check` | Validate the three input days using only the standard library. |
| `.\warehouse\delta-env\Scripts\python.exe lakehouse.py load` | Create or incrementally load `warehouse/delta/intervals` from the included Warehouse snapshots. |
| `python finish_grid.py --finish --delta` | Check and refresh the Docker stack first. Only a verified export proceeds to the Delta load. |
| `.\warehouse\delta-env\Scripts\python.exe lakehouse.py sync` | Import the existing `warehouse/docker-review` export without querying Docker. |
| `.\warehouse\delta-env\Scripts\python.exe lakehouse.py history` | Inspect available Delta commits. |
| `.\warehouse\delta-env\Scripts\python.exe lakehouse.py read --version 0` | Read the initial version without changing the table. Omit the version to read current totals. |
| `.\warehouse\delta-env\Scripts\python.exe lakehouse.py demo` | Exercise schema evolution, a simulated late price, time travel and restore in a temporary directory. |

Use one local writer at a time. The key is dataset and UTC interval start. Only Warehouse rows are accepted. Each incoming UTC day must contain exactly 48 distinct half-hours. The loader checks finite values, price status, observation timestamps, forecast basis and gap arithmetic before writing. It runs the same window SQL as the Spark publisher through SQLite, resetting the wind ramp and trailing price every midnight.

The batch is validated before one native write or MERGE. Incremental selection is by day. Older snapshots and identical replays are skipped. Conflicting data at the same cutoff fails validation. A newer daily snapshot updates all 48 rows together so the cutoff and open-period flags stay consistent. There is no automatic deletion of older delivery days. Use local storage and retain the transaction log and data files for historical reads.

### Recovery exercise

The demo begins with a version without the nullable price publication lag. It adds that column explicitly, inserts two more days and simulates a late €125/MWh settlement at 21:00 UTC on 23 December. A stale input must leave the correction intact. Reading the prior version must reproduce the original rows. Restoring it creates another commit. The expected matched counts are 138, 139 and 138. The simulation never writes to the operational table.

### Portable reference archive

[Download the three-version Delta table](sample/IrishGrid-Delta.zip). It contains only the operational exports from 21–23 December 2026. After extracting it, use this query in a Delta-enabled PySpark session, replacing the path with the extracted directory.

```python
for version in range(3):
    intervals = spark.read.format("delta").option("versionAsOf", version).load("path/to/IrishGrid-Delta")
    print(version, intervals.count())
```

`python lakehouse_seed.py` with PyArrow installed creates `warehouse/delta/IrishGrid-Delta.zip` once. The sample contains one Parquet file and one append commit per day, in chronological order. Extract the whole directory and point a Delta reader at the folder containing `_delta_log`. Versions 0, 1 and 2 contain 48, 96 and 144 rows respectively. These version numbers belong to the separate sample archive. The mutable table uses the native Delta writer and has its own history. CI checks the sample with a native reader and runs the isolated recovery test.

## Kafka and Spark Structured Streaming

The optional stream processes revisions of the same daily exports that feed the dashboard. Each Kafka record carries a complete 48-slot UTC day, keyed by delivery date. This preserves daily windows and prevents two observation times from getting mixed in one day. A later snapshot can fill a missing settlement price and recompute the affected windows in one Delta transaction.

### Replay and verify

From this directory with Docker Desktop running, run the following command. The first build needs Docker Hub, PyPI and Maven Central. Subsequent runs reuse cached image layers.

```powershell
powershell.exe -NoProfile -File .\run_stream.ps1
```

The replay uses a separate single-node Kafka broker, random demo topics and a disposable Delta table. It sends the three warehouse snapshots plus a duplicate, a simulated older cutoff and malformed JSON. Spark consumes them, stops, restarts on the same checkpoint and reads another duplicate. The verifier compares every Delta row with the original exports, checks that the table version stays fixed after restart and reads the rejected message back from Kafka.

The expected result is 7 messages, 3 applied days, 2 duplicates, 1 stale message and 1 dead letter. The target holds 144 rows with 138 matched out of 140 closed intervals. Only a successful end-to-end run writes `STATUS: VERIFIED` to `warehouse/stream-status.txt`. The GitHub Actions job uploads that report. For offline checks, run `python -m unittest -v test_stream`. These exercise the event handling code without starting Kafka.

### Follow the running warehouse

The optional continuous mode requires the existing `irish-grid_captures` volume. Use these commands individually from the project directory.

| Action | PowerShell command |
|---|---|
| Start the local broker, producer and consumer | `.\run_stream.ps1 -Mode Start` |
| Inspect services, counts, cutoffs and Delta version | `.\run_stream.ps1 -Mode Status` |
| Stop streaming and keep its volumes | `.\run_stream.ps1 -Mode Stop` |

The producer checks the read-only Warehouse export directory every 30 seconds. It sends changed files to `grid.snapshots.v1` and advances its in-memory fingerprint only after broker acknowledgement. A restart can resend snapshots. The producer adds no upstream API requests and can miss intermediate revisions overwritten between polls. The Airflow schedule controls source freshness.

Spark reads at most 16 messages per trigger from a single partition. The driver validates each revision and calls the existing Delta merge. The live stream owns a separate table, checkpoint and SQLite receipt ledger on the `stream-state` volume. Keep these together and run one writer. Same-cutoff conflicts and invalid payloads go to `grid.snapshots.v1.rejects` with the original topic, partition and offset in the event ID. The dead-letter payload is capped at 400,000 bytes. Delivery is at least once. If a process stops between a sink acknowledgement and the receipt commit, Delta ignores identical data on retry and a dead letter can repeat with the same ID. Storage and broker failures stop processing so the checkpoint can be retried.

This single-machine configuration publishes no Kafka host ports. It has no broker redundancy. The streaming table is independent of the Power BI download and the local batch Delta table.

## Fabric and Power BI

Download [the two-page Power BI project](power-bi/IrishGrid.zip) and extract the whole archive. Open **IrishGrid.pbip** and select **Refresh** in Power BI Desktop. The report includes 144 half-hours from the three operational days. The initial benchmark is **138 matches across 140 closed periods (98.57%)**. The report excludes the replay. See [the report guide](power-bi/README.md) for the optional PostgreSQL import and audit walkthrough.

Run `python power-bi/build_report.py` from this directory to reproduce the ZIP from `history.js`. This replaces the generated archive only. Keep any Desktop edits in a separate extracted folder. The original CSV and Fabric examples below use the 20 December sample.

- Upload one exported CSV to `Files/irish-grid/intervals.csv` in a Fabric Lakehouse. Import [load_gold.ipynb](fabric/load_gold.ipynb) and attach the Lakehouse as default. The first cell targets the sample. For a collected snapshot set `sample = False` and use the exact `asOf` in that export's data.js. The notebook checks grain and merges newer snapshots into a Delta table by UTC start. Sample and operational tables are separate.
- In Power BI Desktop create a blank query named `Intervals`, paste [Intervals.pq](power-bi/Intervals.pq) in Advanced Editor and adjust the file path. Add [the measures](power-bi/measures.dax) individually. Alternatively use the Fabric table as the source with the same model name.
- Use UTC start on the shared axis, actual and forecast as lines and settlement price in a separate column chart. Set Coverage to percentage and filter the audit table to price status other than received. The sample should show 91.67% coverage, 461.76 MW mean absolute gap and a blank pre-delivery MAE.

The included browser report is the working front end. The notebook, query and measures are integration source files. A hosted workspace and Power BI report require separate execution.

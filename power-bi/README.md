# Irish Grid Intelligence · Power BI

Extract the entire ZIP into a new folder. Open **IrishGrid.pbip** in Power BI Desktop with Power BI project and enhanced report format support enabled. Select **Home → Refresh** to load the embedded warehouse data. Keep the Report and SemanticModel directories together. Save a separate copy before making changes.

## Wind and prices

Use the delivery day filter to compare wind generation and forecast with the half-hour settlement price. Positive gap means less wind than forecast. The right chart compares mean price across two groups of matched intervals. If a day has only one group, the other mean is blank. The chart describes observed prices and does not establish a causal effect.

## Settlement audit

The default snapshot covers 21–23 December 2026 UTC. It contains 144 calendar slots, 140 closed intervals and 138 matches (98.57%). The 20 December sample is excluded. Select **23 December** and **unavailable** in the price status filter to find 21:00 and 21:30. Future and in-progress prices are excluded from missing counts. Clear both filters to see the totals again.

Forecast basis refers to when the warehouse captured the forecast. Only 36 matched half-hours have both quarter-hour forecasts captured before delivery. The remaining forecast comparisons are retrospective.

## Optional connection to the local warehouse

The default report is a fixed import and contains no credentials. For new data, keep the Docker services running. In Power BI Desktop, select Transform data, select the Intervals query and replace the entire Advanced Editor expression with the contents of PostgreSQL.pq. Connect to the local grid database using the grid account. Enter credentials only in the Power BI connection prompt. Select Close & Apply, then Refresh.

This import reads analytics.stg_intervals and keeps Warehouse records only. Refresh obtains all days currently held in PostgreSQL. Airflow updates the warehouse on its own schedule. Refreshing the embedded copy only reloads its fixed records.

The source is the all-island EirGrid wind export and SEMO BM-026 reports. Times are UTC, output is in MW and settlement prices are in €/MWh.

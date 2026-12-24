select dataset, date_key, time_key, region_key, 'eirgrid' as source_key,
       start_utc, snapshot_utc, actual_mw, forecast_mw, gap_mw, ramp_mw, forecast_basis
from {{ ref('stg_intervals') }}

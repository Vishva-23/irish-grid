select dataset, date_key, time_key, region_key, 'semo' as source_key,
       start_utc, snapshot_utc, eur_mwh, trailing_price, price_status
from {{ ref('stg_intervals') }}

select i.*, delivery_day as date_key,
       to_char(start_utc at time zone 'UTC', 'HH24:MI') as time_key,
       'ALL' as region_key,
       case when start_utc > snapshot_utc then 'future'
            when start_utc + interval '30 minutes' > snapshot_utc then 'in progress'
            else 'closed' end as period_state
from {{ source('grid', 'intervals') }} i

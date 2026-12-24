select distinct
    to_char(start_utc at time zone 'UTC', 'HH24:MI') as time_key,
    1 + cast(extract(hour from start_utc at time zone 'UTC') as integer) * 2
      + cast(extract(minute from start_utc at time zone 'UTC') as integer) / 30 as utc_period,
    case when extract(hour from start_utc at time zone 'UTC') >= 17
          and extract(hour from start_utc at time zone 'UTC') < 19
         then 'evening peak' else 'other' end as analysis_window
from {{ source('grid', 'intervals') }}

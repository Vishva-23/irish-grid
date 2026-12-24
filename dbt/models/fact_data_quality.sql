-- One row per feed and half-hour. Retain the source status alongside the time-aware assessment.
select dataset, date_key, time_key, region_key, start_utc, snapshot_utc, period_state,
       'eirgrid' as source_key,
       case when gap_mw is not null then 'complete'
            when period_state <> 'closed' then period_state
            when actual_mw is null and forecast_mw is null then 'missing both'
            when actual_mw is null then 'missing actual'
            else 'missing forecast' end as quality_status
from {{ ref('stg_intervals') }}
union all
select dataset, date_key, time_key, region_key, start_utc, snapshot_utc, period_state,
       'semo' as source_key,
       case when eur_mwh is not null then 'complete'
            when period_state <> 'closed' then period_state
            when price_status = 'unavailable' then 'awaiting report'
            else price_status end as quality_status
from {{ ref('stg_intervals') }}

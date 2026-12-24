with expected as (
    select dataset, start_utc from {{ source('grid','intervals') }}
),
observed as (
    select dataset, start_utc, source_key from {{ ref('fact_wind_generation') }}
    union all
    select dataset, start_utc, source_key from {{ ref('fact_market_price') }}
    union all
    select dataset, start_utc, source_key || '_quality' from {{ ref('fact_data_quality') }}
)
select e.dataset, e.start_utc
from expected e left join observed o using (dataset, start_utc)
group by e.dataset, e.start_utc
having count(o.source_key) <> 4 or count(distinct o.source_key) <> 4

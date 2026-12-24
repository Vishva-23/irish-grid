select q.dataset, q.start_utc, q.source_key
from {{ ref('fact_data_quality') }} q
left join {{ ref('dim_date') }} d using (date_key)
left join {{ ref('dim_time') }} t using (time_key)
left join {{ ref('dim_region') }} r using (region_key)
left join {{ ref('dim_source') }} s using (source_key)
where d.date_key is null or t.time_key is null or r.region_key is null or s.source_key is null
union all
select p.dataset, p.started_utc, p.source_key
from {{ ref('fact_pipeline_run') }} p
left join {{ ref('dim_date') }} d using (date_key)
left join {{ ref('dim_source') }} s using (source_key)
where d.date_key is null or s.source_key is null

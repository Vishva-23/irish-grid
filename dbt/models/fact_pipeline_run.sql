select run_key, dataset, delivery_day as date_key, 'pipeline' as source_key,
       trigger_type, task_name, started_utc, finished_utc, status, stage,
       matched, duration_seconds
from {{ source('grid', 'pipeline_runs') }}

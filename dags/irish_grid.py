from datetime import datetime, timedelta, timezone

from airflow import DAG
from airflow.models.param import Param
from airflow.operators.bash import BashOperator

with DAG(
    "irish_grid",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    schedule="*/15 * * * *",
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=2)},
) as dag:
    for label, offset in [("today", 0), ("yesterday", 1)]:
        BashOperator(
            task_id=f"sync_{label}",
            bash_command='bash /opt/grid/run.sh sync "$GRID_DAY"',
            env={"GRID_DAY": "{{ macros.ds_add(data_interval_end | ds, -" + str(offset) + ") }}"},
            append_env=True,
        )


with DAG(
    "irish_grid_backfill",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    params={
        "first_day": Param(type="string", format="date", title="First UTC day"),
        "last_day": Param(type="string", format="date", title="Last UTC day (inclusive)"),
    },
) as backfill:
    BashOperator(
        task_id="load_range",
        bash_command='bash /opt/grid/run.sh backfill "$FIRST_DAY" "$LAST_DAY"',
        env={"FIRST_DAY": "{{ params.first_day }}", "LAST_DAY": "{{ params.last_day }}"},
        append_env=True,
    )

CREATE TABLE IF NOT EXISTS public.calendar (
    delivery_day date PRIMARY KEY,
    calendar_year integer NOT NULL,
    calendar_month integer NOT NULL,
    weekday_name text NOT NULL,
    is_weekend boolean NOT NULL,
    season text NOT NULL,
    roi_public_holiday text
);

CREATE TABLE IF NOT EXISTS public.pipeline_runs (
    run_key text PRIMARY KEY,
    dataset text NOT NULL,
    delivery_day date NOT NULL REFERENCES public.calendar(delivery_day),
    trigger_type text NOT NULL,
    task_name text NOT NULL,
    started_utc timestamptz NOT NULL,
    finished_utc timestamptz,
    status text NOT NULL,
    stage text NOT NULL,
    matched integer CHECK (matched BETWEEN 0 AND 48),
    duration_seconds numeric
);

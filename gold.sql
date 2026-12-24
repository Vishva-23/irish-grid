-- One row per UTC half-hour. Apply capture cutoff before ranking any revisions.
WITH candidates AS (
    SELECT i.start_utc AS slot, s.*, b.captured_utc,
           CASE WHEN s.metric='forecast' AND b.captured_utc < i.start_utc THEN 1 ELSE 0 END AS prior
    FROM dim_interval i
    JOIN silver s ON s.start_utc IN (i.start_utc, i.quarter_two)
    JOIN bronze b ON b.id=s.raw_id
    WHERE i.day=:day AND b.captured_utc <= :as_of
),
ranked AS (
    SELECT *, ROW_NUMBER() OVER (
        PARTITION BY metric, start_utc
        ORDER BY prior DESC, published_utc DESC, captured_utc DESC, raw_id DESC
    ) AS version_rank
    FROM candidates
),
wind AS (
    SELECT slot,
           CASE WHEN COUNT(*) FILTER (WHERE metric='actual')=2
                THEN ROUND(AVG(value) FILTER (WHERE metric='actual'), 3) END AS actual_mw,
           CASE WHEN COUNT(*) FILTER (WHERE metric='forecast')=2
                THEN ROUND(AVG(value) FILTER (WHERE metric='forecast'), 3) END AS forecast_mw,
           CASE WHEN SUM(prior)=2 THEN 'pre-delivery'
                WHEN COUNT(*) FILTER (WHERE metric='forecast')=2 THEN 'retrospective'
                ELSE 'missing' END AS forecast_basis,
           MAX(captured_utc) FILTER (WHERE metric='forecast') AS forecast_seen_utc,
           MAX(captured_utc) FILTER (WHERE metric='actual') AS actual_seen_utc,
           MAX(raw_id) FILTER (WHERE metric='actual' AND slot=start_utc) AS actual_q1,
           MAX(raw_id) FILTER (WHERE metric='actual' AND slot<>start_utc) AS actual_q2,
           MAX(raw_id) FILTER (WHERE metric='forecast' AND slot=start_utc) AS forecast_q1,
           MAX(raw_id) FILTER (WHERE metric='forecast' AND slot<>start_utc) AS forecast_q2
    FROM ranked WHERE version_rank=1 AND metric IN ('actual','forecast')
    GROUP BY slot
),
rejects AS (
    SELECT q.start_utc, q.reason,
           ROW_NUMBER() OVER (PARTITION BY q.start_utc ORDER BY b.captured_utc DESC, b.id DESC) AS seq
    FROM quarantine q JOIN bronze b ON b.id=q.raw_id
    WHERE b.feed='semo' AND b.captured_utc <= :as_of
)
SELECT i.start_utc, w.actual_mw, w.forecast_mw,
       ROUND(w.forecast_mw - w.actual_mw, 3) AS gap_mw,
       p.value AS eur_mwh,
       CASE WHEN p.value IS NOT NULL THEN 'received'
            ELSE COALESCE(q.reason,'unavailable') END AS price_status,
       COALESCE(w.forecast_basis,'missing') AS forecast_basis,
       w.forecast_seen_utc, w.actual_seen_utc, p.published_utc AS price_published_utc,
       p.captured_utc AS price_seen_utc,
       w.actual_q1, w.actual_q2, w.forecast_q1, w.forecast_q2, p.raw_id AS price_id
FROM dim_interval i
LEFT JOIN wind w ON w.slot=i.start_utc
LEFT JOIN ranked p ON p.slot=i.start_utc AND p.metric='price' AND p.version_rank=1
LEFT JOIN rejects q ON q.start_utc=i.start_utc AND q.seq=1
WHERE i.day=:day
ORDER BY i.start_utc;

select
    w.dataset,
    w.date_key as delivery_day,
    count(*) as periods,
    count(*) filter (where gap_mw is not null and eur_mwh is not null) as matched,
    count(*) filter (where price_status = 'empty report') as empty_reports,
    max(case when gap_mw > 0 then gap_mw end) as largest_shortfall_mw,
    max(eur_mwh) as peak_eur_mwh,
    avg(abs(gap_mw)) as mean_absolute_gap_mw,
    avg(abs(gap_mw)) filter (where forecast_basis = 'pre-delivery') as pre_delivery_mae_mw,
    max(abs(ramp_mw)) as largest_absolute_ramp_mw,
    max(w.snapshot_utc) as snapshot_utc,
    count(*) filter (where i.period_state = 'closed') as closed_periods,
    count(*) filter (where i.period_state = 'closed' and w.gap_mw is not null
                     and p.eur_mwh is not null) as closed_matches,
    avg(p.eur_mwh) filter (where i.period_state = 'closed' and w.gap_mw > 0) as below_forecast_eur_mwh,
    avg(p.eur_mwh) filter (where i.period_state = 'closed' and w.gap_mw <= 0) as at_or_above_forecast_eur_mwh
from {{ ref('fact_wind_generation') }} w
join {{ ref('fact_market_price') }} p using (dataset, start_utc, region_key)
join (select dataset, start_utc, region_key, period_state from {{ ref('stg_intervals') }}) i
    using (dataset, start_utc, region_key)
group by w.dataset, w.date_key

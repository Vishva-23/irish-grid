select * from {{ source('grid', 'intervals') }}
where (eur_mwh is null) <> (price_status <> 'received')
   or abs(gap_mw - (forecast_mw - actual_mw)) > 0.002

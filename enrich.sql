-- Windows reset at UTC midnight. Suppress incomplete two-hour averages.
SELECT start_utc, actual_mw, forecast_mw, gap_mw, eur_mwh, price_status, forecast_basis,
       actual_mw - LAG(actual_mw) OVER (ORDER BY start_utc) AS ramp_mw,
       CASE WHEN COUNT(eur_mwh) OVER trailing = 4
            THEN AVG(eur_mwh) OVER trailing END AS trailing_price
FROM snapshot
WINDOW trailing AS (ORDER BY start_utc ROWS BETWEEN 3 PRECEDING AND CURRENT ROW)
ORDER BY start_utc

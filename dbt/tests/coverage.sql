select * from {{ ref('daily_market') }}
where periods <> 48 or matched > periods
   or closed_matches > closed_periods or closed_periods > periods or closed_matches > matched
   or (dataset = 'Sample' and (matched <> 44 or empty_reports <> 2
       or largest_shortfall_mw is distinct from 1199 or peak_eur_mwh is distinct from 479.15))

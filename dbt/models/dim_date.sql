select delivery_day as date_key, calendar_year, calendar_month, weekday_name,
       is_weekend, season, roi_public_holiday
from {{ source('grid', 'calendar') }}

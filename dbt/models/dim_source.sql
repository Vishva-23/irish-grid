select 'eirgrid' as source_key, 'EirGrid' as provider, 'Wind export' as feed, 15 as cadence_minutes
union all select 'semo', 'SEMO', 'BM-026 settlement prices', 30
union all select 'pipeline', 'Irish Grid', 'Combined processing', null

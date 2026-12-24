let
    Database = PostgreSQL.Database("127.0.0.1:55432", "grid", [CreateNavigationProperties=false]),
    Intervals = Database{[Schema="analytics", Item="stg_intervals"]}[Data],
    Operational = Table.SelectRows(Intervals, each [dataset] = "Warehouse"),
    Columns = Table.SelectColumns(Operational, {"delivery_day","start_utc","actual_mw","forecast_mw",
        "gap_mw","eur_mwh","period_state","price_status","forecast_basis","snapshot_utc"}),
    Status = Table.AddColumn(Columns, "Price status",
        each if [period_state] = "closed" then [price_status] else [period_state], type text),
    Renamed = Table.RenameColumns(Table.RemoveColumns(Status, {"price_status"}), {
        {"delivery_day","Day"}, {"start_utc","Start UTC"}, {"actual_mw","Actual MW"},
        {"forecast_mw","Forecast MW"}, {"gap_mw","Gap MW"}, {"eur_mwh","Price EUR"},
        {"period_state","Period"}, {"forecast_basis","Forecast basis"}, {"snapshot_utc","Snapshot UTC"}}),
    Utc = (stamp) => DateTimeZone.RemoveZone(DateTimeZone.ToUtc(DateTimeZone.From(stamp))),
    TextDates = Table.TransformColumns(Renamed, {
        {"Day", each Date.ToText(Date.From(_), "yyyy-MM-dd", "en-IE"), type text},
        {"Start UTC", each Utc(_), type datetime},
        {"Snapshot UTC", each DateTime.ToText(Utc(_), "yyyy-MM-dd HH:mm:ss", "en-IE"), type text}}),
    Typed = Table.TransformColumnTypes(TextDates, {{"Actual MW",type number},{"Forecast MW",type number},
        {"Gap MW",type number},{"Price EUR",type number},{"Period",type text},{"Forecast basis",type text}})
in
    Typed

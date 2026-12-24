let
    Path = "C:\path\to\irish-grid\intervals.csv",
    Source = Csv.Document(File.Contents(Path), [Delimiter=",", Encoding=65001, QuoteStyle=QuoteStyle.Csv]),
    Headers = Table.PromoteHeaders(Source, [PromoteAllScalars=true]),
    Nulls = Table.ReplaceValue(Headers, "", null, Replacer.ReplaceValue, Table.ColumnNames(Headers)),
    Measures = Table.TransformColumnTypes(Nulls, {
        {"actual_mw", type number}, {"forecast_mw", type number}, {"gap_mw", type number},
        {"eur_mwh", type number}, {"actual_q1", Int64.Type}, {"actual_q2", Int64.Type},
        {"forecast_q1", Int64.Type}, {"forecast_q2", Int64.Type}, {"price_id", Int64.Type}
    }, "en-IE"),
    Timestamps = Table.TransformColumns(Measures,
        List.Transform({"start_utc", "forecast_seen_utc", "actual_seen_utc", "price_published_utc", "price_seen_utc"},
            (column) => {column, each if _ = null then null else DateTimeZone.RemoveZone(
                DateTimeZone.ToUtc(DateTimeZone.FromText(_))), type nullable datetime})),
    Day = Table.AddColumn(Timestamps, "Day", each Date.From([start_utc]), type date)
in
    Day

"""Build a portable PBIP release from the verified warehouse snapshots."""
import base64
import json
from datetime import datetime, timedelta
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/"
REPORT = "IrishGrid.Report/"
MODEL = "IrishGrid.SemanticModel/"
DEF = REPORT + "definition/"
PAGES = ["0e01c5a511aa62e01701", "0e01c5a511aa62e01702"]
FIELDS = {
    "Day": "string", "Start UTC": "dateTime", "Actual MW": "double",
    "Forecast MW": "double", "Gap MW": "double", "Price EUR": "double",
    "Period": "string", "Price status": "string", "Forecast basis": "string",
    "Snapshot UTC": "string",
}
NUM = "#,0.0;-#,0.0;0.0"
EUR = "€#,0.00;-€#,0.00;€0.00"
CLOSED = 'Intervals[Period] = "closed"'
PAIRED = CLOSED + " && NOT ISBLANK(Intervals[Price EUR]) && NOT ISBLANK(Intervals[Gap MW])"
MEASURES = {
    "Closed intervals": (f"COUNTROWS(FILTER(Intervals, {CLOSED})) + 0", "0"),
    "Matched intervals": (f"COUNTROWS(FILTER(Intervals, {PAIRED})) + 0", "0"),
    "Coverage": ("DIVIDE([Matched intervals], [Closed intervals])", "0.00%"),
    "Missing prices": (f"COUNTROWS(FILTER(Intervals, {CLOSED} && ISBLANK(Intervals[Price EUR]))) + 0", "0"),
    "Wind gaps": (f"COUNTROWS(FILTER(Intervals, {CLOSED} && ISBLANK(Intervals[Gap MW]))) + 0", "0"),
    "Early forecasts": (f'COUNTROWS(FILTER(Intervals, {PAIRED} && Intervals[Forecast basis] = "pre-delivery")) + 0', "0"),
    "Actual": (f"AVERAGEX(FILTER(Intervals, {CLOSED}), Intervals[Actual MW])", NUM),
    "Forecast": ("AVERAGE(Intervals[Forecast MW])", NUM),
    "Settlement price": (f"AVERAGEX(FILTER(Intervals, {CLOSED}), Intervals[Price EUR])", EUR),
    "Peak price": (f"MAXX(FILTER(Intervals, {CLOSED}), Intervals[Price EUR])", EUR),
    "Mean absolute gap": (f"AVERAGEX(FILTER(Intervals, {CLOSED} && NOT ISBLANK(Intervals[Gap MW])), ABS(Intervals[Gap MW]))", NUM),
    "Below forecast": (f"AVERAGEX(FILTER(Intervals, {PAIRED} && Intervals[Gap MW] > 0), Intervals[Price EUR])", EUR),
    "At or above forecast": (f"AVERAGEX(FILTER(Intervals, {PAIRED} && Intervals[Gap MW] <= 0), Intervals[Price EUR])", EUR),
}


def observations():
    js = (ROOT.parent / "history.js").read_text(encoding="utf-8").strip()
    snapshots = json.loads(js.removeprefix("window.gridHistory = ").removesuffix(";"))
    seen = set()
    for snapshot in snapshots:
        rows = snapshot["rows"]
        cutoff = datetime.fromisoformat(snapshot["asOf"])
        midnight = datetime.fromisoformat(rows[0]["start_utc"]).replace(hour=0, minute=0)
        if snapshot["source"] != "Warehouse" or len(rows) != 48 or midnight in seen:
            raise ValueError("Expected distinct warehouse days with 48 intervals")
        seen.add(midnight)
        for i, row in enumerate(rows):
            t = datetime.fromisoformat(row["start_utc"])
            if t != midnight + timedelta(minutes=30*i) or t.utcoffset() != timedelta(0):
                raise ValueError("Invalid UTC interval sequence")
            state = "future" if t > cutoff else "in progress" if t + timedelta(minutes=30) > cutoff else "closed"
            status = row["price_status"] if state == "closed" else state
            yield [t.date().isoformat(), t.strftime("%Y-%m-%d %H:%M"), row["actual_mw"],
                   row["forecast_mw"], row["gap_mw"], row["eur_mwh"], state, status,
                   row["forecast_basis"], cutoff.strftime("%Y-%m-%d %H:%M:%S")]


def semantic_model():
    raw = json.dumps(list(observations()), allow_nan=False, separators=(",", ":")).encode()
    payload = base64.b64encode(raw).decode()
    names = ", ".join(json.dumps(k) for k in FIELDS)
    types = ", ".join('{"%s", type %s}' % (k, "number" if v == "double" else "text")
                      for k, v in FIELDS.items() if v != "dateTime")
    source = ["let", f'    Rows = Json.Document(Binary.FromText("{payload}", BinaryEncoding.Base64)),',
              f"    Data = Table.FromRows(Rows, {{{names}}}),",
              '    Timed = Table.TransformColumns(Data, {{"Start UTC", each DateTime.FromText(_, '
              '[Format="yyyy-MM-dd HH:mm", Culture="en-IE"]), type datetime}}),',
              f'    Typed = Table.TransformColumnTypes(Timed, {{{types}}}, "en-IE")', "in", "    Typed"]
    table = {
        "name": "Intervals",
        "columns": [{"name": k, "dataType": v, "sourceColumn": k, "summarizeBy": "none"} |
                    ({"formatString": EUR if k == "Price EUR" else NUM} if v == "double" else
                     {"formatString": "dd MMM HH:mm"} if v == "dateTime" else {})
                    for k, v in FIELDS.items()],
        "measures": [{"name": k, "expression": expr, "formatString": fmt}
                     for k, (expr, fmt) in MEASURES.items()],
        "partitions": [{"name": "Intervals", "mode": "import",
                        "source": {"type": "m", "expression": source}}],
    }
    return {"name": "IrishGrid", "compatibilityLevel": 1600,
            "model": {"culture": "en-IE", "sourceQueryCulture": "en-IE",
                      "defaultPowerBIDataSourceVersion": "powerBI_V3", "tables": [table]}}


def literal(value):
    token = "'" + value.replace("'", "''") + "'" if isinstance(value, str) else (
        str(value).lower() if isinstance(value, bool) else str(value) + "D")
    return {"expr": {"Literal": {"Value": token}}}


def color(code):
    return {"solid": {"color": literal(code)}}


def props(**kwargs):
    return [{"properties": kwargs}]


def field(name):
    kind = "Measure" if name in MEASURES else "Column"
    if kind == "Column" and name not in FIELDS:
        raise ValueError(name)
    return {kind: {"Expression": {"SourceRef": {"Entity": "Intervals"}}, "Property": name}}


def chart(kind, title, roles, sort=None):
    state = {role: {"projections": [{"field": field(k), "queryRef": "Intervals." + k,
              "nativeQueryRef": k} for k in keys]} for role, keys in roles.items()}
    query = {"queryState": state}
    if sort:
        query["sortDefinition"] = {"sort": [{"field": field(sort), "direction": "Ascending"}]}
    objects = {"background": props(show=literal(True), color=color("#FFFFFF"), transparency=literal(0)),
               "title": props(show=literal(True), text=literal(title), fontColor=color("#103C34"),
                              fontSize=literal(12), bold=literal(True))}
    visual = {"visualType": kind, "query": query, "visualContainerObjects": objects,
              "drillFilterOtherVisuals": True}
    if kind == "card":
        visual["objects"] = {"labels": props(color=color("#007761"), fontSize=literal(26),
                                             labelDisplayUnits=literal(0)),
                             "categoryLabels": props(show=literal(False))}
    if kind == "slicer":
        visual["objects"] = {"data": props(mode=literal("Dropdown")), "header": props(show=literal(False))}
    if roles.get("Category") == ["Start UTC"]:
        visual["objects"] = {
            "categoryAxis": props(axisType=literal("Scalar"), showAxisTitle=literal(False),
                                  fontSize=literal(10)),
            "valueAxis": props(showAxisTitle=literal(False), fontSize=literal(10))}
    if kind == "clusteredBarChart":
        visual["objects"] = {"labels": props(show=literal(True), labelDisplayUnits=literal(0),
                                             labelPrecision=literal(2), fontSize=literal(10))}
    if kind == "tableEx":
        visual["objects"] = {
            "values": props(fontSize=literal(11)),
            "columnHeaders": props(fontSize=literal(11), bold=literal(True)),
            "grid": props(rowPadding=literal(4))}
    return visual


def header(text, subtitle):
    def line(value, size, ink):
        return {"textRuns": [{"value": value, "textStyle": {
            "fontFamily": "Segoe UI", "fontSize": size, "color": ink}}]}
    return {"visualType": "textbox", "objects": {"general": props(paragraphs=[
        line(text, "19pt", "#FFFFFF"), line(subtitle, "10pt", "#C6F39C")])},
        "visualContainerObjects": {"background": props(show=literal(True), color=color("#103C34"),
                                                        transparency=literal(0))}}


def layout(page):
    market = page == 0
    title = "Irish Grid   /   Wind and prices" if market else "Irish Grid   /   Settlement audit"
    sub = ("EirGrid and SEMO   •   UTC half-hours   •   Positive gap means wind below forecast"
           if market else "Coverage uses closed periods only   •   Filter by status to isolate missing reports")
    yield 20, 16, 916, 80, header(title, sub)
    yield 948, 16, 312, 80, chart("slicer", "Delivery day · UTC", {"Values": ["Day"]})
    cards = ([("Matched intervals", "Matched half-hours"), ("Coverage", "Coverage"),
              ("Peak price", "Peak price · €/MWh"), ("Mean absolute gap", "Mean absolute gap · MW")]
             if market else [("Closed intervals", "Closed half-hours"), ("Missing prices", "Missing prices"),
                             ("Wind gaps", "Wind gaps"), ("Early forecasts", "Pre-delivery matches")])
    for i, (metric, label) in enumerate(cards):
        yield 20 + i*313, 108, 301, 100, chart("card", label, {"Values": [metric]})
    if market:
        yield 20, 220, 815, 238, chart("lineChart", "All-island wind generation · MW",
            {"Category": ["Start UTC"], "Y": ["Actual", "Forecast"]}, "Start UTC")
        yield 20, 470, 815, 234, chart("clusteredColumnChart", "Imbalance settlement price · €/MWh",
            {"Category": ["Start UTC"], "Y": ["Settlement price"]}, "Start UTC")
        yield 847, 220, 413, 484, chart("clusteredBarChart", "Mean price by wind output · €/MWh",
            {"Category": ["Day"], "Y": ["Below forecast", "At or above forecast"]}, "Day")
    else:
        yield 20, 220, 913, 170, chart("tableEx", "Daily completeness and capture time",
            {"Values": ["Day", "Closed intervals", "Matched intervals", "Coverage", "Snapshot UTC"]}, "Day")
        yield 945, 220, 315, 170, chart("slicer", "Price status", {"Values": ["Price status"]})
        yield 20, 402, 1240, 302, chart("tableEx", "Half-hour audit · wind in MW and price in €/MWh",
            {"Values": ["Start UTC", "Period", "Actual MW", "Forecast MW", "Gap MW",
                        "Price EUR", "Price status", "Forecast basis"]}, "Start UTC")


def document(path, **values):
    return {"$schema": SCHEMA + path + "/schema.json", **values}


def project():
    report = "item/report/definition/"
    yield "IrishGrid.pbip", document("pbip/pbipProperties/1.0.0", version="1.0",
        artifacts=[{"report": {"path": REPORT.rstrip("/")}}], settings={"enableAutoRecovery": True})
    yield MODEL + "definition.pbism", document("item/semanticModel/definitionProperties/1.0.0", version="1.0")
    yield MODEL + "model.bim", semantic_model()
    yield REPORT + "definition.pbir", document("item/report/definitionProperties/2.0.0", version="4.0",
        datasetReference={"byPath": {"path": "../" + MODEL.rstrip("/")}})
    yield DEF + "version.json", document(report + "versionMetadata/1.0.0", version="2.0.0")
    theme = "IrishGrid.json"
    yield REPORT + "StaticResources/RegisteredResources/" + theme, {
        "name": "Irish Grid", "dataColors": ["#007761", "#8060BA", "#D49136", "#245573", "#48A58A"],
        "foreground": "#103C34", "background": "#FFFFFF", "tableAccent": "#007761"}
    yield DEF + "report.json", document(report + "report/2.0.0",
        themeCollection={"customTheme": {"name": theme, "reportVersionAtImport": "5.55",
                                         "type": "RegisteredResources"}},
        resourcePackages=[{"name": "RegisteredResources", "type": "RegisteredResources",
                           "items": [{"name": theme, "path": theme, "type": "CustomTheme"}]}])
    yield DEF + "pages/pages.json", document(report + "pagesMetadata/1.0.0",
        pageOrder=PAGES, activePageName=PAGES[0])
    for n, page in enumerate(PAGES):
        folder = DEF + "pages/" + page + "/"
        yield folder + "page.json", document(report + "page/2.0.0", name=page,
            displayName=["Wind and prices", "Settlement audit"][n], displayOption="FitToPage",
            width=1280, height=720, objects={"background": props(color=color("#EFF4F0"), transparency=literal(0))})
        for i, (x, y, w, h, visual) in enumerate(layout(n)):
            key = page[:16] + f"{n+1:02x}{i+1:02x}"
            yield folder + "visuals/" + key + "/visual.json", document(report + "visualContainer/2.1.0",
                name=key, position=dict(x=x, y=y, width=w, height=h, z=i*1000, tabOrder=i*1000), visual=visual)


def build():
    files = {path: (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
             for path, data in project()}
    for name in ("README.md", "PostgreSQL.pq"):
        files[name] = (ROOT / name).read_text(encoding="utf-8").encode("utf-8")
    target = ROOT / "IrishGrid.zip"
    with ZipFile(target.with_suffix(".tmp"), "w") as archive:
        for path, data in files.items():
            archive.writestr(ZipInfo(path), data, compress_type=ZIP_DEFLATED)
    target.with_suffix(".tmp").replace(target)
    print(f"{target}: {len(files)} files")


if __name__ == "__main__":
    build()

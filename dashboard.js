"use strict";

const get = id => document.getElementById(id);
const deliveryDay = snapshot => snapshot.rows[0].start_utc.slice(0, 10);
const days = [window.gridData, ...(window.gridHistory || [])];
const requested = new URLSearchParams(location.search).get("day");
const snapshot = days.find(d => deliveryDay(d) === requested) || days[0];
const { rows, asOf, source } = snapshot;
const dateLabel = d => new Date(d.rows[0].start_utc).toLocaleDateString("en-IE",
  { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
if (days.length > 1) {
  const picker = get("day");
  picker.hidden = false;
  for (const d of days) picker.add(new Option(dateLabel(d), deliveryDay(d), false, d === snapshot));
  picker.onchange = () => { location.search = "?day=" + picker.value; };
} else {
  get("date").textContent = dateLabel(snapshot);
}
if (snapshot !== days[0]) {
  const fields = Object.keys(rows[0]);
  const quote = value => '"' + String(value ?? "").replaceAll('"', '""') + '"';
  const lines = [fields.join(","), ...rows.map(r => fields.map(k => quote(r[k])).join(","))];
  const link = get("download");
  link.href = URL.createObjectURL(new Blob([lines.join("\r\n") + "\r\n"], { type: "text/csv;charset=utf-8" }));
  link.download = "intervals-" + deliveryDay(snapshot) + ".csv";
}
const fmt = n => n == null ? "—" : n.toLocaleString("en-IE", { maximumFractionDigits: 2 });
const hour = row => row.start_utc.slice(11, 16);
const price = n => n == null ? "—" : "€" + n.toFixed(2);
const maximum = field => rows.reduce((best, row, i) =>
  periodState(row) === "closed" && row[field] != null &&
  (best < 0 || row[field] > rows[best][field]) ? i : best, -1);
const cutoff = Date.parse(asOf);
const gap = maximum("gap_mw");
const peak = maximum("eur_mwh");
function periodState(row) {
  const start = Date.parse(row.start_utc);
  if (start > cutoff) return "future";
  return start + 30 * 60000 > cutoff ? "in progress" : "closed";
}
const closed = rows.filter(row => periodState(row) === "closed");
const pairs = closed.filter(row => row.gap_mw != null && row.eur_mwh != null);
const matched = pairs.length;
const missing = closed.filter(row => row.eur_mwh == null);
const empty = missing.filter(row => row.price_status === "empty report").length;
let selected = gap < 0 ? 0 : gap;

get("mode").textContent = (source === "Sample" ? "Replay" : closed.length < 48 ? "Partial day" : "Snapshot") +
  " · " + asOf.slice(0, 16).replace("T", " ") + " UTC";
for (const id of ["below", "above"]) {
  const group = pairs.filter(r => (r.gap_mw > 0) === (id === "below"));
  const mean = group.length ? group.reduce((sum, r) => sum + r.eur_mwh, 0) / group.length : null;
  get(id).innerHTML = mean == null ? "No matches" : price(mean) + "/MWh<small>" +
    group.length + (group.length === 1 ? " interval" : " intervals") + "</small>";
}
const early = pairs.filter(r => r.forecast_basis === "pre-delivery").length;
get("basis").textContent = early + " of " + matched + " matched intervals use forecasts captured before delivery. " +
  "The comparison describes this day and cannot establish cause.";

function tile(id, label, value, unit, caption, index) {
  const element = get(id);
  element.innerHTML = `<b>${label}</b><strong>${value}<small>${unit}</small></strong><span>${caption}</span>`;
  if (index >= 0) element.onclick = () => select(index);
  if (index === -1) element.disabled = true;
}

tile("gap", "Largest wind shortfall", gap < 0 ? "—" : fmt(Math.max(0, rows[gap].gap_mw)), "MW",
  gap < 0 ? "Wind data unavailable" : rows[gap].gap_mw > 0 ?
    hour(rows[gap]) + " UTC · " + price(rows[gap].eur_mwh) + "/MWh" : "No recorded shortfall", gap);
tile("peak", "Highest observed price", peak < 0 ? "—" : price(rows[peak].eur_mwh), "/MWh",
  peak < 0 ? "Price data unavailable" : hour(rows[peak]) + " UTC · " + fmt(rows[peak].actual_mw) + " MW actual", peak);
tile("coverage", "Matched closed intervals", matched, "/ " + closed.length, missing.length + " missing prices · " +
  closed.filter(r => r.gap_mw == null).length + " wind gaps");

function draw(canvas, isWind) {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio, ratio);
  const step = (width - 56) / rows.length;
  const x = i => 45 + step * (i + 0.5);
  const values = rows.flatMap(r => isWind ? [r.actual_mw, r.forecast_mw] : [r.eur_mwh]).filter(v => v != null);
  const tick = isWind ? 1000 : 100;
  const low = Math.floor(Math.min(0, ...values) / tick) * tick;
  const high = Math.ceil(Math.max(1, ...values) / tick) * tick;
  const y = v => 17 + (high - v) / (high - low) * (height - 46);
  const line = (x1, y1, x2, y2, color) => {
    ctx.beginPath();
    ctx.strokeStyle = color;
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
  };
  ctx.font = "11px Segoe UI, sans-serif";
  ctx.textAlign = "right";
  ctx.fillStyle = "#526861";
  const stride = tick * Math.ceil((high - low) / tick / (isWind ? 5 : 3));
  for (let v = low; v <= high; v += stride) {
    line(45, y(v), width - 10, y(v), "#e1e9e3");
    ctx.fillText(fmt(v), 37, y(v) + 4);
  }
  ctx.textAlign = "center";
  for (let i = 0; i < 48; i += width < 500 ? 12 : 6) {
    ctx.fillText(hour(rows[i]), x(i), height - 9);
  }
  line(45, y(0), width - 10, y(0), "#afc1ba");
  ctx.fillStyle = "#00776112";
  ctx.fillRect(x(selected) - step / 2, 9, step, height - 32);
  if (isWind) {
    for (const [field, colour] of [["forecast_mw", "#8461c2"], ["actual_mw", "#007761"]]) {
      ctx.setLineDash(field === "forecast_mw" ? [6, 5] : []);
      ctx.strokeStyle = colour;
      ctx.lineWidth = 2.6;
      ctx.beginPath();
      rows.forEach((row, i) => {
        if (row[field] == null) return;
        if (rows[i - 1]?.[field] == null) ctx.moveTo(x(i), y(row[field]));
        else ctx.lineTo(x(i), y(row[field]));
      });
      ctx.stroke();
      ctx.setLineDash([]);
      if (rows[selected][field] != null) {
        ctx.beginPath();
        ctx.arc(x(selected), y(rows[selected][field]), 5, 0, Math.PI * 2);
        ctx.fillStyle = colour;
        ctx.fill();
      }
    }
  } else {
    rows.forEach(({ eur_mwh: value }, i) => {
      if (value == null && periodState(rows[i]) !== "closed") return;
      ctx.fillStyle = value == null ? "#f6cc85" : i === selected ? "#103c34" : "#51a38e";
      const size = value == null ? -8 : y(value) - y(0);
      ctx.fillRect(x(i) - step * 0.38, y(0), step * 0.76, size);
    });
  }
  ctx.lineWidth = 1;
  line(x(selected), 9, x(selected), height - 26, "#123b36aa");
}

function charts() {
  draw(get("wind"), true);
  draw(get("prices"), false);
}

function select(index) {
  selected = (index + 48) % 48;
  const r = rows[selected];
  const end = selected === 47 ? "24:00" : hour(rows[selected + 1]);
  get("slider").value = selected;
  get("slider").setAttribute("aria-valuetext", hour(r) + " UTC");
  const pending = periodState(r) !== "closed";
  const distance = r.gap_mw == null ? (pending ? "Interval " + periodState(r) : "Incomplete wind data") :
    r.gap_mw === 0 ? "On forecast" : fmt(Math.abs(r.gap_mw)) + " MW " + (r.gap_mw > 0 ? "below" : "above") + " forecast";
  get("reading").innerHTML = `<h2>${hour(r)} – ${end}<small>UTC</small></h2>
    <p>${distance}</p>
    <dl><div><dt>Actual</dt><dd>${fmt(r.actual_mw)} MW</dd></div>
    <div><dt>Forecast</dt><dd>${fmt(r.forecast_mw)} MW</dd></div>
    <div><dt>Imbalance price</dt><dd>${price(r.eur_mwh)}/MWh</dd></div></dl>`;
  const message = document.createElement("p");
  const delay = Math.round((Date.parse(r.price_published_utc) - Date.parse(r.start_utc)) / 60000 - 30);
  message.textContent = r.price_published_utc ?
    "SEMO published at " + r.price_published_utc.slice(11, 19) + " UTC, " + delay + " min after interval end." :
    pending ? "Settlement period still open or upcoming." : "Price " + r.price_status + ". Excluded from the price ranking.";
  get("reading").append(message);
  const ids = [r.actual_q1, r.actual_q2, r.forecast_q1, r.forecast_q2].filter(v => v != null);
  const day = r.start_utc.slice(0, 10).replaceAll("-", "");
  const resource = "PUB_30MinAvgImbalPrc_" + day + hour(r).replace(":", "") + ".xml";
  get("trace").innerHTML = `<p>EirGrid · ${r.forecast_basis} forecast<br>
    Wind record IDs · ${[...new Set(ids)].join(", ") || "—"}</p>
    <p>SEMO · record ${r.price_id ?? "—"}<br>${resource}</p>
    <p>${source === "Sample" ? "Replay cutoff" : "Snapshot cutoff"} · ${asOf.slice(0,16).replace("T"," ")} UTC</p>`;
  if (source !== "Sample") {
    for (const [label, stamp] of [["Actual", r.actual_seen_utc], ["Forecast", r.forecast_seen_utc], ["Price", r.price_seen_utc]]) {
      const line = document.createElement("p");
      line.textContent = label + " captured · " + (stamp ? stamp.slice(0, 16).replace("T", " ") + " UTC" : "—");
      get("trace").append(line);
    }
  }
  document.querySelectorAll(".track button, tbody tr").forEach(el => {
    el.classList.toggle(el.tagName === "TR" ? "active" : "selected", Number(el.dataset.index) === selected);
  });
  charts();
}

get("qualityNote").textContent = empty + " empty reports · " + (missing.length - empty) + " other missing prices";
for (const [label, field] of [["Wind", "gap_mw"], ["SEMO price", "eur_mwh"]]) {
  const track = document.createElement("div");
  track.className = "track";
  track.innerHTML = "<span>" + label + "</span>";
  rows.forEach((r, i) => {
    const button = document.createElement("button");
    button.dataset.index = i;
    const valid = r[field] != null;
    const pending = periodState(r) !== "closed";
    const status = valid ? "received" : pending ? periodState(r) : field === "gap_mw" ? "missing" : r.price_status;
    button.title = label + " " + hour(r) + " · " + status;
    button.setAttribute("aria-label", button.title);
    if (!valid) button.className = pending ? "pending" : status === "empty report" ? "empty" : "gap";
    button.onclick = () => select(i);
    track.append(button);
  });
  get("matrix").append(track);
}
get("method").textContent = "Each block represents 30 minutes from 00:00 UTC. Grey marks open or future periods, amber marks missing data and stripes mark empty reports. Wind is the mean of two quarter-hour readings. Positive gaps indicate a shortfall." +
  (rows.some(r => r.forecast_basis === "retrospective") ?
  " Retrospective forecasts were collected after the interval began. Their original issue times are unknown." : "");

function table() {
  const filters = { all: () => true, missing: r => missing.includes(r),
    short: r => r.gap_mw > 0, negative: r => r.eur_mwh < 0 };
  const body = document.querySelector("tbody");
  body.replaceChildren();
  rows.forEach((r, i) => {
    if (!filters[get("filter").value](r)) return;
    const tr = body.insertRow();
    tr.dataset.index = i;
    tr.classList.toggle("active", i === selected);
    const button = document.createElement("button");
    button.textContent = hour(r);
    button.onclick = () => {
      select(i);
      document.querySelector("aside").scrollIntoView({ block: "center" });
    };
    tr.insertCell().append(button);
    const status = r.eur_mwh == null && periodState(r) !== "closed" ? periodState(r) : r.price_status;
    for (const value of [fmt(r.actual_mw), fmt(r.forecast_mw), fmt(r.gap_mw), price(r.eur_mwh), status]) {
      tr.insertCell().textContent = value;
    }
  });
  get("count").textContent = body.rows.length;
}
get("filter").onchange = table;
get("prev").onclick = () => select(selected - 1);
get("next").onclick = () => select(selected + 1);
get("slider").oninput = event => select(Number(event.target.value));
for (const chart of [get("wind"), get("prices")]) {
  chart.onclick = event => select(Math.min(47, Math.max(0, Math.floor((event.offsetX - 45) * 48 / (chart.clientWidth - 56)))));
}
window.addEventListener("resize", charts);
table();
select(selected);

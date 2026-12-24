// Run the actual dashboard scripts offline. A small DOM stub captures controls and CSV blobs.
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const read = file => readFileSync(join(__dirname, file), "utf8");

function render(day) {
  const drawing = new Proxy({}, { get: () => () => {} });
  const element = () => ({
    dataset: {}, children: [], rows: [], classList: { toggle() {} },
    clientWidth: 620, clientHeight: 220, getContext: () => drawing,
    add(item) { this.children.push(item); },
    append(item) { this.children.push(item); },
    replaceChildren() { this.rows = []; },
    insertRow() { const row = element(); this.rows.push(row); return row; },
    insertCell() { const cell = element(); this.children.push(cell); return cell; },
    setAttribute() {}, scrollIntoView() {}
  });
  const els = Object.fromEntries([...read("index.html").matchAll(/\bid="([^"]+)"/g)]
    .map(match => [match[1], element()]));
  els.filter.value = "all";
  els.tbody = element();
  const location = {search: "?day=" + day};
  const context = vm.createContext({
    window: { addEventListener() {} }, location, URLSearchParams, Blob,
    URL: { createObjectURL(blob) { els.blob = blob; return "blob:test"; } },
    Option: class { constructor(label, value, _, selected) { Object.assign(this, {label, value, selected}); } },
    document: {
      getElementById: id => els[id], createElement: element,
      querySelector: key => els[key] || element(), querySelectorAll: () => []
    }
  });
  for (const file of ["data.js", "history.js", "dashboard.js"]) {
    vm.runInContext(read(file), context, {filename: file});
  }
  return {els, location};
}

for (const [day, matches, closed, missing, below, above] of [
  ["2026-12-20", 44, 48, 4, "66.44", "227.39"],
  ["2026-12-21", 48, 48, 0, "237.03", "223.29"],
  ["2026-12-22", 48, 48, 0, "93.16", "183.76"],
  ["2026-12-23", 42, 44, 2, "142.11", "No matches"]
]) {
  test(day + " coverage, filters, navigation and CSV", async () => {
    const {els, location} = render(day);
    assert.equal(els.day.children.find(o => o.selected).value, day);
    assert.ok(els.coverage.innerHTML.includes(">" + matches + "<small>/ " + closed + "</small>"));
    assert.ok(els.below.innerHTML.includes(below));
    assert.ok(els.above.innerHTML.includes(above));
    assert.equal(els.tbody.rows.length, 48);
    els.filter.value = "missing";
    els.filter.onchange();
    assert.equal(els.tbody.rows.length, missing);
    els.slider.oninput({target: {value: "47"}});
    els.next.onclick();
    assert.equal(els.slider.value, 0);
    els.prev.onclick();
    assert.equal(els.slider.value, 47);
    els.peak.onclick();
    assert.ok(els.reading.innerHTML.includes("Imbalance price"));
    const csv = els.blob ? await els.blob.text() : read("intervals.csv");
    const lines = csv.trim().split(/\r?\n/);
    assert.equal(lines.length, 49);
    assert.ok(lines.slice(1).every(row => row.replace(/^"/, "").startsWith(day + "T")));
    if (els.blob) assert.equal(els.download.download, "intervals-" + day + ".csv");
    els.day.value = "2026-12-21";
    els.day.onchange();
    assert.equal(location.search, "?day=2026-12-21");
  });
}

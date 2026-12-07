// Exercise the exact chart function provisioned in the dashboard using
// synthetic DataFrames. Node built-ins only; no package installation or I/O
// from the chart function.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const dashboard = JSON.parse(fs.readFileSync(path.join(__dirname,
  '../platform/observability/grafana/dashboards/home/home-energy-monthly.json'), 'utf8'));
const panel = dashboard.panels.find(p => p.id === 23);
const script = new vm.Script('(function(context) { ' + panel.options.getOption + '\n})(context)');
function run(rows, width = 800, dark = false, shape = 'matrix') {
  const names = ['Maand', 'Direct gebruikt (kWh)', 'Teruggeleverd (kWh)', 'Totaal PV-opwek (kWh)'];
  const fields = names.map((name, i) => ({ name, values: rows.map(r => r[i]) }));
  // Actual Grafana groupingToMatrix -> organize output: field.name remains
  // the raw key; the renamed label exists in config/state. The previous
  // synthetic fixture incorrectly replaced the internal name itself.
  if (shape !== 'renamed') {
    fields[0].name = 'Time\\bill_item';
    if (shape !== 'raw') {
      fields[0].config = { displayName: 'Maand' };
      fields[0].state = { displayName: 'Maand' };
    }
  }
  if (shape === 'display') {
    fields[0].name = 'other-internal-key';
    delete fields[0].state;
  }
  if (shape === 'state') {
    fields[0].name = 'other-internal-key';
    delete fields[0].config;
  }
  if (shape === 'missing') fields.pop();
  if (shape === 'shuffled') fields.reverse();
  const context = {
    grafana: { theme: { colors: { text: { primary: dark ? '#eeeeee' : '#222222' } } } },
    panel: { chart: { getWidth: () => width }, data: { series: [
      { fields: [{ name: 'unrelated', values: [1] }] },
      { fields }
    ] } }
  };
  return script.runInNewContext({context}, {timeout: 1000});
}
const chart = run([
  ['2000-01', 60, 40, 100],
  ['2000-02', 50, 0, 50],
  ['2000-03', null, 5, null],
  ['2000-04', 10, 8, 19], // inconsistent
  ['2000-05', -2, 5, 3],  // invalid reset
  ['2000-06', 0, 0, 0],   // valid zero
]);
assert.equal(chart.series.length, 3);
const [direct, exported, total] = chart.series;
assert.equal(direct.type, 'bar');
assert.equal(exported.type, 'bar');
assert.equal(direct.stack, exported.stack);
assert.equal(total.type, 'scatter');
assert.equal(total.stack, undefined);
assert.equal(total.data[0][1], 100);
assert.equal(total.data[1][1], 50);
assert.equal(total.data[5][1], 0);
for (const i of [2, 3, 4]) {
  assert.equal(direct.data[i], null);
  assert.equal(exported.data[i], null);
  assert.equal(total.data[i], null);
}
assert.equal(direct.label.position, 'inside');
assert.equal(exported.label.position, 'inside');
assert.equal(total.label.position, 'top');
assert.equal(total.label.formatter({value: total.data[0]}), '100 kWh');
assert.equal(direct.label.formatter({value: 60}), '60');
assert.equal(exported.label.formatter({value: 0}), '');
assert.match(chart.tooltip.formatter([{dataIndex: 0}]), /Totaal: 100,0 kWh/);
assert.equal(chart.legend.data.length, 2);
assert.equal(chart.legend.selectedMode, false);
assert.equal(run([['2000-01', null, null, null]]).series.length, 0);
assert.equal(run([]).title.text, 'Geen data');
const mobile = run([['2000-01', 60, 40, 100]], 350, true);
assert.equal(mobile.xAxis.axisLabel.rotate, 30);
assert.equal(mobile.series[2].label.color, '#eeeeee');
// Exercise Grafana's raw matrix field, display aliases and reordered columns.
for (const shape of ['matrix', 'raw', 'renamed', 'display', 'state', 'shuffled']) {
  const result = run([['2000-02', 20, 10, 30], ['2000-01', 60, 40, 100]], 800, false, shape);
  assert.equal(result.series.length, 3, shape);
  assert.equal(result.xAxis.data.join(','), '2000-01,2000-02', shape);
  assert.equal(result.series[0].data[0], 60, shape);
  assert.equal(result.series[1].data[0], 40, shape);
  assert.equal(result.series[2].data[0][1], 100, shape);
}
assert.equal(run([['2000-01', 60, 40, 100]], 800, false, 'missing').title.text, 'Geen data');
console.log('PASS: solar chart real matrix field aliases, stack, totals, missing/reset data, zero, tooltip and mobile options');

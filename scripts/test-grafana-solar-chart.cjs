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
function run(rows, width = 800, dark = false) {
  const names = ['Maand', 'Direct gebruikt (kWh)', 'Teruggeleverd (kWh)', 'Totaal PV-opwek (kWh)'];
  const context = {
    grafana: { theme: { colors: { text: { primary: dark ? '#eeeeee' : '#222222' } } } },
    panel: { chart: { getWidth: () => width }, data: { series: [{
      fields: names.map((name, i) => ({ name, values: rows.map(r => r[i]) }))
    }] } }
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
console.log('PASS: solar chart stack, independent total labels, missing/reset data, zero, tooltip and mobile options');

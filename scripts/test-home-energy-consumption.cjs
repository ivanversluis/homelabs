// Exercise the exact provisioned ECharts code without external dependencies.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const file = process.argv[2] || path.join(__dirname, '../platform/observability/grafana/dashboards/home/home-energy-consumption.json');
const model = JSON.parse(fs.readFileSync(file, 'utf8'));
assert.equal(model.uid, 'home-energy-consumption');
assert.equal(model.timezone, 'Europe/Amsterdam');
const panels = Object.fromEntries(model.panels.map(p => [p.id, p]));
const keys = ['import1', 'import2', 'export1', 'export2', 'solar'];
for(const p of model.panels.filter(p=>p.type==='stat'))assert.equal(p.fieldConfig.defaults.decimals,2);
const h = 3600000, m = 60000;
const run = (id, from, to, bucket, options = {}) => {
  const interval = options.interval || m;
  const frames = [];
  const values = (k,t) => {
    if(k==='solar_cached')k='solar';
    const base = {import1:100, import2:200, export1:25, export2:35, solar:500}[k];
    const rate = {import1:0.6, import2:0.4, export1:0.1, export2:0.1, solar:0.5}[k];
    return base + rate * (t-from)/h;
  };
  const makeFrame = (ref, k, times) => ({refId:ref, fields:[
    {name:'Time', type:'time', values:times},
    {name:'Value', type:'number', labels:{energy_register:k}, values:times.map(t=>options.value?options.value(k,t,values(k,t)):values(k,t))}
  ]});
  for(const k of options.cache? [...keys,'solar_cached']:keys) {
    if(options.omit?.includes(k)) continue;
    const times=[];
    for(let t=from;t<=to;t+=interval) if(!options.gap || !options.gap(k,t)) times.push(t);
    frames.push(makeFrame('A',k,times));
    if(!options.missingStart?.includes(k)) frames.push(makeFrame('B',k,[from]));
    if(!options.missingEnd?.includes(k))frames.push(makeFrame('C',k,[to]));
  }
  const context={grafana:{theme:{colors:{text:{primary:'#222'}}},replaceVariables:()=>bucket},panel:{data:{series:frames,timeRange:{from,to},request:{intervalMs:interval}},chart:{getWidth:()=>1000}}};
  const code=panels[id].options.getOption;
  return vm.runInNewContext('(function(context){'+code+'})(context)',{context},{timeout:2000});
};
const near=(actual,expected)=>assert.ok(Math.abs(actual-expected)<1e-8, `${actual} != ${expected}`);
const t=Date.parse('2026-02-01T09:00:00Z');
let p=run(10,t,t+h,'hour');
near(p.series[0].data[0],1); near(p.series[1].data[0],.3); near(p.series[2].data[0][1],1.3);
assert.equal(p.series[0].stack,p.series[1].stack);
assert.equal(p.series[2].stack,undefined);
assert.equal(p.series[2].label.position,'top');
p=run(11,t,t+h,'hour'); near(p.series[0].data[0],.3); near(p.series[1].data[0],.2); near(p.series[2].data[0][1],.5);
p=run(12,t,t+h,'hour'); near(p.series[0].data[0],1); near(p.series[1].data[0],.2);
assert.equal(p.series[0].stack,undefined);
// Non-overlapping minutes sum to the same selected hour.
p=run(10,t,t+h,'minute',{interval:10000});
assert.equal(p.xAxis.data.length,60);
near(p.series[2].data.reduce((s,x)=>s+x[1],0),1.3);
// Selected partial hours are clipped at both actual boundaries.
p=run(10,t+15*m,t+h+15*m,'hour',{interval:10000});
assert.equal(p.xAxis.data.length,2);
near(p.series[2].data[0][1],.975); near(p.series[2].data[1][1],.325);
assert.match(p.tooltip.formatter([{dataIndex:0}]),/deelinterval/);
// PV loss must not turn into zero PV or prevent grid import visibility.
p=run(10,t,t+h,'hour',{omit:['solar']}); near(p.series[0].data[0],1);
assert.equal(p.series[1].data[0],null);assert.equal(p.series[2].data[0],null);
assert.match(p.title.text,/geen volledig totaal/);
p=run(11,t,t+h,'hour',{omit:['solar']});assert.equal(p.series.length,0);
// Missing boundary, missing samples, and resets must not become invented totals.
p=run(10,t,t+h,'hour',{missingStart:['solar']});assert.equal(p.series[2].data[0],null);
p=run(10,t,t+h,'hour',{gap:(k,x)=>k==='solar'&&x>=t+20*m&&x<=t+30*m});assert.equal(p.series[2].data[0],null);
p=run(10,t,t+h,'hour',{value:(k,x,v)=>k==='solar'&&x>=t+30*m?v-10:v});assert.equal(p.series[2].data[0],null);
// Negative solar self-consumption (e.g. quantisation or an inconsistent site) is unknown.
p=run(10,t,t+h,'hour',{value:(k,x,v)=>k==='solar'?500:v});assert.equal(p.series[2].data[0],null);
// Actual measured zero, unlike missing data, remains a valid bar.
p=run(10,t,t+h,'hour',{value:(k,x,v)=>({import1:100,import2:200,export1:25,export2:35,solar:500})[k]});near(p.series[2].data[0][1],0);
// Amsterdam calendar days, including 23h spring and 25h autumn transitions.
for(const [start,end,hrs] of [['2026-03-28T23:00:00Z','2026-03-29T22:00:00Z',23],['2026-10-24T22:00:00Z','2026-10-25T23:00:00Z',25]]){
  p=run(10,Date.parse(start),Date.parse(end),'day',{interval:h});assert.equal(p.xAxis.data.length,1);near(p.series[2].data[0][1],1.3*hrs);
}
p=run(10,Date.parse('2026-10-24T22:00:00Z'),Date.parse('2026-10-25T23:00:00Z'),'hour',{interval:10*m});
assert.equal(p.xAxis.data.length,25);assert.notEqual(p.xAxis.axisLabel.formatter('2'),p.xAxis.axisLabel.formatter('3'));
// Monday-based week boundaries and actual calendar-month lengths.
p=run(10,Date.parse('2026-01-04T23:00:00Z'),Date.parse('2026-01-18T23:00:00Z'),'week',{interval:h});assert.equal(p.xAxis.data.length,2);near(p.series[2].data[0][1],1.3*168);
p=run(10,Date.parse('2026-01-31T23:00:00Z'),Date.parse('2026-03-31T22:00:00Z'),'month',{interval:h});assert.equal(p.xAxis.data.length,2);near(p.series[2].data[0][1],1.3*28*24);near(p.series[2].data[1][1],1.3*(31*24-1));
// A seven-day winter-shaped profile: the inverter retains its last cumulative
// reading through long overnight poll failures. Use synthetic values only.
const day=24*h, start=Date.parse('2025-01-05T23:00:00Z');
const elapsed=x=>x-start;
const daylight=x=>elapsed(x)%day>=8*h&&elapsed(x)%day<16*h;
const generation=x=>500+2*Math.floor(elapsed(x)/day)+.25*Math.min(8,Math.max(0,(elapsed(x)%day)/h-8));
const overnight={
  interval:10*m,cache:true,
  gap:(k,x)=>k==='solar'&&!daylight(x),
  missingStart:['solar'],missingEnd:['solar'],
  value:(k,x,v)=>k==='solar'||k==='solar_cached'?generation(x):
    k==='export1'||k==='export2'?({export1:25,export2:35}[k]+(generation(x)-500)*.1):v
};
// Omit the live end sample as well, just as at a calendar midnight.
const dayChart=run(10,start,start+7*day,'day',overnight);
assert.equal(dayChart.xAxis.data.length,7);
for(let i=0;i<7;i++){
  near(dayChart.series[0].data[i],24);
  near(dayChart.series[1].data[i],1.6);
  near(dayChart.series[2].data[i][1],25.6);
}
assert.match(dayChart.title.text,/Totaal: 179,20 kWh/);
assert.match(dayChart.tooltip.formatter([{dataIndex:0}]),/PV-grens geschat/);
assert.equal(dayChart.series[0].label.formatter({value:24}),'24,00');
assert.equal(dayChart.series[2].label.formatter({value:['0',25.6]}),'25,60 kWh');
assert.match(dayChart.tooltip.formatter([{dataIndex:0}]),/Eigen zonnestroom: 1,60 kWh/);
const pvChart=run(11,start,start+7*day,'day',overnight);
for(let i=0;i<7;i++){
  near(pvChart.series[0].data[i],1.6);
  near(pvChart.series[1].data[i],.4);
  near(pvChart.series[2].data[i][1],2);
}
const weekChart=run(10,start,start+7*day,'week',overnight);
near(weekChart.series[2].data[0][1],179.2);
// A true interior PV gap does not erase a cumulative calendar delta, but an
// unresolved boundary, negative delta or observed reset is still rejected.
const internalGap=run(10,start,start+day,'day',{interval:10*m,gap:(k,x)=>k==='solar'&&x>=start+9*h&&x<=start+12*h});
near(internalGap.series[2].data[0][1],31.2);
const noStart=run(10,start,start+day,'day',{interval:10*m,missingStart:['solar']});
assert.equal(noStart.series[2].data[0],null);
const reset=run(10,start,start+day,'day',{interval:10*m,value:(k,x,v)=>k==='solar'&&x>=start+12*h?v-20:v});
assert.equal(reset.series[2].data[0],null);
const gridGap=run(10,start,start+day,'day',{interval:10*m,gap:(k,x)=>k==='import1'&&x>=start+9*h&&x<=start+12*h});
assert.equal(gridGap.series[2].data[0],null);
const short=run(10,start,start+h,'hour',{interval:10*m,cache:true,omit:['solar']});
assert.equal(short.series[2].data[0],null);
// Excessively granular requests must suggest zooming rather than exhaust memory.
p=run(10,t,t+24*h,'minute',{interval:h});assert.match(p.title.text,/groter interval|Zoom in/);
console.log('PASS: selected endpoints, all five bucket modes, overnight PV cache, decimal formatting, stack totals, missing data, resets, partial intervals, DST and limits');

import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {metricView,taggingComposition} from '../src/metrics.ts';
const expected:Record<string,number[]>={all:[4,0,0],empty:[0,4,0],denied:[0,0,4],complete:[3,1,0],'mostly-untagged':[1,3,0],tie:[2,2,0],partial:[2,1,1],'mostly-unknown':[1,0,3],'partial-zero':[0,2,2],'no-eligible':[0,0,0]};
for(const [kind,values] of Object.entries(expected)){
 test('tagging display: '+kind,()=>{
  const scan=scans.find(s=>s.report.scan_id==='demo-tagging-'+kind)!;
  assert.ok(scan);
  const m=scan.report.measurements.find(m=>m.measurement_id==='RES-01-M01')!;
  const view=metricView(m,scan.report);
  const chart=taggingComposition(view);
  assert.deepEqual(chart.segments.map(s=>s.value),values);
  assert.equal(chart.complete,kind!=='no-eligible');
  assert.equal(chart.noVerification,kind==='denied');
  assert.equal(chart.verified,values[0]+values[1]);
  assert.equal(view.stats[2].value,values[0]+values[1]===0?null:values[0]);
  assert.equal(m.status,kind==='no-eligible'?'NOT_APPLICABLE':kind==='denied'?'NOT_MEASURED':values[2]>0?'PARTIALLY_MEASURED':'MEASURED');
 });
}

import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {filteredMeasurement,descriptionComposition,metricView,taggingComposition} from '../src/metrics.ts';
test('resource type filters recalculate description composition without using stale totals',()=>{
 const r=scans.find(s=>s.report.scan_id==='demo-descriptions-mostly-present')!.report;
 const m=r.measurements.find(m=>m.measurement_id==='VIS-02-M01')!;
 const kb=new Set(r.resources.filter(x=>x.type==='knowledge_base').map(x=>x.resource_id));
 const filtered=filteredMeasurement(m,new Set(m.units.filter(u=>kb.has(u.facts.resource_ref)).map(u=>u.unit_id)));
 assert.deepEqual(descriptionComposition(filtered),{eligible:2,verified:2,yes:2,no:0,unknown:0});
});
test('tagging filter recomputes denominators and does not use the report summary',()=>{
 const r=scans.find(s=>s.report.scan_id==='demo-tagging-partial')!.report;
 const m=r.measurements.find(m=>m.measurement_id==='RES-01-M01')!;
 const filtered=filteredMeasurement(m,new Set([m.units[3].unit_id]));
 const chart=taggingComposition(metricView(filtered,r));
 assert.equal(chart.considered,1);assert.equal(chart.verified,0);assert.equal(chart.noVerification,true);
});
test('empty filter does not turn lack of matches into a zero-percent finding',()=>{
 const r=scans.find(s=>s.report.scan_id==='demo-descriptions-all')!.report;
 const m=r.measurements.find(m=>m.measurement_id==='VIS-02-M01')!;
 const filtered=filteredMeasurement(m,new Set());
 assert.equal(filtered.status,'NOT_APPLICABLE');
 assert.equal(descriptionComposition(filtered).eligible,0);
});

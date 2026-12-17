import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans,visualLabMetric} from '../src/fixtures.ts';
import {descriptionComposition} from '../src/metrics.ts';
const expected:Record<string,number[]>={all:[4,0,0],none:[0,4,0],unknown:[0,0,4],'mostly-present':[3,1,0],'mostly-basic':[1,3,0],partial:[2,1,1],'mostly-unknown':[1,0,3],'not-applicable':[0,0,0]};
for(const [id,values] of Object.entries(expected))test('descriptions: '+id,()=>{
 const scan=scans.find(s=>s.report.scan_id==='demo-descriptions-'+id)!;
 const m=scan.report.measurements.find(m=>m.measurement_id==='VIS-02-M01')!;
 const d=descriptionComposition(m);
 assert.deepEqual([d.yes,d.no,d.unknown],values);
 assert.equal(d.eligible,values.reduce((a,b)=>a+b,0));
 assert.equal(visualLabMetric[scan.report.scope.account_ref!],m.measurement_id);
});

test('new visual scenarios omit object metadata samples',()=>{for(const s of scans.filter(x=>x.report.scan_id.startsWith('demo-descriptions-')))assert.ok(s.report.measurements.find(m=>m.measurement_id==='VIS-02-M01')!.units.every(u=>!Object.hasOwn(u.facts,'document_metadata')))});

import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {processingInventory,filteredMeasurement} from '../src/metrics.ts';
const expected:Record<string,[number,number,string]>={explicit:[1,1,'MEASURED'],managed:[1,1,'MEASURED'],omitted:[1,1,'MEASURED'],mixed:[2,2,'MEASURED'],'multi-source':[1,3,'MEASURED'],partial:[1,1,'PARTIALLY_MEASURED'],denied:[2,0,'NOT_MEASURED'],'mixed-coverage':[2,1,'PARTIALLY_MEASURED'],'no-source':[1,0,'PARTIALLY_MEASURED'],na:[0,0,'NOT_APPLICABLE']};
for(const [id,[bases,sources,status]] of Object.entries(expected))test('processing: '+id,()=>{
 const r=scans.find(s=>s.report.scan_id==='demo-processing-'+id)!.report;
 const m=r.measurements.find(m=>m.measurement_id==='VIS-04-M01')!;
 assert.deepEqual(processingInventory(m,r),{bases,sources});
 assert.equal(m.status,status);
});
test('filter one source without duplicating the knowledge base',()=>{
 const r=scans.find(s=>s.report.scan_id==='demo-processing-multi-source')!.report;
 const m=r.measurements.find(m=>m.measurement_id==='VIS-04-M01')!;
 assert.deepEqual(processingInventory(filteredMeasurement(m,new Set([m.units[1].unit_id])),r),{bases:1,sources:1});
});

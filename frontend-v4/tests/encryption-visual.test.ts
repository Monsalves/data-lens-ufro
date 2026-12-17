import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {remainingSummary,remainingTable} from '../src/RemainingMetricViews.ts';
import {filteredMeasurement} from '../src/metrics.ts';
function report(id:string){return scans.find(s=>s.report.scan_id==='demo-encryption-'+id)!.report}
function metric(id:string){return report(id).measurements.find(m=>m.measurement_id==='SEG-01-06')!}
for(const [id,counts] of Object.entries({aws:[0,2,0],customer:[2,0,0],mixed:[1,2,1],partial:[0,0,1],denied:[0,0,2],absent:[0,0,1],na:[0,0,0]}))test('encryption '+id,()=>assert.deepEqual(remainingSummary(metric(id),report(id)).categories.map(c=>c.value),counts));
test('key units do not inflate storage denominator',()=>{const r=report('customer'),m=metric('customer');assert.equal(m.units.length,4);assert.equal(remainingSummary(m,r).denominator,2)});
test('new visual scenarios omit object encryption samples',()=>{for(const s of scans.filter(x=>x.report.scan_id.startsWith('demo-encryption-')))assert.ok(s.report.measurements.find(m=>m.measurement_id==='SEG-01-06')!.units.every(u=>u.facts.encryption_scope!=='pdf_sample'))});
test('filter keeps only selected storage unit',()=>{const r=report('mixed'),m=metric('mixed'),u=m.units.find(u=>u.facts.encryption_scope==='storage'&&u.facts.key_management==='customer_managed')!;assert.deepEqual(remainingSummary(filteredMeasurement(m,new Set([u.unit_id])),r).categories.map(c=>c.value),[1,0,0])});

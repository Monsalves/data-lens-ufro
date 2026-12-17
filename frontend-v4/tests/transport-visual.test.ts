import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {remainingSummary,remainingTable} from '../src/RemainingMetricViews.ts';
import {filteredMeasurement} from '../src/metrics.ts';
function report(id:string){return scans.find(s=>s.report.scan_id==='demo-transport-'+id)!.report}
function metric(id:string){return report(id).measurements.find(m=>m.measurement_id==='SEG-02')!}
for(const [id,counts] of Object.entries({full:[1,0,0],'objects-only':[1,0,0],'bucket-only':[1,0,0],'policy-no-deny':[0,1,0],'no-policy':[0,1,0],tls:[0,1,0],denied:[0,0,1],mixed:[2,2,1],na:[0,0,0]}))test('transport '+id,()=>assert.deepEqual(remainingSummary(metric(id),report(id)).categories.map(c=>c.value),counts));
test('partial scope is not full scope',()=>{const r=report('objects-only');assert.deepEqual(remainingTable(metric('objects-only'),r).rows[0].cells,[true,'Observada',false,true])});
test('denied is unknown not absent',()=>{const r=report('denied');assert.deepEqual(remainingTable(metric('denied'),r).rows[0].cells,[null,null,null,null])});
test('confirmed absence differs from access denied',()=>{const r=report('no-policy');assert.deepEqual(remainingTable(metric('no-policy'),r).rows[0].cells,[false,'No observada',false,false])});
test('filtered counts recompute',()=>{const r=report('mixed'),m=metric('mixed');assert.deepEqual(remainingSummary(filteredMeasurement(m,new Set([m.units[4].unit_id])),r).categories.map(c=>c.value),[0,0,1])});

test('confirmed absence uses the same category with or without a bucket policy',()=>{for(const id of ['policy-no-deny','no-policy']){const r=report(id),m=metric(id);assert.equal(remainingTable(m,r).rows[0].categories[0],'Sin denegación explícita');assert.equal(remainingSummary(m,r).categories[1].name,'Sin denegación explícita')}});

import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {freshnessObservation,freshnessComposition,filteredMeasurement} from '../src/metrics.ts';
function m(id:string){return scans.find(s=>s.report.scan_id==='demo-freshness-'+id)!.report.measurements.find(m=>m.measurement_id==='CAL-02')!}
for(const [id,category] of Object.entries({recent:'Sin cambios',old:'Sin cambios',changed:'Con cambios','no-history':'Sin verificar','partial-list':'Sin verificar','partial-history':'Sin verificar',denied:'Sin verificar',empty:'Sin PDF'}))test('freshness '+id,()=>assert.equal(freshnessObservation(m(id).units[0]).category,category));
test('incomplete list does not manufacture proportion',()=>{const o=freshnessObservation(m('partial-list').units[0]);assert.equal(o.n,3);assert.equal(o.ratio,null)});
test('mixed coverage and selected scope',()=>{const x=m('mixed'),d=freshnessComposition(x);assert.equal(d.total,5);assert.equal(d.maxAge,360);assert.equal(d.changes,8);assert.deepEqual(d.counts.map(x=>x.count),[2,2,1,0]);assert.equal(freshnessComposition(filteredMeasurement(x,new Set([x.units[2].unit_id]))).changes,0)});
test('no applicable units',()=>assert.equal(freshnessComposition(m('na')).total,0));

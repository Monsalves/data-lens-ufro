import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {exposureComposition,exposureObservation,exposureOverview,remainingTable} from '../src/RemainingMetricViews.ts';
import {filteredMeasurement} from '../src/metrics.ts';
function report(id:string){return scans.find(s=>s.report.scan_id==='demo-exposure-'+id)!.report}
function metric(id:string){return report(id).measurements.find(m=>m.measurement_id==='SEG-03')!}
function groups(id:string){return exposureComposition(metric(id),report(id))}
for(const [id,expected] of Object.entries({blocked:[1,0,0,0],'partial-block':[0,1,0,0],unblocked:[0,0,1,0],'unknown-block':[0,0,0,1],denied:[0,0,0,1]}))test('block '+id,()=>assert.deepEqual(groups(id).find(g=>g.id==='block')!.counts.map(c=>c.count),expected));
test('public policy can coexist with full block',()=>{const r=report('public-blocked'),o=exposureObservation(metric('public-blocked').units[0],r);assert.equal(o.block,'Completo');assert.equal(o.policy,'Públicas')});
test('absent policy distinct from unknown',()=>{assert.deepEqual(groups('unblocked').find(g=>g.id==='policy')!.counts.map(c=>c.count),[0,0,1,0]);assert.deepEqual(groups('denied').find(g=>g.id==='policy')!.counts.map(c=>c.count),[0,0,0,1])});
test('network scope is not a policy classification',()=>{assert.deepEqual(groups('network-public').map(g=>g.id),['network']);assert.deepEqual(groups('network-private')[0].counts.map(c=>c.count),[0,1,0])});
test('native and managed kept separate',()=>{assert.deepEqual(groups('native').map(g=>g.id),['native']);assert.deepEqual(groups('managed').map(g=>g.id),['managed']);assert.equal(groups('na').length,0)});
test('mixed scope and filtering',()=>{const r=report('mixed'),m=metric('mixed');assert.deepEqual(groups('mixed').map(g=>g.total),[4,4,2,1,1]);assert.deepEqual(exposureComposition(filteredMeasurement(m,new Set([m.units[4].unit_id])),r).map(g=>g.id),['network']);assert.equal(remainingTable(m,r).rows[4].cells[2],'Regla pública observada')});

test('overview counts resources once across heterogeneous services',()=>{const r=report('mixed'),m=metric('mixed'),d=exposureOverview(m,r);assert.equal(d.total,8);assert.deepEqual(d.counts.map(c=>c.count),[2,3,1,2])});
test('native block and managed policy presence do not classify public access',()=>{for(const id of ['native','managed'])assert.deepEqual(exposureOverview(metric(id),report(id)).counts.map(c=>c.count),[0,0,0,1])});
test('multiple source or index scopes do not inflate counts',()=>{const r=report('public-blocked'),m=metric('public-blocked'),u=m.units[0],d=exposureOverview({...m,units:[u,{...u,unit_id:'duplicate-scope'}]},r);assert.equal(d.total,1);assert.deepEqual(d.counts.map(c=>c.count),[1,0,0,0])});
test('direct public signal remains observable even with full S3 block',()=>assert.deepEqual(exposureOverview(metric('public-blocked'),report('public-blocked')).counts.map(c=>c.count),[1,0,0,0]));
test('unknown remains distinct from absent policy',()=>{assert.deepEqual(exposureOverview(metric('denied'),report('denied')).counts.map(c=>c.count),[0,0,2,0]);assert.deepEqual(exposureOverview(metric('unblocked'),report('unblocked')).counts.map(c=>c.count),[0,1,0,0])});

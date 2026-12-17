import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {sensitivityComposition,remainingTable} from '../src/RemainingMetricViews.ts';
function report(id:string){return scans.find(s=>s.report.scan_id==='demo-sensitivity-'+id)!.report}
function metric(id:string){return report(id).measurements.find(m=>m.measurement_id==='CUM-01')!}
function d(id:string){return sensitivityComposition(metric(id),report(id))}
test('classification scopes are separate',()=>{assert.deepEqual(d('mixed').tagCounts.map(c=>c.count),[1,1,1]);assert.deepEqual(d('mixed').macieCounts.map(c=>c.count),[1,1,1,1])});
test('disabled Macie is not zero findings',()=>{assert.equal(d('disabled').findings,null);assert.deepEqual(d('disabled').macieCounts.map(c=>c.count),[0,0,1,0])});
test('complete zero is different from partial zero',()=>{assert.deepEqual(d('zero').macieCounts.map(c=>c.count),[0,1,0,0]);assert.deepEqual(d('partial-zero').macieCounts.map(c=>c.count),[0,0,0,1])});
test('document counts are distinct from finding counts',()=>{assert.equal(d('findings').findings,3);assert.equal(d('findings').documents,2)});
test('partial positive lower bound',()=>{const r=report('partial');assert.equal(remainingTable(metric('partial'),r).rows[0].cells[2],'≥ 2')});
test('unmeasured tags are not absent',()=>assert.deepEqual(d('tags-denied').tagCounts.map(c=>c.count),[0,0,1]));
test('NA excluded',()=>{assert.equal(d('na').tagTotal,0);assert.equal(d('na').macieTotal,0)});

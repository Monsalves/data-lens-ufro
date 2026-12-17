import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {retentionComposition,remainingTable} from '../src/RemainingMetricViews.ts';
function report(id:string){return scans.find(s=>s.report.scan_id==='demo-retention-'+id)!.report}
function metric(id:string){return report(id).measurements.find(m=>m.measurement_id==='CUM-06')!}
function d(id:string){return retentionComposition(metric(id),report(id))}
test('S3 controls distinct',()=>assert.deepEqual(d('full').groups.map(g=>g.counts.map(c=>c.count)),[[1,0,0],[1,0,0],[1,0,0]]));
test('zero rules differ from denied',()=>{assert.deepEqual(d('none').groups[0].counts.map(c=>c.count),[0,1,0]);assert.deepEqual(d('denied').groups[0].counts.map(c=>c.count),[0,0,1])});
test('suspended versioning is not enabled',()=>assert.deepEqual(d('suspended').groups[1].counts.map(c=>c.count),[0,1,0]));
test('partial reads preserve known rules',()=>assert.deepEqual(d('partial').groups.map(g=>g.counts.map(c=>c.count)),[[1,0,0],[0,0,1],[0,0,1]]));
test('logs do not enter S3 denominators',()=>{assert.equal(d('logs').total,0);assert.equal(d('indefinite').logs,1)});
test('mixed layers count separate resources',()=>{assert.equal(d('mixed').total,3);assert.equal(d('mixed').backups,2);assert.equal(d('mixed').logs,2)});
test('NA excluded',()=>assert.equal(d('na').applicable,0));
test('table preserves suspended state and unknown counts',()=>{const r=report('suspended');assert.equal(remainingTable(metric('suspended'),r).rows[0].cells[1],'Suspendido');const x=report('denied');assert.equal(remainingTable(metric('denied'),x).rows[0].cells[0],null)});

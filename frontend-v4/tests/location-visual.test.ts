import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {locationComposition,remainingTable} from '../src/RemainingMetricViews.ts';
function rows(id:string){const r=scans.find(s=>s.report.scan_id==='demo-location-'+id)!.report;return remainingTable(r.measurements.find(m=>m.measurement_id==='CUM-02')!,r).rows}
function d(id:string){return locationComposition(rows(id))}
test('distinct regions not location records',()=>{assert.equal(d('single').regions,1);assert.equal(d('single').total,2);assert.equal(d('multi').regions,2)});
test('configured replica distinct from verified storage',()=>assert.deepEqual(d('replica').counts.map(c=>c.count),[1,1,0,0]));
test('potential inference regions count as separate locations of one profile',()=>{assert.equal(d('processing').regions,2);assert.deepEqual(d('processing').counts.map(c=>c.count),[0,0,2,0])});
test('unresolved location and unresolved query remain distinct',()=>{assert.equal(d('unknown').total,1);assert.equal(d('unknown').regions,0);assert.equal(d('denied').total,0);assert.equal(d('denied').unresolvedQueries,1)});
test('empty and not applicable do not invent unresolved locations',()=>{for(const id of ['empty','na']){assert.equal(d(id).total,0);assert.equal(d(id).unresolvedQueries,0)}});
test('mixed counts',()=>{assert.deepEqual(d('mixed').counts.map(c=>c.count),[2,2,1,1]);assert.equal(d('mixed').unresolvedQueries,1)});
test('row level filters preserve actual matching regions',()=>{const r=rows('processing').filter(r=>r.cells[1]==='us-west-2');assert.equal(locationComposition(r).regions,1);assert.equal(locationComposition(r).total,1)});

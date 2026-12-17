import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {observabilityComposition,associationCount,associationObservation,filteredMeasurement} from '../src/metrics.ts';
const expected:Record<string,number[][]>={all:[[3,0,0],[3,0,0]],none:[[0,2,0],[0,2,0]],mixed:[[2,2,0],[2,2,0]],'logging-only':[[2,0,0],[0,2,0]],'alarms-only':[[0,2,0],[2,0,0]],partial:[[1,1,0],[1,0,1]],'partial-empty':[[0,1,1],[1,0,1]],'partial-positive':[[1,1,0],[1,1,0]],denied:[[0,0,2],[0,0,2]],concentrated:[[3,1,0],[1,3,0]],na:[[0,0,0],[0,0,0]]};
function read(id:string){const r=scans.find(s=>s.report.scan_id==='demo-observability-'+id)!.report;return {r,m:r.measurements.find(m=>m.measurement_id==='VIS-05-M02')!}}
for(const [id,counts] of Object.entries(expected))test('observability '+id,()=>{const {r,m}=read(id);assert.deepEqual(observabilityComposition(m,r).map(g=>[g.counts.present,g.counts.absent,g.counts.unknown]),counts);});
test('incomplete empty listing is not zero',()=>{const {m}=read('partial-empty');assert.equal(associationCount(m.units[0],'alarms'),null);});
test('partial positive count is a lower bound',()=>{const {m}=read('partial-positive');assert.equal(associationCount(m.units[0],'alarms'),'≥ 2');});
test('one complete lookup is not affected by failure of the other',()=>{const {m}=read('partial');assert.equal(associationObservation(m.units[0],'logging_destinations').complete,true);});
test('filter counts only selected KB',()=>{const {r,m}=read('concentrated');const [g,a]=observabilityComposition(filteredMeasurement(m,new Set([m.units[1].unit_id])),r);assert.equal(g.total,1);assert.equal(a.counts.absent,1);});

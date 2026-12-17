import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {vectorComposition,vectorObservation,filteredMeasurement} from '../src/metrics.ts';
function m(id:string){return scans.find(s=>s.report.scan_id==='demo-vector-'+id)!.report.measurements.find(m=>m.measurement_id==='CAL-08')!}
for(const [id,expected] of Object.entries({match:[1,0,0,0],mismatch:[0,1,0,0],partial:[1,0,0,0],unknown:[0,0,1,0],managed:[0,0,0,1],'managed-denied':[0,0,0,1],mixed:[3,1,1,1],denied:[0,0,1,0],na:[0,0,0,0]}))test('vector '+id,()=>assert.deepEqual(vectorComposition(m(id)).counts.map(x=>x.count),expected));
test('S3 vector presence does not imply count',()=>{const o=vectorObservation(m('match').units[0]);assert.equal(o.presence,'Vectores observados');assert.equal(o.searchable,null)});
test('AOSS count preserves granularity',()=>assert.equal(vectorObservation(m('aoss').units[0]).searchable?.granularity,'index'));
test('absence of metrics is not an empty vector index',()=>assert.equal(vectorObservation(m('aoss-no-metrics').units[0]).presence,null));
test('scope filter only includes selected unit',()=>{const x=m('mixed');assert.equal(vectorComposition(filteredMeasurement(x,new Set([x.units[5].unit_id]))).comparable,0)});

import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {indexingComposition,indexingObservation,filteredMeasurement} from '../src/metrics.ts';
function m(id:string){return scans.find(s=>s.report.scan_id==='demo-indexing-'+id)!.report.measurements.find(m=>m.measurement_id==='CAL-04')!}
for(const [id,expected] of Object.entries({all:[100,100,0,0],mixed:[100,75,10,15],other:[100,0,100,0],unknown:[100,0,0,100],'partial-bedrock':[100,40,10,50],multi:[180,125,10,45],empty:[0,0,0,0]}))test('indexing '+id,()=>{const d=indexingComposition(m(id));assert.deepEqual([d.denominator,d.indexed,d.other,d.unknown],expected)});
test('denied Bedrock: no fabricated verified counts',()=>{const d=indexingComposition(m('denied-bedrock'));assert.equal(d.hasEvidence,false);assert.equal(d.unknown,100);assert.equal(d.denominator,100);assert.equal(indexingObservation(m('denied-bedrock').units[0]).i,null)});
test('partial S3 cannot produce percentage',()=>{const d=indexingComposition(m('partial-s3'));assert.equal(d.denominator,null);assert.equal(d.observedIndexed,25);assert.equal(indexingObservation(m('partial-s3').units[0]).ratio,null)});
test('denied S3 and not applicable',()=>{assert.equal(indexingComposition(m('denied-s3')).denominator,null);assert.equal(indexingComposition(m('na')).denominator,null)});
test('selected origin recomputes distribution',()=>{const x=m('multi'),d=indexingComposition(filteredMeasurement(x,new Set([x.units[1].unit_id])));assert.equal(d.denominator,50);assert.equal(d.indexed,50)});

test('known S3 inventory survives NOT_MEASURED without changing state',()=>{const u=m('denied-bedrock').units[0];assert.equal(u.status,'NOT_MEASURED');const o=indexingObservation(u);assert.equal(o.d,100);assert.equal(o.i,null);assert.equal(o.v,null);assert.equal(o.unknown,100);assert.equal(o.ratio,null)});
test('zero verified statuses is not evidence of indexing failure',()=>assert.equal(indexingComposition(m('unknown')).hasEvidence,false));

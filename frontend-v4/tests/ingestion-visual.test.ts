import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {ingestionComposition,ingestionObservation,filteredMeasurement} from '../src/metrics.ts';
function m(id:string){return scans.find(s=>s.report.scan_id==='demo-ingestion-'+id)!.report.measurements.find(m=>m.measurement_id==='CAL-07')!}
for(const [id,expected] of Object.entries({all:[2,2,0,0,0],mixed:[4,1,1,1,1],failed:[2,0,2,0,0],active:[2,0,0,0,2],empty:[0,0,0,0,0],multi:[2,1,1,0,0]}))test('ingestion '+id,()=>{const d=ingestionComposition(m(id));assert.deepEqual([d.total,...d.counts.slice(0,4).map(x=>x.count)],expected)});
test('complete jobs can include document errors',()=>{const d=ingestionComposition(m('doc-errors'));assert.equal(d.failed,7);assert.equal(d.scanned,150);assert.equal(d.ratio,7/150*100)});
test('missing stats do not count as zero',()=>{const d=ingestionComposition(m('missing-stats'));assert.equal(d.comparable,1);assert.equal(d.failed,3);assert.equal(d.scanned,100)});
test('partial history preserves observations but not ratio',()=>{const d=ingestionComposition(m('partial'));assert.equal(d.total,2);assert.equal(d.historyComplete,false);assert.equal(d.failed,5);assert.equal(d.ratio,null)});
test('denied and empty remain distinct',()=>{assert.equal(ingestionComposition(m('denied')).total,null);assert.equal(ingestionComposition(m('empty')).total,0);assert.equal(ingestionComposition(m('empty')).ratio,null)});
test('scope filter only includes selected origin',()=>{const x=m('multi');const d=ingestionComposition(filteredMeasurement(x,new Set([x.units[1].unit_id])));assert.equal(d.total,1);assert.equal(d.failed,10)});
test('not applicable',()=>assert.equal(ingestionComposition(m('na')).origins,0));

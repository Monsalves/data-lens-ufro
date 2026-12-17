import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {identityObservation,identityComposition,remainingTable} from '../src/RemainingMetricViews.ts';
function report(id:string){return scans.find(s=>s.report.scan_id==='demo-identity-'+id)!.report}
function metric(id:string){return report(id).measurements.find(m=>m.measurement_id==='SEG-04')!}
for(const [id,expected] of Object.entries({explicit:[0,1,0],wildcards:[1,0,0],exclusions:[1,0,0],empty:[0,1,0],'partial-positive':[1,0,0],'partial-zero':[0,0,1],denied:[0,0,1],mixed:[2,1,2],na:[0,0,0]}))test('identity '+id,()=>assert.deepEqual(identityComposition(metric(id),report(id)).counts.map(c=>c.count),expected));
test('absence requires complete policy enumeration and documents',()=>{const o=identityObservation(metric('partial-zero').units[0]);assert.equal(o.wildcardCount,0);assert.equal(o.complete,false);assert.equal(o.category,'Sin verificar')});
test('observed partial count is lower bound',()=>{const r=report('partial-positive');assert.equal(remainingTable(metric('partial-positive'),r).rows[0].cells[1],'≥ 1')});
test('denied does not produce zero policies',()=>assert.equal(identityComposition(metric('denied'),report('denied')).policyCount,null));

import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {auditComposition,auditObservation,remainingTable} from '../src/RemainingMetricViews.ts';
import {filteredMeasurement,metricResourceRef} from '../src/metrics.ts';
function report(id:string){return scans.find(s=>s.report.scan_id==='demo-audit-'+id)!.report}
function metric(id:string){return report(id).measurements.find(m=>m.measurement_id==='SEG-07')!}
function d(id:string){return auditComposition(metric(id),report(id))}
test('full coverage uses actual grouped E6 fields',()=>assert.deepEqual(d('full').groups.map(g=>g.counts.map(c=>c.count)),[[1,0,0],[1,0,0],[1,0,0],[1,0,0]]));
test('confirmed absence and unknown distinct',()=>{assert.deepEqual(d('none').groups[0].counts.map(c=>c.count),[0,1,0]);assert.deepEqual(d('denied').groups[0].counts.map(c=>c.count),[0,0,1])});
test('no data class excluded from denominator',()=>assert.deepEqual(d('no-data').groups.map(g=>g.total),[1,1,0,0]));
test('mixed scope denominators',()=>{assert.deepEqual(d('mixed').groups.map(g=>g.total),[5,5,4,4]);assert.deepEqual(d('mixed').groups[2].counts.map(c=>c.count),[1,1,2])});
test('table agrees with grouped coverage',()=>{const r=report('management');assert.deepEqual(remainingTable(metric('management'),r).rows[0].cells,['Configurado','Configurado','Sin cobertura completa observada','Sin cobertura completa observada'])});
test('NA is not unknown',()=>assert.equal(d('na').total,0));
test('filters recalculate scope',()=>{const r=report('mixed'),m=metric('mixed');assert.deepEqual(auditComposition(filteredMeasurement(m,new Set([m.units[3].unit_id])),r).groups.map(g=>g.total),[1,1,0,0])});

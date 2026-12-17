import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {unitCoverageDetail} from '../src/coverageDetail.ts';
function unit(id:string){return scans.find(s=>s.report.scan_id==='demo-observability-'+id)!.report.measurements.find(m=>m.measurement_id==='VIS-05-M02')!.units[0]}
test('partial separates obtained logs from denied alarms',()=>{const d=unitCoverageDetail(unit('partial'));assert.equal(d.obtained[0].label,'Destinos de registro asociados');assert.equal(d.obtained[0].result,'1');assert.equal(d.pending[0].label,'Alarmas asociadas');assert.equal(d.pending[0].reason,'Permiso de consulta denegado');assert.equal(d.pending[0].result,'—')});
test('incomplete positive list is both observed and pending',()=>{const d=unitCoverageDetail(unit('partial-positive'));assert.equal(d.obtained.length,2);assert.equal(d.pending.length,2);assert.ok(d.pending.every(r=>r.reason==='Listado incompleto'))});
test('missing indicators do not invent reasons',()=>{const d=unitCoverageDetail({...unit('partial'),indicators:[],reason_codes:[]});assert.equal(d.hasIndicators,false);assert.equal(d.pending.length,0);assert.equal(d.otherReasons.length,0)});
test('confirmed absence preserves numeric zero',()=>{const d=unitCoverageDetail(unit('none'));assert.equal(d.obtained[0].result,'0');assert.equal(d.pending.length,0)});
test('unattributed unit reasons stay separate',()=>{const d=unitCoverageDetail({...unit('partial'),reason_codes:['ACCESS_DENIED','API_ERROR']});assert.deepEqual(d.otherReasons,['Error en la consulta AWS'])});

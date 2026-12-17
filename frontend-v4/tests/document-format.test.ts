import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {freshnessObservation,indexingObservation,metricView,processingComposition} from '../src/metrics.ts';
import {documentCountField,isMultiformatReport,type Unit} from '../src/model.ts';

const multi=scans.find(scan=>scan.report.catalog_version==='2026-12-03')!.report;
const old=scans.find(scan=>scan.report.catalog_version==='18+2')!.report;

test('la presentación usa etiquetas multiformato y conserva las históricas',()=>{
  assert.equal(isMultiformatReport(multi),true);
  assert.equal(scans.filter(scan=>scan.report.scan_id===multi.scan_id).length,1);
  assert.equal(metricView(multi.measurements.find(m=>m.measurement_id==='VIS-02-M02')!,multi).stats[0].label,'Documentos elegibles');
  assert.equal(metricView(old.measurements.find(m=>m.measurement_id==='VIS-02-M02')!,old).stats[0].label,'PDF elegibles');
});

test('el campo nuevo, incluso null, prevalece sobre valores PDF heredados',()=>{
  assert.equal(documentCountField({eligible_document_count:null,eligible_pdf_count:4},'eligible'),null);
  assert.equal(documentCountField({eligible_pdf_count:4},'eligible'),4);
});

test('la elegibilidad desconocida no se convierte en cero ni en cobertura completa',()=>{
  const unit={unit_id:'unknown',scope_refs:['source'],status:'MEASURED',reason_codes:[],facts:{
    eligible_document_count:null,eligibility_complete:false,listing_complete:true,filters_resolved:true,
    hours_since_complete:4,history_complete:true,modified_after_finish_count:0,
    source_listing_complete:true,indexed_count:0,status_verified_count:0,status_unknown_count:0
  },indicators:[]} as unknown as Unit;
  assert.equal(freshnessObservation(unit).d,null);
  const indexed=indexingObservation(unit);
  assert.equal(indexed.complete,false);
  assert.equal(indexed.ratio,null);
});

test('la proporción de indexación multiformato viene del indicador backend',()=>{
  const unit={unit_id:'indexed',scope_refs:['source'],status:'MEASURED',reason_codes:[],facts:{
    eligible_document_count:2,eligibility_complete:true,indexed_count:1,status_verified_count:2,status_unknown_count:0
  },indicators:[{key:'indexed_minimum_pct_of_eligible',status:'MEASURED',value:50,numerator:1,denominator:2}]} as unknown as Unit;
  assert.equal(indexingObservation(unit).ratio,50);
  assert.equal(indexingObservation({...unit,indicators:[]} as Unit).ratio,null);
});

test('un origen multiformato vacío muestra su universo genérico',()=>{
  const unit={unit_id:'empty',scope_refs:['source'],status:'MEASURED',reason_codes:[],facts:{
    eligible_document_count:0,eligibility_complete:true,listing_complete:true,filters_resolved:true,
    hours_since_complete:4,history_complete:true,modified_after_finish_count:0
  },indicators:[]} as unknown as Unit;
  assert.equal(freshnessObservation(unit).category,'Sin documentos elegibles');
});

test('VIS-04 distingue el valor predeterminado de un valor desconocido',()=>{
  const measurement=multi.measurements.find(m=>m.measurement_id==='VIS-04-M01')!;
  const groups=processingComposition(measurement,multi);
  assert.ok(groups[0].items.some(item=>item.label==='Predeterminado'));
  assert.ok(groups[1].items.some(item=>item.label==='No informado'));
});

import assert from 'node:assert/strict';
import {test} from 'node:test';
import {orientations,selectedOrientation,orientationLabel} from '../src/orientation.ts';
import {dataLens,type RecommendationResult} from '../src/services.ts';
import {integratedDemoScan} from '../src/fixtures.ts';
import {printDiagnostic} from '../src/printDiagnostic.ts';

test('la selección por defecto y los resultados históricos conservan su significado',()=>{
 assert.equal(selectedOrientation({}),'autonomous');
 assert.equal(selectedOrientation({guidance_enabled:true}),'guides');
 assert.equal(orientationLabel({guidance_enabled:true}),'Con guiado');
 assert.equal(orientationLabel({guidance_enabled:false}),'Sin guiado');
 assert.equal(orientationLabel({guidance_enabled:null}),'Orientación no registrada');
 assert.deepEqual(Object.values(orientations).map(o=>o.label),[
  'Autónomo','Guías por medición','Agent Skills',
  'Autónomo con contexto bajo demanda','Autónomo con fundamentación verificable',
  'Autónomo con verificación independiente','Investigación y síntesis fundamentada',
 ]);
});

test('las modalidades conservan orientación, compatibilidad, límites y caché en la solicitud',async()=>{
 const original=globalThis.fetch;
 const sent:unknown[]=[];
 globalThis.fetch=async(_,init)=>{
  sent.push(JSON.parse(String(init?.body)));
  return new Response('{}',{status:202,headers:{'content-type':'application/json'}});
 };
 try {
  for(const orientation of ['skills','guides','autonomous','on_demand','grounded','independent_verifier','evidence_first'] as const){
   const options={orientation,guidance_enabled:orientation==='guides',model_id:'fixture',inference_connection_id:'fixture',
    confirm:true as const,execution_settings:{mode:'custom' as const,max_rounds:6,prompt_caching:true},
    ...(orientation==='independent_verifier'?{verifier_model_id:'us.anthropic.claude-sonnet-5-5'}:{}),
    ...(orientation==='evidence_first'?{investigator_model_id:'investigator-fixture',synthesizer_model_id:'synth-fixture',verifier_model_id:'verify-fixture',documentation_mcp:'both' as const,document_selector_enabled:true,document_selector_model_id:'selector-fixture'}:{})};
   await dataLens.generateRecommendations('123456789012','scan_fixture',options);
   assert.deepEqual(sent.at(-1),options);
   if(orientation!=='evidence_first'){
    const payload=sent.at(-1) as Record<string,unknown>;
    assert.equal('documentation_mcp' in payload,false);
    assert.equal('document_selector_enabled' in payload,false);
    assert.equal('document_selector_model_id' in payload,false);
   }
  }
 } finally {globalThis.fetch=original}
});

test('el resultado Evidence-First conserva el ledger sin alterar reportes anteriores',()=>{
 const result:RecommendationResult={orientation:'evidence_first',enabled:true,status:'completed',model_id:'investigator-fixture',
  generated_at:null,usage:null,items:[],evidence_ledger:{models:{investigator:'investigator-fixture',synthesizer:'synth-fixture',verifier:'verify-fixture'},
   stages:[{stage:'evidence_research',status:'completed'},{stage:'evidence_document_selection',status:'completed'}],coverage:{status:'partial'},verification:[{verdict:'SUPPORTED'}],
   document_selection:{status:'completed',model_id:'selector-fixture'},
   synthesis:{recommendations:1},exclusions:[{reason:'insufficient evidence'}]}};
 assert.equal(result.evidence_ledger?.coverage instanceof Object,true);
 assert.equal(result.orientation,'evidence_first');
});

test('el reporte descargable muestra la modalidad y las activaciones de la ejecución elegida',()=>{
 let html='';
 const previous=globalThis.window;
 const document={write:(text:string)=>{html=text},close(){},getElementById:()=>null};
 globalThis.window={open:()=>({document,focus(){}})} as unknown as Window & typeof globalThis;
 try {
  const result={run_id:'rr_example',orientation:'skills',guidance_enabled:false,status:'completed_empty',
   inference_config:{skills:{activated:['vector-storage','<script>']}}} as RecommendationResult;
  printDiagnostic(integratedDemoScan.report,[],'Prueba','synthetic','Escenario','completed',[],result);
  assert.match(html,/Agent Skills · Skills activadas · vector-storage, &lt;script&gt;/);
  assert.doesNotMatch(html,/Sin guiado/);
 } finally {globalThis.window=previous}
});

test('el reporte de cliente presenta la nueva orientación sin incorporar la traza técnica',()=>{
 let html='';
 const previous=globalThis.window;
 const document={write:(text:string)=>{html=text},close(){},getElementById:()=>null};
 globalThis.window={open:()=>({document,focus(){}})} as unknown as Window & typeof globalThis;
 try {
  const result:RecommendationResult={run_id:'rr_grounded',orientation:'evidence_first',guidance_enabled:false,status:'completed_empty',
   context_breakdown:{initial_diagnostic_bytes:120},
   inference_config:{local_evidence_calls:[{round:1,ref:'diag://fixture',bytes:32,estimated_tokens:8,status:'ok'}]},
   investigator_model_id:'investigator-fixture',synthesizer_model_id:'synth-fixture',verifier_model_id:'verify-fixture',
   evidence_ledger:{models:{investigator:'investigator-fixture',synthesizer:'synth-fixture',verifier:'verify-fixture'},stages:[{stage:'evidence_research',status:'completed'},{stage:'evidence_document_selection',status:'completed'}],coverage:{status:'partial'},verification:{status:'verified'},synthesis:{count:1},document_selection:{status:'completed',selected:2},exclusions:[{id:'rec-x'}]},
   research_trace:{passages:[{id:'p1',text:'PASAGE_MARKER_IN_REPORT'}],grounding:[{recommendation_id:'rec-1',grounding:{status:'grounded'}}]}};
  printDiagnostic(integratedDemoScan.report,[],'Prueba','api','Evaluación completa','completed',[],result);
  assert.match(html,/Investigación y síntesis fundamentada/);
  assert.match(html,/investigator-fixture.*synth-fixture.*verify-fixture/);
  assert.match(html,/evidence_research/);
  assert.match(html,/document_selection/);
  assert.doesNotMatch(html,/PASAGE_MARKER_IN_REPORT|diag:\/\/fixture|initial_diagnostic_bytes/);
 } finally {globalThis.window=previous}
});

test('el archivo saneado conserva las seis fotografías y rechaza cambios de identidad',async()=>{
 const {readFileSync}=await import('node:fs');
 const cases=JSON.parse(readFileSync(new URL('../../tests/scenarios/v2_controlled_scenarios.json',import.meta.url),'utf8')).scenarios;
 assert.equal(cases.length,6);
 const original=globalThis.fetch;
 try {
  for(const {e6_report:report} of cases){
   const provenance={source:'sanitized_import',verified:false,reported_account_ref:report.scope.account_ref};
   globalThis.fetch=async()=>new Response(JSON.stringify({report,provenance,name:'Caso de prueba'}),{headers:{'content-type':'application/json'}});
   const scan=await dataLens.getScan('900000000000',report.scan_id);
   assert.deepEqual(scan.report,report);
   await assert.rejects(dataLens.getScan('900000000000','wrong-id'),/no corresponde/);
   await assert.rejects(dataLens.getScan('123456789012',report.scan_id),/no corresponde/);
   provenance.source='aws_live';
   await assert.rejects(dataLens.getScan('900000000000',report.scan_id),/no corresponde/);
   provenance.source='sanitized_import';
   provenance.reported_account_ref='900000000099';
   await assert.rejects(dataLens.getScan('900000000000',report.scan_id),/no corresponde/);
  }
 } finally {globalThis.fetch=original}
});

import assert from 'node:assert/strict';
import {test} from 'node:test';
import {dataLens,terminalRecommendation} from '../src/services.ts';

test('reconoce estados activos y terminales del monitor',()=>{
 for(const status of ['queued','running','cancelling','canceling'])assert.equal(terminalRecommendation(status),false,status);
 for(const status of ['cancelled','completed','completed_empty','failed','limit_reached'])assert.equal(terminalRecommendation(status),true,status);
});

test('la descarga técnica corresponde al diagnóstico y a la ejecución seleccionada',()=>{
 assert.equal(dataLens.recommendationHistoryUrl('123456789012','scan_fixture','rr_fixture'),
  '/api/v1/accounts/123456789012/scans/scan_fixture/recommendation-runs/rr_fixture/technical-history');
});

test('la solicitud de evaluación E6 conserva los modelos opcionales de Evidence-First',async()=>{
 const original=globalThis.fetch;
 let sent:unknown;
 globalThis.fetch=async(_input,init)=>{
  sent=JSON.parse(String(init?.body));
  return new Response(JSON.stringify({id:'run_fixture',state:'queued',stage:'queued'}),{status:202,headers:{'content-type':'application/json'}});
 };
 try {
  const recommendation={orientation:'evidence_first' as const,guidance_enabled:false,inference_connection_id:'conn_fixture',model_id:'model_fixture',
   investigator_model_id:'investigator_fixture',synthesizer_model_id:'synth_fixture',verifier_model_id:'verify_fixture',documentation_mcp:'documentation' as const,
   document_selector_enabled:true,document_selector_model_id:'us.amazon.nova-lite-v1:0',confirm:true as const,
   execution_settings:{mode:'custom' as const,prompt_caching:true,max_rounds:40,max_queries:24,max_seconds:900,read_timeout_seconds:150,max_output_tokens:8192}};
  await dataLens.startRun('conn_fixture',{topology_id:'top_fixture',name:'Evidence first',recommendation});
  assert.deepEqual((sent as {recommendation:unknown}).recommendation,recommendation);
 } finally {globalThis.fetch=original;}
});

test('el servicio inicia, retoma, pagina eventos y cancela un run con su scan',async()=>{
 const calls:Array<{url:string;method:string;body:string|undefined}> = [];
 const original=globalThis.fetch;
 globalThis.fetch=async(input,init)=>{
  calls.push({url:String(input),method:init?.method??'GET',body:init?.body?.toString()});
  return new Response(JSON.stringify({run_id:'rr_fixture',scan_id:'scan_fixture',status:'running',events:[]}),
   {status:200,headers:{'content-type':'application/json'}});
 };
 try{
  const options={confirm:true as const,guidance_enabled:true,inference_connection_id:'conn_fixture',model_id:'model_fixture',
   execution_settings:{mode:'custom' as const,prompt_caching:true,max_rounds:12,max_queries:18,max_seconds:180,max_total_tokens:128000,
    max_estimated_cost_usd:null,read_timeout_seconds:60,max_output_tokens:8192}};
  await dataLens.generateRecommendations('123456789012','scan_fixture',options);
  await dataLens.getActiveRecommendationRun('123456789012','scan_fixture');
  await dataLens.getRecommendationRun('123456789012','scan_fixture','rr_fixture',7,undefined,50);
  await dataLens.getRecommendationRun('123456789012','scan_fixture','rr_fixture',0,undefined,100,true);
  await dataLens.cancelRecommendationRun('123456789012','scan_fixture','rr_fixture');
  assert.deepEqual(calls.map(({url,method})=>[url,method]),[
   ['/api/v1/accounts/123456789012/scans/scan_fixture/recommendation-runs','POST'],
   ['/api/v1/accounts/123456789012/scans/scan_fixture/recommendation-runs/active','GET'],
   ['/api/v1/accounts/123456789012/scans/scan_fixture/recommendation-runs/rr_fixture?after=7&limit=50','GET'],
   ['/api/v1/accounts/123456789012/scans/scan_fixture/recommendation-runs/rr_fixture?after=0&limit=100&recent=true','GET'],
   ['/api/v1/accounts/123456789012/scans/scan_fixture/recommendation-runs/rr_fixture/cancel','POST'],
  ]);
  assert.deepEqual(JSON.parse(calls[0].body!),options);
 }finally{globalThis.fetch=original;}
});

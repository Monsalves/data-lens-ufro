import assert from 'node:assert/strict';
import {test} from 'node:test';
import {
 accessTokenForRequest,
 authHeader,
 authSnapshot,
 buildAuthorizationUrl,
 completeAuthorization,
 configureCognitoConfigForTests,
 expireSession,
 getAccessToken,
 getCognitoAuthConfig,
 parseTokenResponse,
 pkceChallenge,
 resetAuthForTests,
 setSessionForTests,
 startLogin,
} from '../src/auth.ts';
import {setProductionDeploymentForTests} from '../src/runtimeConfig.ts';
import {AWS_CREDENTIALS_UNAVAILABLE_EVENT,ApiError,dataLens,errorMessage,saveBlob,type InferenceConnection,type LabDiscoverModelsResult,type ModelCapabilities,type RecommendationOptions} from '../src/services.ts';
import {
 activeRecommendationModelIds,
 capabilityLimitCeilings,
 catalogDefaultModelId,
 combinedLimitCeilings,
 DEFAULT_EXECUTION,
 DEFAULT_RECOMMENDATION,
 limitWithinCeilings,
 managedLimitSummary,
 normalizeProductionOptions,
 recommendationRequest,
 verifiedInferenceConnections,
} from '../src/recommendationSettings.ts';

function installProductionAuthWindow(search=''){
 const storage=new Map<string,string>();
 const assigned:string[]=[];
 const historyTargets:string[]=[];
 const location={
  origin:'https://datalens.example',search,href:'https://datalens.example/'+search,
  assign:(url:string)=>{assigned.push(url);location.href=url;},
 };
 const win={
  location,
  sessionStorage:{
   getItem:(key:string)=>storage.get(key)??null,
   setItem:(key:string,value:string)=>{storage.set(key,value);},
   removeItem:(key:string)=>{storage.delete(key);},
  },
  history:{
   replaceState:(_state:unknown,_title:string,url?:string)=>{
    const target=url??'/';
    historyTargets.push(target);
    location.href='https://datalens.example'+target;
    location.search='';
   },
  },
 };
 (globalThis as {window?:unknown}).window=win;
 return {storage,assigned,historyTargets,location};
}

function jsonResponse(body:unknown,status=200){
 return new Response(JSON.stringify(body),{status,headers:{'content-type':'application/json'}});
}

test('Cognito: Authorization Code + PKCE público valida state y conserva la sesión solo en memoria',async()=>{
 const originalFetch=globalThis.fetch;
 const originalWindow=(globalThis as {window?:unknown}).window;
 const originalCrypto=crypto;
 setProductionDeploymentForTests(true);
 resetAuthForTests();
 try {
  configureCognitoConfigForTests({
   domain:'https://auth.example.test',
   clientId:'public-client',
   redirectUri:'https://datalens.example/',
   scopes:['openid','profile','email'],
  });
  const browser=installProductionAuthWindow();
  await startLogin();
  assert.equal(browser.assigned.length,1);
  const authorize=new URL(browser.assigned[0]);
  assert.equal(authorize.origin,'https://auth.example.test');
  assert.equal(authorize.pathname,'/oauth2/authorize');
  assert.equal(authorize.searchParams.get('response_type'),'code');
  assert.equal(authorize.searchParams.get('client_id'),'public-client');
  assert.equal(authorize.searchParams.get('redirect_uri'),'https://datalens.example/');
  assert.equal(authorize.searchParams.get('code_challenge_method'),'S256');
  assert.ok((authorize.searchParams.get('state')??'').length>=32);
  assert.ok((authorize.searchParams.get('code_challenge')??'').length>=43);
  assert.equal(authorize.searchParams.get('client_secret'),null);
  assert.equal(authorize.searchParams.get('code_verifier'),null);

  const stored=browser.storage.get('data-lens-cognito-pkce');
  assert.ok(stored);
  const transaction=JSON.parse(stored) as {state:string;codeVerifier:string};
  assert.equal(transaction.state,authorize.searchParams.get('state'));
  assert.equal(await pkceChallenge(transaction.codeVerifier),authorize.searchParams.get('code_challenge'));

  let tokenRequest:{url:string;method:string;body:string}= {url:'',method:'',body:''};
  globalThis.fetch=async(input,init)=>{
   tokenRequest={url:String(input),method:String(init?.method),body:String(init?.body)};
   return jsonResponse({access_token:'fixture-access-token',token_type:'Bearer',expires_in:3600});
  };
  browser.location.search='?code=auth-code&state='+encodeURIComponent(transaction.state);
  browser.location.href='https://datalens.example/?code=auth-code&state='+encodeURIComponent(transaction.state);
  const resolved=getCognitoAuthConfig();
  assert.ok('config' in resolved);
  assert.equal(await completeAuthorization(resolved.config),true);
  assert.equal(tokenRequest.url,'https://auth.example.test/oauth2/token');
  assert.equal(tokenRequest.method,'POST');
  const tokenBody=new URLSearchParams(tokenRequest.body);
  assert.equal(tokenBody.get('grant_type'),'authorization_code');
  assert.equal(tokenBody.get('code'),'auth-code');
  assert.equal(tokenBody.get('code_verifier'),transaction.codeVerifier);
  assert.equal(tokenBody.get('redirect_uri'),'https://datalens.example/');
  assert.equal(tokenBody.get('client_secret'),null);
  assert.equal(browser.historyTargets.at(-1),'/');
  assert.equal(browser.storage.has('data-lens-cognito-pkce'),false);
  assert.equal(authSnapshot().status,'authenticated');
  assert.deepEqual(authHeader(),{Authorization:'Bearer fixture-access-token'});
  assert.equal(getAccessToken(),'fixture-access-token');

  expireSession('Tu sesión expiró. Inicia sesión nuevamente.');
  assert.equal(authSnapshot().status,'expired');
  assert.equal(getAccessToken(),null);
  assert.deepEqual(authHeader(),{});
 } finally {
  globalThis.fetch=originalFetch;
  if(originalWindow===undefined)delete (globalThis as {window?:unknown}).window;
  else (globalThis as {window?:unknown}).window=originalWindow;
  configureCognitoConfigForTests(undefined);
  resetAuthForTests();
  setProductionDeploymentForTests(undefined);
  void originalCrypto;
 }
});

test('Cognito: un state inválido no canjea el código y muestra error',async()=>{
 const originalFetch=globalThis.fetch;
 const originalWindow=(globalThis as {window?:unknown}).window;
 setProductionDeploymentForTests(true);
 resetAuthForTests();
 try {
  configureCognitoConfigForTests({
   domain:'https://auth.example.test',clientId:'public-client',
   redirectUri:'https://datalens.example/',scopes:['openid'],
  });
  const browser=installProductionAuthWindow();
  await startLogin();
  let calls=0;
  globalThis.fetch=async()=>{calls+=1;return jsonResponse({access_token:'never-used',expires_in:3600});};
  browser.location.search='?code=auth-code&state=wrong-state';
  const resolved=getCognitoAuthConfig();
  assert.ok('config' in resolved);
  assert.equal(await completeAuthorization(resolved.config),true);
  assert.equal(calls,0);
  assert.equal(authSnapshot().status,'error');
  assert.match(authSnapshot().error??'',/no se pudo validar/i);
  assert.deepEqual(authHeader(),{});
 } finally {
  globalThis.fetch=originalFetch;
  if(originalWindow===undefined)delete (globalThis as {window?:unknown}).window;
  else (globalThis as {window?:unknown}).window=originalWindow;
  configureCognitoConfigForTests(undefined);
  resetAuthForTests();
  setProductionDeploymentForTests(undefined);
 }
});

test('Cognito: PKCE S256 y rechazo de respuestas de token vencidas o inválidas',async()=>{
 assert.equal(await pkceChallenge('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'),'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM');
 assert.equal(parseTokenResponse({access_token:'fixture',expires_in:60},1_000).expiresAt,61_000);
 assert.throws(()=>parseTokenResponse({access_token:'fixture',expires_in:0},1_000));
 assert.throws(()=>parseTokenResponse({access_token:'fixture',expires_in:-5},1_000));
 assert.throws(()=>parseTokenResponse({access_token:'bad token with spaces',expires_in:60},1_000));
 const url=buildAuthorizationUrl({domain:'https://auth.example.test',clientId:'public-client',redirectUri:'https://datalens.example/',scopes:['openid','email']},'state-1','challenge-1');
 const parsed=new URL(url);
 assert.equal(parsed.searchParams.get('scope'),'openid email');
 assert.equal(parsed.searchParams.get('code_challenge'),'challenge-1');
 assert.equal(parsed.searchParams.get('state'),'state-1');
});

test('Cognito: renueva una sola vez en paralelo y conserva o rota el token de renovación',async()=>{
 const originalFetch=globalThis.fetch;
 setProductionDeploymentForTests(true);
 resetAuthForTests();
 try {
  configureCognitoConfigForTests({
   domain:'https://auth.example.test',clientId:'public-client',
   redirectUri:'https://datalens.example/',scopes:['openid'],
  });
  setSessionForTests({accessToken:'expired',refreshToken:'refresh-a',expiresAt:Date.now()-1});
  const grants:string[]=[];
  const headers:string[]=[];
  globalThis.fetch=async(input,init)=>{
   if(String(input)==='https://auth.example.test/oauth2/token'){
    const body=new URLSearchParams(String(init?.body));
    assert.equal(body.get('grant_type'),'refresh_token');
    assert.equal(body.get('client_id'),'public-client');
    assert.equal(body.has('client_secret'),false);
    grants.push(body.get('refresh_token')??'');
    return grants.length===1
     ?jsonResponse({access_token:'fresh-a',refresh_token:'refresh-b',expires_in:15})
     :jsonResponse({access_token:'fresh-b',expires_in:3600});
   }
   headers.push(new Headers(init?.headers).get('Authorization')??'');
   return String(input).endsWith('/initial-payload')?jsonResponse({ok:true}):jsonResponse([]);
  };
  await Promise.all([
   dataLens.listInferenceConnections(),
   dataLens.downloadRecommendationPayload('123456789012','scan_fixture','rr_fixture'),
  ]);
  assert.deepEqual(headers,['Bearer fresh-a','Bearer fresh-a']);
  assert.deepEqual(grants,['refresh-a']);
  assert.equal(await accessTokenForRequest(),'fresh-b');
  assert.deepEqual(grants,['refresh-a','refresh-b']);
  assert.equal(authSnapshot().displayName,'fixture@example.test');
 } finally {
  globalThis.fetch=originalFetch;
  resetAuthForTests();
  setProductionDeploymentForTests(undefined);
 }
});

test('Cognito: una caída de renovación permite reintentar y el rechazo exige iniciar sesión',async()=>{
 const originalFetch=globalThis.fetch;
 setProductionDeploymentForTests(true);
 resetAuthForTests();
 try {
  configureCognitoConfigForTests({
   domain:'https://auth.example.test',clientId:'public-client',
   redirectUri:'https://datalens.example/',scopes:['openid'],
  });
  setSessionForTests({refreshToken:'refresh-fixture',expiresAt:Date.now()-1});
  globalThis.fetch=async(input)=>{
   assert.equal(String(input),'https://auth.example.test/oauth2/token');
   return jsonResponse({},503);
  };
  await assert.rejects(()=>dataLens.listInferenceConnections(),{code:'AuthenticationUnavailable'});
  assert.equal(authSnapshot().status,'authenticated');
  globalThis.fetch=async(input)=>{
   assert.equal(String(input),'https://auth.example.test/oauth2/token');
   return jsonResponse({error:'invalid_grant'},400);
  };
  await assert.rejects(()=>dataLens.listInferenceConnections(),{code:'AuthenticationRequired'});
  assert.equal(authSnapshot().status,'expired');
 } finally {
  globalThis.fetch=originalFetch;
  resetAuthForTests();
  setProductionDeploymentForTests(undefined);
 }
});

test('servicios: Bearer centralizado y sesión vencida local sin llamada a la API',async()=>{
 const originalFetch=globalThis.fetch;
 setProductionDeploymentForTests(true);
 resetAuthForTests();
 try {
  let calls=0;
  globalThis.fetch=async()=>{calls+=1;return jsonResponse([]);};
  setSessionForTests({accessToken:'fixture-expired',expiresAt:Date.now()-1_000});
  await assert.rejects(()=>dataLens.listInferenceConnections(),error=>error instanceof ApiError&&error.code==='AuthenticationRequired');
  assert.equal(calls,0);
  assert.equal(authSnapshot().status,'expired');
 } finally {
  globalThis.fetch=originalFetch;
  resetAuthForTests();
  setProductionDeploymentForTests(undefined);
 }
});

test('servicios: 401 AuthenticationRequired pide iniciar sesión y no repite escrituras',async()=>{
 const originalFetch=globalThis.fetch;
 setProductionDeploymentForTests(true);
 resetAuthForTests();
 try {
  setSessionForTests({accessToken:'fixture-access-token'});
  let calls=0;
  globalThis.fetch=async()=>{
   calls+=1;
   return jsonResponse({error:{code:'AuthenticationRequired',message:'Expiró'}},401);
  };
  const options:RecommendationOptions={...DEFAULT_RECOMMENDATION,inference_connection_id:'server-managed',model_id:'model-a'};
  await assert.rejects(()=>dataLens.generateRecommendations('123456789012','scan_fixture',options),error=>{
   return error instanceof ApiError&&error.code==='AuthenticationRequired'&&/inicia sesión/i.test(errorMessage(error));
  });
  assert.equal(calls,1);
  assert.equal(authSnapshot().status,'expired');
 } finally {
  globalThis.fetch=originalFetch;
  resetAuthForTests();
  setProductionDeploymentForTests(undefined);
 }
});

test('servicios: 401 AwsCredentialsUnavailable pide renovar la conexión AWS sin cerrar la sesión',async()=>{
 const originalFetch=globalThis.fetch;
 const originalWindow=(globalThis as {window?:unknown}).window;
 setProductionDeploymentForTests(true);
 resetAuthForTests();
 try {
  const events:string[]=[];
  (globalThis as {window?:unknown}).window={dispatchEvent:(event:Event)=>{events.push(event.type);return true;}};
  setSessionForTests({accessToken:'fixture-access-token'});
  let calls=0;
  globalThis.fetch=async()=>{
   calls+=1;
   return jsonResponse({error:{code:'AwsCredentialsUnavailable',message:'Credenciales vencidas'}},401);
  };
  await assert.rejects(()=>dataLens.listConnections(),error=>{
   return error instanceof ApiError&&error.code==='AwsCredentialsUnavailable'&&/renueva la conexión aws/i.test(errorMessage(error));
  });
  assert.equal(calls,1);
  assert.deepEqual(events,[AWS_CREDENTIALS_UNAVAILABLE_EVENT]);
  assert.equal(authSnapshot().status,'authenticated');
 } finally {
  globalThis.fetch=originalFetch;
  if(originalWindow===undefined)delete (globalThis as {window?:unknown}).window;
  else (globalThis as {window?:unknown}).window=originalWindow;
  resetAuthForTests();
  setProductionDeploymentForTests(undefined);
 }
});

test('servicios: peticiones y descargas usan Bearer en cabecera sin tokens en URL',async()=>{
 const originalFetch=globalThis.fetch;
 setProductionDeploymentForTests(true);
 resetAuthForTests();
 try {
  setSessionForTests({accessToken:'fixture-secret-token'});
  const calls:Array<{url:string;method:string;headers:Record<string,string>}>=[];
  globalThis.fetch=async(input,init)=>{
   const headers=Object.fromEntries(new Headers(init?.headers).entries());
   const url=String(input);
   calls.push({url,method:String(init?.method??'GET'),headers});
   if(url.endsWith('/inference/connections'))return jsonResponse([]);
   if(url.endsWith('/technical-history'))return new Response('<html>historial</html>',{status:200,headers:{'content-type':'text/html'}});
   if(url.endsWith('/initial-payload'))return new Response('{"ok":true}',{status:200,headers:{'content-type':'application/json'}});
   return jsonResponse({},404);
  };
  await dataLens.listInferenceConnections();
  const history=await dataLens.downloadRecommendationHistory('123456789012','scan_fixture','rr_fixture');
  const payload=await dataLens.downloadRecommendationPayload('123456789012','scan_fixture','rr_fixture');
  assert.equal(calls.length,3);
  assert.equal(calls[0].url,'/api/v1/inference/connections');
  assert.equal(calls[0].headers.authorization,'Bearer fixture-secret-token');
  assert.equal(calls[1].url,'/api/v1/accounts/123456789012/scans/scan_fixture/recommendation-runs/rr_fixture/technical-history');
  assert.equal(calls[1].headers.authorization,'Bearer fixture-secret-token');
  assert.equal(calls[1].headers.accept,'text/html');
  assert.equal(calls[2].url,'/api/v1/accounts/123456789012/scans/scan_fixture/recommendation-runs/rr_fixture/initial-payload');
  assert.equal(calls[2].headers.authorization,'Bearer fixture-secret-token');
  assert.equal(calls[2].headers.accept,'application/json');
  for(const call of calls){
   assert.equal(call.url.includes('fixture-secret-token'),false);
   assert.equal(call.url.includes('token='),false);
  }
  assert.equal(await history.text(),'<html>historial</html>');
  assert.equal(await payload.text(),'{"ok":true}');
  assert.equal(dataLens.recommendationHistoryUrl('123456789012','scan_fixture','rr_fixture').includes('fixture-secret-token'),false);
  assert.equal(dataLens.recommendationPayloadUrl('123456789012','scan_fixture','rr_fixture').includes('fixture-secret-token'),false);
 } finally {
  globalThis.fetch=originalFetch;
  resetAuthForTests();
  setProductionDeploymentForTests(undefined);
 }
});

test('producción: selecciona solo server-managed y toma default_model_id del catálogo',()=>{
 const base={account_id:'123456789012',name:'Conexión',region:'us-east-1',state:'verified' as const,identity_arn:'arn:aws:iam::123456789012:role/demo',verified_at:'2026-01-01T00:00:00Z'};
 const connections:InferenceConnection[]=[
  {...base,id:'server-managed'},
  {...base,id:'local-profile'},
  {...base,id:'server-managed',expires_at:'2020-01-01T00:00:00Z'},
 ];
 assert.deepEqual(verifiedInferenceConnections(connections,true).map(item=>item.id),['server-managed']);
 assert.deepEqual(verifiedInferenceConnections(connections,false).map(item=>item.id),['server-managed','local-profile']);
 const catalog={
  identity_arn:base.identity_arn,region:base.region,count:2,default_model_id:'model-b',warnings:[],
  models:[{model_id:'model-a',label:'Modelo A'},{model_id:'model-b',label:'Modelo B'}],
 } as unknown as LabDiscoverModelsResult;
 assert.equal(catalogDefaultModelId(catalog),'model-b');
 assert.equal(catalogDefaultModelId({...catalog,default_model_id:'not-allowed'}),'model-a');
 const original:RecommendationOptions={
  ...DEFAULT_RECOMMENDATION,inference_connection_id:'server-managed',model_id:'manual-model',
  orientation:'evidence_first',review_enabled:true,investigator_model_id:'manual-investigator',
  synthesizer_model_id:'model-a',verifier_model_id:'manual-verifier',document_selector_enabled:true,
  document_selector_model_id:'manual-selector',
 };
 const normalized=normalizeProductionOptions(original,catalog);
 assert.equal(normalized.changed,true);
 assert.equal(normalized.options.model_id,'model-b');
 assert.equal(normalized.options.investigator_model_id,'model-b');
 assert.equal(normalized.options.synthesizer_model_id,'model-a');
 assert.equal(normalized.options.verifier_model_id,'model-b');
 assert.equal(normalized.options.document_selector_model_id,'model-b');
 assert.deepEqual(activeRecommendationModelIds(normalized.options).sort(),['model-a','model-b']);
});

test('producción: topes de model-capabilities se combinan y se listan para modelos de etapa',()=>{
 const capabilities:ModelCapabilities={
  reasoning:{levels:['low','medium','high'],default:'medium'},
  provider:{max_context_tokens:200000,max_output_tokens:64000,inference_timeout_seconds:3600,source_url:'https://docs.aws.amazon.com'},
  effective_max_output_tokens:4096,effective_read_timeout_seconds:30,
  max_rounds:6,max_queries:8,max_seconds:120,max_total_tokens:50000,
  max_estimated_cost_usd:0.5,max_output_tokens:8192,read_timeout_seconds:45,max_active_runs:2,
 };
 const stage:ModelCapabilities={...capabilities,effective_max_output_tokens:2048,effective_read_timeout_seconds:20,max_rounds:4,max_estimated_cost_usd:0.25,max_active_runs:1};
 assert.deepEqual(capabilityLimitCeilings(capabilities),{
  max_rounds:6,max_queries:8,max_seconds:120,max_total_tokens:50000,
  max_estimated_cost_usd:0.5,max_output_tokens:4096,read_timeout_seconds:30,max_active_runs:2,
 });
 const combined=combinedLimitCeilings([capabilities,stage]);
 assert.equal(combined.max_rounds,4);
 assert.equal(combined.max_estimated_cost_usd,0.25);
 assert.equal(combined.max_output_tokens,2048);
 assert.equal(combined.read_timeout_seconds,20);
 assert.equal(combined.max_active_runs,1);
 assert.equal(limitWithinCeilings('max_rounds',20,combined),4);
 assert.equal(limitWithinCeilings('max_rounds',null,combined),null);
 const summary=managedLimitSummary(stage);
 assert.ok(summary.includes('Ejecuciones simultáneas: 1'));
 assert.ok(summary.includes('Rondas: 4'));
 assert.ok(summary.includes('Presupuesto: 0.25 USD'));
 assert.ok(summary.some(line=>line.startsWith('Salida por llamada:')));
 assert.ok(summary.some(line=>line.startsWith('Espera por llamada: 20 s')));
});

test('producción: conserva confirmación, evita unbounded y conserva los modelos de etapa',()=>{
 const limits={...DEFAULT_EXECUTION.limits,max_rounds:12};
 const request=recommendationRequest({
  ...DEFAULT_RECOMMENDATION,inference_connection_id:'server-managed',model_id:'model-a',
  orientation:'evidence_first',investigator_model_id:'model-a',synthesizer_model_id:'model-b',
  verifier_model_id:'model-b',document_selector_enabled:true,document_selector_model_id:'model-a',
 },{mode:'unbounded',prompt_caching:true,limits},true);
 assert.equal(request.confirm,true);
 assert.equal(request.execution_settings?.mode,'custom');
 assert.equal(request.execution_settings?.prompt_caching,true);
 assert.equal(request.execution_settings?.max_rounds,12);
 assert.equal(request.orientation,'evidence_first');
 assert.equal(request.investigator_model_id,'model-a');
 assert.equal(request.synthesizer_model_id,'model-b');
 assert.equal(request.verifier_model_id,'model-b');
 assert.equal(request.document_selector_model_id,'model-a');
 const local=recommendationRequest({...DEFAULT_RECOMMENDATION,model_id:'model-a'},{mode:'unbounded',prompt_caching:false,limits},false);
 assert.equal(local.execution_settings?.mode,'unbounded');
 void saveBlob;
});

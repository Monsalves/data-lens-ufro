import {DEFAULT_RECOMMENDATION,recommendationRequest} from './recommendationSettings.ts';
import React,{useEffect,useMemo,useRef,useState,type FormEvent} from 'react';
import Alert from '@cloudscape-design/components/alert';
import Button from '@cloudscape-design/components/button';
import Spinner from '@cloudscape-design/components/spinner';
import Toggle from '@cloudscape-design/components/toggle';
import {AssetIcon} from './AssetNode.tsx';
import {ChoiceSelect,Glyph} from './ui.tsx';
import {WizardHeader,WizardSteps,WizardCounts,RecommendationConfiguration,ExecutionSummary} from './RecommendationWizardParts.tsx';
import {DEFAULT_EXECUTION,ExecutionMonitor,type ExecutionConfig} from './InferenceExecution.tsx';
import {
 ApiError,
 agentReviewLabels,
 dataLens,
 discoveryProvenanceLabels,
 errorMessage,
 terminalRecommendation,
 type AgentScope,
 type Connection,
 type Decision,
 type Discovery,
 type InferenceConnection,
 type RecommendationOptions,
 type RecommendationRun,
 type Run,
 type Topology,
} from './services.ts';

const stageLabels:Record<Run['stage'],string>={
 queued:'En cola',
 identity:'Verificación de identidad',
 evaluation:'Evaluación de evidencias',
 snapshot:'Guardado del diagnóstico E6',
 recommendations:'Generando recomendaciones',
 completed:'Finalizada',
 failed:'Fallida',
};
const runLabels:Record<Run['state'],string>={
 queued:'En cola',
 running:'En ejecución',
 completed:'Completo',
 partial:'Parcial',
 failed:'Fallido',
};
const confirmationLabels={PENDING:'Pendiente',CONFIRMED:'Confirmado',REJECTED:'Rechazado'};
const discoveryStates:Record<string,string>={
 complete:'Descubrimiento completo',
 partial:'Descubrimiento parcial',
 unavailable:'Descubrimiento no disponible',
};
const resolutionStates:Record<string,string>={
 complete:'Completa',
 partial:'Parcial',
 unavailable:'No disponible',
 not_supported:'Tipo sin soporte',
 empty:'Sin selección',
};
const requiresConnection=(code?:string)=>code==='AwsCredentialsUnavailable'||code==='AwsScopeMismatch'||code==='ConnectionNotFound';
const terminal=(run:Run)=>run.state==='completed'||run.state==='partial'||run.state==='failed';
const agentLabel=(agent:AgentScope)=>[agent.agent_name??agent.agent_id,agent.family,agent.alias_name??agent.endpoint,agent.version].filter(Boolean).join(' · ');
const pad=(n:number)=>String(n).padStart(2,'0');

function AwsMark({type,size=36}:{type:string;size?:number}){
 return <svg width={size} height={size} viewBox={'0 0 '+size+' '+size} aria-hidden="true"><AssetIcon type={type} size={size}/></svg>;
}
function Chip({kind,children}:{kind:'ok'|'warn'|'neutral'|'bad';children:React.ReactNode}){
 return <span className={'nw-chip '+kind}>{children}</span>;
}
function Heading({n,title,description,aside}:{n:number;title:string;description:string;aside?:React.ReactNode}){
 return <header className="nw-heading"><div><small className="nw-overline">ETAPA {pad(n)} / 06</small><h2>{title}</h2><p>{description}</p></div>{aside}</header>;
}
function Node({type,title,sub}:{type:string;title:string;sub:string}){
 return <div className="nw-node"><AwsMark type={type} size={37}/><div><b title={title}>{title}</b><small>{sub}</small></div></div>;
}
function Loading({title,description,region}:{title:string;description:string;region:string}){
 return <section className="nw-loading" role="status" aria-live="polite">
  <Spinner size="large"/>
  <small className="nw-overline">AWS · {region}</small>
  <h2>{title}</h2>
  <p>{description}</p>
  <small>Consultando metadatos de solo lectura en la cuenta seleccionada</small>
 </section>;
}

function extractSources(dataSources:unknown):{id:string;name:string;sub:string}[]{
 if(!dataSources||typeof dataSources!=='object')return [];
 const raw=(dataSources as {items?:unknown[]}).items;
 if(!Array.isArray(raw))return [];
 return raw.map((entry,index)=>{
  const item=(entry&&typeof entry==='object'?entry:{}) as Record<string,unknown>;
  const name=String(item.name??item.bucket_name??item.s3_bucket??item.id??`Origen ${index+1}`);
  const type=String(item.type??'S3');
  const sub=type==='S3'?'Amazon S3':type;
  return {id:String(item.id??index),name,sub};
 });
}

function extractStorage(storage:unknown):{resolved:boolean;kind:string;title:string;sub:string}{
 if(!storage||typeof storage!=='object')return {resolved:false,kind:'vector_bucket',title:'',sub:''};
 const item=storage as Record<string,unknown>;
 const status=String(item.status??'');
 const rawType=String(item.type??'').toUpperCase();
 if(status==='unavailable'||status==='not_supported'||(!rawType&&status!=='complete'&&status!=='managed')){
  return {resolved:false,kind:'vector_bucket',title:'',sub:''};
 }
 if(rawType.includes('OPENSEARCH')||rawType.includes('AOSS')){
  return {
   resolved:true,
   kind:'aoss_collection',
   title:String(item.index_name??item.collection_name??'Colección de búsqueda'),
   sub:'OpenSearch Serverless',
  };
 }
 if(rawType.includes('S3_VECTORS')||rawType.includes('VECTOR')){
  return {
   resolved:true,
   kind:'vector_bucket',
   title:String(item.index_name??'Índice vectorial'),
   sub:'Amazon S3 Vectors',
  };
 }
 if(rawType.includes('MANAGED')||status==='managed'){
  return {
   resolved:true,
   kind:'knowledge_base',
   title:'Almacenamiento administrado',
   sub:'Managed KB',
  };
 }
 return {
  resolved:true,
  kind:'knowledge_base',
  title:String(item.index_name??rawType) || 'Almacenamiento vectorial',
  sub:rawType||'Almacenamiento detectado',
 };
}

function TopologyDiagram({item,agent}:{item:Topology['items'][number];agent?:{name:string;sub:string;family:string}}){
 const sources=extractSources(item.data_sources);
 const storage=extractStorage(item.storage);
 const partial=item.resolution_status!=='complete';
 return <div className="nw-diagram">
  <div className="nw-diagram-top">
   {agent
    ?<><Node type={agent.family.toLowerCase().includes('core')||agent.family.toLowerCase().includes('runtime')?'runtime':'agent'} title={agent.name} sub={agent.sub}/><div className="nw-connector"/></>
    :<div className="nw-direct-label">Knowledge Base seleccionada directamente</div>}
   <Node type="knowledge_base" title={item.name??item.knowledge_base_id} sub="Amazon Bedrock"/>
  </div>
  <div className="nw-branch-line"/>
  <div className="nw-diagram-branches">
   <div>
    <small className="nw-overline">ORÍGENES DE DATOS</small>
    {sources.length
     ?sources.map(s=><Node key={s.id} type="s3_bucket" title={s.name} sub={s.sub}/>)
     :<div className="nw-unresolved"><Glyph name="info" size={16}/> {partial?'Sin orígenes resueltos':'Sin orígenes configurados'}</div>}
   </div>
   <div>
    <small className="nw-overline">ALMACENAMIENTO VECTORIAL</small>
    {storage.resolved
     ?<Node type={storage.kind} title={storage.title} sub={storage.sub}/>
     :<div className="nw-unresolved"><Glyph name="info" size={16}/> No se pudo resolver el almacenamiento</div>}
   </div>
  </div>
 </div>;
}

function ScopeReview({discovery,busy,onDecision}:{discovery:Discovery;busy:boolean;onDecision:(d:Decision)=>Promise<boolean>}) {
 const [agentId,setAgent]=useState(''),[baseId,setBase]=useState(''),[reason,setReason]=useState('');
 const agent=discovery.agents.find(row=>row.id===agentId);
 const hasConfirmed=discovery.links.some(row=>row.agent_scope_id===agentId&&row.user_confirmation.status==='CONFIRMED');
 const manualBases=discovery.knowledge_bases.filter(base=>!discovery.links.some(row=>row.agent_scope_id===agentId&&row.knowledge_base_id===base.id));
 const declared=agent?.review_status==='DECLARED_NO_RAG';
 const unresolvedCount=discovery.agents.filter(row=>row.review_status==='UNRESOLVED'||row.review_status==='NO_ENABLED_NATIVE_ASSOCIATION_OBSERVED').length;
 const save=async (action:'manual'|'no_rag'|'reopen')=>{
  const decision:Decision={action,agent_scope_id:agentId,reason:reason.trim()};
  if (action==='manual') decision.knowledge_base_id=baseId;
  if (await onDecision(decision)) { setReason(''); setBase(''); }
 };
 if (!discovery.agents.length) return null;
 return <details className="nw-decisions nw-scope-review">
  <summary>Otras decisiones sobre ámbitos de agente{unresolvedCount>0?` (${unresolvedCount} sin resolver)`:''}</summary>
  <div className="nw-review">
   <label>Ámbito del agente
    <select value={agentId} disabled={busy} onChange={e=>{setAgent(e.target.value);setBase('');setReason('');}}>
     <option value="">Seleccionar ámbito</option>
     {discovery.agents.map(row=><option value={row.id} key={row.id}>{agentLabel(row)} · {agentReviewLabels[row.review_status]??row.review_status}</option>)}
    </select>
   </label>
   {agent&&<>
    <p>{agentReviewLabels[agent.review_status]??agent.review_status}</p>
    {!declared&&<label>Knowledge Base para vínculo manual
     <select value={baseId} disabled={busy} onChange={e=>setBase(e.target.value)}>
      <option value="">Seleccionar base</option>
      {manualBases.map(base=><option key={base.id} value={base.id}>{base.name??base.id}</option>)}
     </select>
    </label>}
    <label>Motivo de la decisión sobre el agente<input disabled={busy} value={reason} maxLength={1024} placeholder="Registra el fundamento…" onChange={e=>setReason(e.target.value)}/></label>
    <div className="nw-inline-actions">
     {declared
      ?<button type="button" className="secondary compact" disabled={busy||!reason.trim()} onClick={()=>void save('reopen')}>Reabrir ámbito</button>
      :<>
       <button type="button" className="secondary compact" disabled={busy||!reason.trim()||hasConfirmed} onClick={()=>void save('no_rag')}>Declarar sin RAG</button>
       <button type="button" className="compact" disabled={busy||!reason.trim()||!manualBases.some(base=>base.id===baseId)} onClick={()=>void save('manual')}>Confirmar vínculo manual</button>
      </>}
    </div>
   </>}
  </div>
 </details>;
}

function Limitations({items}:{items:string[]}) {
 return items.length?<details className="nw-decisions"><summary>Limitaciones informadas ({items.length})</summary><ul>{items.map((item,index)=><li key={index}>{item}</li>)}</ul></details>:null;
}

export function ConnectedWizard({connections,inferenceConnections,accountId,preferredConnection,apiError,onConnections,onResult,onSaved,onExit}:{
 inferenceConnections:InferenceConnection[];
 connections:Connection[];accountId:string;preferredConnection:{id:string;attempt:number};apiError:string;onConnections:()=>void;
 onResult:(accountId:string,region:string,scanId:string,signal:AbortSignal,watch?:{connectionId:string;runId:string})=>Promise<void>;onSaved:()=>void;onExit:()=>void;
}) {
 const [execution,setExecution]=useState<ExecutionConfig>(DEFAULT_EXECUTION),[monitor,setMonitor]=useState<RecommendationRun>();
 const [executionValid,setExecutionValid]=useState(true);
 const [withAi,setWithAi]=useState(false),[inference,setInference]=useState<RecommendationOptions>(DEFAULT_RECOMMENDATION);
 const [step,setStep]=useState(0),[selectedConnection,setConnection]=useState(preferredConnection.id),[name,setName]=useState('Evaluación RAG');
 const [discovery,setDiscovery]=useState<Discovery>(),[directIds,setDirectIds]=useState<string[]>([]),[linkIds,setLinkIds]=useState<string[]>([]);
 const [topology,setTopology]=useState<Topology>(),[run,setRun]=useState<Run>();
 const [error,setError]=useState(''),[staleRevision,setStaleRevision]=useState(false),[pollError,setPollError]=useState(''),[pollAttempt,setPollAttempt]=useState(0),[busy,setBusy]=useState('');
 const [busyKind,setBusyKind]=useState<'discover'|'resolve'|'other'|null>(null);
 const [connectionIssue,setConnectionIssue]=useState(false);

 // UI state for Selection (step 2) and Topology (step 3)
 const [selTab,setSelTab]=useState<'confirmed'|'pending'|'bases'>('confirmed');
 const [searchQuery,setSearchQuery]=useState(''),[selPage,setSelPage]=useState(0);
 const [reviewId,setReviewId]=useState(''),[reviewReason,setReviewReason]=useState('');
 const [topFocus,setTopFocus]=useState(''),[topQuery,setTopQuery]=useState(''),[topPage,setTopPage]=useState(0),[onlyPartial,setOnlyPartial]=useState(false);

 const surfaceRef=useRef<HTMLDivElement>(null);
 const action=useRef<AbortController>();
 const seenRun=useRef<string>();
 const seenPreference=useRef(preferredConnection.attempt);

 const connection=connections.find(row=>row.id===selectedConnection)||(!selectedConnection?connections.find(row=>row.account_id===accountId&&row.state==='verified')??connections.find(row=>row.state==='verified'):undefined);
 const verified=connections.filter(row=>row.state==='verified');
 const connectionForWork=discovery?connections.find(row=>row.id===selectedConnection):connection;
 const runId=run?.id;
 const running=Boolean(run&&!terminal(run));
 const locked=Boolean(busy||run);

 useEffect(()=>{surfaceRef.current?.scrollTo({top:0})},[step,busyKind]);
 useEffect(()=>{if(!run?.scan_id||!run.recommendation_run_id||!connectionForWork)return;const c=new AbortController();let timer:ReturnType<typeof setTimeout>;const poll=async()=>{try{const next=await dataLens.getRecommendationRun(connectionForWork.account_id,run.scan_id!,run.recommendation_run_id!,0,c.signal);setMonitor(next);if(!terminalRecommendation(next.status))timer=setTimeout(()=>void poll(),1500)}catch(e){if(!c.signal.aborted)setPollError(errorMessage(e))}};void poll();return()=>{c.abort();clearTimeout(timer)}},[run?.scan_id,run?.recommendation_run_id,connectionForWork?.account_id,pollAttempt]);
 useEffect(()=>()=>action.current?.abort(),[]);
 useEffect(()=>{
  if (seenPreference.current===preferredConnection.attempt) return;
  seenPreference.current=preferredConnection.attempt;
  if (busy||running) return;
  reset();setConnection(preferredConnection.id);
 },[preferredConnection,busy,running]);
 useEffect(()=>{
  if (!runId||!selectedConnection||!running) return;
  const controller=new AbortController();
  let timeout:number;
  const poll=async()=>{
   try {
    const next=await dataLens.getRun(selectedConnection,runId,controller.signal);
    if (controller.signal.aborted) return;
    setRun(next);
    if (!terminal(next)) timeout=window.setTimeout(()=>void poll(),1200);
   } catch (e) {
    if (!controller.signal.aborted) setPollError(errorMessage(e));
   }
  };
  timeout=window.setTimeout(()=>void poll(),800);
  return ()=>{controller.abort();window.clearTimeout(timeout);};
 },[runId,selectedConnection,running,pollAttempt]);

 useEffect(()=>{
  if (run&&terminal(run)&&seenRun.current!==run.id) {
   seenRun.current=run.id;
   onSaved();
  }
 },[run,onSaved]);

 async function perform(label:string,callback:(signal:AbortSignal)=>Promise<void>,kind:'discover'|'resolve'|'other'='other') {
  if (action.current) return false;
  const controller=new AbortController();
  action.current=controller;
  setBusy(label);setBusyKind(kind);
  setError('');setStaleRevision(false);setConnectionIssue(false);
  try {
   await callback(controller.signal);
   return !controller.signal.aborted;
  } catch (e) {
   if (!controller.signal.aborted) {
    setError(errorMessage(e));
    setStaleRevision(e instanceof ApiError&&e.code==='StaleRevision');
    if(e instanceof ApiError&&requiresConnection(e.code)) {setConnectionIssue(true);onSaved();}
   }
   return false;
  } finally {
   if (action.current===controller) action.current=undefined;
   if (!controller.signal.aborted) {setBusy('');setBusyKind(null);}
  }
 }

 function clearDiscovery() {
  setDiscovery(undefined);setDirectIds([]);setLinkIds([]);setTopology(undefined);
  setSelTab('confirmed');setSearchQuery('');setSelPage(0);setReviewId('');setReviewReason('');
  setTopFocus('');setTopQuery('');setTopPage(0);setOnlyPartial(false);
 }

 function reset() {
  clearDiscovery();setRun(undefined);setError('');setStaleRevision(false);setConnectionIssue(false);setPollError('');setExecution(DEFAULT_EXECUTION);setMonitor(undefined);setWithAi(false);setInference(DEFAULT_RECOMMENDATION);setStep(0);
 }

 function loadDiscovery(id:string) {
  void perform('Descubriendo agentes y Knowledge Bases…',async signal=>{
   const result=await dataLens.discover(id,signal);
   if (signal.aborted) return;
   clearDiscovery();setConnection(id);setDiscovery(result);
   const hasConfirmed=result.links.some(row=>row.eligibility_for_scan&&row.user_confirmation.status==='CONFIRMED');
   const hasPending=result.links.some(row=>row.user_confirmation.status!=='CONFIRMED');
   setSelTab(hasConfirmed?'confirmed':hasPending?'pending':'bases');
   setStep(1);
  },'discover');
 }

 function discover(e:FormEvent) {
  e.preventDefault();
  if (!connection||connection.state!=='verified'||!name.trim()) return;
  if (discovery&&selectedConnection===connection.id&&!staleRevision) {setStep(1);return;}
  loadDiscovery(connection.id);
 }

 function review(decision:Decision) {
  if (!discovery) return Promise.resolve(false);
  return perform('Guardando decisión…',async signal=>{
   const result=await dataLens.review(selectedConnection,discovery.id,discovery.revision,[decision],signal);
   if (signal.aborted) return;
   setDiscovery(result);setTopology(undefined);
   setLinkIds(old=>old.filter(id=>result.links.some(row=>row.id===id&&row.eligibility_for_scan&&row.user_confirmation.status==='CONFIRMED')));
  });
 }

 function resolve() {
  if (!discovery||(!directIds.length&&!linkIds.length)) return;
  if (topology) {setStep(3);return;}
  void perform('Resolviendo topología…',async signal=>{
   const result=await dataLens.resolve(selectedConnection,discovery.id,{revision:discovery.revision,knowledge_base_ids:directIds,link_ids:linkIds},signal);
   if (signal.aborted) return;
   setTopology(result);setTopFocus('');setTopQuery('');setTopPage(0);setOnlyPartial(false);setStep(3);
  },'resolve');
 }

 function start() {
  if (!topology) return;
  void perform('Solicitando inicio del diagnóstico…',async signal=>{
   const result=await dataLens.startRun(selectedConnection,{topology_id:topology.id,name:name.trim(),opt_in:true,...(withAi?{recommendation:recommendationRequest(inference,execution)}:{})},signal);
   if (!signal.aborted) {setPollError('');setRun(result);}
  });
 }

 const eligible=discovery?.links.filter(row=>row.eligibility_for_scan&&row.user_confirmation.status==='CONFIRMED')??[];
 const pendingLinks=discovery?.links.filter(row=>!(row.eligibility_for_scan&&row.user_confirmation.status==='CONFIRMED'))??[];
 const selectedLinkBases=new Set(eligible.filter(row=>linkIds.includes(row.id)).map(row=>row.knowledge_base_id));
 const uniqueSelectedBases=useMemo(()=>{
  if(!discovery)return [];
  const ids=new Set<string>([...selectedLinkBases,...directIds]);
  return discovery.knowledge_bases.filter(b=>ids.has(b.id));
 },[discovery,selectedLinkBases,directIds]);
 const scopeCount=linkIds.length+directIds.length;
 const failedDiscoveryCalls=discovery?.evidence?.filter(query=>query.ok===false)??[];
 const runNeedsConnection=requiresConnection(run?.error?.code);

 // Selection list filtering and pagination
 const normalizedQuery=searchQuery.trim().toLowerCase();
 const visibleLinks=(selTab==='confirmed'?eligible:pendingLinks).filter(row=>{
  if(!normalizedQuery)return true;
  const agent=discovery?.agents.find(a=>a.id===row.agent_scope_id);
  const base=discovery?.knowledge_bases.find(b=>b.id===row.knowledge_base_id);
  return `${agent?agentLabel(agent):row.agent_scope_id} ${base?.name??row.knowledge_base_id} ${row.discovery_status}`.toLowerCase().includes(normalizedQuery);
 });
 const visibleBases=(discovery?.knowledge_bases??[]).filter(base=>{
  if(!normalizedQuery)return true;
  return `${base.name??''} ${base.id}`.toLowerCase().includes(normalizedQuery);
 });
 const rowCount=selTab==='bases'?visibleBases.length:visibleLinks.length;
 const selPages=Math.max(1,Math.ceil(rowCount/6));
 const currentSelPage=Math.min(selPage,selPages-1);

 // Topology entries (per selected link + per direct base)
 const topologyScopes=useMemo(()=>{
  if(!topology)return [];
  const entries:{id:string;item:Topology['items'][number];agent?:{name:string;sub:string;family:string}}[]=[];
  const itemByKb=new Map(topology.items.map(it=>[it.knowledge_base_id,it]));
  for(const lid of topology.link_ids){
   const link=discovery?.links.find(l=>l.id===lid);
   if(!link)continue;
   const item=itemByKb.get(link.knowledge_base_id);
   if(!item)continue;
   const ag=discovery?.agents.find(a=>a.id===link.agent_scope_id);
   entries.push({
    id:`link-${lid}`,
    item,
    agent:{
     name:ag?.agent_name??ag?.agent_id??link.agent_scope_id,
     sub:`${ag?.family??'Agente'} · ${discoveryProvenanceLabels[link.discovery_status]??link.discovery_status}`,
     family:ag?.family??'Bedrock Agents',
    },
   });
  }
  for(const kbId of topology.knowledge_base_ids){
   const item=itemByKb.get(kbId);
   if(!item)continue;
   entries.push({id:`direct-${kbId}`,item});
  }
  if(!entries.length){
   for(const item of topology.items){
    entries.push({id:`item-${item.knowledge_base_id}`,item});
   }
  }
  return entries;
 },[topology,discovery]);

 const filteredTopology=topologyScopes.filter(entry=>{
  if(onlyPartial&&entry.item.resolution_status==='complete')return false;
  if(!topQuery.trim())return true;
  const needle=topQuery.trim().toLowerCase();
  return `${entry.agent?.name??''} ${entry.item.name??''} ${entry.item.knowledge_base_id}`.toLowerCase().includes(needle);
 });
 const activeTopology=filteredTopology.find(entry=>entry.id===topFocus)??filteredTopology[0];
 const topPages=Math.max(1,Math.ceil(filteredTopology.length/7));
 const currentTopPage=Math.min(topPage,topPages-1);
 const partialTopCount=(topology?.items??[]).filter(it=>it.resolution_status!=='complete').length;

 const handleStepJump=(target:number)=>{
  if(locked||target>=step)return;
  setError('');
  setStep(target);
 };

 const canAdvance=!locked&&(
  step===0?Boolean(connection&&connection.state==='verified'&&name.trim()):
  step===1?Boolean(discovery):
  step===2?scopeCount>0:
  step===3?Boolean(topology):
  step===4?(!withAi||(executionValid&&Boolean(inference.inference_connection_id)&&Boolean(inference.model_id))):
  false
 );

 const headerContextTitle=connectionForWork?.name??(verified.length?'Selecciona una conexión':'Sin conexiones verificadas');
 const headerContextSubtitle=connectionForWork?`${connectionForWork.account_id} · ${connectionForWork.region}`:'Modo conectado local';

 return <section className="nw-root app-workflow">
  <WizardHeader title="Nuevo diagnóstico" contextTitle={headerContextTitle} contextSubtitle={headerContextSubtitle} disabled={Boolean(busy)} onExit={onExit}/>
  <WizardSteps step={step} onStep={handleStepJump}/>
  <div className="nw-surface" ref={surfaceRef} aria-busy={Boolean(busy)}>
   {error&&<Alert type="error" header="No se pudo completar el paso actual" action={<div className="nw-inline-actions">
    {connectionIssue&&<Button onClick={onConnections}>Verificar conexión AWS</Button>}
    {staleRevision&&selectedConnection&&<Button disabled={locked} onClick={()=>loadDiscovery(selectedConnection)}>Volver a descubrir el alcance</Button>}
   </div>}>{error}</Alert>}

   {busyKind==='discover'||busyKind==='resolve'?<Loading
    title={busyKind==='discover'?'Descubriendo recursos AWS':'Resolviendo la topología'}
    description={busyKind==='discover'?'Identificando agentes, Knowledge Bases y vínculos candidatos en la región seleccionada.':'Identificando los orígenes de datos y el almacenamiento vectorial del alcance seleccionado.'}
    region={connectionForWork?.region??connection?.region??'us-east-1'}
   />:<>
    {busy&&<p role="status" className="muted" style={{marginBottom:12}}>{busy}</p>}

    {step===0&&<form id="discover-rag" onSubmit={discover}>
     <Heading n={1} title="Configura tu diagnóstico" description="Selecciona una conexión AWS verificada y define el nombre de esta evaluación."/>
     <div className="nw-config-grid">
      <div className="nw-form">
       <label>Nombre del diagnóstico
        <input value={name} maxLength={128} disabled={locked} placeholder="Ej. Evaluación RAG producción" onChange={e=>setName(e.target.value)}/>
       </label>
       <div className="nw-connection-choice">
        <label><span>Conexión AWS</span>
         <ChoiceSelect label="Conexión AWS para el diagnóstico" value={connection?.id??''} disabled={locked||!verified.length} onChange={id=>{setConnection(id);clearDiscovery();setError('');setConnectionIssue(false);}} options={verified.length?verified.map(row=>({value:row.id,label:`${row.name} · ${row.account_id} · ${row.region}`})):[{value:'',label:'Sin conexiones verificadas'}]}/>
        </label>
        <button type="button" className="secondary compact nw-new-connection" onClick={onConnections}>+ Nueva conexión</button>
       </div>
       {!verified.length&&!connectionIssue&&<Alert type="info">{apiError||'No hay conexiones AWS verificadas todavía. Registra un perfil local o credenciales temporales en Conexiones para iniciar el diagnóstico.'}</Alert>}
      </div>
      <aside className="nw-account">
       <AwsMark type="knowledge_base" size={46}/>
       <h3>{connection?.name??'Sin conexión seleccionada'}</h3>
       <p>{connection?`${connection.account_id} · ${connection.region}`:'Verifica una identidad AWS para explorar la región'}</p>
       <Chip kind={connection?.state==='verified'?'ok':'warn'}>{connection?.state==='verified'?'Conexión verificada':'Pendiente de conexión'}</Chip>
       <hr/>
       <div className="nw-mini-row">
        <Glyph name="shield" size={20}/>
        <span><b>Lecturas de solo lectura</b><small>{connection?.identity_arn??'Se utilizan únicamente consultas de metadatos autorizadas mediante STS.'}</small></span>
       </div>
       <div className="nw-mini-row">
        <Glyph name="layers" size={20}/>
        <span><b>Diagnóstico E6 v1.1</b><small>Inventaría agentes, Knowledge Bases, orígenes S3 y evalúa 18 mediciones en 5 pilares.</small></span>
       </div>
      </aside>
     </div>
    </form>}

    {step===1&&discovery&&<>
     <Heading n={2} title="Descubrimiento completado" description={`Inventario regional obtenido en ${discovery.region}. Revisa el resumen antes de seleccionar el alcance.`} aside={<Chip kind={discovery.status==='complete'?'ok':'warn'}>{discoveryStates[discovery.status]??discovery.status}</Chip>}/>
     <WizardCounts label="Descubrimiento" items={[{label:'Ámbitos de agente',value:discovery.agents.length},{label:'Knowledge Bases',value:discovery.knowledge_bases.length},{label:'Vínculos detectados',value:discovery.links.length}]}/>
     <div className="nw-note">
      <Glyph name="check" size={18}/>
      <span>Vínculos confirmados y elegibles: <b>{eligible.length}</b> · Pendientes o por revisar: <b>{pendingLinks.length}</b> · Knowledge Bases independientes: <b>{discovery.independent_knowledge_base_ids.length}</b>. En el siguiente paso podrás confirmar o rechazar vínculos y seleccionar bases directamente.</span>
     </div>
     {failedDiscoveryCalls.length>0&&<details className="nw-decisions">
      <summary>Consultas con errores ({failedDiscoveryCalls.length})</summary>
      <ul>{failedDiscoveryCalls.map((query,index)=><li key={index}>{query.service} · {query.operation} · {query.code??'Sin código informado'}</li>)}</ul>
     </details>}
     <Limitations items={discovery.limitations}/>
    </>}

    {step===2&&discovery&&<>
     <Heading n={3} title="Selecciona los casos a evaluar" description="Revisa los vínculos candidatos y define el alcance del diagnóstico." aside={<Chip kind={discovery.status==='complete'?'ok':'warn'}>{discoveryStates[discovery.status]??discovery.status}</Chip>}/>
     <WizardCounts label="Alcance de la selección" items={[{label:'Agentes descubiertos',value:discovery.agents.length},{label:'Knowledge Bases',value:discovery.knowledge_bases.length},{label:'Alcances seleccionados',value:scopeCount}]}/>
     <div className="nw-selection-grid">
      <div>
       <div className="nw-tabs" role="group" aria-label="Categorías de selección">
        {([
         {id:'confirmed',title:'Casos confirmados',n:eligible.length},
         {id:'pending',title:'Requieren revisión',n:pendingLinks.length},
         {id:'bases',title:'Knowledge Bases',n:discovery.knowledge_bases.length},
        ] as const).map(t=><button type="button" key={t.id} aria-pressed={selTab===t.id} className={selTab===t.id?'active':''} onClick={()=>{setSelTab(t.id);setSearchQuery('');setSelPage(0);setReviewId('');setReviewReason('');}}>{t.title}<span>{t.n}</span></button>)}
       </div>
       <div className="nw-list-tools">
        <label className="nw-search"><Glyph name="search" size={17}/><input aria-label="Buscar alcance" placeholder="Buscar por nombre o identificador…" value={searchQuery} onChange={e=>{setSearchQuery(e.target.value);setSelPage(0);}}/></label>
        {selTab==='confirmed'&&visibleLinks.length>0&&<button type="button" className="secondary compact" disabled={locked} onClick={()=>{setLinkIds(old=>[...new Set([...old,...visibleLinks.filter(row=>!directIds.includes(row.knowledge_base_id)).map(row=>row.id)])]);setTopology(undefined);}}>Seleccionar resultados filtrados ({visibleLinks.filter(row=>!directIds.includes(row.knowledge_base_id)).length})</button>}
        {selTab==='bases'&&<small>Incluye bases con o sin agentes asociados.</small>}
       </div>
       <div className="nw-list">
        {selTab==='bases'
         ?visibleBases.slice(currentSelPage*6,currentSelPage*6+6).map(base=>{
          const viaLink=selectedLinkBases.has(base.id);
          const checked=directIds.includes(base.id);
          const independent=discovery.independent_knowledge_base_ids.includes(base.id);
          return <label className={'nw-choice '+(checked?'chosen':'')} key={base.id}>
           <input type="checkbox" checked={checked} disabled={locked||viaLink} onChange={e=>{setDirectIds(old=>e.target.checked?[...old,base.id]:old.filter(id=>id!==base.id));setTopology(undefined);}}/>
           <AwsMark type="knowledge_base" size={32}/>
           <span className="nw-choice-text">
            <b>{base.name??base.id}</b>
            <small>{base.id}{independent?' · KB directa sin agente (C07)':''}{viaLink?' · Ya incluida mediante un vínculo RAG':''}</small>
           </span>
           <Chip kind={viaLink?'ok':'neutral'}>{viaLink?'Incluida':'KB directa'}</Chip>
          </label>;
         })
         :visibleLinks.slice(currentSelPage*6,currentSelPage*6+6).map(row=>{
          const agent=discovery.agents.find(item=>item.id===row.agent_scope_id);
          const base=discovery.knowledge_bases.find(item=>item.id===row.knowledge_base_id);
          const isConfirmedTab=selTab==='confirmed';
          const checked=linkIds.includes(row.id);
          const status=row.user_confirmation.status;
          const queries=(row.evidence_indices??[]).flatMap(index=>{const q=discovery.evidence?.[index];return q?[{index,q}]:[];});
          const agentName=agent?agentLabel(agent):row.agent_scope_id;
          const isAgentCore=(agent?.family??'').toLowerCase().includes('core')||(agent?.family??'').toLowerCase().includes('runtime');
          return <div className={'nw-choice-wrap '+(checked?'chosen':'')} key={row.id}>
           <div className="nw-choice">
            {isConfirmedTab&&<input aria-label={'Seleccionar '+agentName} type="checkbox" disabled={locked||directIds.includes(row.knowledge_base_id)} checked={checked} onChange={e=>{setLinkIds(old=>e.target.checked?[...old,row.id]:old.filter(id=>id!==row.id));setTopology(undefined);}}/>}
            <AwsMark type={isAgentCore?'runtime':'agent'} size={32}/>
            <span className="nw-choice-text">
             <b>{agentName}</b>
             <small>{discoveryProvenanceLabels[row.discovery_status]??row.discovery_status}{directIds.includes(row.knowledge_base_id)?' · KB ya seleccionada directamente':''}</small>
            </span>
            <span className="nw-link-arrow"><Glyph name="arrow" size={16}/></span>
            <span className="nw-choice-base">
             <b>{base?.name??row.knowledge_base_id}</b>
             <small>{confirmationLabels[status]}</small>
            </span>
            <button type="button" className="secondary compact" onClick={()=>{setReviewId(reviewId===row.id?'':row.id);setReviewReason('');}}>{reviewId===row.id?'Cerrar':'Revisar'}</button>
           </div>
           {reviewId===row.id&&<div className="nw-review">
            <p>{row.user_confirmation.reason?`Último motivo: ${row.user_confirmation.reason}`:`Estado: ${confirmationLabels[status]} · ${row.eligibility_for_scan?'Elegible para evaluación':'Sin elegibilidad para evaluación'}`}</p>
            <details>
             <summary>Detalles y evidencia del vínculo</summary>
             <p>{row.id}</p>
             {queries.length>0&&<ul>{queries.map(({index,q})=><li key={index}>{q.service} · {q.operation} · {q.code??(q.ok===true?'Correcta':q.ok===false?'Fallida':'Sin resultado')}</li>)}</ul>}
             <pre>{JSON.stringify({hallazgos:row.findings??[],contradicciones:row.contradictions??[],referencias_de_evidencia:row.evidence_indices??[]},null,2)}</pre>
            </details>
            <label>Motivo de la decisión<input value={reviewReason} maxLength={1024} disabled={locked} placeholder="Registra el fundamento…" onChange={e=>setReviewReason(e.target.value)}/></label>
            <div className="nw-inline-actions">
             <button type="button" className="secondary compact" disabled={locked||!reviewReason.trim()||status==='REJECTED'} onClick={()=>void review({action:'reject',reason:reviewReason.trim(),link_id:row.id}).then(ok=>{if(ok){setReviewId('');setReviewReason('');}})}>Rechazar vínculo</button>
             <button type="button" className="compact" disabled={locked||!reviewReason.trim()||status==='CONFIRMED'||agent?.review_status==='DECLARED_NO_RAG'} onClick={()=>void review({action:'confirm',reason:reviewReason.trim(),link_id:row.id}).then(ok=>{if(ok){setReviewId('');setReviewReason('');}})}>Confirmar vínculo</button>
            </div>
           </div>}
          </div>;
         })}
       </div>
       {!rowCount&&<div className="nw-empty">
        {selTab==='bases'&&!discovery.knowledge_bases.length
         ?(discovery.coverage.inventory?.knowledge_bases?.status==='complete'?'El listado completo no devolvió Knowledge Bases en esta región.':'No se pudo confirmar qué Knowledge Bases hay en esta región.')
         :'No hay elementos en esta categoría.'}
       </div>}
       {rowCount>6&&<div className="nw-pagination">
        <small>{currentSelPage*6+1}–{Math.min((currentSelPage+1)*6,rowCount)} de {rowCount}</small>
        <button type="button" className="secondary compact" disabled={currentSelPage===0} onClick={()=>setSelPage(currentSelPage-1)}>Anterior</button>
        <button type="button" className="secondary compact" disabled={currentSelPage>=selPages-1} onClick={()=>setSelPage(currentSelPage+1)}>Siguiente</button>
       </div>}
       <ScopeReview discovery={discovery} busy={locked} onDecision={review}/>
      </div>
      <aside className="nw-scope">
       <small className="nw-overline">ALCANCE DE EVALUACIÓN</small>
       <strong className="nw-big">{scopeCount}</strong>
       <p>Casos y bases seleccionados</p>
       <div className="nw-scope-line"><span>Vínculos RAG</span><b>{linkIds.length}</b></div>
       <div className="nw-scope-line"><span>Bases directas</span><b>{directIds.length}</b></div>
       <div className="nw-scope-line"><span>KB únicas</span><b>{uniqueSelectedBases.length}</b></div>
       <div className="nw-scope-line"><span>Por revisar</span><b>{pendingLinks.length}</b></div>
       {uniqueSelectedBases.length>0&&<details><summary>Ver bases incluidas</summary>{uniqueSelectedBases.map(b=><p key={b.id}>{b.name??b.id}</p>)}</details>}
       <button type="button" className="secondary compact" disabled={!scopeCount||locked} onClick={()=>{setLinkIds([]);setDirectIds([]);setTopology(undefined);}}>Limpiar selección</button>
       <small>Las bases compartidas se cuentan una sola vez.</small>
      </aside>
     </div>
    </>}

    {step===3&&topology&&<>
     <Heading n={4} title="Revisa la topología detectada" description="Explora las dependencias resueltas por cada alcance antes de configurar el diagnóstico." aside={<Chip kind={partialTopCount>0?'warn':'ok'}>{partialTopCount>0?'Resolución parcial':'Resolución completa'}</Chip>}/>
     <WizardCounts label="Alcance de la topología" items={[{label:'Vínculos RAG',value:topology.link_ids.length},{label:'KB únicas',value:topology.items.length},{label:'Bases con resolución parcial',value:partialTopCount}]}/>
     <div className="nw-topology-grid">
      <aside className="nw-top-list">
       <div className="nw-top-list-header">
        <b>Alcances ({topologyScopes.length})</b>
        <label className="nw-search"><Glyph name="search" size={15}/><input aria-label="Buscar topología" value={topQuery} placeholder="Buscar agente o KB" onChange={e=>{setTopQuery(e.target.value);setTopPage(0);}}/></label>
        <label className="nw-check-inline"><input type="checkbox" checked={onlyPartial} onChange={e=>{setOnlyPartial(e.target.checked);setTopPage(0);}}/> Solo resolución parcial</label>
       </div>
       {filteredTopology.slice(currentTopPage*7,currentTopPage*7+7).map(entry=>{
        const isPartial=entry.item.resolution_status!=='complete';
        return <button type="button" key={entry.id} className={'nw-top-item '+(activeTopology?.id===entry.id?'active':'')} onClick={()=>setTopFocus(entry.id)}>
         <AwsMark type={entry.agent?'agent':'knowledge_base'} size={25}/>
         <span><b>{entry.agent?.name??entry.item.name??entry.item.knowledge_base_id}</b><small>{entry.agent?(entry.item.name??entry.item.knowledge_base_id):'Selección directa'}</small></span>
         <i className={isPartial?'warn':'ok'} title={resolutionStates[entry.item.resolution_status]??entry.item.resolution_status}/>
        </button>;
       })}
       {!filteredTopology.length&&<div className="nw-empty">Sin alcances en el filtro.</div>}
       {topPages>1&&<div className="nw-pagination">
        <small>{currentTopPage+1}/{topPages}</small>
        <button type="button" className="secondary compact" aria-label="Página anterior" disabled={!currentTopPage} onClick={()=>setTopPage(currentTopPage-1)}><Glyph name="previous" size={14}/></button>
        <button type="button" className="secondary compact" aria-label="Página siguiente" disabled={currentTopPage>=topPages-1} onClick={()=>setTopPage(currentTopPage+1)}><Glyph name="next" size={14}/></button>
       </div>}
      </aside>
      <div className="nw-top-detail">
       {activeTopology?<>
        <div className="nw-top-detail-head">
         <div>
          <small className="nw-overline">VISTA DE ARQUITECTURA</small>
          <h3>{activeTopology.agent?.name??activeTopology.item.name??activeTopology.item.knowledge_base_id}</h3>
          <p>{activeTopology.item.name??activeTopology.item.knowledge_base_id} · {connectionForWork?.region}</p>
         </div>
         <Chip kind={activeTopology.item.resolution_status==='complete'?'ok':'warn'}>{resolutionStates[activeTopology.item.resolution_status]??activeTopology.item.resolution_status}</Chip>
        </div>
        <TopologyDiagram item={activeTopology.item} agent={activeTopology.agent}/>
        <div className="nw-note">
         <Glyph name="info" size={16}/>
         <span>{activeTopology.item.resolution_status==='complete'?'Dependencias resueltas desde AWS. Las bases compartidas se evalúan una sola vez.':'Resolución parcial o incompleta; el diagnóstico conservará la evidencia disponible y registrará las limitaciones.'}</span>
        </div>
       </>:<div className="nw-empty">Selecciona un alcance para revisar su topología.</div>}
      </div>
     </div>
     <Limitations items={topology.limitations}/>
    </>}

    {step===4&&topology&&<>
     <Heading n={5} title="Configura el alcance técnico" description="Los 18 indicadores base de los cinco pilares se ejecutan siempre. Opcionalmente activa las recomendaciones con IA."/>
     <WizardCounts label="Configuración técnica" items={[{label:'Mediciones base',value:18},{label:'Pilares',value:5},{label:'KB únicas',value:topology.items.length}]}/>
     <div className="nw-option">
      <span className="nw-count-icon"><Glyph name="spark" size={23}/></span>
      <div>
       <b>Recomendaciones mediante IA</b>
       <p>Opcional. Genera recomendaciones sobre los hallazgos guardados mediante Amazon Bedrock y documentación oficial de AWS (MCP).</p>
      </div>
      <span className="nw-toggle"><Toggle checked={withAi} disabled={locked} onChange={({detail})=>setWithAi(detail.checked)} ariaLabel="Generar recomendaciones IA"/></span>
     </div>
     {withAi&&<div className="nw-option-panel">
      <RecommendationConfiguration onValidity={setExecutionValid} connections={inferenceConnections} options={inference} onOptions={setInference} config={execution} onConfig={setExecution} disabled={locked}/>
     </div>}
     <div className="nw-note">
      <Glyph name="shield" size={18}/>
      <span>El escaneo E6 v1.1 realiza únicamente lecturas de metadatos y configuración en la cuenta de diagnóstico. Las recomendaciones IA se ejecutan por separado después de guardar la fotografía.</span>
     </div>
    </>}

    {step===5&&topology&&<>
     <Heading
      n={6}
      title={!run?'Todo listo para ejecutar':terminal(run)?(run.state==='failed'?'Diagnóstico con errores':'Diagnóstico completado'):'Ejecutando diagnóstico'}
      description={!run?'Revisa el resumen de parámetros antes de iniciar la evaluación en AWS.':'El progreso se actualiza automáticamente a medida que avanzan las etapas.'}
      aside={run?<Chip kind={run.state==='completed'?'ok':run.state==='failed'?'bad':'warn'}>{runLabels[run.state]}</Chip>:undefined}
     />
     <WizardCounts label="Resumen antes de ejecutar" items={[{label:'Alcances seleccionados',value:topology.link_ids.length+topology.knowledge_base_ids.length},{label:'KB únicas',value:topology.items.length},{label:'Mediciones base',value:18}]}/>
     <div className="nw-review-summary">
      <div className="nw-scope-line"><span>Diagnóstico</span><b>{name}</b></div>
      <div className="nw-scope-line"><span>Conexión AWS</span><b>{connectionForWork?.name} · {connectionForWork?.account_id}</b></div>
      <div className="nw-scope-line"><span>Región</span><b>{connectionForWork?.region}</b></div>
      <div className="nw-scope-line"><span>Alcance</span><b>{topology.link_ids.length} vínculos RAG · {topology.knowledge_base_ids.length} KB directas</b></div>
      <div className="nw-scope-line"><span>Recomendaciones IA</span><b>{withAi?'Activadas':'Desactivadas'}</b></div>
     </div>
     {withAi&&<div style={{marginTop:14}}><ExecutionSummary options={inference} config={execution} connections={inferenceConnections}/></div>}

     {!run&&<div className="nw-inline-actions" style={{marginTop:18,justifyContent:'flex-start'}}>
      <button type="button" className="large" disabled={locked||(withAi&&(!executionValid||!inference.inference_connection_id||!inference.model_id))} onClick={start}>Iniciar diagnóstico</button>
     </div>}

     {run&&<div style={{marginTop:18,display:'grid',gap:12}}>
      <div className="panel" role="status" aria-live="polite">
       <div className="panel-heading"><b>{runLabels[run.state]}</b><span className="muted">{stageLabels[run.stage]}</span></div>
      {run.error&&<Alert type="error">{run.error.message}</Alert>}
      {run.recommendation_error&&!['cancelled','limit_reached'].includes(monitor?.status??'')&&!['RecommendationCancelled','RecommendationLimitReached'].includes(run.recommendation_error.code)&&<Alert type="warning">La IA falló: {run.recommendation_error.message}. El diagnóstico guardado sigue disponible.</Alert>}
       {run.scan_id&&<p className="muted" style={{marginTop:6}}>Mediciones E6 guardadas en el historial local.</p>}
      </div>
      {pollError&&<Alert type="warning" action={<Button onClick={()=>{setPollError('');setPollAttempt(n=>n+1);}}>Reintentar seguimiento</Button>}>{pollError}</Alert>}
      {monitor&&<ExecutionMonitor accountId={connectionForWork!.account_id} scanId={run.scan_id!} run={monitor} onCancel={()=>{if(connectionForWork&&run.scan_id)void dataLens.cancelRecommendationRun(connectionForWork.account_id,run.scan_id,monitor.run_id).then(setMonitor).catch(e=>setPollError(errorMessage(e)))}}/>}
      <div className="nw-inline-actions" style={{justifyContent:'flex-start'}}>
       {run.scan_id&&connectionForWork&&(!withAi||(monitor&&terminalRecommendation(monitor.status))||Boolean(run.recommendation_error))&&<button type="button" className="large" disabled={Boolean(busy)} onClick={()=>void perform('Recuperando diagnóstico E6…',signal=>onResult(connectionForWork.account_id,connectionForWork.region,run.scan_id!,signal,withAi&&!terminal(run)?{connectionId:selectedConnection,runId:run.id}:undefined))}>Abrir resumen final <Glyph name="arrow" size={16}/></button>}
       {run.state==='failed'&&!run.scan_id&&(runNeedsConnection
        ?<button type="button" className="secondary" disabled={Boolean(busy)} onClick={onConnections}>Verificar conexión AWS</button>
        :<button type="button" className="secondary" disabled={Boolean(busy)} onClick={start}>Reintentar diagnóstico</button>)}
       {terminal(run)&&<button type="button" className="secondary" disabled={Boolean(busy)} onClick={reset}>Preparar otro diagnóstico</button>}
      </div>
     </div>}
    </>}
   </>}
  </div>
  <div className="nw-footer">
   <Button disabled={step===0||locked} onClick={()=>{setError('');setStep(step-1);}}>Atrás</Button>
   <small>Paso {step+1} de 6 · Modo conectado</small>
   {step===0&&<Button variant="primary" formAction="submit" form="discover-rag" disabled={!canAdvance}>{discovery?'Continuar':'Descubrir recursos'}</Button>}
   {step===1&&<Button variant="primary" disabled={!canAdvance} onClick={()=>{setError('');setStep(2);}}>Continuar</Button>}
   {step===2&&<Button variant="primary" disabled={!canAdvance} onClick={resolve}>{topology?'Continuar':'Resolver topología'}</Button>}
   {step===3&&<Button variant="primary" disabled={!canAdvance} onClick={()=>{setError('');setStep(4);}}>Continuar</Button>}
   {step===4&&<Button variant="primary" disabled={!canAdvance} onClick={()=>{setError('');setStep(5);}}>Continuar</Button>}
   {step===5&&!run&&<Button variant="primary" disabled={locked||(withAi&&(!executionValid||!inference.inference_connection_id||!inference.model_id))} onClick={start}>Iniciar diagnóstico</Button>}
   {step===5&&run&&<span/>}
  </div>
 </section>;
}

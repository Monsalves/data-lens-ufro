import React,{useEffect,useMemo,useRef,useState} from 'react';
import Alert from '@cloudscape-design/components/alert';
import Button from '@cloudscape-design/components/button';
import Container from '@cloudscape-design/components/container';
import FormField from '@cloudscape-design/components/form-field';
import Header from '@cloudscape-design/components/header';
import Input from '@cloudscape-design/components/input';
import Select from '@cloudscape-design/components/select';
import SpaceBetween from '@cloudscape-design/components/space-between';
import Spinner from '@cloudscape-design/components/spinner';
import StatusIndicator from '@cloudscape-design/components/status-indicator';
import Toggle from '@cloudscape-design/components/toggle';
import {AssetIcon} from './AssetNode.tsx';
import {Glyph,ChoiceSelect} from './ui.tsx';
import type {Account} from './model.ts';
import {WizardHeader,WizardSteps,WizardCounts} from './RecommendationWizardParts.tsx';

type Review='confirmed'|'pending'|'rejected';
type Base={id:string;name:string;kind:'vector_bucket'|'aoss_collection'|'knowledge_base';sources:string[];partial:boolean};
type Case={id:string;name:string;family:string;baseId:string;evidence:'native'|'iam'|'unresolved'|'manual'};
const topics=['Documental','Soporte','Comercial','Finanzas','Recursos humanos','Operaciones','Compras','Legal','Productos','Proyectos','Clientes','Inventario','Analítica','Capacitación','Calidad','Marketing','Incidentes','Contratos','Logística','Servicios'];
const bases:Base[]=Array.from({length:15},(_,i)=>({id:'kb-'+(i+1),name:'KB · '+topics[i],kind:i%5===4?'knowledge_base':i%3===1?'aoss_collection':'vector_bucket',sources:i%4===0?['Documentos principales','Material complementario']:['Documentos '+topics[i].toLowerCase()],partial:i===7||i===13}));
const seedCases:Case[]=topics.map((topic,i)=>{const core=i%3===0;const evidence=core?(i%2===0?'iam':'unresolved'):'native';return {id:'case-'+(i+1),name:'Asistente '+topic.toLowerCase(),family:core?'AgentCore':'Bedrock Agents',baseId:evidence==='unresolved'?'':bases[i%12].id,evidence}});
const initialReviews=()=>Object.fromEntries(seedCases.map(c=>[c.id,c.evidence==='native'?'confirmed':'pending'])) as Record<string,Review>;
const sourceLabel=(c:Case)=>({native:'Asociación nativa',iam:'Evidencia IAM',unresolved:'Sin relación resuelta',manual:'Asociación manual'}[c.evidence]);
const baseFor=(id:string)=>bases.find(b=>b.id===id)!;
const pad=(n:number)=>String(n).padStart(2,'0');
function AwsMark({type,size=36}:{type:string;size?:number}){return <svg width={size} height={size} viewBox={'0 0 '+size+' '+size} aria-hidden="true"><AssetIcon type={type} size={size}/></svg>}
function Chip({kind,children}:{kind:'ok'|'warn'|'neutral'|'bad';children:React.ReactNode}){return <span className={'nw-chip '+kind}>{children}</span>}
function Loading({title,description,region}:{title:string;description:string;region:string}){return <section className="nw-loading" role="status" aria-live="polite"><Spinner size="large"/><small className="nw-overline">AWS · {region}</small><h2>{title}</h2><p>{description}</p><small>Simulación visual · no se están consultando servicios AWS</small></section>}
function Heading({n,title,description,aside}:{n:number;title:string;description:string;aside?:React.ReactNode}){return <header className="nw-heading"><div><small className="nw-overline">ETAPA {pad(n)} / 06</small><h2>{title}</h2><p>{description}</p></div>{aside}</header>}
function Node({type,title,sub}:{type:string;title:string;sub:string}){return <div className="nw-node"><AwsMark type={type} size={37}/><div><b title={title}>{title}</b><small>{sub}</small></div></div>}
function TopologyDiagram({base,agent}:{base:Base;agent?:Case}){
 return <div className="nw-diagram"><div className="nw-diagram-top">{agent?<><Node type={agent.family==='AgentCore'?'runtime':'agent'} title={agent.name} sub={agent.family+' · '+sourceLabel(agent)}/><div className="nw-connector"/></>:<div className="nw-direct-label">Knowledge Base seleccionada directamente</div>}<Node type="knowledge_base" title={base.name} sub="Amazon Bedrock"/></div><div className="nw-branch-line"/><div className="nw-diagram-branches"><div><small className="nw-overline">ORÍGENES DE DATOS</small>{base.sources.map(s=><Node key={s} type="s3_bucket" title={s} sub="Amazon S3"/>)}</div><div><small className="nw-overline">ALMACENAMIENTO VECTORIAL</small>{base.partial?<div className="nw-unresolved"><Glyph name="info"/> No se pudo resolver el índice</div>:<Node type={base.kind} title={base.kind==='knowledge_base'?'Almacenamiento administrado':base.kind==='aoss_collection'?'Colección de búsqueda':'Índice vectorial'} sub={base.kind==='aoss_collection'?'OpenSearch Serverless':base.kind==='vector_bucket'?'Amazon S3 Vectors':'Managed KB'}/>}</div></div></div>
}
export function VisualConnectionForm({initialRegion='us-east-1',onCancel,onSaved}:{initialRegion?:string;onCancel:()=>void;onSaved:(account:Account)=>void}){
 const [alias,setAlias]=useState(''),[method,setMethod]=useState<'profile'|'temporary'>('profile'),[profile,setProfile]=useState('default'),[region,setRegion]=useState(initialRegion);
 const methods=[{value:'profile',label:'Perfil AWS local'},{value:'temporary',label:'Credenciales temporales'}];
 const regions=Array.from(new Set([initialRegion,'us-east-1','us-west-2','eu-west-1','sa-east-1']));
 return <section className="nw-root nw-registration">
  <form onSubmit={event=>{event.preventDefault();onSaved({id:'visual-'+crypto.randomUUID(),name:alias.trim()||'Conexión de demostración',region,state:'unverified'});}}>
   <Container header={<Header variant="h2" description="La conexión se guarda en memoria durante esta sesión.">Registrar conexión AWS</Header>}>
    <SpaceBetween size="l">
     <Alert type="info">Laboratorio visual. No introduzcas credenciales reales. Aquí no se realizan llamadas AWS.</Alert>
     <FormField label="Nombre o alias"><Input value={alias} placeholder="Ej. Cuenta de desarrollo" onChange={({detail})=>setAlias(detail.value.slice(0,128))}/></FormField>
     <FormField label="Método de conexión"><Select selectedOption={methods.find(option=>option.value===method)??methods[0]} options={methods} onChange={({detail})=>setMethod(detail.selectedOption.value==='temporary'?'temporary':'profile')}/></FormField>
     {method==='profile'?<FormField label="Perfil AWS local (ficticio)"><Select selectedOption={{value:profile,label:profile}} options={[{value:'default',label:'default'},{value:'desarrollo',label:'desarrollo'}]} onChange={({detail})=>setProfile(detail.selectedOption.value??'default')}/></FormField>:<SpaceBetween size="s"><Alert type="warning">Las credenciales temporales están disponibles solo en la aplicación local.</Alert>{['Access Key ID','Secret Access Key','Session Token'].map(label=><FormField key={label} label={label}><Input disabled value="" placeholder="Disponible en la aplicación local" type="password"/></FormField>)}</SpaceBetween>}
     <FormField label="Región AWS"><Select selectedOption={{value:region,label:region}} options={regions.map(value=>({value,label:value}))} onChange={({detail})=>setRegion(detail.selectedOption.value??initialRegion)}/></FormField>
     <Alert type="info">En local, usa credenciales temporales del rol DataLensReadOnlyRole. STS verifica la identidad, no garantiza los permisos efectivos.</Alert>
     <SpaceBetween direction="horizontal" size="xs"><Button formAction="none" variant="link" onClick={onCancel}>Cancelar</Button><Button formAction="submit" variant="primary">Registrar conexión simulada</Button></SpaceBetween>
    </SpaceBetween>
   </Container>
  </form>
 </section>
}
type SimEvent={seq:number;sec:number;kind:'stage'|'llm_call'|'mcp_query';category:string;label:string;detail:string;url?:string;rounds:number;queries:number;inTok:number;outTok:number;cost:string};
const SIM_AI_EVENTS:SimEvent[]=[
 {seq:1,sec:1,kind:'stage',category:'Preparación de evidencia',label:'Preparación del contexto E6 saneado',detail:'18 mediciones · alcance seleccionado sin credenciales',rounds:0,queries:0,inTok:0,outTok:0,cost:'0.0000 USD'},
 {seq:2,sec:2,kind:'llm_call',category:'Investigación y recomendaciones',label:'Ronda Bedrock #1 iniciada',detail:'Planificación de investigación documental',rounds:1,queries:0,inTok:6420,outTok:410,cost:'0.0254 USD'},
 {seq:3,sec:3,kind:'mcp_query',category:'Investigación y recomendaciones',label:'Búsqueda en AWS Documentation MCP',detail:'SEG-02 · S3 bucket policy aws:SecureTransport',url:'https://docs.aws.amazon.com/AmazonS3/latest/userguide/security-best-practices.html',rounds:1,queries:2,inTok:6420,outTok:410,cost:'0.0254 USD'},
 {seq:4,sec:4,kind:'mcp_query',category:'Investigación y recomendaciones',label:'Lectura de guía oficial AWS',detail:'RES-01-M01 · Bedrock Knowledge Bases tagging',url:'https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base.html',rounds:1,queries:4,inTok:6420,outTok:410,cost:'0.0254 USD'},
 {seq:5,sec:6,kind:'llm_call',category:'Investigación y recomendaciones',label:'Ronda Bedrock #2 completada',detail:'Cruce de evidencia con pasajes oficiales',rounds:2,queries:4,inTok:12890,outTok:1280,cost:'0.0579 USD'},
 {seq:6,sec:7,kind:'mcp_query',category:'Investigación y recomendaciones',label:'Verificación de política de cifrado KMS',detail:'SEG-01-06 · S3 server-side encryption with KMS',rounds:2,queries:5,inTok:12890,outTok:1280,cost:'0.0579 USD'},
 {seq:7,sec:8,kind:'llm_call',category:'Investigación y recomendaciones',label:'Ronda Bedrock #3 completada · Síntesis final',detail:'6 recomendaciones priorizadas con referencias verificadas',rounds:3,queries:5,inTok:18420,outTok:2315,cost:'0.0912 USD'},
];
const fmtSec=(s:number)=>String(Math.floor(s/60)).padStart(2,'0')+':'+String(Math.floor(s%60)).padStart(2,'0');

function VisualAiConsole({stepIndex,status,inferenceLabel,onCancel}:{stepIndex:number;status:'running'|'completed'|'cancelled';inferenceLabel:string;onCancel:()=>void}){
 const [show,setShow]=useState(true),[confirm,setConfirm]=useState(false);
 const active=status==='running';
 const visible=SIM_AI_EVENTS.slice(0,Math.max(1,Math.min(stepIndex,SIM_AI_EVENTS.length)));
 const current=visible[visible.length-1];
 const counters:[string,string][]=[
  ['Tiempo',fmtSec(current.sec)],
  ['Rondas Bedrock',String(current.rounds)],
  ['Consultas MCP',String(current.queries)],
  ['Tokens entrada',`${current.inTok}${active?' · parcial':''}`],
  ['Tokens salida',`${current.outTok}${active?' · parcial':''}`],
  ['Costo estimado',current.cost],
 ];
 const limits={max_rounds:12,max_queries:20,max_output_tokens:16384,cache_enabled:true,mcp_servers:['aws-documentation'],mode:'visual-simulation'};
 return <section className="execution-monitor" aria-label="Seguimiento de ejecución">
  <header className="execution-monitor-header">
   <div>
    <StatusIndicator type={active?'in-progress':status==='cancelled'?'stopped':'success'}>
     {active?'En ejecución':status==='cancelled'?'Cancelada':'Completada'}
    </StatusIndicator>
    <h3>Seguimiento de recomendaciones</h3>
    <p className="muted">{inferenceLabel} · Motor autónomo (simulación visual)</p>
   </div>
   <div className="execution-monitor-actions">
    {active&&<Button variant="normal" onClick={()=>setConfirm(true)}>Cancelar ejecución</Button>}
   </div>
  </header>
  {confirm&&active&&<Alert type="warning" header="¿Detener esta generación?">
   <SpaceBetween size="s">
    <span>El diagnóstico y las recomendaciones anteriores se conservan. Una llamada ya enviada puede seguir consumiendo tiempo y dinero.</span>
    <SpaceBetween direction="horizontal" size="xs">
     <Button onClick={()=>setConfirm(false)}>Continuar</Button>
     <Button variant="primary" onClick={()=>{setConfirm(false);onCancel()}}>Confirmar cancelación</Button>
    </SpaceBetween>
   </SpaceBetween>
  </Alert>}
  <div className="execution-counters">{counters.map(([k,v])=><div key={k}><small>{k}</small><b>{v}</b></div>)}</div>
  <details>
   <summary>Límites efectivos</summary>
   <pre>{JSON.stringify(limits,null,2)}</pre>
  </details>
  <div className="execution-event-heading">
   <div><b>Actividad de la ejecución</b><small>Eventos técnicos simulados</small></div>
   <button type="button" className="link" onClick={()=>setShow(s=>!s)} aria-expanded={show}>{show?'Ocultar actividad':'Mostrar actividad'}</button>
  </div>
  {show&&<>
   <p className="muted">Actividad reciente · Desde secuencia 0 · última secuencia disponible {current.seq}</p>
   <ol className="execution-events">{[...visible].reverse().map(ev=><li key={ev.seq}>
    <time>+{fmtSec(ev.sec)}</time>
    <span className={'execution-event-dot '+ev.kind}/>
    <div>
     <span className="execution-event-category">{ev.category}</span>
     <b>{ev.label}</b>
     <p>{ev.detail}</p>
     {ev.url&&<a href={ev.url} target="_blank" rel="noreferrer">{ev.url}</a>}
    </div>
   </li>)}</ol>
  </>}
  <div className="execution-monitor-footer"><small>Simulación visual sin llamadas a AWS ni Bedrock. En modo conectado, el costo es estimado.</small></div>
 </section>;
}

export function VisualWizard({accounts,account,onAccount,onRegister,onOpenResults,onExit,inferenceLabel}:{accounts:Account[];inferenceLabel:string;account:string;onAccount:(v:string)=>void;onRegister:(account:Account)=>void;onOpenResults:(ai:boolean)=>void;onExit:()=>void}){
 const [step,setStep]=useState(0),[name,setName]=useState('Evaluación RAG'),[region,setRegion]=useState(accounts.find(a=>a.id===account)?.region??'us-east-1');
 const [reviews,setReviews]=useState(initialReviews),[selected,setSelected]=useState<string[]>([]),[direct,setDirect]=useState<string[]>([]);
 const [manualLinks,setManualLinks]=useState<Record<string,string>>({}),[manualBase,setManualBase]=useState('');
 const cases:Case[]=seedCases.map(c=>manualLinks[c.id]?{...c,baseId:manualLinks[c.id],evidence:'manual'}:c);
 const [reasons,setReasons]=useState<Record<string,string>>({}),[reviewId,setReviewId]=useState(''),[reason,setReason]=useState('');
 const [tab,setTab]=useState<'confirmed'|'pending'|'bases'>('confirmed'),[q,setQ]=useState(''),[page,setPage]=useState(0);
 const [busy,setBusy]=useState<'discover'|'resolve'|'run'|'ai'|null>(null),[discovered,setDiscovered]=useState(false),[resolved,setResolved]=useState(false),[done,setDone]=useState(false);
 const [aiTick,setAiTick]=useState(0),[aiStatus,setAiStatus]=useState<'running'|'completed'|'cancelled'>('running');
 const [focus,setFocus]=useState(''),[topQuery,setTopQuery]=useState(''),[topPage,setTopPage]=useState(0),[onlyPartial,setOnlyPartial]=useState(false);
 const [ai,setAi]=useState(false);
 const [newConnection,setNewConnection]=useState(false);
 const surfaceRef=useRef<HTMLDivElement>(null);
 useEffect(()=>{surfaceRef.current?.scrollTo({top:0})},[step,busy]);
 const selectedCases=cases.filter(c=>selected.includes(c.id)&&reviews[c.id]==='confirmed');
 const linkedBases=new Set(selectedCases.map(c=>c.baseId));
 const selectedBases=bases.filter(b=>linkedBases.has(b.id)||direct.includes(b.id));
 const scopeCount=selectedCases.length+direct.length;
 const confirmed=cases.filter(c=>reviews[c.id]==='confirmed'),pending=cases.filter(c=>reviews[c.id]==='pending');
 const topology=useMemo(()=>[...selectedCases.map(c=>({id:c.id,agent:c,base:baseFor(c.baseId)})),...direct.map(id=>({id:'direct-'+id,agent:undefined,base:baseFor(id)}))],[selected,reviews,direct]);
 const filteredTopology=topology.filter(t=>(!onlyPartial||t.base.partial)&&((t.agent?.name??'')+' '+t.base.name).toLowerCase().includes(topQuery.toLowerCase()));
 const activeTopology=filteredTopology.find(t=>t.id===focus)??filteredTopology[0];
 const search=q.trim().toLowerCase();
 const visibleCases=(tab==='confirmed'?confirmed:pending).filter(c=>(c.name+' '+c.family+' '+(bases.find(b=>b.id===c.baseId)?.name??'')).toLowerCase().includes(search));
 const visibleBases=bases.filter(b=>b.name.toLowerCase().includes(search));
 const rowCount=tab==='bases'?visibleBases.length:visibleCases.length;
 const pages=Math.max(1,Math.ceil(rowCount/6)),currentPage=Math.min(page,pages-1);
 const tPages=Math.max(1,Math.ceil(filteredTopology.length/7)),currentTopPage=Math.min(topPage,tPages-1);
 useEffect(()=>{
  if(!busy||busy==='ai')return;
  const timer=window.setTimeout(()=>{
   if(busy==='discover'){setDiscovered(true);setStep(1);setBusy(null)}
   else if(busy==='resolve'){setResolved(true);setFocus('');setStep(3);setBusy(null)}
   else if(ai){setAiTick(1);setAiStatus('running');setBusy('ai')}
   else{setDone(true);setBusy(null)}
  },busy==='run'?1800:1650);
  return()=>window.clearTimeout(timer);
 },[busy,ai]);
 useEffect(()=>{
  if(busy!=='ai')return;
  if(aiTick>=SIM_AI_EVENTS.length){
   const endTimer=window.setTimeout(()=>{setAiStatus('completed');setDone(true);setBusy(null)},900);
   return()=>window.clearTimeout(endTimer);
  }
  const timer=window.setTimeout(()=>setAiTick(t=>t+1),1100);
  return()=>window.clearTimeout(timer);
 },[busy,aiTick]);
 function cancelAiSimulation(){setAiStatus('cancelled');setDone(true);setBusy(null)}
 function resetScope(){setDiscovered(false);setResolved(false);setDone(false);setAiTick(0);setAiStatus('running');setReviews(initialReviews());setManualLinks({});setManualBase('');setSelected([]);setDirect([]);setReasons({});setReviewId('');setReason('');setTab('confirmed');setQ('');setPage(0);setFocus('');setTopQuery('');setTopPage(0);setOnlyPartial(false);setAi(false)}
 function toggleCase(c:Case){if(direct.includes(c.baseId)||reviews[c.id]!=='confirmed')return;setSelected(s=>s.includes(c.id)?s.filter(id=>id!==c.id):[...s,c.id]);setResolved(false)}
 function toggleBase(b:Base){if(linkedBases.has(b.id))return;setDirect(s=>s.includes(b.id)?s.filter(id=>id!==b.id):[...s,b.id]);setResolved(false)}
 function decide(id:string,status:Review){if(!reason.trim())return;const c=cases.find(x=>x.id===id);if(status==='confirmed'&&c?.evidence==='unresolved'){if(!bases.some(b=>b.id===manualBase))return;setManualLinks(old=>({...old,[id]:manualBase}));}setManualBase('');setReviews(r=>({...r,[id]:status}));setReasons(r=>({...r,[id]:reason.trim()}));setSelected(s=>s.filter(x=>x!==id));setReviewId('');setReason('');setResolved(false)}
 function next(){if(step===0){if(discovered)setStep(1);else{setStep(1);setBusy('discover')}}else if(step===1)setStep(2);else if(step===2){if(resolved)setStep(3);else{setStep(3);setBusy('resolve')}}else if(step===3)setStep(4);else if(step===4)setStep(5);else if(!done)setBusy('run')}
 const canNext=!busy&&(step===0?Boolean(account&&name.trim()&&!newConnection):step===2?scopeCount>0:step===3?resolved:step===5?!done:true);
 const footerText=step===0?'Descubrir recursos':step===2?'Resolver topología':step===5?'Iniciar diagnóstico':'Continuar';
 const accountName=accounts.find(a=>a.id===account)?.name??'Cuenta de laboratorio';
 return <section className="nw-root nw-immersive">
 <WizardHeader title="Nuevo diagnóstico" contextTitle={accountName} contextSubtitle={`${region} · Laboratorio visual`} disabled={!!busy&&busy!=='ai'} onExit={()=>{if(done||step===0||window.confirm("¿Salir del asistente? Se descartará la configuración de esta simulación."))onExit()}}/>
 <WizardSteps step={step} onStep={busy||done?undefined:setStep}/>
 <div className="nw-surface" ref={surfaceRef}>
 {busy==='ai'?<><Heading n={6} title="Generando recomendaciones con IA" description="El diagnóstico técnico terminó; el agente autónomo consulta documentación oficial AWS (simulación)." aside={<Chip kind="neutral">En curso</Chip>}/><VisualAiConsole stepIndex={aiTick} status="running" inferenceLabel={inferenceLabel} onCancel={cancelAiSimulation}/></>:
 busy?<Loading title={busy==='discover'?'Descubriendo recursos AWS':busy==='resolve'?'Resolviendo la topología':'Ejecutando diagnóstico'} description={busy==='discover'?'Identificando agentes, Knowledge Bases y vínculos candidatos.':busy==='resolve'?'Identificando los orígenes y el almacenamiento del alcance seleccionado.':'Evaluando las mediciones técnicas del alcance seleccionado.'} region={region}/>:
 step===0?<><Heading n={1} title="Configura tu diagnóstico" description="Selecciona una conexión y la región que deseas explorar."/><div className="nw-config-grid"><div className="nw-form"><label>Nombre del diagnóstico<input maxLength={128} value={name} onChange={e=>setName(e.target.value)}/></label><div className="nw-connection-choice"><label>Cuenta AWS<ChoiceSelect label="Cuenta AWS de demostración" value={account} options={accounts.map(a=>({value:a.id,label:a.name}))} onChange={v=>{onAccount(v);setRegion(accounts.find(a=>a.id===v)?.region??region);resetScope()}}/></label><button type="button" className="secondary compact nw-new-connection" aria-expanded={newConnection} onClick={()=>setNewConnection(v=>!v)}>{newConnection?'Cancelar':'+ Nueva conexión'}</button></div><label>Región<ChoiceSelect label="Región AWS" value={region} options={['us-east-1','us-west-2','eu-west-1','sa-east-1'].map(v=>({value:v,label:v}))} onChange={v=>{setRegion(v);resetScope()}}/></label>{newConnection&&<VisualConnectionForm initialRegion={region} onCancel={()=>setNewConnection(false)} onSaved={row=>{onRegister(row);setRegion(row.region??region);resetScope();setNewConnection(false)}}/>}</div><aside className="nw-account"><AwsMark type="knowledge_base" size={46}/><h3>{accountName}</h3><p>{region} · Datos ficticios</p><Chip kind="neutral">Conexión de demostración</Chip><hr/><div className="nw-mini-row"><Glyph name="shield" size={20}/><span><b>Rol de diagnóstico de solo lectura</b><small>DataLensReadOnlyRole · No se requieren credenciales para esta vista.</small></span></div><div className="nw-mini-row"><Glyph name="layers" size={20}/><span><b>Escenario de escala</b><small>20 agentes y 15 Knowledge Bases, algunas compartidas.</small></span></div></aside></div></>:
 step===1?<><Heading n={2} title="Descubrimiento completado" description="El inventario de ejemplo está disponible."/><WizardCounts label="Descubrimiento" items={[{label:'Agentes',value:cases.length},{label:'Knowledge Bases',value:bases.length},{label:'Vínculos candidatos IAM',value:cases.filter(c=>c.evidence==='iam').length}]}/><div className="nw-note"><Glyph name="check"/> Asociaciones nativas de Classic: {cases.filter(c=>c.evidence==='native').length} · Candidatos IAM: {cases.filter(c=>c.evidence==='iam').length} · Sin vínculo resuelto: {cases.filter(c=>c.evidence==='unresolved').length}. No se inspeccionan variables de entorno. Las KB también se pueden seleccionar directamente.</div></>:
 step===2?<><Heading n={3} title="Selecciona los casos a evaluar" description="Revisa los vínculos candidatos y define el alcance del diagnóstico." aside={<Chip kind="ok">Descubrimiento completado</Chip>}/><WizardCounts label="Alcance de la selección" items={[{label:'Agentes descubiertos',value:cases.length},{label:'Knowledge Bases',value:bases.length},{label:'Alcances seleccionados',value:scopeCount}]}/><div className="nw-selection-grid"><div><div className="nw-tabs" role="group" aria-label="Categorías de selección">{([{id:'confirmed',title:'Casos confirmados',n:confirmed.length},{id:'pending',title:'Requieren revisión',n:pending.length},{id:'bases',title:'Knowledge Bases',n:bases.length}] as const).map(t=><button key={t.id} aria-pressed={tab===t.id} className={tab===t.id?'active':''} onClick={()=>{setTab(t.id);setQ('');setPage(0);setReviewId('');setReason('')}}>{t.title}<span>{t.n}</span></button>)}</div><div className="nw-list-tools"><label className="nw-search"><Glyph name="search" size={17}/><input aria-label="Buscar alcance" placeholder="Buscar por nombre…" value={q} onChange={e=>{setQ(e.target.value);setPage(0)}}/></label>{tab==='confirmed'&&visibleCases.length>0&&<button type="button" className="secondary compact" disabled={!visibleCases.some(c=>!direct.includes(c.baseId))} onClick={()=>{setSelected(s=>[...new Set([...s,...visibleCases.filter(c=>!direct.includes(c.baseId)).map(c=>c.id)])]);setResolved(false)}}>Seleccionar resultados filtrados ({visibleCases.filter(c=>!direct.includes(c.baseId)).length})</button>}{tab==='bases'&&<small>Incluye bases con o sin agentes asociados.</small>}</div><div className="nw-list">{tab==='bases'?visibleBases.slice(currentPage*6,currentPage*6+6).map(b=><label className={'nw-choice '+(direct.includes(b.id)?'chosen':'')} key={b.id}><input type="checkbox" checked={direct.includes(b.id)} disabled={linkedBases.has(b.id)} onChange={()=>toggleBase(b)}/><AwsMark type="knowledge_base" size={32}/><span className="nw-choice-text"><b>{b.name}</b><small>{linkedBases.has(b.id)?'Ya incluida mediante un vínculo seleccionado':cases.some(c=>c.baseId===b.id)?'Base con asociaciones':'Base independiente'}</small></span><Chip kind="neutral">KB directa</Chip></label>):visibleCases.slice(currentPage*6,currentPage*6+6).map(c=><div className={'nw-choice-wrap '+(selected.includes(c.id)?'chosen':'')} key={c.id}><div className="nw-choice">{tab==='confirmed'?<input aria-label={'Seleccionar '+c.name} type="checkbox" disabled={direct.includes(c.baseId)} checked={selected.includes(c.id)} onChange={()=>toggleCase(c)}/>:null}<AwsMark type={c.family==='AgentCore'?'runtime':'agent'} size={32}/><span className="nw-choice-text"><b>{c.name}</b><small>{c.family} · {sourceLabel(c)}{direct.includes(c.baseId)?' · KB ya seleccionada directamente':''}</small></span><span className="nw-link-arrow"><Glyph name="arrow" size={16}/></span><span className="nw-choice-base"><b>{c.baseId?baseFor(c.baseId).name:'Sin KB asociada'}</b><small>{c.baseId?'Knowledge Base':'Requiere asociación manual'}</small></span>{tab==='pending'?<button className="secondary compact" onClick={()=>{setReviewId(reviewId===c.id?'':c.id);setReason('');setManualBase('')}}>Revisar</button>:<Chip kind="ok">{c.evidence==='native'?'Nativa':c.evidence==='manual'?'Manual':'IAM confirmada'}</Chip>}</div>{reviewId===c.id&&tab==='pending'&&<div className="nw-review"><p>{c.evidence==='unresolved'?'No existe evidencia suficiente para inferir una KB. Selecciona la relación conocida sin consultar configuración sensible.':'Candidato de demostración basado en permisos IAM sobre ARN específicos; no acredita uso efectivo.'}</p>{c.evidence==='unresolved'&&<label>Knowledge Base<ChoiceSelect label="Knowledge Base para asociación manual" value={manualBase} options={[{value:'',label:'Seleccionar base'},...bases.map(b=>({value:b.id,label:b.name}))]} onChange={setManualBase}/></label>}<label>Motivo de la decisión<input value={reason} onChange={e=>setReason(e.target.value)} placeholder="Registra el fundamento…" maxLength={1024}/></label><div className="nw-inline-actions"><button className="secondary compact" disabled={!reason.trim()} onClick={()=>decide(c.id,'rejected')}>Rechazar</button><button className="compact" disabled={!reason.trim()||(c.evidence==='unresolved'&&!manualBase)} onClick={()=>decide(c.id,'confirmed')}>Confirmar vínculo</button></div></div>}</div>)}</div>{!rowCount&&<div className="nw-empty">No hay resultados en esta categoría.</div>}<div className="nw-pagination"><small>{rowCount?currentPage*6+1:0}–{Math.min((currentPage+1)*6,rowCount)} de {rowCount}</small><button className="secondary compact" disabled={currentPage===0} onClick={()=>setPage(currentPage-1)}>Anterior</button><button className="secondary compact" disabled={currentPage>=pages-1} onClick={()=>setPage(currentPage+1)}>Siguiente</button></div>{Object.keys(reasons).length>0&&<details className="nw-decisions"><summary>Decisiones de revisión ({Object.keys(reasons).length})</summary>{Object.entries(reasons).map(([id,r])=><p key={id}>{cases.find(c=>c.id===id)?.name} · {reviews[id]==='confirmed'?'Confirmado':'Rechazado'} · {r}</p>)}</details>}</div><aside className="nw-scope"><small className="nw-overline">ALCANCE DE EVALUACIÓN</small><strong className="nw-big">{scopeCount}</strong><p>Casos y bases seleccionados</p><div className="nw-scope-line"><span>Vínculos RAG</span><b>{selectedCases.length}</b></div><div className="nw-scope-line"><span>Bases directas</span><b>{direct.length}</b></div><div className="nw-scope-line"><span>KB únicas</span><b>{selectedBases.length}</b></div><div className="nw-scope-line"><span>Por revisar</span><b>{pending.length}</b></div>{selectedBases.length>0&&<details><summary>Ver bases incluidas</summary>{selectedBases.map(b=><p key={b.id}>{b.name}</p>)}</details>}<button className="secondary compact" disabled={!scopeCount} onClick={()=>{setSelected([]);setDirect([]);setResolved(false)}}>Limpiar selección</button><small>Las bases compartidas se cuentan una sola vez.</small></aside></div></>:
 step===3?<><Heading n={4} title="Revisa la topología detectada" description="Explora las dependencias por caso. No necesitas visualizar todos los agentes a la vez." aside={<Chip kind={selectedBases.some(b=>b.partial)?'warn':'ok'}>{selectedBases.some(b=>b.partial)?'Resolución parcial':'Resolución completa'}</Chip>}/><WizardCounts label="Alcance de la topología" items={[{label:'Casos RAG',value:selectedCases.length},{label:'KB únicas',value:selectedBases.length},{label:'Bases con resolución parcial',value:selectedBases.filter(b=>b.partial).length}]}/><div className="nw-topology-grid"><aside className="nw-top-list"><div className="nw-top-list-header"><b>Alcances ({topology.length})</b><label className="nw-search"><Glyph name="search" size={15}/><input aria-label="Buscar topología" value={topQuery} placeholder="Buscar agente o KB" onChange={e=>{setTopQuery(e.target.value);setTopPage(0)}}/></label><label className="nw-check-inline"><input type="checkbox" checked={onlyPartial} onChange={e=>{setOnlyPartial(e.target.checked);setTopPage(0)}}/> Solo resolución parcial</label></div>{filteredTopology.slice(currentTopPage*7,currentTopPage*7+7).map(t=><button key={t.id} className={'nw-top-item '+(activeTopology?.id===t.id?'active':'')} onClick={()=>setFocus(t.id)}><AwsMark type={t.agent?'agent':'knowledge_base'} size={25}/><span><b>{t.agent?.name??t.base.name}</b><small>{t.agent?t.base.name:'Selección directa'}</small></span><i className={t.base.partial?'warn':'ok'} title={t.base.partial?'Parcial':'Completa'}/></button>)}{!filteredTopology.length&&<div className="nw-empty">Sin alcances en el filtro.</div>}<div className="nw-pagination"><small>{currentTopPage+1}/{tPages}</small><button className="secondary compact" aria-label="Página anterior" disabled={!currentTopPage} onClick={()=>setTopPage(currentTopPage-1)}><Glyph name="previous" size={14}/></button><button className="secondary compact" aria-label="Página siguiente" disabled={currentTopPage>=tPages-1} onClick={()=>setTopPage(currentTopPage+1)}><Glyph name="next" size={14}/></button></div></aside><div className="nw-top-detail">{activeTopology?<><div className="nw-top-detail-head"><div><small className="nw-overline">VISTA DE ARQUITECTURA</small><h3>{activeTopology.agent?.name??activeTopology.base.name}</h3><p>{activeTopology.base.name} · {region}</p></div><Chip kind={activeTopology.base.partial?'warn':'ok'}>{activeTopology.base.partial?'Parcial':'Completa'}</Chip></div><TopologyDiagram base={activeTopology.base} agent={activeTopology.agent}/><div className="nw-note"><Glyph name="info"/>{activeTopology.base.partial?'Origen identificado; almacenamiento vectorial pendiente de resolver.':'Dependencias del caso ficticio identificadas. Las bases compartidas se muestran en cada caso sin duplicar su conteo.'}</div></>:<div className="nw-empty">Selecciona un alcance para revisar su topología.</div>}</div></div></>:
 step===4?<><Heading n={5} title="Configura el alcance técnico" description="Los 18 indicadores se mantienen. El rol delimita las lecturas."/><WizardCounts label="Configuración técnica" items={[{label:'Mediciones base',value:18},{label:'Pilares',value:5},{label:'KB únicas',value:selectedBases.length}]}/><div className="nw-option"><span className="nw-count-icon"><Glyph name="spark" size={23}/></span><div><b>Recomendaciones mediante IA</b><p>Opcional. Genera recomendaciones después de guardar el diagnóstico, mediante una identidad Bedrock independiente y documentación oficial de AWS (MCP).</p></div><span className="nw-toggle"><Toggle checked={ai} onChange={({detail})=>setAi(detail.checked)} ariaLabel="Generar recomendaciones IA"/></span></div>{ai&&<div className="nw-option"><span className="nw-count-icon"><Glyph name="spark" size={23}/></span><div><b>Configuración de inferencia</b><p>{inferenceLabel} · AWS Knowledge MCP</p></div></div>}<div className="nw-note"><Glyph name="shield"/> El rol excluye descarga de documentos, muestreos S3 por objeto, variables de entorno, lectura de logs, Security Hub y consultas masivas de identidades. No se realizan llamadas AWS en este laboratorio.</div></>:
 <><Heading n={6} title={done?(ai&&aiStatus==='cancelled'?'Generación IA cancelada':'Simulación completada'):'Todo listo para ejecutar'} description={done?'El recorrido de demostración terminó; puedes abrir el caso integral de ejemplo.':'Revisa los parámetros antes de iniciar el diagnóstico.'} aside={done?<Chip kind={ai&&aiStatus==='cancelled'?'warn':'ok'}>{ai&&aiStatus==='cancelled'?'Cancelada':'Completada'}</Chip>:undefined}/>{done&&ai?<VisualAiConsole stepIndex={aiTick} status={aiStatus} inferenceLabel={inferenceLabel} onCancel={cancelAiSimulation}/>:<><WizardCounts label="Resumen antes de ejecutar" items={[{label:'Casos seleccionados',value:scopeCount},{label:'KB únicas',value:selectedBases.length},{label:'Mediciones base',value:18}]}/><div className="nw-review-summary">{[['Diagnóstico',name],['Cuenta',accountName],['Región',region],['Rol requerido','DataLensReadOnlyRole'],['Recomendaciones IA',ai?'Activadas (visual)':'Desactivadas'],['Motor de recomendaciones',ai?'Motor autónomo':'No corresponde']].map(([k,v])=><div className="nw-scope-line" key={k}><span>{k}</span><b>{v}</b></div>)}</div></>}<div className="nw-note"><Glyph name="info"/>{done?'Se abrirá un escenario integral predefinido, no un reporte real de los recursos seleccionados.':'Laboratorio visual: la ejecución simula la espera y no genera un diagnóstico real.'}</div>{done&&<div className="nw-inline-actions nw-done-actions"><button className="secondary" onClick={()=>{resetScope();setStep(0)}}>Preparar otro diagnóstico</button><button onClick={()=>onOpenResults(ai&&aiStatus!=='cancelled')}>Abrir resumen de ejemplo <Glyph name="arrow"/></button></div>}</>}
 </div><div className="nw-footer">{!done&&<button className="secondary" disabled={step===0||!!busy} onClick={()=>setStep(s=>s-1)}><Glyph name="back" size={16}/> Atrás</button>}<small>Paso {step+1} de 6 · Laboratorio visual</small>{!done&&!busy&&<button disabled={!canNext} onClick={next}>{footerText}<Glyph name="arrow" size={16}/></button>}</div>
 </section>
}

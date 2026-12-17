import {orientationLabel} from './orientation.ts';
import {useEffect,useState} from 'react';
import Alert from '@cloudscape-design/components/alert';
import Button from '@cloudscape-design/components/button';
import Input from '@cloudscape-design/components/input';
import StatusIndicator from '@cloudscape-design/components/status-indicator';
import SpaceBetween from '@cloudscape-design/components/space-between';
import {dataLens,errorMessage,saveBlob,terminalRecommendation,type RecommendationRun} from './services.ts';
import {RecommendationTrace,verificationStatus} from './RecommendationTrace.tsx';
export {DEFAULT_EXECUTION} from './recommendationSettings.ts';
export type {ExecutionConfig,ExecutionLimits} from './recommendationSettings.ts';

const timeText=(s:number)=>String(Math.floor(s/60)).padStart(2,'0')+':'+String(Math.floor(s%60)).padStart(2,'0');
const evidenceStageLabels:Record<string,string>={evidence_preparation:'Preparación de evidencia',evidence_research:'Investigación documental',evidence_focused_research:'Investigación focalizada',evidence_document_selection:'Selección documental',evidence_synthesis:'Síntesis',evidence_validation:'Validación determinista',evidence_mechanical_repair:'Corrección mecánica',evidence_verification:'Verificación semántica',evidence_semantic_repair:'Corrección semántica',evidence_reverification:'Reverificación',evidence_coverage:'Cobertura y coherencia'};

function LocalExportStatus({run,accountId,scanId}:{run:RecommendationRun;accountId:string;scanId:string}){
 const [resolved,setResolved]=useState<RecommendationRun['local_export']>();
 const initial=run.local_export;
 useEffect(()=>{
  if(initial?.status!=='pending')return;
  const controller=new AbortController();
  let timer:ReturnType<typeof setTimeout>;
  const poll=async()=>{
   try{
    const next=await dataLens.getRecommendationRun(accountId,scanId,run.run_id,0,controller.signal,1,true);
    if(controller.signal.aborted)return;
    if(next.local_export?.status==='pending')timer=setTimeout(()=>void poll(),1000);
    else setResolved(next.local_export??null);
   }catch{
    if(!controller.signal.aborted)setResolved(null);
   }
  };
  timer=setTimeout(()=>void poll(),1000);
  return()=>{controller.abort();clearTimeout(timer)};
 },[accountId,scanId,run.run_id,initial?.status]);
 const result=initial?.status==='pending'&&resolved!==undefined?resolved:initial;
 if(!result)return null;
 const labels={pending:'Guardando evidencias…',completed:'Evidencias guardadas',partial:'Exportación parcial de evidencias',failed:'Falló la exportación de evidencias'};
 return <small className="muted" role="status" style={{overflowWrap:'anywhere'}}>
  {labels[result.status]}{result.path&&<> · <code>{result.path}</code></>}
 </small>;
}

export function TechnicalHistoryDownload({run,accountId,scanId}:{run:RecommendationRun;accountId:string;scanId:string}){
 const [busy,setBusy]=useState<'history'|'payload'|null>(null);
 const [error,setError]=useState('');
 const [failedKind,setFailedKind]=useState<'history'|'payload'|null>(null);
 useEffect(()=>{setError('');setFailedKind(null);},[run.run_id]);
 if(!terminalRecommendation(run.status))return null;
 const download=async(kind:'history'|'payload')=>{
  if(busy)return;
  setBusy(kind);setError('');
  try {
   const blob=kind==='history'
    ? await dataLens.downloadRecommendationHistory(accountId,scanId,run.run_id)
    : await dataLens.downloadRecommendationPayload(accountId,scanId,run.run_id);
   saveBlob(blob,kind==='history'?`historial-tecnico-${run.run_id}.html`:`entrada-saneada-${run.run_id}.json`);
  } catch(e){setFailedKind(kind);setError(errorMessage(e));}
  finally{setBusy(null);}
 };
 return <><button type="button" className="technical-history-download app-action secondary" disabled={Boolean(busy)} onClick={()=>void download('history')}>
  {busy==='history'?'Descargando historial técnico…':'Descargar historial técnico'}
 </button>
 {run.result?.context_breakdown?.preparation?.sha256&&<button type="button" className="technical-history-download app-action secondary" disabled={Boolean(busy)} onClick={()=>void download('payload')}>
  {busy==='payload'?'Descargando entrada saneada…':'Descargar entrada saneada (JSON)'}
 </button>}
 {error&&<span role="alert" className="muted">No se pudo descargar el archivo. {error} <button type="button" className="link" disabled={Boolean(busy)} onClick={()=>{if(failedKind)void download(failedKind)}}>Reintentar</button></span>}
 <LocalExportStatus key={run.run_id} run={run} accountId={accountId} scanId={scanId}/></>;
}

export function ExecutionMonitor({run,onCancel,accountId,scanId}:{run:RecommendationRun;onCancel:()=>void;accountId:string;scanId:string}){
 const [recent,setRecent]=useState(true),[retryPage,setRetryPage]=useState(0);const [after,setAfter]=useState(0),[input,setInput]=useState('0'),[page,setPage]=useState<RecommendationRun>(),[pageError,setPageError]=useState('');
 useEffect(()=>{setAfter(0);setInput('0');setPage(undefined);setRecent(true)},[run.run_id]);
 useEffect(()=>{
  const controller=new AbortController();
  let timer:ReturnType<typeof setTimeout>;
  const load=async()=>{
   try{
    const next=await dataLens.getRecommendationRun(accountId,scanId,run.run_id,after,controller.signal,100,recent);
    if(controller.signal.aborted)return;
    setPage(next);setPageError('');
    if(!terminalRecommendation(next.status))timer=setTimeout(()=>void load(),1500);
   }catch(error){
    if(controller.signal.aborted)return;
    setPageError(errorMessage(error));
   }
  };
  void load();
  return()=>{controller.abort();clearTimeout(timer)};
 },[accountId,scanId,run.run_id,run.status,after,recent,retryPage]);
 const [show,setShow]=useState(true),[confirm,setConfirm]=useState(false);const active=!terminalRecommendation(run.status);const limits=run.effective_limits??{};
 const display=(value:unknown)=>value===null||value===undefined?'No informado':String(value);
 const tokenDisplay=(value:number|null|undefined)=>value==null?'No informado':display(value)+(run.usage_status==='partial'?' · parcial':'');
 const counters=[['Tiempo',run.elapsed_seconds==null?'No informado':timeText(run.elapsed_seconds)],['Rondas Bedrock',display(run.rounds)],['Consultas MCP',display(run.queries)],['Tokens entrada',tokenDisplay(run.input_tokens)],['Tokens salida',tokenDisplay(run.output_tokens)],['Costo estimado',run.estimated_cost_usd==null?'No calculado':`${run.estimated_cost_usd} USD`]];
 const statuses:Record<string,string>={queued:'En cola',running:'En ejecución',in_progress:'En ejecución',canceling:'Cancelando',cancelling:'Cancelando',cancelled:'Cancelada',canceled:'Cancelada',completed:'Completada',partial:'Parcial',completed_empty:'Completada sin recomendaciones',no_findings:'Sin hallazgos',failed:'Fallida',limited:'Límite alcanzado',limit_reached:'Límite alcanzado'};
 const pageAfter=recent?Math.max(0,(page?.last_sequence??0)-100):after;
 const goToPage=(sequence:number)=>{
  setRecent(false);setAfter(sequence);setInput(String(sequence));
 };
 return <section className="execution-monitor" aria-label="Seguimiento de ejecución">
  <header className="execution-monitor-header">
   <div>
    <StatusIndicator type={active?'in-progress':run.status==='failed'?'error':run.status==='partial'?'warning':'success'}>{statuses[run.status]??run.status}</StatusIndicator>
    <h3>Seguimiento de recomendaciones</h3>
    <p className="muted">{run.model_id??'Modelo no informado'} · {orientationLabel(run)}</p>
    {run.orientation==='evidence_first'&&<p className="muted">Investigador · {run.investigator_model_id??run.model_id??'No informado'} · Sintetizador · {run.synthesizer_model_id??'Predeterminado del servicio'}</p>}
    {run.verifier_model_id&&<p className="muted">Verificador técnico · {run.verifier_model_id}</p>}
    {run.result?.verification_trace&&<p className="muted">{verificationStatus(run.result.verification_trace.status)}</p>}
   </div>
   <div className="execution-monitor-actions">
    {active&&!['canceling','cancelling'].includes(run.status)&&
    <Button variant="normal" onClick={()=>setConfirm(true)}>Cancelar ejecución</Button>}
    {!active&&<TechnicalHistoryDownload run={run} accountId={accountId} scanId={scanId}/>}
   </div>
  </header>
  {confirm&&active&&<Alert type="warning" header="¿Detener esta generación?">
   <SpaceBetween size="s"><span>El diagnóstico y las recomendaciones anteriores se conservan. Una llamada ya enviada puede seguir consumiendo tiempo y dinero.</span>
    <SpaceBetween direction="horizontal" size="xs"><Button onClick={()=>setConfirm(false)}>Continuar</Button><Button variant="primary" onClick={()=>{setConfirm(false);onCancel()}}>Confirmar cancelación</Button></SpaceBetween>
   </SpaceBetween>
  </Alert>}
  {run.result?.inference_config?.skills&&<p>Skills activadas · {run.result.inference_config.skills.activated.join(', ')||'Ninguna'}</p>}
  <RecommendationTrace result={run.result}/>
  {run.error&&<Alert type="error" header="La ejecución terminó con un error">{run.error.message}</Alert>}
  <div className="execution-counters">{counters.map(([name,value])=><div key={name}><small>{name}</small><b>{value}</b></div>)}</div>
  <details>
   <summary>Límites efectivos</summary>
   {Object.keys(limits).length?<pre>{JSON.stringify(limits,null,2)}</pre>:<p>Límites históricos sin detalle.</p>}
  </details>
  <div className="execution-event-heading">
   <div><b>Actividad de la ejecución</b><small>Eventos técnicos</small></div>
   <button type="button" className="link" onClick={()=>setShow(!show)} aria-expanded={show}>{show?'Ocultar actividad':'Mostrar actividad'}</button>
  </div>
  {show&&<>
   <div className="execution-event-heading execution-event-pagination">
    <label>Eventos después de la secuencia <Input type="number" inputMode="numeric" value={input} onChange={({detail})=>setInput(detail.value)}/></label>
    <Button onClick={()=>{const cursor=Number(input);if(Number.isSafeInteger(cursor)&&cursor>=0)goToPage(cursor)}}>Consultar página</Button>
    <Button disabled={!page?.has_more} onClick={()=>goToPage(page?.next_after??after)}>Página siguiente</Button>
    <Button onClick={()=>goToPage(0)}>Primera página</Button>
    <Button variant={recent?'primary':'normal'} onClick={()=>{setRecent(true);setInput(String(Math.max(0,(page?.last_sequence??0)-100)))}}>Actividad reciente</Button>
   </div>
   {pageError&&<Alert type="warning" action={<Button variant="link" onClick={()=>setRetryPage(n=>n+1)}>Reintentar</Button>}>No se pudo consultar la actividad. {pageError}</Alert>}
   <p className="muted">{recent?'Actividad reciente · ':''}Desde secuencia {pageAfter} · última secuencia disponible {page?.last_sequence??'No informada'}</p>
   <ol className="execution-events">{[...(page?.events??[])].reverse().map(event=><li key={event.sequence}>
    <time>+{timeText(event.elapsed_seconds??0)}</time>
    <span className={'execution-event-dot '+event.kind}/>
    <div>
     <span className="execution-event-category">{event.stage&&evidenceStageLabels[event.stage]?evidenceStageLabels[event.stage]:event.agent_role?event.agent_role==='verifier'?'Verificador técnico':'Investigación y recomendaciones':event.kind==='skill_activated'||event.kind==='skill_rejected'?'Agent Skills · local':event.kind}</span><b>{event.label}</b>
     {(event.measurement_id||event.topic||event.title)&&<p>{[event.measurement_id,event.topic,event.title].filter(Boolean).join(' · ')}</p>}
     {event.url&&/^https:\/\//.test(event.url)&&<a href={event.url} target="_blank" rel="noreferrer">{event.url}</a>}
    </div>
   </li>)}</ol>
  </>}
  <div className="execution-monitor-footer"><small>El costo es estimado. Las llamadas a Bedrock ya enviadas pueden seguir generando costos durante y después de la cancelación.</small></div>
 </section>
}

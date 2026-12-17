import {DEFAULT_RECOMMENDATION,recommendationRequest} from './recommendationSettings.ts';
import {orientationLabel} from './orientation.ts';
import {WizardHeader,RecommendationConfiguration,ExecutionSummary} from './RecommendationWizardParts.tsx';
import {useEffect,useRef,useState} from 'react';
import {ChoiceSelect,Glyph} from './ui.tsx';
import {dataLens,terminalRecommendation,errorMessage,recommendationErrorMessage,type InferenceConnection,type RecommendationOptions,type RecommendationResult,type RecommendationRun} from './services.ts';
import {DEFAULT_EXECUTION,ExecutionMonitor,TechnicalHistoryDownload,type ExecutionConfig} from './InferenceExecution.tsx';
import Alert from '@cloudscape-design/components/alert';
import Button from '@cloudscape-design/components/button';
interface RecommendationScan {key:string;accountId:string;id:string}
export interface RecommendationRequestState {result?:RecommendationResult;runs?:RecommendationResult[];reading?:boolean;generating?:boolean;readError?:string;generationError?:string;selectedRunId?:string;polling?:boolean;latest?:RecommendationResult;wizardError?:string;monitor?:RecommendationRun;selectedMonitor?:RecommendationRun}
export function useScanRecommendations(scan?:RecommendationScan,watch?:{connectionId:string;runId:string}){
 const [states,setStates]=useState<Record<string,RecommendationRequestState>>({}),[attempt,setAttempt]=useState(0);const {key,accountId,id}=scan??{};const busy=useRef(false), activeRuns=useRef<Record<string,string>>({}),selectionRequest=useRef(0);
 const update=(k:string,change:Partial<RecommendationRequestState>)=>setStates(old=>({...old,[k]:{...old[k],...change}}));
 useEffect(()=>{if(!key||!accountId||!id)return;const c=new AbortController();let timer:ReturnType<typeof setTimeout>|undefined;let activeId:string|undefined=activeRuns.current[key];let first=true;
 const load=async()=>{try{
  let [runs,latest,diagnostic,active]=await Promise.all([dataLens.listRecommendationRuns(accountId,id,c.signal),dataLens.getRecommendations(accountId,id,c.signal),watch?.runId?dataLens.getRun(watch.connectionId,watch.runId,c.signal):Promise.resolve(undefined),dataLens.getActiveRecommendationRun(accountId,id,c.signal)]);
  if(c.signal.aborted)return;
  const diagnosticActive=Boolean(diagnostic&&!['completed','partial','failed'].includes(diagnostic.state));
  const candidate=active?.run_id??activeRuns.current[key]??runs[0]?.run_id??diagnostic?.recommendation_run_id;
  if(candidate&&candidate!==activeId){activeId=candidate}
  let monitor:RecommendationRun|undefined;
  if(activeId){monitor=await dataLens.getRecommendationRun(accountId,id,activeId,0,c.signal,1,true);}
  if(c.signal.aborted)return;
  if(monitor&&terminalRecommendation(monitor.status)){
   if(monitor.result){runs=[monitor.result,...runs.filter(r=>r.run_id!==monitor!.run_id)];latest=monitor.result}
   else {runs=await dataLens.listRecommendationRuns(accountId,id,c.signal);latest=await dataLens.getRecommendations(accountId,id,c.signal);if(c.signal.aborted)return}
  }
  const progress=diagnosticActive||Boolean(monitor&&!terminalRecommendation(monitor.status));if(monitor&&terminalRecommendation(monitor.status))delete activeRuns.current[key];
  setStates(old=>{const current=old[key],selected=current?.selectedRunId&&runs.find(r=>r.run_id===current.selectedRunId);return {...old,[key]:{...current,runs,latest: runs[0]??latest,result:selected||runs[0]||latest,monitor:monitor??current?.monitor,reading:false,polling:progress,readError:undefined,wizardError:diagnostic?.recommendation_error&&!['RecommendationCancelled','RecommendationLimitReached'].includes(diagnostic.recommendation_error.code)&&!['cancelled','limit_reached'].includes(monitor?.status??'')?diagnostic.recommendation_error.message:undefined}}});
  if(progress)timer=setTimeout(()=>void load(),1500);
 }catch(e){if(!c.signal.aborted)update(key,{reading:false,polling:false,readError:'No se pudo actualizar el resultado. '+errorMessage(e)})}finally{first=false}};
 if(first)update(key,{reading:true,readError:undefined});void load();return()=>{c.abort();if(timer)clearTimeout(timer)};
 },[key,accountId,id,attempt,watch?.connectionId,watch?.runId]);
 const generate=async(options:RecommendationOptions)=>{if(!key||!accountId||!id||busy.current)return;busy.current=true;update(key,{generating:true,generationError:undefined,selectedRunId:undefined,monitor:undefined});try{const monitor=await dataLens.generateRecommendations(accountId,id,options);activeRuns.current[key]=monitor.run_id;update(key,{monitor,polling:true,generationError:undefined});setAttempt(v=>v+1)}catch(e){update(key,{generationError:recommendationErrorMessage(e)})}finally{busy.current=false;update(key,{generating:false})}};
 const cancel=async()=>{if(!key||!accountId||!id)return;const monitor=states[key]?.monitor;if(!monitor)return;try{activeRuns.current[key]=monitor.run_id;const next=await dataLens.cancelRecommendationRun(accountId,id,monitor.run_id);update(key,{monitor:{...next,events:monitor.events},polling:!terminalRecommendation(next.status)});setAttempt(v=>v+1)}catch(e){update(key,{readError:'No se pudo solicitar la cancelación. '+errorMessage(e)})}};
 const select=(runId:string)=>{if(!key||!accountId||!id)return;const request=++selectionRequest.current;setStates(old=>{const current=old[key];const result=runId?current?.runs?.find(r=>r.run_id===runId):current?.latest;return result?{...old,[key]:{...current,result,selectedRunId:runId||undefined,selectedMonitor:undefined}}:old});if(runId)void dataLens.getRecommendationRun(accountId,id,runId).then(monitor=>{if(request===selectionRequest.current)update(key,{selectedMonitor:monitor})}).catch(e=>{if(request===selectionRequest.current)update(key,{readError:'No se pudo cargar el seguimiento seleccionado. '+errorMessage(e)})})};
 return {states,generate,cancel,select,refresh:()=>setAttempt(v=>v+1)};
}
const statusLabel:Record<string,string>={not_generated:'Sin generar',in_progress:'En curso',running:'En curso',completed:'Completada',partial:'Parcial',completed_empty:'Completada sin recomendaciones',no_findings:'Sin hallazgos',failed:'Fallida',cancelled:'Cancelada',limited:'Límite alcanzado',limit_reached:'Límite alcanzado'};
function RecommendationRunSelector({state,onSelect}:{state?:RecommendationRequestState;onSelect:(id:string)=>void}){
  const options=[{value:'',label:'Último resultado'},...(state?.runs??[]).flatMap(run=>run.run_id?[{
    value:run.run_id,
    label:(run.generated_at?new Date(run.generated_at).toLocaleString('es-CL'):'Ejecución')+' · '+orientationLabel(run)+' · '+(statusLabel[run.status]??run.status),
  }]:[])];
  return <ChoiceSelect label="Resultado de recomendaciones" value={state?.selectedRunId??''} options={options} onChange={onSelect}/>;
}
export type RecommendationWorkspaceView = 'configure' | 'track';

type SavedDiagnosis = {
  name: string;
  accountId: string;
  regions: string[];
  startedAt: string;
  id: string;
};

function displayedMonitor(state?: RecommendationRequestState) {
  return state?.selectedRunId ? state.selectedMonitor : state?.monitor;
}

export function RecommendationGenerator({state,onRefresh,onSelect,onOpen,snapshot,showHistoryDetails=false}:{
  state?: RecommendationRequestState;
  onRefresh: () => void;
  onSelect: (id: string) => void;
  onOpen: (view: RecommendationWorkspaceView) => void;
  snapshot: SavedDiagnosis;
  showHistoryDetails?: boolean;
}) {
  const result=state?.result;
  const monitor=displayedMonitor(state);
  const inProgress=monitor&&!terminalRecommendation(monitor.status);
  return <section className="panel rec-control-panel" aria-label="Ejecuciones de recomendaciones">
    <div className="rec-control-toolbar">
      <div className="rec-control-result">
        {!!state?.runs?.length?<><span className="control-label">Resultado</span><RecommendationRunSelector state={state} onSelect={onSelect}/></>
          :<span className="muted">{state?.reading?'Consultando resultados…':'Sin recomendaciones guardadas'}</span>}
        {result&&(showHistoryDetails||result.status!=='completed')&&
          <span className="status">{statusLabel[result.status]??result.status}</span>}
      </div>
      <div className="rec-control-actions">
        {inProgress&&<Button id="track-recommendations" variant="normal" onClick={()=>onOpen('track')}>Ver seguimiento</Button>}
        <Button id="configure-recommendations" variant="primary" disabled={state?.reading||state?.generating||state?.polling}
          onClick={()=>onOpen('configure')}>{result?.run_id?'Generar nueva ejecución':'Generar recomendaciones'}</Button>
      </div>
    </div>
    {showHistoryDetails&&monitor&&!inProgress&&<details className="rec-history-actions">
      <summary className="app-action secondary">Seguimiento y descargas <Glyph name="chevron" size={14}/></summary>
      <div className="rec-control-actions">
        <Button id="track-recommendations" variant="normal" onClick={()=>onOpen('track')}>Ver seguimiento</Button>
        <TechnicalHistoryDownload run={monitor} accountId={snapshot.accountId} scanId={snapshot.id}/>
      </div>
    </details>}
    {state?.readError&&<Alert type="error" action={<Button variant="link" onClick={onRefresh}>Reintentar</Button>}>{state.readError}</Alert>}
    {state?.wizardError&&<Alert type="error">{state.wizardError}</Alert>}
  </section>;
}

const stages = ['Configurar','Confirmar','Seguimiento'] as const;

export function RecommendationWorkspace({view,snapshot,state,connections,returnLabel,onGenerate,onCancel,onRefresh,onClose,onSummary}:{
  view: RecommendationWorkspaceView;
  snapshot: SavedDiagnosis;
  state?: RecommendationRequestState;
  connections: InferenceConnection[];
  returnLabel: string;
  onGenerate: (options: RecommendationOptions) => Promise<void>;
  onCancel: () => Promise<void>;
  onRefresh: () => void;
  onClose: () => void;
  onSummary: () => void;
}) {
  const [step,setStep]=useState(view==='track'?2:0);
  const [valid,setValid]=useState(true);
  const [options,setOptions]=useState<RecommendationOptions>(DEFAULT_RECOMMENDATION);
  const [config,setConfig]=useState<ExecutionConfig>(DEFAULT_EXECUTION);
  const previousRun=useRef<string>();
  const heading=useRef<HTMLHeadingElement>(null);
  const connectionReady=connections.some(connection=>connection.id===options.inference_connection_id&&
    connection.state==='verified'&&(!connection.expires_at||Date.parse(connection.expires_at)>Date.now()));
  const canContinue=valid&&connectionReady&&Boolean(options.model_id.trim())&&!state?.generating&&!state?.polling;
  const current=displayedMonitor(state);
  const monitor=view==='configure'&&current?.run_id===previousRun.current?undefined:current;

  useEffect(()=>{
    window.scrollTo(0,0);
    heading.current?.focus({preventScroll:true});
  },[step]);

  function start(){
    if(!canContinue)return;
    previousRun.current=current?.run_id;
    setStep(2);
    void onGenerate(recommendationRequest(options,config));
  }

  return <section className="nw-root app-workflow" aria-labelledby="recommendation-workspace-title">
    <WizardHeader title={view==='track'?'Seguimiento':'Nueva ejecución'} onExit={onClose} exitLabel={returnLabel}/>
    {view==='configure'&&<ol className="workflow-progress" aria-label="Etapas de la ejecución">
      {stages.map((label,index)=><li key={label} aria-current={index===step?'step':undefined} className={index<step?'done':''}>
        <span aria-hidden="true">{index+1}</span>{label}
      </li>)}
    </ol>}
    <div className="nw-surface">
      <header className="nw-heading"><div>
        <h2 id="recommendation-workspace-title" ref={heading} tabIndex={-1}>{step===0?'Configura la ejecución':step===1?'Confirma la generación':'Seguimiento de la ejecución'}</h2>
        <p>{step===0?'Elige la conexión y el modelo para el diagnóstico guardado.':step===1?'Revisa la configuración antes de iniciar Bedrock.':'Consulta el estado, los tiempos y el consumo de la ejecución.'}</p>
      </div></header>
      <div className="run-snapshot">
        <div><span>Diagnóstico</span><b>{snapshot.name}</b></div>
        <div><span>Cuenta y región</span><b>{snapshot.accountId} · {snapshot.regions.join(', ')||'No informada'}</b></div>
        <div><span>Fecha</span><b>{snapshot.startedAt?new Date(snapshot.startedAt).toLocaleString('es-CL'):'No informada'}</b></div>
      </div>
      {step===0&&<div className="run-stage">
        {!connections.some(connection=>connection.state==='verified'&&(!connection.expires_at||Date.parse(connection.expires_at)>Date.now()))&&
          <p className="inference-note">Para iniciar una ejecución, registra una conexión de inferencia en Conexiones.</p>}
        <RecommendationConfiguration onValidity={setValid} connections={connections} options={options} onOptions={setOptions} config={config} onConfig={setConfig}/>
      </div>}
      {step===1&&<div className="run-stage"><ExecutionSummary options={options} config={config} connections={connections}/></div>}
      {step===2&&<div className="run-stage">
        {monitor&&<ExecutionMonitor accountId={snapshot.accountId} scanId={snapshot.id} run={monitor}
          onCancel={()=>void onCancel()}/>}
        {!monitor&&!state?.generationError&&!state?.readError&&<p role="status" className="muted">{view==='track'?'Consultando seguimiento…':'Iniciando generación…'}</p>}
        {view==='configure'&&state?.generationError&&<Alert type="error">{state.generationError}</Alert>}
        {state?.readError&&<Alert type="error" action={<Button variant="link" onClick={onRefresh}>Reintentar</Button>}>{state.readError}</Alert>}
      </div>}
    </div>
    <footer className="nw-footer">
      {step===1||(step===2&&view==='configure'&&state?.generationError&&!monitor)
        ?<Button variant="normal" onClick={()=>setStep(step-1)}>Atrás</Button>
        :<Button variant="normal" onClick={onClose}>Volver</Button>}
      {step===0&&<Button variant="primary" disabled={!canContinue} onClick={()=>setStep(1)}>Revisar configuración</Button>}
      {step===1&&<Button variant="primary" disabled={!canContinue} onClick={start}>Iniciar generación</Button>}
      {step===2&&monitor&&terminalRecommendation(monitor.status)&&
        <Button variant="primary" onClick={onSummary}>Abrir resumen final</Button>}
    </footer>
  </section>;
}

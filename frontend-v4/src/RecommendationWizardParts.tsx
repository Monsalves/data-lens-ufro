import {Glyph} from './ui.tsx';
import {InferencePicker,useInferenceCatalog} from './InferenceConnections.tsx';
import {useEffect,useMemo,useState} from 'react';
import {activeRecommendationModelIds,combinedLimitCeilings,DEFAULT_DOCUMENTATION,DEFAULT_REVIEWER,DOCUMENT_LABEL,EFFORT_LABEL,LIMIT_KEYS,limitWithinCeilings,managedLimitSummary,normalizeProductionOptions,verifiedInferenceConnections,type ExecutionConfig,type ExecutionLimits} from './recommendationSettings.ts';
import {dataLens,type InferenceConnection,type ModelCapabilities,type ReasoningEffort,type RecommendationOptions} from './services.ts';
import {isProductionDeployment} from './runtimeConfig.ts';
import KeyValuePairs from '@cloudscape-design/components/key-value-pairs';
import Steps from '@cloudscape-design/components/steps';
import type {StepsProps} from '@cloudscape-design/components/steps';
import Button from '@cloudscape-design/components/button';
import Checkbox from '@cloudscape-design/components/checkbox';
import ExpandableSection from '@cloudscape-design/components/expandable-section';
import FormField from '@cloudscape-design/components/form-field';
import Input from '@cloudscape-design/components/input';
import Select from '@cloudscape-design/components/select';
import {morrisOpazoLogo} from './assets/morrisOpazoLogo.ts';

export function WizardSteps({step,onStep}:{step:number;onStep?:(step:number)=>void}){
 const titles=['Conexión','Descubrimiento','Selección','Topología','Configuración','Ejecución'];
 const steps:StepsProps.Step[]=titles.map((title,i)=>{
  const current=i===step;
  const status:StepsProps.Status=i<step?'success':current?'in-progress':'pending';
  const label=current
   ?<span className="nw-step-label" aria-current="step">{title}</span>
   :onStep&&i<step
    ?<button type="button" className="nw-step-link" aria-label={`Volver a la etapa ${i+1} de ${titles.length}: ${title}`} onClick={()=>onStep(i)}>{title}</button>
    :<span className="nw-step-label">{title}</span>;
  return {
   status,
   statusIconAriaLabel:i<step?'Completada':current?'En curso':'Pendiente',
   header:label,
  };
 });
 return <div className="nw-steps">
  <Steps className="nw-steps-native" orientation="horizontal" ariaLabel="Etapas del diagnóstico" steps={steps}/>
 </div>;
}

export function WizardCounts({label,items}:{label:string;items:{label:string;value:number|string}[]}){
 return <KeyValuePairs className="nw-count-grid" ariaLabel={label} columns={Math.min(3,items.length)} minColumnWidth={110}
  items={items.map(item=>({label:item.label,value:<strong className="nw-count-value">{item.value}</strong>}))}/>;
}

const advancedFields = [
 ['max_rounds','Máximo de rondas',1,'rondas',Number.MAX_SAFE_INTEGER],
 ['max_queries','Máximo de consultas documentales',1,'consultas',Number.MAX_SAFE_INTEGER],
 ['max_seconds','Tiempo máximo de ejecución',1,'segundos'],
 ['read_timeout_seconds','Tiempo de espera por llamada Bedrock',1,'segundos'],
 ['max_total_tokens','Máximo de tokens totales',1,'tokens',Number.MAX_SAFE_INTEGER],
 ['max_output_tokens','Máximo de tokens de salida por llamada',1,'tokens',2**31-1],
] as const;

interface CapabilityEntry {id:string;data?:ModelCapabilities;settled:boolean}

function useCapabilitiesForModels(modelIds:string[],revision:number){
 const key=modelIds.filter(id=>id&&!/\s/.test(id)).join('\u0000');
 const [entries,setEntries]=useState<Record<string,CapabilityEntry>>({});
 useEffect(()=>{
  const ids=key?key.split('\u0000'):[];
  if(!ids.length)return;
  const controllers:AbortController[]=[];
  for(const id of ids){
   const controller=new AbortController();
   controllers.push(controller);
   dataLens.modelCapabilities(id,controller.signal).then(
    data=>{if(!controller.signal.aborted)setEntries(old=>({...old,[id]:{id,data,settled:true}}));},
    ()=>{if(!controller.signal.aborted)setEntries(old=>({...old,[id]:{id,settled:true}}));});
  }
  return()=>{for(const controller of controllers)controller.abort();};
 },[key,revision]);
 return entries;
}

function ReasoningPicker({label,capabilities,value,onChange,disabled}:{
 label:string;capabilities?:ModelCapabilities;value?:ReasoningEffort;onChange:(v:ReasoningEffort)=>void;disabled:boolean;
}){
 const reasoning=capabilities?.reasoning;
 if(!reasoning?.levels.length)return null;
 const selected=value??reasoning.default??'';
 return <FormField label={label}><Select disabled={disabled} selectedOption={{label:EFFORT_LABEL[selected as ReasoningEffort]??selected,value:selected}}
  options={reasoning.levels.map(level=>({label:EFFORT_LABEL[level],value:level}))}
  onChange={({detail})=>onChange(detail.selectedOption.value as ReasoningEffort)}/></FormField>;
}

function NumberLimit({label,unit,value,step,max,disabled,onChange,constraintText,integer=false,managed=false}:{
 label:string;unit:string;value:number|null;step:number;max?:number;disabled:boolean;onChange:(value:number|null)=>void;constraintText?:string;integer?:boolean;managed?:boolean;
}){
 return <FormField label={label} description={unit} constraintText={constraintText}><Input type="number" inputMode="numeric" nativeInputAttributes={{min:step,max,step}}
  disabled={disabled} value={value==null?'':String(value)} placeholder={managed?'Tope administrado':'Sin límite'} onChange={({detail})=>{
   if(detail.value==='')onChange(null);
   else {
    const value=Number(detail.value);
    if(Number.isFinite(value)&&value>0&&(!integer||Number.isSafeInteger(value)))onChange(value);
   }
  }}/></FormField>;
}

function ProviderLimits({label,capabilities}:{label:string;capabilities?:ModelCapabilities}){
 const provider=capabilities?.provider;
 if(!provider)return null;
 return <div><b>{label}</b><small>
  Contexto: {provider.max_context_tokens?.toLocaleString('es-CL')??'sin tope publicado'} ·
  Salida: {provider.max_output_tokens?.toLocaleString('es-CL')??'sin tope publicado'} ·
  Espera por llamada: {provider.inference_timeout_seconds==null?'sin tope publicado':provider.inference_timeout_seconds+' s'}
 </small>{provider.source_url&&<a href={provider.source_url} target="_blank" rel="noreferrer">Fuente de AWS</a>}</div>;
}

function ManagedLimits({label,capabilities}:{label:string;capabilities?:ModelCapabilities}){
 const parts=managedLimitSummary(capabilities);
 if(!parts.length)return null;
 return <div className="managed-limits"><b>{label} · topes efectivos administrados</b><small>{parts.join(' · ')}</small></div>;
}

export function RecommendationConfiguration({connections,options,onOptions,config,onConfig,disabled=false,onValidity}:{
 connections:InferenceConnection[];options:RecommendationOptions;onOptions:(value:RecommendationOptions)=>void;
 config:ExecutionConfig;onConfig:(value:ExecutionConfig)=>void;disabled?:boolean;onValidity?:(valid:boolean)=>void;
}){
 const production=isProductionDeployment();
 const modelId=options.model_id.trim();
 const reviewerId=options.review_enabled?(options.verifier_model_id??(production?'':DEFAULT_REVIEWER)).trim():'';
 const evidenceFirst=options.orientation==='evidence_first';
 const investigatorId=evidenceFirst?(options.investigator_model_id??'').trim():'';
 const synthesizerId=evidenceFirst?(options.synthesizer_model_id??'').trim():'';
 const selectorId=evidenceFirst&&options.document_selector_enabled?(options.document_selector_model_id??'').trim():'';
 const activeModelIds=useMemo(()=>activeRecommendationModelIds(options),[
  options.model_id,options.review_enabled,options.verifier_model_id,options.orientation,
  options.investigator_model_id,options.synthesizer_model_id,options.document_selector_enabled,options.document_selector_model_id,
 ]);
 const managed=production?verifiedInferenceConnections(connections,true)[0]:undefined;
 const catalog=useInferenceCatalog(options.inference_connection_id,!production||managed?.id===options.inference_connection_id);
 const catalogIds=useMemo(()=>new Set(catalog.models.map(model=>model.model_id)),[catalog.models]);
 const capabilityModelIds=useMemo(()=>production
  ? (catalog.loaded&&!catalog.error?activeModelIds.filter(id=>catalogIds.has(id)):[])
  : activeModelIds,[production,catalog.loaded,catalog.error,activeModelIds,catalogIds]);
 const [capabilityRevision,retryCapabilities]=useState(0);
 const capabilities=useCapabilitiesForModels(capabilityModelIds,capabilityRevision);
 const main=capabilities[modelId];
 const reviewer=capabilities[reviewerId];
 const modelChoices=useMemo(()=>activeRecommendationModelIds(options).map(id=>({label:labelForModelId(id,options),id})),[
  options.model_id,options.review_enabled,options.verifier_model_id,options.orientation,
  options.investigator_model_id,options.synthesizer_model_id,options.document_selector_enabled,options.document_selector_model_id,
 ]);
 const ceilings=useMemo(()=>production
  ?combinedLimitCeilings(activeModelIds.map(id=>capabilities[id]?.data))
  :{},[production,activeModelIds,capabilities]);

 useEffect(()=>{
  if(!production)return;
  if(managed&&options.inference_connection_id!==managed.id){
   onOptions({...options,inference_connection_id:managed.id,model_id:'',reasoning_effort:undefined});
  }
 },[production,managed,options,onOptions]);

 useEffect(()=>{
  if(!production||!catalog.loaded||catalog.error)return;
  const normalized=normalizeProductionOptions(options,{models:catalog.models,default_model_id:catalog.defaultModelId});
  if(normalized.changed)onOptions(normalized.options);
 },[production,catalog.loaded,catalog.error,catalog.models,catalog.defaultModelId,options,onOptions]);

 useEffect(()=>{
  if(production&&config.mode==='unbounded')onConfig({...config,mode:'custom'});
 },[production,config,onConfig]);

 useEffect(()=>{
  if(!production||!capabilityModelIds.length)return;
  const limits={...config.limits};
  let changed=false;
  for(const key of LIMIT_KEYS){
   const cap=ceilings[key];
   if(cap!==undefined&&limits[key]!==null&&limits[key]>cap){limits[key]=cap;changed=true;}
  }
  if(changed)onConfig({...config,mode:config.mode==='default'?'custom':config.mode,limits});
 },[production,capabilityModelIds,ceilings,config,onConfig]);

 const validModel=(id:string)=>Boolean(id&&!/\s/.test(id)&&(!production||(catalog.loaded&&!catalog.error&&catalogIds.has(id))));
 const stageValid=!production||!evidenceFirst||(
  validModel(investigatorId)&&validModel(synthesizerId)&&validModel((options.verifier_model_id??'').trim())
  &&(!options.document_selector_enabled||validModel(selectorId)));
 const valid=Boolean(validModel(modelId)&&(!options.review_enabled||validModel(reviewerId))&&stageValid&&(!production||(managed&&config.mode!=='unbounded'&&activeModelIds.every(id=>capabilities[id]?.data))));
 useEffect(()=>{onValidity?.(valid)},[valid,onValidity]);
 const unbounded=!production&&config.mode==='unbounded';
 const updateLimit=(key:keyof ExecutionLimits,value:number|null)=>onConfig({
  ...config,mode:'custom',limits:{...config.limits,[key]:production?limitWithinCeilings(key,value,ceilings):value},
 });
 const capabilityFailure=production
  ? modelChoices.some(({id})=>capabilities[id]?.settled&&!capabilities[id]?.data)
  : (modelId&&main?.settled&&!main.data)||(reviewerId&&reviewer?.settled&&!reviewer.data);
 const showProviderFor=[...new Map(modelChoices.map(entry=>[entry.id,entry])).values()];
 return <div className="nw-rec-config">
  <InferencePicker connections={connections} value={options} onChange={onOptions} disabled={disabled}
   models={catalog.models} catalogLoading={catalog.loading} catalogError={catalog.error}/>
  {production&&catalog.error&&<Button disabled={disabled} onClick={catalog.reload}>Reintentar catálogo</Button>}
  <div className="inference-form">
   <ReasoningPicker label="Esfuerzo de razonamiento" capabilities={main?.data} value={options.reasoning_effort}
    onChange={reasoning_effort=>onOptions({...options,reasoning_effort})} disabled={disabled}/>
   <FormField label="Fuente documental"><Select disabled={disabled} selectedOption={{
    value:options.documentation_mcp??DEFAULT_DOCUMENTATION,label:DOCUMENT_LABEL[options.documentation_mcp??DEFAULT_DOCUMENTATION],
   }} options={Object.entries(DOCUMENT_LABEL).map(([id,label])=>({value:id,label}))}
    onChange={({detail})=>onOptions({...options,documentation_mcp:detail.selectedOption.value as keyof typeof DOCUMENT_LABEL})}/></FormField>
   <Checkbox disabled={disabled} checked={!!options.review_enabled} onChange={({detail})=>onOptions({
    ...options,review_enabled:detail.checked,verifier_model_id:undefined,verifier_effort:undefined,
   })}>Revisión técnica independiente</Checkbox>
   {options.review_enabled&&<ReasoningPicker label="Esfuerzo de razonamiento del revisor" capabilities={reviewer?.data}
    value={options.verifier_effort} onChange={verifier_effort=>onOptions({...options,verifier_effort})} disabled={disabled}/>}
   <Checkbox disabled={disabled} checked={config.prompt_caching}
    onChange={({detail})=>onConfig({...config,prompt_caching:detail.checked})}>Caché de prompts</Checkbox>
   <NumberLimit label="Presupuesto máximo estimado" unit={production?'USD · el costo es estimado':'USD'} step={0.01} managed={production} disabled={disabled||unbounded}
    max={production?ceilings.max_estimated_cost_usd:undefined}
    constraintText={production&&ceilings.max_estimated_cost_usd!==undefined?`Tope administrado: ${ceilings.max_estimated_cost_usd} USD`:undefined}
    value={unbounded?null:config.limits.max_estimated_cost_usd}
    onChange={value=>updateLimit('max_estimated_cost_usd',value)}/>
  </div>
  <ExpandableSection className="execution-settings" headerText="Configuración avanzada" variant="container">
   <div className="execution-settings-inner">
    <b>Límites de usuario</b>
    {!production&&<Checkbox checked={unbounded} disabled={disabled}
     onChange={({detail})=>onConfig({...config,mode:detail.checked?'unbounded':'custom'})}>Ejecutar sin límites de usuario</Checkbox>}
    {unbounded?<p className="execution-warning">La ejecución puede consumir más tiempo y recursos. Se mantienen las restricciones técnicas.</p>:
     <div className="execution-fields">{advancedFields.map(([key,label,step,unit,max])=>{
      const cap=production?ceilings[key]:undefined;
      const effectiveMax=cap===undefined?max:Math.min(cap,max??cap);
      return <NumberLimit key={key} label={label} unit={unit} step={step} max={effectiveMax} managed={production} integer={max!==undefined} disabled={disabled}
       constraintText={cap!==undefined?`Tope administrado: ${cap}`:undefined}
       value={config.limits[key]} onChange={value=>updateLimit(key,value)}/>;
     })}</div>}
    <div className="execution-limit-summary">
     <b>{production?'Restricciones técnicas del proveedor y topes administrados':'Restricciones técnicas del proveedor'}</b>
     {production
      ? showProviderFor.map(({id,label})=><div key={id}><ProviderLimits label={label} capabilities={capabilities[id]?.data}/>
        <ManagedLimits label={label} capabilities={capabilities[id]?.data}/></div>)
      : <><ProviderLimits label="Modelo principal" capabilities={main?.data}/>
        {options.review_enabled&&<ProviderLimits label="Modelo revisor" capabilities={reviewer?.data}/>}</>}
     <small>{production
      ?'Los topes administrados se consultan para el modelo principal, el revisor y los modelos de etapa activos. El servidor aplica el menor tope entre la solicitud, el proveedor y la política del despliegue.'
      :'Si el proveedor fija un máximo inferior al valor solicitado, se aplica el máximo del proveedor.'}</small>
    </div>
   </div>
  </ExpandableSection>
  {capabilityFailure&&<div role="status">No se pudieron consultar las capacidades del modelo. {production
   ?<Button disabled={disabled} onClick={()=>retryCapabilities(revision=>revision+1)}>Reintentar capacidades</Button>
   :'El servicio aplicará su configuración efectiva.'}</div>}
  {(production?!managed:!connections.length)&&<div className="nw-note"><Glyph name="info" size={16}/>
   <span>{production?'La conexión administrada de inferencia aún no está disponible.':'Configura primero una conexión de inferencia Bedrock en '}<b>{production?'':<span>Conexiones</span>}</b>{production?'':'.'}</span></div>}
 </div>;
}

function labelForModelId(id:string,options:RecommendationOptions):string {
 if(id===options.model_id.trim())return 'Modelo principal';
 if(options.review_enabled&&id===(options.verifier_model_id??'').trim())return 'Modelo revisor';
 if(options.orientation==='evidence_first'){
  if(id===(options.investigator_model_id??'').trim())return 'Modelo investigador';
  if(id===(options.synthesizer_model_id??'').trim())return 'Modelo sintetizador';
  if(id===(options.verifier_model_id??'').trim())return 'Modelo verificador';
  if(options.document_selector_enabled&&id===(options.document_selector_model_id??'').trim())return 'Modelo selector documental';
 }
 return 'Modelo';
}

export function WizardHeader({title,contextTitle,contextSubtitle,onExit,disabled=false,exitLabel='Salir del asistente'}:{
 title:string;contextTitle?:string;contextSubtitle?:string;onExit:()=>void;disabled?:boolean;exitLabel?:string;
}){
 return <header className="nw-full-header">
  <div className="nw-full-brand">
   <img src={morrisOpazoLogo} alt="Morris & Opazo" width={531} height={77}/>
   <span className="nw-brand-name">Data Lens</span>
   <span className="nw-brand-sep" aria-hidden="true"/>
   <h1>{title}</h1>
  </div>
  {(contextTitle||contextSubtitle)&&<div className="nw-full-context">{contextTitle&&<b>{contextTitle}</b>}{contextSubtitle&&<small>{contextSubtitle}</small>}</div>}
  <button type="button" disabled={disabled} onClick={onExit}>{exitLabel}</button>
 </header>;
}

export function ExecutionSummary({options,config,connections}:{
 options:RecommendationOptions;config:ExecutionConfig;connections:InferenceConnection[];
}){
 const conn=connections.find(c=>c.id===options.inference_connection_id);
 const reviewModel=options.verifier_model_id||DEFAULT_REVIEWER;
 const effortText=(effort?:ReasoningEffort)=>effort?' · Esfuerzo '+EFFORT_LABEL[effort].toLowerCase():'';
 const limitText=[...advancedFields.map(([key,label])=>[key,label] as const),
  ['max_estimated_cost_usd','Presupuesto estimado (USD)'] as const]
  .map(([key,label])=>label+' · '+(config.limits[key]??'sin límite')).join(' · ');
 return <div className="nw-review-summary">
  <div className="nw-scope-line"><span>Identidad de inferencia</span><b>{conn?conn.name+' · '+conn.region:'No seleccionada'}</b></div>
  <div className="nw-scope-line"><span>Modelo principal</span><b>{options.model_id+effortText(options.reasoning_effort)}</b></div>
  <div className="nw-scope-line"><span>Fuente documental</span><b>{DOCUMENT_LABEL[options.documentation_mcp??DEFAULT_DOCUMENTATION]}</b></div>
  <div className="nw-scope-line"><span>Revisión técnica independiente</span>
   <b>{options.review_enabled?reviewModel+effortText(options.verifier_effort):'Desactivada'}</b></div>
  <div className="nw-scope-line"><span>Caché de prompts</span><b>{config.prompt_caching?'Activada':'Desactivada'}</b></div>
  <div className="nw-scope-line"><span>Límites de usuario</span><b>{config.mode==='unbounded'?'Sin límites de usuario':limitText}</b></div>
  <p className="muted">El costo es estimado. Las llamadas a Bedrock se contabilizan según el uso observado y pueden variar; el presupuesto máximo es un tope de control, no un precio fijo.</p>
 </div>;
}

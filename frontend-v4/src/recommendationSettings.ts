import defaults from '../../backend/recommendations/artifacts/autonomous_defaults.json' with {type:'json'};
import type {ExecutionSettings,InferenceConnection,LabDiscoverModelsResult,ModelCapabilities,RecommendationOptions} from './services.ts';
import {isProductionDeployment} from './runtimeConfig.ts';

export type ExecutionLimits = Required<Omit<ExecutionSettings,'mode'|'prompt_caching'>>;
export type ExecutionConfig = {prompt_caching:boolean; mode:ExecutionSettings['mode']; limits:ExecutionLimits};
export const DEFAULT_EXECUTION:ExecutionConfig = {mode:'default',prompt_caching:defaults.prompt_caching,limits:defaults.limits};
export const DEFAULT_DOCUMENTATION = defaults.documentation_mcp as NonNullable<RecommendationOptions['documentation_mcp']>;
export const DEFAULT_RECOMMENDATION:RecommendationOptions = {
  orientation:'autonomous_optimized',inference_connection_id:'',model_id:defaults.model_id,
  documentation_mcp:DEFAULT_DOCUMENTATION,review_enabled:false,guidance_enabled:false,confirm:true,
};
export const DEFAULT_REVIEWER = defaults.verifier_model_id;
export const MANAGED_INFERENCE_CONNECTION_ID = 'server-managed';
export const EFFORT_LABEL = {low:'Bajo',medium:'Medio',high:'Alto'};
export const DOCUMENT_LABEL = {knowledge:'Knowledge MCP',documentation:'Documentation MCP',both:'Ambos MCP'};

export const LIMIT_KEYS = [
  'max_rounds','max_queries','max_seconds','max_total_tokens','max_estimated_cost_usd',
  'read_timeout_seconds','max_output_tokens',
] as const;
export type LimitKey = typeof LIMIT_KEYS[number];
export type LimitCeilings = Partial<Record<LimitKey,number>> & {max_active_runs?:number};

export function connectionReady(connection:InferenceConnection|undefined|null, now=Date.now()):boolean {
  return Boolean(connection&&connection.state==='verified'
    &&(!connection.expires_at||Date.parse(connection.expires_at)>now));
}

export function verifiedInferenceConnections(connections:InferenceConnection[], production=isProductionDeployment()):InferenceConnection[] {
  const verified=connections.filter(connection=>connectionReady(connection));
  return production
    ? verified.filter(connection=>connection.id===MANAGED_INFERENCE_CONNECTION_ID)
    : verified;
}

export function catalogModels(catalog?:Pick<LabDiscoverModelsResult,'models'|'default_model_id'>|null) {
  const seen=new Set<string>();
  return (catalog?.models??[]).filter(model=>{
    if(!model.model_id||seen.has(model.model_id))return false;
    seen.add(model.model_id);
    return true;
  });
}

export function catalogDefaultModelId(catalog?:Pick<LabDiscoverModelsResult,'models'|'default_model_id'>|null):string {
  const models=catalogModels(catalog);
  const preferred=catalog?.default_model_id?.trim();
  if(preferred&&models.some(model=>model.model_id===preferred))return preferred;
  return models[0]?.model_id??'';
}

export function catalogModelChoices(catalog?:Pick<LabDiscoverModelsResult,'models'|'default_model_id'>|null){
  return catalogModels(catalog).map(model=>({value:model.model_id,label:model.label&&model.label!==model.model_id?`${model.label} · ${model.model_id}`:model.model_id}));
}

export function activeRecommendationModelIds(options:RecommendationOptions):string[] {
  const ids=[options.model_id];
  if(options.review_enabled&&options.verifier_model_id)ids.push(options.verifier_model_id);
  if(options.orientation==='evidence_first'){
    if(options.investigator_model_id)ids.push(options.investigator_model_id);
    if(options.synthesizer_model_id)ids.push(options.synthesizer_model_id);
    if(options.verifier_model_id)ids.push(options.verifier_model_id);
    if(options.document_selector_enabled&&options.document_selector_model_id)ids.push(options.document_selector_model_id);
  }
  return [...new Set(ids.map(id=>id?.trim()).filter((id):id is string=>Boolean(id)))];
}

export function normalizeProductionOptions(options:RecommendationOptions, catalog?:Pick<LabDiscoverModelsResult,'models'|'default_model_id'>|null):{options:RecommendationOptions;changed:boolean} {
  const models=catalogModels(catalog);
  const allowed=new Set(models.map(model=>model.model_id));
  const fallbackId=catalogDefaultModelId(catalog);
  const next:RecommendationOptions={...options};
  let changed=false;
  const assign=<K extends keyof RecommendationOptions>(key:K,value:RecommendationOptions[K])=>{
    if(next[key]!==value){next[key]=value;changed=true;}
  };
  const valid=(id:string|undefined|null)=>Boolean(id&&allowed.has(id.trim()));
  if(!valid(next.model_id)){
    assign('model_id',fallbackId);
    assign('reasoning_effort',undefined);
  }
  if(next.review_enabled&&!valid(next.verifier_model_id)){
    assign('verifier_model_id',fallbackId);
    assign('verifier_effort',undefined);
  }
  const orientation=next.orientation??DEFAULT_RECOMMENDATION.orientation;
  if(orientation==='evidence_first'){
    if(!valid(next.investigator_model_id)){
      assign('investigator_model_id',fallbackId);
    }
    if(!valid(next.synthesizer_model_id)){
      assign('synthesizer_model_id',fallbackId);
    }
    if(!valid(next.verifier_model_id)){
      assign('verifier_model_id',fallbackId);
    }
    if(next.document_selector_enabled&&!valid(next.document_selector_model_id)){
      assign('document_selector_model_id',fallbackId);
    }
    if(!next.document_selector_enabled&&next.document_selector_model_id!==undefined){
      assign('document_selector_model_id',undefined);
    }
  }else{
    if(next.investigator_model_id!==undefined)assign('investigator_model_id',undefined);
    if(next.synthesizer_model_id!==undefined)assign('synthesizer_model_id',undefined);
    if(next.document_selector_enabled!==undefined)assign('document_selector_enabled',undefined);
    if(next.document_selector_model_id!==undefined)assign('document_selector_model_id',undefined);
    if(orientation==='autonomous_optimized'&&!next.review_enabled){
      if(next.verifier_model_id!==undefined)assign('verifier_model_id',undefined);
      if(next.verifier_effort!==undefined)assign('verifier_effort',undefined);
    }
  }
  return {options:next,changed};
}

export function capabilityLimitCeilings(capabilities?:ModelCapabilities|null):LimitCeilings {
  if(!capabilities)return {};
  const ceilings:LimitCeilings={};
  for(const key of LIMIT_KEYS){
    const effective=key==='max_output_tokens'
      ? capabilities.effective_max_output_tokens
      : key==='read_timeout_seconds'
        ? capabilities.effective_read_timeout_seconds
        : undefined;
    const configured=capabilities[key];
    const values=[configured,effective].filter((value):value is number=>typeof value==='number'&&Number.isFinite(value)&&value>0);
    const raw=values.length?Math.min(...values):undefined;
    if(raw!==undefined)ceilings[key]=raw;
  }
  if(typeof capabilities.max_active_runs==='number'&&Number.isFinite(capabilities.max_active_runs)&&capabilities.max_active_runs>0){
    ceilings.max_active_runs=capabilities.max_active_runs;
  }
  return ceilings;
}

export function managedLimitSummary(capabilities?:ModelCapabilities|null):string[] {
 const ceilings=capabilityLimitCeilings(capabilities);
 if(!Object.keys(ceilings).length)return [];
 return [
  ceilings.max_active_runs!==undefined?`Ejecuciones simultáneas: ${ceilings.max_active_runs}`:null,
  ceilings.max_rounds!==undefined?`Rondas: ${ceilings.max_rounds}`:null,
  ceilings.max_queries!==undefined?`Consultas: ${ceilings.max_queries}`:null,
  ceilings.max_seconds!==undefined?`Tiempo: ${ceilings.max_seconds} s`:null,
  ceilings.max_total_tokens!==undefined?`Tokens totales: ${ceilings.max_total_tokens.toLocaleString('es-CL')}`:null,
  ceilings.max_estimated_cost_usd!==undefined?`Presupuesto: ${ceilings.max_estimated_cost_usd} USD`:null,
  ceilings.read_timeout_seconds!==undefined?`Espera por llamada: ${ceilings.read_timeout_seconds} s`:null,
  ceilings.max_output_tokens!==undefined?`Salida por llamada: ${ceilings.max_output_tokens.toLocaleString('es-CL')}`:null,
 ].filter((value):value is string=>Boolean(value));
}

export function combinedLimitCeilings(capabilitiesList:(ModelCapabilities|undefined|null)[]):LimitCeilings {
  const combined:LimitCeilings={};
  for(const capabilities of capabilitiesList){
    const ceilings=capabilityLimitCeilings(capabilities);
    for(const key of LIMIT_KEYS){
      const value=ceilings[key];
      if(value!==undefined)combined[key]=combined[key]===undefined?value:Math.min(combined[key]!,value);
    }
    if(ceilings.max_active_runs!==undefined){
      combined.max_active_runs=combined.max_active_runs===undefined
        ? ceilings.max_active_runs
        : Math.min(combined.max_active_runs,ceilings.max_active_runs);
    }
  }
  return combined;
}

export function limitWithinCeilings(key:LimitKey,value:number|null,ceilings:LimitCeilings):number|null {
  if(value===null)return null;
  const ceiling=ceilings[key];
  return ceiling===undefined?value:Math.min(value,ceiling);
}

export function recommendationRequest(options:RecommendationOptions, execution:ExecutionConfig, production=isProductionDeployment()):RecommendationOptions {
  const {inference_connection_id, model_id, reasoning_effort, documentation_mcp, review_enabled,
    verifier_model_id, verifier_effort, orientation, guidance_enabled} = options;
  const selectedOrientation=orientation??DEFAULT_RECOMMENDATION.orientation;
  const mode:ExecutionSettings['mode']=production&&execution.mode==='unbounded'?'custom':execution.mode;
  const evidenceFirst=selectedOrientation==='evidence_first';
  const clean=(value?:string)=>value?.trim()||undefined;
  const verifier=evidenceFirst?clean(verifier_model_id):(review_enabled?(clean(verifier_model_id)||DEFAULT_REVIEWER):undefined);
  const stageFields=evidenceFirst?{
    investigator_model_id:clean(options.investigator_model_id)||model_id.trim(),
    synthesizer_model_id:clean(options.synthesizer_model_id),
    verifier_model_id:verifier,
    ...(options.document_selector_enabled!==undefined?{document_selector_enabled:options.document_selector_enabled}:{}),
    ...(options.document_selector_enabled&&clean(options.document_selector_model_id)
      ?{document_selector_model_id:clean(options.document_selector_model_id)}:{}),
  }:{};
  return {
    ...DEFAULT_RECOMMENDATION,
    ...(selectedOrientation!==DEFAULT_RECOMMENDATION.orientation?{orientation:selectedOrientation}:{}),
    guidance_enabled:Boolean(guidance_enabled),
    inference_connection_id,
    model_id:model_id.trim(),
    reasoning_effort,
    documentation_mcp,
    review_enabled:!!review_enabled,
    ...(verifier?{verifier_model_id:verifier,verifier_effort}:{}),
    ...stageFields,
    execution_settings:{mode,prompt_caching:execution.prompt_caching,
      ...(mode==='custom'?execution.limits:{})},
  };
}

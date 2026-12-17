import type {Orientation} from './orientation.ts';
import {type Account,type Recommendation,type Report,type Scan,validateReport} from './model.ts';
import {accessTokenForRequest,authSnapshot,expireSession,rejectAccessToken} from './auth.ts';
import {isProductionDeployment,runtimeEnvironment} from './runtimeConfig.ts';

export interface Connection {
 id:string; account_id:string; name:string; region:string;
 identity_arn?:string|null; verified_at?:string|null; state:Account['state'];
}
export interface ConnectionRequest {profile:string; region:string; alias?:string}
export interface TemporaryConnectionRequest {
 access_key_id:string; secret_access_key:string; session_token:string; region:string; alias?:string;
}
export interface KnowledgeBase {id:string; name?:string|null; type?:string|null; status?:string|null}
export interface AgentScope {
 id:string; family:string; agent_id:string; agent_name?:string|null;
 alias_name?:string|null; endpoint?:string|null; version?:string|null; review_status:string;
}
export interface Candidate {
 id:string; agent_scope_id:string; knowledge_base_id:string; discovery_status:string;
 user_confirmation:{status:'PENDING'|'CONFIRMED'|'REJECTED';reason?:string|null}; eligibility_for_scan:boolean;
 findings?:unknown[]|null; contradictions?:unknown[]|null; evidence_indices?:number[]|null;
}
export interface DiscoveryEvidence {service:string;operation:string;ok?:boolean|null;code?:string|null}
export interface Discovery {
 id:string; revision:number; status:string; region:string; knowledge_bases:KnowledgeBase[];
 agents:AgentScope[]; links:Candidate[]; independent_knowledge_base_ids:string[];
 review_events:unknown[]; coverage:{inventory?:{knowledge_bases?:{status?:string}}}; limitations:string[]; evidence?:DiscoveryEvidence[];
}
export interface Decision {
 action:'confirm'|'reject'|'manual'|'no_rag'|'reopen'; reason:string;
 link_id?:string; agent_scope_id?:string; knowledge_base_id?:string;
}
export interface ReviewEvent extends Decision {
 actor:string; source:'operator'; timestamp_utc:string;
}
export interface TopologySelection {revision:number; knowledge_base_ids:string[]; link_ids:string[]}
export interface Topology {
 id:string; status:string; knowledge_base_ids:string[]; link_ids:string[]; limitations:string[];
 items:{knowledge_base_id:string; name?:string|null; resolution_status:string; data_sources?:unknown;storage?:unknown}[];
}
export interface InferenceConnection extends Connection {expires_at?:string|null}
export interface InferenceRequest {credential_source:'profile'|'default_chain'|'temporary';region:string;alias?:string;profile?:string;access_key_id?:string;secret_access_key?:string;session_token?:string;expires_at?:string}
export interface ExecutionSettings {prompt_caching?:boolean;mode:'default'|'custom'|'unbounded';max_rounds?:number|null;max_queries?:number|null;max_seconds?:number|null;max_total_tokens?:number|null;max_estimated_cost_usd?:number|null;read_timeout_seconds?:number|null;max_output_tokens?:number|null}
export type ReasoningEffort = "low"|"medium"|"high";
export interface ModelCapabilities {
 reasoning:{levels:ReasoningEffort[];default:ReasoningEffort|null};
 provider:{max_context_tokens:number|null;max_output_tokens:number|null;inference_timeout_seconds:number|null;source_url:string|null};
 effective_max_output_tokens:number|null;
 effective_read_timeout_seconds:number|null;
 max_active_runs?:number;
 shared_worker_count?:number;
 event_page_size?:number;
 event_page_max?:number;
 max_archive_bytes?:number;
 max_rounds?:number|null;
 max_queries?:number|null;
 max_seconds?:number|null;
 max_total_tokens?:number|null;
 max_estimated_cost_usd?:number|null;
 max_output_tokens?:number|null;
 read_timeout_seconds?:number|null;
 [key:string]:unknown;
}
export interface RecommendationOptions {reasoning_effort?:ReasoningEffort;review_enabled?:boolean;verifier_effort?:ReasoningEffort;orientation?:Orientation;inference_connection_id:string;model_id:string;investigator_model_id?:string;synthesizer_model_id?:string;verifier_model_id?:string;documentation_mcp?:'knowledge'|'documentation'|'both';document_selector_enabled?:boolean;document_selector_model_id?:string;guidance_enabled:boolean;confirm:true;execution_settings?:ExecutionSettings}
export const terminalRecommendation=(status:string)=>!['queued','running','in_progress','canceling','cancelling'].includes(status);
export interface LocalRecommendationExport {status:'pending'|'completed'|'partial'|'failed';path?:string|null}
export type EvidenceFirstStage='evidence_preparation'|'evidence_research'|'evidence_focused_research'|'evidence_document_selection'|'evidence_synthesis'|'evidence_validation'|'evidence_mechanical_repair'|'evidence_verification'|'evidence_semantic_repair'|'evidence_reverification'|'evidence_coverage';
export interface EvidenceLedger {models?:Record<string,string|null>;stages?:Array<Record<string,unknown>>;coverage?:Record<string,unknown>|Array<Record<string,unknown>>;verification?:Record<string,unknown>|Array<Record<string,unknown>>;synthesis?:Record<string,unknown>|Array<Record<string,unknown>>;document_selection?:Record<string,unknown>|Array<Record<string,unknown>>|null;exclusions?:Array<Record<string,unknown>>;[key:string]:unknown}
export interface RecommendationRun {local_export?:LocalRecommendationExport|null;orientation?:Orientation|null;run_id:string;scan_id:string;status:string;events?:{sequence:number;kind:string;label:string;elapsed_seconds:number;agent_role?:'recommender'|'verifier'|null;stage?:'investigation'|'technical_verification'|'recommendation_revision'|'final_verification'|EvidenceFirstStage|null;measurement_id?:string|null;topic?:string|null;title?:string|null;url?:string|null}[];last_sequence?:number;next_after?:number;has_more?:boolean;elapsed_seconds?:number;rounds?:number;queries?:number;input_tokens?:number|null;output_tokens?:number|null;usage_status?:'measured'|'partial'|'unknown'|null;estimated_cost_usd?:number|null;requested_settings?:ExecutionSettings;effective_limits?:Record<string,unknown>;model_id?:string|null;investigator_model_id?:string|null;synthesizer_model_id?:string|null;verifier_model_id?:string|null;guidance_enabled?:boolean|null;error?:{code:string;message:string}|null;items?:ArchivedRecommendation[];result?:RecommendationResult|null}

export interface RunRequest {topology_id:string; name:string; history_days?:number; opt_in?:boolean;recommendation?:RecommendationOptions}
export interface Run {
 id:string; state:'queued'|'running'|'completed'|'partial'|'failed';
 stage:'queued'|'identity'|'evaluation'|'snapshot'|'recommendations'|'completed'|'failed';
 recommendation_run_id?:string|null;recommendation_error?:{code:string;message:string}|null;
 scan_id?:string|null; error?:{code:string;message:string}|null;
}
export interface ScanSummary {
 id:string; name:string; account_id:string; region:string; started_at:string;
 finished_at?:string|null; status:string;
 provenance?:{source:'aws_live'|'historical_import'|'sanitized_import'|'synthetic_scenario'|'legacy_unknown';verified:boolean;reported_account_ref?:string|null;reported_regions?:string[]}|null;
}
export type ConnectedScan = Omit<Scan,'source'> & {source:'api';reviewEvents:ReviewEvent[]};
export interface AwsPractice {id:string;title:string;url:string}
export interface ArchivedRecommendation extends Recommendation {
 origin:'ai';
 evidence_refs:string[];
 practices:AwsPractice[];
}
export type RecommendationStatus = 'not_generated'|'in_progress'|'completed'|'completed_empty'|'partial'|'no_findings'|'failed'|'cancelled'|'limit_reached';
export interface RecommendationVersions {
 corpus_version?:string|null;
 prompt_version?:string|null;
 schema_version?:string|null;
 retriever_version?:string|null;
 engine_version?:string|null;
 source_contract?:string|null;
 model_id?:string|null;
 [key:string]:unknown;
}
export interface RecommendationResult {
 orientation?:Orientation|null;
 context_breakdown?:({initial_diagnostic_bytes?:number;preparation?:{sha256?:string}}&Record<string,unknown>)|null;
 enabled:boolean;
 run_id?:string;guidance_enabled?:boolean|null;sources?:Array<{title?:string;url?:string}>;
 status:RecommendationStatus;
 model_id:string|null;
 verifier_model_id?:string|null;
 investigator_model_id?:string|null;
 synthesizer_model_id?:string|null;
 evidence_ledger?:EvidenceLedger|null;
 verification_trace?:Record<string,unknown>|null;
 generated_at:string|null;
 usage:{input_tokens:number;output_tokens:number}|null;
 items:ArchivedRecommendation[];
 limitations?:string[];
 no_recommendations_reason?:string;
 latency_ms?:number|null;
 stop_reason?:string|null;
 retries?:number|null;
 versions?:RecommendationVersions|null;
 inference_config?:(Record<string,unknown>&{skills?:{activated:string[]};local_evidence_calls?:Array<{round?:number;ref?:string|null;path?:string[];offset?:number;status?:string;bytes?:number;estimated_tokens?:number;duration_ms?:number}>})|null;
 research_trace?:({passages?:Array<{id?:string|null;source_id?:string|null;text?:string|null;origin?:'search'|'read';start_index?:number|null;end_index?:number|null;truncated?:boolean|null;next_start_index?:number|null}>;grounding?:Array<{recommendation_id?:string;grounding?:unknown}>}&Record<string,unknown>)|null;
 retrieval_summary?:Record<string,unknown>|null;
 error?:{code:string;message:string}|null;
 estimated_input_tokens?:number|null;
 usage_status?:string|null;
 usage_detail?:Record<string,unknown>|null;
 attempts?:Array<Record<string,unknown>>;
 cost_estimate?:Record<string,unknown>|null;
 uses_unapproved_artifacts?:boolean;
}

export type LabSourceType = 'stored_scan'|'imported_e6'|'synthetic_scenario';
export type LabEffort = 'low'|'medium'|'high'|'xhigh'|'max';
export type LabCredentialSource = 'profile'|'default_chain'|'temporary';

export interface LabTemporaryInferenceSessionRequest {
 access_key_id:string;
 secret_access_key:string;
 session_token:string;
 region:string;
 alias?:string;
}

export interface LabTemporaryInferenceSession {
 id:string;
 account_id:string;
 name:string;
 region:string;
 identity_arn:string;
 principal:string;
 verified_at:string;
 state:'verified'|'expired';
}

export interface LabDiscoverModelsRequest {
 credential_source:LabCredentialSource;
 profile?:string|null;
 temporary_session_id?:string|null;
 region:string;
}

export interface LabDiscoverModelsResult {
 identity_arn:string;
 region:string;
 count:number;
 models:LabModel[];
 default_model_id?:string|null;
 warnings:string[];
}

export interface LabInferenceInput {
 credential_source?:LabCredentialSource;
 profile?:string|null;
 temporary_session_id?:string|null;
 region:string;
 model_id:string;
 allow_same_account_local?:boolean;
 max_tokens?:number;
 effort?:LabEffort|null;
 temperature?:number|null;
 read_timeout?:number;
}

export interface LabInferenceSummary extends LabInferenceInput {
 credential_source:LabCredentialSource;
 profile:string|null;
 allow_same_account_local:boolean;
 max_tokens:number;
 effort:LabEffort|null;
 temperature:number|null;
 read_timeout:number;
 inference_mode?:string;
}

export interface LabLimitsInput {
 max_context_tokens?:number;
 max_output_tokens?:number|null;
 max_invocations?:number|null;
 max_estimated_cost_usd?:number|null;
}

export interface LabModelCapabilities {
 model_id:string;
 inference_mode:string;
 supports_effort:boolean;
 supports_temperature:boolean;
 temperature_compatible_with_effort:boolean;
 supports_json_schema_output_format:boolean;
 notes:string[];
}

export interface LabPricingRate {
 input_per_1m:number;
 output_per_1m:number;
 cache_write_per_1m?:number|null;
 cache_read_per_1m?:number|null;
 currency:string;
}

export interface LabModel {
 model_id:string;
 label:string;
 provider:string;
 recommended_regions:string[];
 capabilities:LabModelCapabilities;
 has_pricing:boolean;
 pricing_by_region:Record<string,LabPricingRate>;
}

export interface LabCorpus {
 id:string;
 corpus_version:string;
 status:string;
 approved:boolean;
 requires_candidate_opt_in:boolean;
 date?:string|null;
 scope?:string|null;
 filename:string;
 entries_count:number;
 path:string;
}

export interface LabPrompt {
 id:string;
 version:string;
 status?:string|null;
 date?:string|null;
 source_contract?:string|null;
 corpus_version?:string|null;
 filename:string;
 path:string;
}

export interface LabSchema {
 id:string;
 schema_version:string;
 schema_id:string;
 title?:string|null;
 filename:string;
 path:string;
}

export interface LabScenario {
 scenario_id:string;
 protocol_ref?:string|null;
 title?:string|null;
 family?:string|null;
 description?:string|null;
 relevant_practices:string[];
 incompatible_practices:string[];
 expected_behavior?:string|null;
 scan_id?:string|null;
 schema_version?:string|null;
 catalog_version?:string|null;
 source_format?:string|null;
}

export interface LabPricingMetadata {
 pricing_version:string;
 currency:string;
 effective_date:string;
 source_url:string;
 disclaimer:string;
 supported_regions:string[];
 supported_modalities:string[];
}

export interface LabCatalog {
 corpora:LabCorpus[];
 prompts:LabPrompt[];
 schemas:LabSchema[];
 scenarios:LabScenario[];
 stored_scans:ScanSummary[];
 models:LabModel[];
 profiles:string[];
 temporary_sessions?:LabTemporaryInferenceSession[];
 regions:string[];
 default_inference_config:LabInferenceSummary|null;
 pricing_metadata:LabPricingMetadata|null;
}

export interface LabPreflightRequest {
 inference:LabInferenceInput;
 source_type?:LabSourceType|null;
 account_id?:string|null;
 scan_id?:string|null;
 scenario_id?:string|null;
 report?:Record<string,unknown>|null;
 diagnostic_identity_arn?:string|null;
 evaluated_account_id?:string|null;
 verified_test_config?:boolean;
}

export interface LabPreflightResult {
 status:string;
 identity_arn:string|null;
 region:string|null;
 model_id:string|null;
 inference_mode:string|null;
 capabilities:LabModelCapabilities|null;
 provenance_status:string;
 available:boolean;
 error_code:string|null;
 details:Record<string,unknown>;
 provenance?:Record<string,unknown>|null;
}

export interface LabDryRunRequest {
 source_type:LabSourceType;
 account_id?:string|null;
 scan_id?:string|null;
 scenario_id?:string|null;
 report?:Record<string,unknown>|null;
 filename?:string|null;
 corpus_id?:string|null;
 allow_candidate_corpus?:boolean;
 prompt_id?:string|null;
 inference?:LabInferenceInput|null;
 limits?:LabLimitsInput|null;
 save_experiment?:boolean;
 capture_experimental_trace?:boolean;
}

export interface LabInvokeRequest {
 source_type:LabSourceType;
 account_id?:string|null;
 scan_id?:string|null;
 scenario_id?:string|null;
 report?:Record<string,unknown>|null;
 filename?:string|null;
 corpus_id?:string|null;
 allow_candidate_corpus?:boolean;
 prompt_id?:string|null;
 inference:LabInferenceInput;
 limits?:LabLimitsInput|null;
 diagnostic_identity_arn?:string|null;
 evaluated_account_id?:string|null;
 verified_test_config?:boolean;
 max_retries?:number;
 confirm:boolean;
 capture_experimental_trace?:boolean;
}

export interface LabRetrievalSelected {
 bp_id:string;
 reasons:string[];
 scope_refs:string[];
 condition_assessment:Record<string,string[]>;
}

export interface LabExperimentRecord {
 experiment_id:string|null;
 created_at:string;
 mode:'dry_run'|'invoke'|string;
 status:string;
 source_type:LabSourceType;
 scan_id?:string|null;
 account_id?:string|null;
 scenario_id?:string|null;
 filename?:string|null;
 model_id?:string|null;
 region?:string|null;
 inference_mode?:string|null;
 versions?:RecommendationVersions|null;
 corpus_version?:string|null;
 prompt_version?:string|null;
 schema_version?:string|null;
 uses_unapproved_artifacts?:boolean;
 experimental_capture_enabled?:boolean;
 has_execution_trace?:boolean;
 inference_config?:Record<string,unknown>|null;
 limits?:Record<string,unknown>|null;
 provenance?:Record<string,unknown>|null;
 prompt_metrics?:{
  estimated_input_tokens?:number;
  prompt_bytes?:number;
  facts_count?:number;
  evidence_count?:number;
  knowledge_count?:number;
 }|null;
 estimated_input_tokens?:number|null;
 pre_invocation_cost_estimate?:Record<string,unknown>|null;
 cost_estimate?:Record<string,unknown>|null;
 cost?:Record<string,unknown>|null;
 usage?:{
  input_tokens?:number|null;
  output_tokens?:number|null;
  total_tokens?:number|null;
  cache_read_input_tokens?:number|null;
  cache_write_input_tokens?:number|null;
 }|null;
 usage_status?:string|null;
 usage_detail?:Record<string,unknown>|null;
 attempts?:Array<Record<string,unknown>>;
 latency_ms?:number|null;
 stop_reason?:string|null;
 retries?:number|null;
 retrieval_summary?:{
  selected_count?:number;
  discarded_count?:number;
  selected_ids?:string[];
  discarded_ids?:string[];
  discarded_reasons?:Record<string,number>;
 }|null;
 retrieval_trace?:{
  corpus_version?:string;
  retriever_version?:string;
  selected?:LabRetrievalSelected[];
  discarded?:Array<Record<string,unknown>>;
 }|null;
 case_payload?:{
  case_ref?:string;
  limitations?:string[];
  facts?:unknown[];
  evidence?:unknown[];
  [key:string]:unknown;
 }|null;
 items?:ArchivedRecommendation[];
 recommendations_count?:number;
 limitations?:string[];
 no_recommendations_reason?:string;
 error?:{code?:string;message?:string}|null;
 error_code?:string|null;
}

export interface LabExperimentQueryParams {
 scan_id?:string;
 account_id?:string;
 limit?:number;
}

export class ApiError extends Error {
 readonly code:string;
 constructor(code:string, message:string) { super(message); this.name='ApiError'; this.code=code; }
}

export const AWS_CREDENTIALS_UNAVAILABLE_EVENT='data-lens:aws-credentials-unavailable';

function notifyAwsCredentialsUnavailable():void {
 if (typeof window!=='undefined' && typeof window.dispatchEvent==='function' && typeof CustomEvent==='function') {
  window.dispatchEvent(new CustomEvent(AWS_CREDENTIALS_UNAVAILABLE_EVENT));
 }
}

async function requestHeaders(signal?:AbortSignal):Promise<Record<string,string>> {
 if (runtimeEnvironment().MODE==='visual') {
  throw new ApiError('VISUAL_MODE','El laboratorio visual no envía datos ni consulta la API.');
 }
 signal?.throwIfAborted();
 const headers:Record<string,string>={Accept:'application/json'};
 if (isProductionDeployment()) {
  let token:string|null;
  try {
   token=await accessTokenForRequest();
  } catch {
   signal?.throwIfAborted();
   throw new ApiError('AuthenticationUnavailable','No se pudo renovar la sesión. Intenta nuevamente.');
  }
  signal?.throwIfAborted();
  if (!token) {
   if (authSnapshot().status==='authenticated') expireSession('Tu sesión expiró. Inicia sesión nuevamente.');
   throw new ApiError('AuthenticationRequired','Tu sesión no está activa. Inicia sesión nuevamente.');
  }
  headers.Authorization=`Bearer ${token}`;
 }
 return headers;
}

async function responseError(response:Response, authorization?:string):Promise<ApiError> {
 let code='API_ERROR';
 let message=`La API devolvió un error (${response.status}).`;
 if (response.headers.get('content-type')?.toLowerCase().includes('application/json')) {
  try {
   const data=await response.json();
   if (data&&typeof data==='object'&&data.error&&typeof data.error==='object') {
    if (typeof data.error.code==='string'&&data.error.code) code=data.error.code;
    if (typeof data.error.message==='string'&&data.error.message) message=data.error.message;
   }
  } catch {
   // Keep the generic error when the error envelope is unavailable.
  }
 }
 if (response.status===401&&code==='AuthenticationRequired') {
  rejectAccessToken(authorization);
  return new ApiError('AuthenticationRequired','Tu sesión expiró o no es válida. Inicia sesión nuevamente.');
 }
 if (response.status===401&&code==='AwsCredentialsUnavailable') {
  notifyAwsCredentialsUnavailable();
  return new ApiError('AwsCredentialsUnavailable','La conexión AWS ya no dispone de credenciales válidas. Renueva la conexión AWS con credenciales temporales.');
 }
 return new ApiError(code,message);
}

async function request<T>(path:string, signal?:AbortSignal, body?:object, method?:'GET'|'POST'|'DELETE'):Promise<T> {
 const headers=await requestHeaders(signal);
 const httpMethod=method??(body===undefined?'GET':'POST');
 const sendJson=httpMethod!=='GET';
 if (sendJson) headers['Content-Type']='application/json';
 let response:Response;
 try {
  response=await fetch(`/api/v1${path}`, {
   method:httpMethod,
   headers,
   body:sendJson?JSON.stringify(body??{}):undefined,
   signal,
   cache:'no-store',
   redirect:'error',
  });
 } catch (error) {
  if (signal?.aborted) throw error;
  throw new ApiError('API_UNAVAILABLE','La API de Data Lens no está disponible.');
 }
 if (!response.ok) throw await responseError(response,headers.Authorization);
 if (!response.headers.get('content-type')?.includes('application/json')) {
  throw new ApiError('API_UNAVAILABLE','La API de Data Lens no está disponible.');
 }
 return await response.json() as T;
}

async function authenticatedBlob(path:string, accept:string, signal?:AbortSignal):Promise<Blob> {
 const headers=await requestHeaders(signal);
 headers.Accept=accept;
 let response:Response;
 try {
  response=await fetch(`/api/v1${path}`, {
   method:'GET',
   headers,
   signal,
   cache:'no-store',
   redirect:'error',
  });
 } catch (error) {
  if (signal?.aborted) throw error;
  throw new ApiError('API_UNAVAILABLE','La API de Data Lens no está disponible.');
 }
 if (!response.ok) throw await responseError(response,headers.Authorization);
 return await response.blob();
}

export function saveBlob(blob:Blob,filename:string):void {
 const url=URL.createObjectURL(blob);
 const link=document.createElement('a');
 link.href=url;
 link.download=filename;
 link.rel='noopener';
 link.style.display='none';
 document.body.appendChild(link);
 link.click();
 link.remove();
 setTimeout(()=>URL.revokeObjectURL(url),1000);
}

const connectionPath=(id:string)=>`/connections/${encodeURIComponent(id)}`;
const discoveryPath=(connectionId:string,id:string)=>`${connectionPath(connectionId)}/discoveries/${encodeURIComponent(id)}`;
const scansPath=(accountId:string)=>`/accounts/${encodeURIComponent(accountId)}/scans`;
const scanPath=(accountId:string,id:string)=>`${scansPath(accountId)}/${encodeURIComponent(id)}`;
const buildLabQuery=(params?:LabExperimentQueryParams)=>{
 const query=new URLSearchParams();
 if (params?.scan_id) query.set('scan_id',params.scan_id);
 if (params?.account_id) query.set('account_id',params.account_id);
 if (typeof params?.limit==='number') query.set('limit',String(params.limit));
 const text=query.toString();
 return text?`?${text}`:'';
};

export const dataLens = {
 modelCapabilities:(modelId:string,signal?:AbortSignal)=>request<ModelCapabilities>(`/inference/model-capabilities?model_id=${encodeURIComponent(modelId)}`,signal),
 listInferenceConnections:(signal?:AbortSignal)=>request<InferenceConnection[]>('/inference/connections',signal),
 createInferenceConnection:(body:InferenceRequest)=>request<InferenceConnection>('/inference/connections',undefined,body),
 deleteInferenceConnection:(id:string)=>request<{deleted:boolean;id:string}>(`/inference/connections/${encodeURIComponent(id)}`,undefined,{},'DELETE'),
 inferenceModels:(id:string,signal?:AbortSignal)=>request<LabDiscoverModelsResult>(`/inference/connections/${encodeURIComponent(id)}/models`,signal),
 listRecommendationRuns:(accountId:string,id:string,signal?:AbortSignal)=>request<RecommendationResult[]>(`${scanPath(accountId,id)}/recommendation-runs`,signal),
 listConnections:(signal?:AbortSignal)=>request<Connection[]>('/connections',signal),
 listLocalProfiles:(signal?:AbortSignal)=>request<string[]>('/connections/profiles',signal),
 verifyConnection:(body:ConnectionRequest,signal?:AbortSignal)=>request<Connection>('/connections',signal,body),
 verifyTemporaryConnection:(body:TemporaryConnectionRequest,signal?:AbortSignal)=>request<Connection>('/connections/temporary',signal,body),
 discover:(connectionId:string,signal?:AbortSignal)=>request<Discovery>(`${connectionPath(connectionId)}/discoveries`,signal,{}),
 review:(connectionId:string,id:string,revision:number,decisions:Decision[],signal?:AbortSignal)=>
  request<Discovery>(`${discoveryPath(connectionId,id)}/review`,signal,{revision,decisions}),
 resolve:(connectionId:string,id:string,selection:TopologySelection,signal?:AbortSignal)=>
  request<Topology>(`${discoveryPath(connectionId,id)}/topologies`,signal,selection),
 startRun:(connectionId:string,body:RunRequest,signal?:AbortSignal)=>request<Run>(`${connectionPath(connectionId)}/runs`,signal,body),
 getRun:(connectionId:string,id:string,signal?:AbortSignal)=>request<Run>(`${connectionPath(connectionId)}/runs/${encodeURIComponent(id)}`,signal),
 listAllScans:(signal?:AbortSignal)=>request<ScanSummary[]>('/scans',signal),
 listScans:(accountId:string,signal?:AbortSignal)=>request<ScanSummary[]>(scansPath(accountId),signal),
 importScan:(report:unknown,name?:string,signal?:AbortSignal)=>request<ScanSummary>('/scans/import',signal,{report,name}),
 async sanitizedScan(accountId:string,id:string):Promise<Report> {
  return validateReport(await request<unknown>(`${scanPath(accountId,id)}/sanitized`));
 },
 async sanitizeImportedScan(report:Report):Promise<Report> {
  return validateReport(await request<unknown>('/scans/sanitize',undefined,report));
 },
 getRecommendations:(accountId:string,id:string,signal?:AbortSignal)=>
  request<RecommendationResult>(`${scanPath(accountId,id)}/recommendations`,signal),
 generateRecommendations:(accountId:string,id:string,options:RecommendationOptions)=>
  request<RecommendationRun>(`${scanPath(accountId,id)}/recommendation-runs`,undefined,options),
 getActiveRecommendationRun:(accountId:string,id:string,signal?:AbortSignal)=>request<RecommendationRun|null>(`${scanPath(accountId,id)}/recommendation-runs/active`,signal),
 getRecommendationRun:(accountId:string,id:string,runId:string,after=0,signal?:AbortSignal,limit=100,recent=false)=>request<RecommendationRun>(`${scanPath(accountId,id)}/recommendation-runs/${encodeURIComponent(runId)}?after=${after}&limit=${limit}${recent?'&recent=true':''}`,signal),
 recommendationPayloadUrl:(accountId:string,id:string,runId:string)=>`/api/v1${scanPath(accountId,id)}/recommendation-runs/${encodeURIComponent(runId)}/initial-payload`,
 recommendationHistoryUrl:(accountId:string,id:string,runId:string)=>`/api/v1${scanPath(accountId,id)}/recommendation-runs/${encodeURIComponent(runId)}/technical-history`,
 downloadRecommendationPayload:(accountId:string,id:string,runId:string,signal?:AbortSignal)=>
  authenticatedBlob(`${scanPath(accountId,id)}/recommendation-runs/${encodeURIComponent(runId)}/initial-payload`,'application/json',signal),
 downloadRecommendationHistory:(accountId:string,id:string,runId:string,signal?:AbortSignal)=>
  authenticatedBlob(`${scanPath(accountId,id)}/recommendation-runs/${encodeURIComponent(runId)}/technical-history`,'text/html',signal),
 cancelRecommendationRun:(accountId:string,id:string,runId:string)=>request<RecommendationRun>(`${scanPath(accountId,id)}/recommendation-runs/${encodeURIComponent(runId)}/cancel`,undefined,{}),
 getLabCatalog:(signal?:AbortSignal)=>request<LabCatalog>('/lab/catalog',signal),
 listLabTemporarySessions:(signal?:AbortSignal)=>
  request<LabTemporaryInferenceSession[]>('/lab/inference-sessions/temporary',signal),
 createLabTemporarySession:(body:LabTemporaryInferenceSessionRequest,signal?:AbortSignal)=>
  request<LabTemporaryInferenceSession>('/lab/inference-sessions/temporary',signal,body),
 deleteLabTemporarySession:(sessionId:string,signal?:AbortSignal)=>
  request<{deleted:boolean;id:string}>(`/lab/inference-sessions/temporary/${encodeURIComponent(sessionId)}`,signal,{},'DELETE'),
 discoverLabModels:(body:LabDiscoverModelsRequest,signal?:AbortSignal)=>
  request<LabDiscoverModelsResult>('/lab/models/discover',signal,body),
 labPreflight:(body:LabPreflightRequest,signal?:AbortSignal)=>request<LabPreflightResult>('/lab/preflight',signal,body),
 labDryRun:(body:LabDryRunRequest,signal?:AbortSignal)=>request<LabExperimentRecord>('/lab/dry-run',signal,body),
 labInvoke:(body:LabInvokeRequest,signal?:AbortSignal)=>request<LabExperimentRecord>('/lab/invoke',signal,body),
 listLabExperiments:(params?:LabExperimentQueryParams,signal?:AbortSignal)=>
  request<LabExperimentRecord[]>(`/lab/experiments${buildLabQuery(params)}`,signal),
 getLabExperiment:(experimentId:string,signal?:AbortSignal)=>
  request<LabExperimentRecord>(`/lab/experiments/${encodeURIComponent(experimentId)}`,signal),
 labExportUrl:(format:'json'|'csv',params?:Pick<LabExperimentQueryParams,'scan_id'|'account_id'>)=>{
  const query=new URLSearchParams({format});
  if (params?.scan_id) query.set('scan_id',params.scan_id);
  if (params?.account_id) query.set('account_id',params.account_id);
  return `/api/v1/lab/experiments/export?${query.toString()}`;
 },
 labAnalysisExportUrl:(experimentId:string)=>
  `/api/v1/lab/experiments/${encodeURIComponent(experimentId)}/analysis-export`,
 async getScan(accountId:string,id:string,signal?:AbortSignal):Promise<ConnectedScan> {
  const data=await request<{name:string;report:unknown;provenance?:ScanSummary['provenance'];review_events?:ReviewEvent[]|null;recommendations?:Recommendation[]|null}>(scanPath(accountId,id),signal);
  const report=validateReport(data.report);
  // The import API groups pseudonymous snapshots under a reserved archive account.
  const origin=data.provenance;
  const archivedAlias=accountId==='900000000000' && origin?.source==='sanitized_import'
   && origin.verified===false && origin.reported_account_ref===report.scope.account_ref
   && /^900000000[0-9]{3}$/.test(report.scope.account_ref??'');
  if ((!archivedAlias&&report.scope.account_ref!==accountId)||report.scan_id!==id) {
   throw new ApiError('SNAPSHOT_MISMATCH','El diagnóstico recibido no corresponde a la cuenta o ejecución solicitada.');
  }
  const recommendations=data.recommendations?.filter(item=>item.origin==='ai')??[];
  return {report,name:data.name,reviewEvents:data.review_events??[],recommendations,aiStatus:recommendations.length?'completed':'disabled',source:'api'};
 },
};

export const errorMessage=(error:unknown)=>{
 if (error instanceof ApiError) {
  if (error.code==='AuthenticationRequired') return 'Tu sesión expiró o no es válida. Inicia sesión nuevamente.';
  if (error.code==='AccessDenied') return 'La sesión no tiene acceso a Data Lens.';
  if (error.code==='AuthenticationUnavailable') return 'No se pudo verificar la sesión en este momento. Intenta nuevamente más tarde.';
  if (error.code==='AwsCredentialsUnavailable') return 'La conexión AWS expiró o ya no es válida. Renueva la conexión AWS con credenciales temporales.';
 }
 return error instanceof Error?error.message:'No se pudo completar la operación.';
};
export const recommendationErrorMessage=(error:unknown):string=>{
 if (!(error instanceof ApiError)) return errorMessage(error);
 switch (error.code) {
  case 'AuthenticationRequired':return 'Tu sesión expiró o no es válida. Inicia sesión nuevamente.';
  case 'AccessDenied':return 'La sesión no tiene acceso a Data Lens.';
  case 'RecommendationsInProgress':return 'Hay una generación de recomendaciones en curso. Consulta el resultado guardado en unos instantes.';
  case 'RecommendationsDisabled':return 'La generación con Amazon Bedrock está deshabilitada o carece de configuración de perfil de inferencia y modelo.';
  case 'InferenceIdentityUnavailable':return 'No se pudo verificar la identidad AWS configurada para inferencia en Amazon Bedrock.';
  case 'InferenceAccountConflict':return 'La cuenta AWS de inferencia debe ser distinta de la cuenta evaluada.';
  case 'InferenceIdentityConflict':return 'La inferencia local en la misma cuenta requiere una identidad distinta del principal de diagnóstico.';
  case 'InferenceDiagnosticRoleForbidden':return 'No se permite usar el rol de diagnóstico de solo lectura para inferencia.';
  case 'DiagnosticProvenanceUnverified':return 'No se pudo verificar la procedencia del diagnóstico para autorizar la inferencia de forma segura.';
  case 'IncompatibleInferenceParameter':return 'Los parámetros de inferencia seleccionados son incompatibles con este modelo (por ejemplo, temperature y effort simultáneos o effort en un modelo sin soporte).';
  case 'OutputTokenLimitExceeded':return 'max_tokens supera el límite de tokens de salida configurado para el experimento.';
  case 'EstimatedBudgetExceeded':return 'El costo estimado previo supera el presupuesto máximo referencial configurado para el experimento.';
  case 'LabDisabled':return 'El laboratorio experimental solo está habilitado en desarrollo local.';
  case 'InferenceCredentialsUnavailable':
  case 'BedrockCredentialsUnavailable':return 'Las credenciales AWS de inferencia no están disponibles o expiraron.';
  case 'AwsCredentialsUnavailable':return 'La conexión AWS expiró o ya no es válida. Renueva la conexión AWS con credenciales temporales antes de volver a intentar.';
  case 'ManualInferenceDisabled':return 'El registro y la eliminación manual de conexiones de inferencia están deshabilitados en este despliegue.';
  case 'LocalProfilesDisabled':return 'Los perfiles AWS locales no están disponibles en este despliegue. Usa credenciales temporales.';
  case 'UnboundedInferenceDisabled':return 'La ejecución sin límites de usuario está deshabilitada en este despliegue.';
  case 'InferenceModelNotAllowed':return 'El modelo seleccionado no está autorizado para la inferencia administrada.';
  case 'InferenceConnectionNotFound':return 'La conexión de inferencia seleccionada no está disponible.';
  case 'RunCapacityReached':return 'Se alcanzó el límite de ejecuciones simultáneas. Espera a que termine otra ejecución.';
  case 'AwsScopeMismatch':return 'La identidad AWS debe corresponder a la cuenta y región originales del diagnóstico.';
  case 'BedrockAccessDenied':return 'AWS denegó la invocación del modelo de Amazon Bedrock.';
  case 'BedrockThrottled':return 'Amazon Bedrock limitó las invocaciones. Puedes volver a intentarlo más tarde.';
  case 'BedrockModelUnavailable':return 'El modelo configurado de Amazon Bedrock no está disponible para esta conexión.';
  case 'BedrockUnavailable':return 'Amazon Bedrock no pudo atender la solicitud.';
  case 'CorpusUnavailable':return 'No se pudo cargar un corpus de conocimiento aprobado para generar recomendaciones.';
  case 'SensitiveDataLeakBlocked':return 'El escáner de seguridad bloqueó el envío porque detectó datos sensibles en el payload.';
  case 'ContextBudgetExceeded':return 'El contexto del diagnóstico supera el presupuesto máximo permitido para inferencia.';
  case 'PromptArtifactUnavailable':return 'No se pudieron cargar los artefactos versionados de prompt o esquema de salida.';
  case 'RetrievalFailed':return 'No se pudo completar la recuperación estructurada de conocimiento para este caso.';
  case 'InvalidEvidenceReport':return 'El reporte E6 no cumple el contrato requerido para generar recomendaciones.';
  case 'InvalidRecommendationOutput':return 'La respuesta del modelo no pudo validarse contra la evidencia del diagnóstico.';
  default:return errorMessage(error);
 }
};
export const discoveryProvenanceLabels:Record<string,string>={
 VERIFIED_CONFIG:'Asociación nativa observada',
 SUGGESTED:'Sugerido por IAM',
 MANUAL:'Vínculo manual',
};
export const agentReviewLabels:Record<string,string>={
 DECLARED_NO_RAG:'Declarado sin RAG',
 HAS_CONFIRMED_LINK:'Vínculo confirmado',
 PENDING_REVIEW:'Pendiente de revisión',
 NO_ENABLED_NATIVE_ASSOCIATION_OBSERVED:'Sin asociación nativa habilitada observada',
 UNRESOLVED:'Sin resolver',
};
export const regions=['us-east-1','us-east-2','us-west-2','eu-west-1','sa-east-1'];

export function importE6(text:string):Scan {
 let parsed:unknown;
 try {
  parsed=JSON.parse(text);
 } catch {
  throw new Error('El archivo E6 no contiene JSON válido.');
 }
 const report=validateReport(parsed);
 return {report,name:`Diagnóstico ${report.scan_id}`,recommendations:[],aiStatus:'disabled',source:'imported'};
}
export function exportE6(report:Report,sanitized=false){const text=JSON.stringify(report,null,2);const blob=new Blob([text],{type:'application/json'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download=`${report.scan_id.replace(/[^a-zA-Z0-9_.-]/g,'_')}${sanitized?'-saneado':''}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}

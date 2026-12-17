import {type Measurement,type Report,type Unit,fmt,isNum,label,TYPES,isMultiformatReport} from './model.ts';
import {metricResourceRef,metricView,freshnessObservation,freshnessAge,indexingObservation,indexingComposition,ingestionObservation,ingestionStates,vectorObservation,type Cell,type Row} from './metrics.ts';

export type SummaryCategory={name:string;value:Cell;tone:'blue'|'slate'|'amber'|'unknown'};
export type EvidenceSummary={categories:SummaryCategory[];denominator?:number|null;scope:string;heading:string;kind:'donut'|'counts';note?:string};
export type EvidenceRow={unit:Unit;ref:string;name:string;type:string;region:string;cells:Cell[];categories:string[];kbName?:string|null};
export type EvidenceTable={heading:string;columns:string[];rows:EvidenceRow[]};
const known=(v:unknown):v is number=>isNum(v)&&v>=0&&Number.isInteger(v);
const scalar=(v:unknown):Cell=>typeof v==='string'||typeof v==='boolean'||isNum(v)?v:null;
const applicable=(u:Unit)=>u.status!=='NOT_APPLICABLE';
const readable=(u:Unit)=>applicable(u)&&u.status!=='NOT_MEASURED';
const observed=(u:Unit,k:string,indicator=k)=>readable(u)?u.facts[k]??u.indicators?.find(i=>i.key===indicator)?.value??null:null;
const array=(v:unknown):any[]=>Array.isArray(v)?v:[];
const unique=(v:string[])=>[...new Set(v.filter(Boolean))];
export const encryptionEligible=(u:Unit)=>applicable(u)&&(u.facts.encryption_scope==='storage'||(u.facts.encryption_scope===undefined&&(u.facts.key_management!==undefined||u.facts.algorithm!==undefined)));
export const keyCategory=(u:Unit)=>!applicable(u)?'No aplica':!readable(u)?'Sin verificar':u.facts.key_management==='customer_managed'?'Gestión cliente':['service_owned','aws_managed','aws_owned'].includes(u.facts.key_management)?'Gestión AWS / servicio':'Sin verificar';
const transportCategory=(u:Unit)=>{if(!applicable(u))return 'No aplica';const v=observed(u,'explicit_deny_insecure_transport','explicit_transport_deny_observed');return v===true?'Con denegación explícita':v===false?'Sin denegación explícita':'Sin verificar'};
export const malwareStates=['Cobertura completa','Cobertura parcial','Sin cobertura observada','Sin verificar'] as const;
export function malwareObservation(u:Unit){
 const f=u.facts,read=readable(u),v=read?f.prefix_coverage??f.coverage??u.indicators?.find(i=>i.key==='prefix_coverage')?.value:null;
 const category=!applicable(u)?'No aplica':v==='full'?malwareStates[0]:v==='partial'?malwareStates[1]:v==='none'?malwareStates[2]:malwareStates[3];
 const plans=read&&Array.isArray(f.plans)?f.plans:null;
 const count=plans===null?null:plans.length;
 const complete=plans!==null&&(u.indicators?.find(i=>i.key==='relevant_plan_count')?.status==='MEASURED'||u.status==='MEASURED'&&!f.coverage_reason);
 return {category,plans,count,complete,active:plans?.filter(p=>p.status==='ACTIVE').length??null,warning:plans?.filter(p=>p.status==='WARNING').length??null,prefixes:Array.isArray(f.source_prefixes)?f.source_prefixes:null};
}
const malwareCategory=(u:Unit)=>malwareObservation(u).category;
const categoryFor=(id:string,u:Unit)=>id==='SEG-01-06'?keyCategory(u):id==='SEG-02'?transportCategory(u):malwareCategory(u);
const friendly=(v:Cell):Cell=>typeof v==='string'?({'customer_managed':'Gestionada por cliente','service_owned':'Gestionada por servicio','aws_managed':'Gestionada por AWS','aws_owned':'Propiedad de AWS','full':'Completa','partial':'Parcial','none':'Ninguna','unknown':'Sin verificar','verified':'Verificada','configured':'Configurada','potential':'Potencial','unresolved':'Sin resolver','not_configured':'No configurado','MANAGED':'Administrado','S3_VECTORS':'S3 Vectors','VECTOR':'Vectorial'} as Record<string,string>)[v]??v:v;
export const publicBlockFields=['BlockPublicAcls','IgnorePublicAcls','BlockPublicPolicy','RestrictPublicBuckets'] as const;
export const exposureGroups=[
 {id:'block',heading:'Bloqueo de acceso público S3',labels:['Completo','Parcial','Sin bloqueo','Sin verificar']},
 {id:'policy',heading:'Políticas de bucket S3',labels:['Públicas','No públicas','Sin política','Sin verificar']},
 {id:'network',heading:'Acceso de red OpenSearch',labels:['Regla pública observada','Reglas restringidas','Sin verificar']},
 {id:'native',heading:'S3 Vectors',labels:['Bloqueo nativo','Sin verificar']},
 {id:'managed',heading:'Política de Knowledge Base',labels:['Presente','Ausente','Sin verificar']}
] as const;
export type ExposureGroupId=typeof exposureGroups[number]['id'];
export const exposureCategory=(id:ExposureGroupId,name:string)=>exposureGroups.find(g=>g.id===id)!.heading+' · '+name;
export function exposureObservation(u:Unit,report:Report){
 const f=u.facts,ref=f.resource_ref??u.scope_refs[0],type=report.resources.find(r=>r.resource_id===ref)?.type;
 const read=readable(u);
 const combined=f.public_access_block?.combined;
 const flags=publicBlockFields.map(k=>read&&typeof combined?.[k]==='boolean'?combined[k] as boolean:null);
 const yes=flags.filter(x=>x===true).length,no=flags.filter(x=>x===false).length;
 const block=flags.every(x=>x===true)||read&&f.public_access_block===true?'Completo':flags.every(x=>x===false)?'Sin bloqueo':yes>0&&no>0?'Parcial':'Sin verificar';
 const publicPolicy=read?(f.policy_is_public??f.policy_public):null;
 const policy=read&&publicPolicy===true?'Públicas':read&&f.policy_present===false?'Sin política':read&&publicPolicy===false?'No públicas':'Sin verificar';
 const network=read&&f.matched_network_exposure==='public_rule_observed'?'Regla pública observada':read&&f.matched_network_exposure==='restricted_rules_observed'?'Reglas restringidas':'Sin verificar';
 const native=read&&f.native_public_block===true?'Bloqueo nativo':'Sin verificar';
 const managed=read&&f.policy_present===true?'Presente':read&&f.policy_present===false?'Ausente':'Sin verificar';
 const isAoss=type==='aoss_collection'||type==='opensearch_collection'||type==='vector_index'&&(f.matched_network_exposure!==undefined||f.network_rules!==undefined);
 const categories:{id:ExposureGroupId;name:string}[]=!applicable(u)?[]:type==='s3_bucket'?[{id:'block',name:block},{id:'policy',name:policy}]:isAoss?[{id:'network',name:network}]:type==='vector_bucket'?[{id:'native',name:native}]:type==='knowledge_base'?[{id:'managed',name:managed}]:[];
 return {type,flags,yes,no,block,policy,network,native,managed,categories};
}
export function exposureComposition(m:Measurement,report:Report){
 const observations=m.units.filter(applicable).map(u=>exposureObservation(u,report));
 return exposureGroups.map(g=>{const rows=observations.flatMap(o=>o.categories.filter(c=>c.id===g.id));return {id:g.id,heading:g.heading,total:rows.length,counts:g.labels.map(name=>({name,count:rows.filter(c=>c.name===name).length}))}}).filter(g=>g.total>0);
}
// Overview of direct policy/network signals, not a determination of effective exposure.
// Count each resource once even when E6 contains multiple source prefixes or index/role scopes.
export const exposureOverviewStates=['Con señal pública','Sin señal en la consulta','Sin verificar','Sin clasificación directa'] as const;
export type ExposureOverviewState=typeof exposureOverviewStates[number];
export function exposureOverview(m:Measurement,report:Report){
 const byResource=new Map<string,ExposureOverviewState[]>();
 for(const u of m.units.filter(applicable)){
  const o=exposureObservation(u,report),ref=metricResourceRef(m,u,report)||u.unit_id;
  const direct=o.categories.find(c=>c.id==='policy'||c.id==='network');
  const state:ExposureOverviewState=direct?.name==='Públicas'||direct?.name==='Regla pública observada'?'Con señal pública':
   direct?.name==='No públicas'||direct?.name==='Sin política'||direct?.name==='Reglas restringidas'?'Sin señal en la consulta':
   direct||!o.type?'Sin verificar':'Sin clasificación directa';
  byResource.set(ref,[...(byResource.get(ref)??[]),state]);
 }
 const states=new Map<string,ExposureOverviewState>();
 for(const [ref,values] of byResource){
  states.set(ref,values.includes('Con señal pública')?'Con señal pública':values.includes('Sin verificar')?'Sin verificar':values.every(x=>x==='Sin señal en la consulta')?'Sin señal en la consulta':values.every(x=>x==='Sin clasificación directa')?'Sin clasificación directa':'Sin verificar');
 }
 return {total:states.size,states,counts:exposureOverviewStates.map(name=>({name,count:[...states.values()].filter(s=>s===name).length}))};
}
export const identityStates=['Con comodines o exclusiones','Sin comodines ni exclusiones','Sin verificar'] as const;
export function identityObservation(u:Unit){
 const f=u.facts,read=readable(u);
 const policies=read&&Array.isArray(f.policies)?f.policies:null;
 const indicator=u.indicators?.find(i=>i.key==='policies_observed');
 const policyCount=policies?policies.length:read&&known(f.policy_count)?f.policy_count:null;
 const patterns=read&&Array.isArray(f.wildcard_statements)?f.wildcard_statements:null;
 const wildcardCount=patterns?patterns.length:read&&known(f.wildcard_statement_count)?f.wildcard_statement_count:null;
 const complete=policies!==null&&indicator?.status==='MEASURED'&&policies.every(p=>Array.isArray(p.statements));
 const category=wildcardCount!==null&&wildcardCount>0?identityStates[0]:complete&&wildcardCount===0?identityStates[1]:identityStates[2];
 return {policies,policyCount,patterns,wildcardCount,complete,category,trustCount:read&&Array.isArray(f.trust_statements)?f.trust_statements.length:null,boundary:read&&typeof f.permissions_boundary_ref==='string'?f.permissions_boundary_ref:null};
}
export function identityComposition(m:Measurement,report:Report){
 const roles=new Map<string,ReturnType<typeof identityObservation>[]>();
 for(const u of m.units.filter(applicable)){const ref=metricResourceRef(m,u,report)||u.unit_id;roles.set(ref,[...(roles.get(ref)??[]),identityObservation(u)])}
 const rows=[...roles.values()].map(r=>({category:r.some(o=>o.category===identityStates[0])?identityStates[0]:r.every(o=>o.category===identityStates[1])?identityStates[1]:identityStates[2],policyCount:r.every(o=>o.policyCount===null)?null:Math.max(...r.map(o=>o.policyCount??0)),complete:r.every(o=>o.complete)}));
 const knownRows=rows.filter(r=>r.policyCount!==null);
 return {total:rows.length,policyCount:knownRows.length?knownRows.reduce((n,r)=>n+r.policyCount!,0):null,complete:rows.length>0&&rows.every(r=>r.complete),counts:identityStates.map(name=>({name,count:rows.filter(r=>r.category===name).length}))};
}
export const auditClasses=[{key:'management_read',category:'Management',operation:'read',label:'Gestión · Lectura'},{key:'management_write',category:'Management',operation:'write',label:'Gestión · Escritura'},{key:'data_read',category:'Data',operation:'read',label:'Datos · Lectura'},{key:'data_write',category:'Data',operation:'write',label:'Datos · Escritura'}] as const;
export const auditStates=['Configurado','Sin cobertura completa observada','Sin verificar','No aplica'] as const;
export type AuditState=typeof auditStates[number];
export function auditObservation(u:Unit,ref:string){
 const f=u.facts,grouped=Array.isArray(f.event_coverage),coverage=grouped?f.event_coverage.filter((c:any)=>c.resource_ref===ref):[];
 return auditClasses.map(c=>{
  const matches=coverage.filter((r:any)=>r.event_category===c.category&&r.operation_class===c.operation);
  const legacy=observed(u,c.key);
  const notApplicable=!applicable(u)||grouped&&coverage.some((r:any)=>r.event_category==='Management')&&c.category==='Data'&&!coverage.some((r:any)=>r.event_category==='Data');
  const value=grouped?matches.length&&matches.every((r:any)=>r.configured===true)?true:matches.some((r:any)=>r.configured===false)?false:null:legacy;
  const state:AuditState=notApplicable?'No aplica':!readable(u)?'Sin verificar':value===true?'Configurado':value===false?'Sin cobertura completa observada':'Sin verificar';
  return {...c,state,trailRefs:[...new Set(matches.flatMap((r:any)=>array(r.active_trail_refs)).filter((x:any)=>typeof x==='string'))] as string[],granularity:matches[0]?.granularity??null};
 });
}
export function auditComposition(m:Measurement,report:Report){
 const rows=m.units.filter(applicable).map(u=>auditObservation(u,metricResourceRef(m,u,report)));
 const groups=auditClasses.map((c,i)=>{const states=rows.map(r=>r[i].state).filter(s=>s!=='No aplica');return {...c,total:states.length,counts:auditStates.slice(0,3).map(name=>({name,count:states.filter(s=>s===name).length}))}});
 return {total:rows.length,groups};
}
export const classificationStates=['Con claves de clasificación','Sin claves de clasificación','Sin verificar'] as const;
export const sensitivityStates=['Con hallazgos','Sin hallazgos observados','Macie deshabilitado','Sin verificar'] as const;
export function sensitivityObservation(u:Unit,report:Report){
 const f=u.facts,read=readable(u),source=u.scope_refs.some(ref=>report.resources.some(r=>r.resource_id===ref&&r.type==='data_source'));
 const hasMacie=f.macie!==null&&typeof f.macie==='object';
 const isMacie=hasMacie||u.indicators?.some(i=>i.key==='macie_available'||i.key==='macie_findings_observed')===true||source&&u.scope_refs.length>1;
 const isTags=Array.isArray(f.classification_tags)||u.indicators?.some(i=>i.key==='classification_tags_observed')===true||!isMacie;
 const tags=read&&Array.isArray(f.classification_tags)?f.classification_tags:null;
 const macie=hasMacie?f.macie:{};
 const availability=read&&macie.availability==='available'?'Disponible':read&&macie.availability==='disabled'?'Deshabilitado':'Sin verificar';
 const findingCount=read&&known(macie.finding_count)?macie.finding_count:null;
 const documents=read&&known(macie.unique_documents)?macie.unique_documents:null;
 const complete=availability==='Disponible'&&macie.query_complete===true;
 const tagState=tags===null?classificationStates[2]:tags.length>0?classificationStates[0]:classificationStates[1];
 const macieState=availability==='Deshabilitado'?sensitivityStates[2]:findingCount!==null&&findingCount>0?sensitivityStates[0]:complete&&findingCount===0?sensitivityStates[1]:sensitivityStates[3];
 return {isTags,isMacie,tags,tagState,macieState,availability,findingCount,documents,complete,findings:read&&Array.isArray(macie.findings)?macie.findings as {finding_ref?:string;document_ref?:string;type?:string;severity?:string;occurrence_count?:number|null;updated_at?:string}[]:null};
}
export function sensitivityComposition(m:Measurement,report:Report){
 const units=m.units.filter(applicable).map(u=>sensitivityObservation(u,report)),tags=units.filter(o=>o.isTags),macie=units.filter(o=>o.isMacie);
 const observed=macie.filter(o=>o.findingCount!==null);
 // Findings and documents are scoped to each source; aggregate only with explicit identities or a single source.
 const allRows=observed.length>0&&observed.every(o=>o.findings!==null&&o.findings.length===o.findingCount);
 const findings=allRows?new Set(observed.flatMap(o=>o.findings!.map(r=>r.finding_ref).filter((x):x is string=>typeof x==='string'))).size:observed.length===1?observed[0].findingCount:null;
 const documents=allRows?new Set(observed.flatMap(o=>o.findings!.map(r=>r.document_ref).filter((x):x is string=>typeof x==='string'))).size:observed.length===1?observed[0].documents:null;
 return {tagTotal:tags.length,macieTotal:macie.length,tagCounts:classificationStates.map(name=>({name,count:tags.filter(o=>o.tagState===name).length})),macieCounts:sensitivityStates.map(name=>({name,count:macie.filter(o=>o.macieState===name).length})),findings,documents,complete:macie.length>0&&macie.every(o=>o.complete)};
}
export const locationStates=['Verificadas','Configuradas','Potenciales','Sin resolver'] as const;
export function locationState(l:any){return typeof l?.region!=='string'||!l.region?'Sin resolver':l.certainty==='verified'?'Verificadas':l.certainty==='configured'?'Configuradas':l.certainty==='potential'?'Potenciales':'Sin resolver'}
export const locationRole=(v:unknown)=>typeof v==='string'?({source:'Origen documental',kb:'Knowledge Base',vector:'Almacenamiento vectorial',vector_store:'Almacenamiento vectorial',replica:'Réplica',backup:'Respaldo',log:'Logs',processing:'Procesamiento'} as Record<string,string>)[v]??v:null;
export const locationCountry=(v:unknown)=>typeof v==='string'?({US:'Estados Unidos',BR:'Brasil',MX:'México',CA:'Canadá',IE:'Irlanda',GB:'Reino Unido',DE:'Alemania',FR:'Francia',CH:'Suiza',SE:'Suecia',IT:'Italia',ES:'España',JP:'Japón',KR:'Corea del Sur',IN:'India',HK:'Hong Kong',TW:'Taiwán',SG:'Singapur',AU:'Australia',ID:'Indonesia',MY:'Malasia',TH:'Tailandia',NZ:'Nueva Zelanda',ZA:'Sudáfrica',BH:'Baréin',AE:'Emiratos Árabes Unidos',IL:'Israel',CN:'China'} as Record<string,string>)[v]??v:null;
export function locationComposition(rows:EvidenceRow[]){
 const applicableRows=rows.filter(r=>applicable(r.unit));
 const locations=applicableRows.filter(r=>locationStates.some(s=>r.categories.includes(s)));
 const regions=new Set(locations.map(r=>r.cells[1]).filter((r):r is string=>typeof r==='string'&&!!r));
 return {total:locations.length,regions:regions.size,counts:locationStates.map(name=>({name,count:locations.filter(r=>r.categories.includes(name)).length})),unresolvedQueries:new Set(applicableRows.filter(r=>r.categories.includes('Consulta sin resolver')).map(r=>r.unit.unit_id)).size};
}
export const retentionControls=['Reglas de ciclo de vida','Versionado habilitado','Object Lock habilitado'] as const;
export const retentionStates=['Observado','No observado / no habilitado','Sin verificar'] as const;
export function retentionObservation(u:Unit,report:Report){
 const f=u.facts,read=readable(u),life=f.s3_lifecycle;
 const isLogs=Array.isArray(f.logs_retention)||u.indicators?.some(i=>i.key==='associated_delivery_count'||String(i.key).startsWith('log_retention_mode_'))===true;
 const isStorage=!!life||!isLogs&&u.scope_refs.some(ref=>report.resources.some(r=>r.resource_id===ref&&['s3_bucket','data_source'].includes(r.type)))&&!Object.hasOwn(f,'replica_retention_coverage');
 const rules:any[]|null=read&&Array.isArray(life?.rules)?life.rules:null;
 const version=read&&typeof life?.versioning_status==='string'?life.versioning_status:null;
 const lock=read&&typeof life?.object_lock?.enabled==='boolean'?life.object_lock.enabled:read&&typeof life?.object_lock==='boolean'?life.object_lock:null;
 const values=[rules===null?null:rules.length>0,version==='Enabled'?true:version==='Suspended'||version==='not_configured'?false:null,lock];
 const states=values.map(v=>v===true?retentionStates[0]:v===false?retentionStates[1]:retentionStates[2]);
 const backups:any[]|null=read&&Array.isArray(f.backup_retention)?f.backup_retention:null,logs:any[]|null=read&&Array.isArray(f.logs_retention)?f.logs_retention:null;
 return {isStorage,isLogs,rules,version,lock,states,backups,logs,deletion:read&&typeof f.kb_deletion_policy==='string'?f.kb_deletion_policy:null};
}
export function retentionComposition(m:Measurement,report:Report){
 const obs=m.units.filter(applicable).map(u=>retentionObservation(u,report)),storage=obs.filter(o=>o.isStorage);
 const countRefs=(groups:(any[]|null)[],key:string)=>{const available=groups.filter((g):g is any[]=>g!==null);if(!available.length)return null;const rows=available.flat();return rows.every(r=>typeof r[key]==='string')?new Set(rows.map(r=>r[key])).size:available.length===1?rows.length:null};
 return {total:storage.length,groups:retentionControls.map((name,i)=>({name,counts:retentionStates.map(state=>({name:state,count:storage.filter(o=>o.states[i]===state).length}))})),backups:countRefs(obs.map(o=>o.backups),'recovery_point_ref'),logs:countRefs(obs.map(o=>o.logs),'destination_ref'),applicable:obs.length};
}
const headings:Record<string,string>={
 'CAL-02':'Frescura al momento del diagnóstico','CAL-04':'Cobertura de indexación','CAL-07':'Ejecuciones y errores','CAL-08':'Estado del almacenamiento vectorial',
 'SEG-01-06':'Gestión de claves de cifrado','SEG-02':'Política de transporte','SEG-03':'Configuración de exposición pública','SEG-04':'Identidades y políticas','SEG-07':'Auditoría observada','SEG-08':'Cobertura de protección',
 'CUM-01':'Clasificación y detección','CUM-02':'Localizaciones identificadas','CUM-06':'Configuración de retención'
};
const tableTitles:Record<string,string>={
 'CAL-02':'Orígenes evaluados','CAL-04':'Cobertura por origen','CAL-07':'Ingestas por origen','CAL-08':'Almacenamientos vectoriales',
 'SEG-01-06':'Recursos y cifrado','SEG-02':'Políticas por recurso','SEG-03':'Configuración de acceso público','SEG-04':'Roles y políticas evaluados','SEG-07':'Cobertura de eventos por recurso','SEG-08':'Protección por origen',
 'CUM-01':'Clasificación y hallazgos por recurso','CUM-02':'Localizaciones de recursos','CUM-06':'Retención por recurso y origen'
};
export function remainingSummary(m:Measurement,report:Report):EvidenceSummary{
 const id=m.measurement_id,v=metricView(m,report),units=m.units.filter(applicable);
 const scope=fmt(units.length)+' unidades consideradas';
 const result=(categories:SummaryCategory[],denominator?:number|null):EvidenceSummary=>({kind:denominator!==undefined?'donut':'counts',categories,denominator,scope,heading:headings[id]??'Resultados observados',note:v.note});
 const c=(name:string,value:Cell,tone:SummaryCategory['tone']='blue'):SummaryCategory=>({name,value,tone});
 if(id==='CAL-04'){
  const d=indexingComposition(m);
  const docs=isMultiformatReport(report)?'documentos':'PDF';
  return {...result([c('Indexados confirmados',d.complete?d.indexed:d.observedIndexed),c('Otros estados verificados',d.other,'slate'),c('Sin verificar',d.unknown,'amber')],d.denominator),scope:fmt(d.total)+(d.complete?' '+docs+' elegibles':' '+docs+' observados')+' · '+fmt(d.verified)+' estados verificados',note:!d.complete?'Universo documental o distribución incompletos; no se calcula el porcentaje.':d.total===0?'No hay '+docs+' elegibles.':!d.hasEvidence?'No se obtuvieron estados documentales.':v.note};
 }
 if(['SEG-01-06','SEG-02','SEG-08'].includes(id)){
  const relevant=id==='SEG-01-06'?units.filter(encryptionEligible):units;
  const labels=id==='SEG-01-06'?['Gestión cliente','Gestión AWS / servicio','Sin verificar']:id==='SEG-02'?['Con denegación explícita','Sin denegación explícita','Sin verificar']:[...malwareStates];
  const tones:SummaryCategory['tone'][]=id==='SEG-08'?['blue','unknown','slate','amber']:['blue','slate','amber'];
  return {...result(labels.map((name,i)=>c(name,relevant.filter(u=>categoryFor(id,u)===name).length,tones[i])),relevant.length),scope:fmt(relevant.length)+(id==='SEG-08'?' orígenes considerados':' unidades de recurso consideradas')};
 }
 if(id==='CAL-08'){
  const observedTypes=unique(units.filter(readable).map(u=>String(u.facts.storage_type??u.facts.vector_store_type??'')));
  return {...result([c('Unidades consideradas',units.length),c('Tecnologías identificadas',observedTypes.length,'slate')]),scope:observedTypes.length?observedTypes.map(x=>fmt(friendly(x))).join(' · '):'Tecnología no informada'};
 }
 if(id==='SEG-03'||id==='SEG-04'||id==='SEG-07'||id==='CUM-01')return {...result([]),scope:''};
 if(id==='CUM-02'){
  const regions=unique(v.rows.filter(r=>readable(r.unit)&&typeof r.cells[1]==='string').map(r=>String(r.cells[1])));
  return {...result([c('Regiones identificadas',regions.length),c('Localizaciones observadas',v.rows.filter(r=>readable(r.unit)&&typeof r.cells[1]==='string').length,'slate')]),scope:regions.length?regions.slice(0,4).join(' · ')+(regions.length>4?' · +'+(regions.length-4):''):'Regiones no informadas'};
 }
 if(id==='CUM-06')return {...result([]),scope:''};
 return result(v.stats.map((s,i)=>c(s.label,s.value==='No calculable'?null:scalar(s.value),i===0?'blue':i===1?'slate':'amber')));
}
export function remainingTable(m:Measurement,report:Report):EvidenceTable{
 const id=m.measurement_id,v=metricView(m,report);
 const make=(r:Row,extra?:Cell[]):EvidenceRow=>{
  const ref=r.ref??metricResourceRef(m,r.unit,report),resource=report.resources.find(x=>x.resource_id===ref);
  const u=r.unit;
  const cells=(extra??r.cells).map(c=>readable(u)?friendly(scalar(c)):null);
  let categories:string[]=[];
  if(['SEG-01-06','SEG-02','SEG-08'].includes(id))categories=[id==='SEG-01-06'&&!encryptionEligible(u)?'Fuera de distribución':categoryFor(id,u)];
  if(id==='CAL-04'){
   const o=indexingObservation(u);
   categories=!applicable(u)?['No aplica']:[...(o.i!==null&&o.i>0?['Indexados confirmados']:[]),...(o.other!==null&&o.other>0?['Otros estados verificados']:[]),...(o.unknown===null||o.unknown>0||!o.complete?['Sin verificar']:[]),...(o.complete&&o.d===0?[isMultiformatReport(report)?'Sin documentos elegibles':'Sin PDF']:[])];
  }
  return {unit:u,ref,name:r.name,type:TYPES[resource?.type??'']??resource?.type??'No identificado',region:resource?.region??'Región no informada',cells,categories};
 };
 let columns=v.columns,rows=v.rows.map(r=>make(r));
 if(id==='CAL-02'){
  columns=['Última ingesta completa','Antigüedad',isMultiformatReport(report)?'Documentos elegibles':'PDF observados','Cambios posteriores observados','Proporción'];
  rows=v.rows.map(r=>{const u=r.unit,o=freshnessObservation(u),job=u.facts.latest_complete_job;
   const finished=typeof job?.finished_at==='string'?job.finished_at:null;
   const kbRef=u.scope_refs.find(ref=>report.resources.some(x=>x.resource_id===ref&&x.type==='knowledge_base'));
   return {...make(r,[finished?finished.replace('T',' ').replace('Z',' UTC'):null,freshnessAge(o.age),o.d,o.n,o.ratio===null?null:fmt(Math.round(o.ratio*10)/10)+' %']),categories:[applicable(u)?o.category:'No aplica'],kbName:kbRef?label(report,kbRef):null};
  });
 }
 if(id==='CAL-07'){
  columns=['Ejecuciones observadas','Completas','Fallidas','Otras ejecuciones','Documentos fallidos','Proporción de errores'];
  rows=v.rows.map(r=>{const u=r.unit,o=ingestionObservation(u),kbRef=u.scope_refs.find(ref=>report.resources.some(x=>x.resource_id===ref&&x.type==='knowledge_base'));return {...make(r),cells:[o.jobs?.length??null,o.counts?.[0]??null,o.counts?.[1]??null,o.counts?o.counts.slice(2).reduce((n,x)=>n+x,0):null,o.failed,o.ratio===null?null:fmt(Math.round(o.ratio*10)/10)+' %'],kbName:kbRef?label(report,kbRef):null,categories:applicable(u)?[...ingestionStates.filter((_,i)=>(o.counts?.[i]??0)>0),...(!o.historyComplete?['Historial sin verificar por completo']:[]),...(o.historyComplete&&o.jobs?.length===0?['Sin ejecuciones']:[])]:['No aplica']}});
 }
 if(id==='CAL-04'){
  columns=[isMultiformatReport(report)?'Documentos elegibles':'PDF observados','Indexados confirmados','Otros estados','Sin verificar','Indexados / elegibles'];
  rows=v.rows.map(r=>{const o=indexingObservation(r.unit),kbRef=r.unit.scope_refs.find(ref=>report.resources.some(x=>x.resource_id===ref&&x.type==='knowledge_base'));return {...make(r),cells:[o.d,o.i,o.other,o.complete?o.unknown:null,o.ratio===null?null:fmt(Math.round(o.ratio*10)/10)+' %'],kbName:kbRef?label(report,kbRef):null}});

 }
 if(id==='SEG-01-06'){
  columns=['Ámbito','Algoritmo','Gestión de clave','Clave asociada'];
  rows=v.rows.map(r=>{const u=r.unit,f=u.facts,scope=f.encryption_scope,kind=scope==='storage'?'Almacenamiento':scope==='key'?'Clave KMS':scope==='pdf_sample'?'Muestra PDF':scope==='job'?'Ingesta':scope==='knowledge_base'?'Knowledge Base':typeof scope==='string'?scope:null;
   return {...make(r),cells:applicable(u)?[kind,readable(u)?scalar(f.algorithm??f.encryption_algorithm):null,scope==='pdf_sample'?null:readable(u)?friendly(scalar(f.key_management)):null,typeof f.key_ref==='string'?label(report,f.key_ref):null]:[null,null,null,null]};
  });
 }
 if(id==='CAL-08'){
  columns=['Tecnología','Dimensiones esperadas','Dimensiones observadas','Compatibilidad','Presencia de vectores'];
  rows=v.rows.map(r=>{const u=r.unit,o=vectorObservation(u);const kbNames=u.scope_refs.filter(ref=>report.resources.some(x=>x.resource_id===ref&&x.type==='knowledge_base')).map(ref=>label(report,ref));return {...make(r),cells:applicable(u)?[o.technology,o.expectedDimensions,o.observedDimensions,o.compatibility,o.presence]:[null,null,null,null,null],kbName:kbNames.join(' · ')||null,categories:applicable(u)?[o.compatibility]:['No aplica']}});

 }
 if(id==='SEG-04'){
  columns=['Políticas observadas','Declaraciones con comodines o exclusiones','Política de confianza','Límite de permisos'];
  rows=v.rows.map(r=>{const o=identityObservation(r.unit);return {...make(r),cells:applicable(r.unit)?[o.policyCount,o.wildcardCount!==null&&(o.complete||o.wildcardCount>0)?o.wildcardCount===0?0:!o.complete?'≥ '+o.wildcardCount:o.wildcardCount:null,o.trustCount===null?null:'Observada',o.boundary?label(report,o.boundary):null]:[null,null,null,null],categories:applicable(r.unit)?[o.category]:['No aplica']}});
 }
 if(id==='SEG-03'){
  columns=['Bloqueo S3 / nativo','Política del recurso','Acceso de red'];
  rows=v.rows.map(r=>{const u=r.unit,o=exposureObservation(u,report),get=(id:ExposureGroupId)=>o.categories.find(c=>c.id===id)?.name??null;
   const block=get('block'),native=get('native'),policy=get('policy'),managed=get('managed'),network=get('network');
   return {...make(r),cells:[block??native,policy??managed,network],categories:applicable(u)?o.categories.map(c=>exposureCategory(c.id,c.name)):['No aplica']};
  });
 }
 if(id==='SEG-02'){
  columns=['Política presente','Denegación explícita','Cobertura bucket','Cobertura objetos'];
  rows=v.rows.map(r=>{const u=r.unit,f=u.facts,deny=observed(u,'explicit_deny_insecure_transport','explicit_transport_deny_observed');return make(r,[scalar(f.policy_present),deny===true?'Observada':deny===false?'No observada':null,scalar(f.bucket_scope_covered),scalar(f.object_scope_covered)])});
 }
 if(id==='SEG-07'){
  columns=auditClasses.map(c=>c.label);
  rows=v.rows.map(r=>{const base=make(r),o=auditObservation(r.unit,base.ref);return {...base,cells:o.map(c=>c.state),categories:applicable(r.unit)?[...new Set(o.filter(c=>c.state!=='No aplica').map(c=>c.state))]:['No aplica']}});
 }
 if(id==='SEG-08'){
  columns=['Cobertura de prefijos','Planes observados','Planes activos','Planes con advertencia'];
  rows=v.rows.map(r=>{const u=r.unit,o=malwareObservation(u),kbRef=u.scope_refs.find(ref=>report.resources.some(x=>x.resource_id===ref&&x.type==='knowledge_base'));const observedCount=(n:number|null)=>n===null?null:o.complete?n:n>0?'≥ '+n:null;return {...make(r),cells:applicable(u)?[o.category,observedCount(o.count),observedCount(o.active),observedCount(o.warning)]:[null,null,null,null],kbName:kbRef?label(report,kbRef):null,categories:[o.category]}});
 }
 if(id==='CUM-01'){
  columns=['Clasificación declarada','Macie','Hallazgos observados','Documentos identificados'];
  rows=v.rows.map(r=>{const u=r.unit,o=sensitivityObservation(u,report),show=(n:number|null)=>n===null?null:o.complete?n:n>0?'≥ '+n:null;
   return {...make(r),cells:applicable(u)?[o.isTags?o.tagState:null,o.isMacie?o.availability:null,o.isMacie?show(o.findingCount):null,o.isMacie?show(o.documents):null]:[null,null,null,null],categories:applicable(u)?[...(o.isTags?['Clasificación · '+o.tagState]:[]),...(o.isMacie?['Macie · '+o.macieState]:[])]:['No aplica']};
  });
 }
 if(id==='CUM-02'){
  columns=['Función','Región','País','Certeza'];
  rows=v.rows.flatMap(r=>{
   const l=array(r.unit.facts.locations).find(x=>x.resource_ref===r.ref&&(x.role??null)===r.cells[0]&&(x.region??null)===r.cells[1]&&(x.certainty??null)===r.cells[2]);
   const display=make(r);
   if(!applicable(r.unit))return [{...display,cells:[null,null,null,null],categories:['No aplica']}];
   if(l&&readable(r.unit)){const state=locationState(l);return [{...display,region:l.region??'Región no informada',cells:[locationRole(l.role),scalar(l.region),locationCountry(l.country),state],categories:[state]}]}
   if(l||r.unit.status!=='MEASURED')return [{...display,cells:[null,null,null,'Consulta sin resolver'],categories:['Consulta sin resolver']}];
   return [{...display,cells:[null,null,null,'Sin destinos observados'],categories:['Sin destinos observados']}];
  });
 }
 if(id==='CUM-06'){
  columns=['Reglas de ciclo de vida','Versionado','Object Lock','Eliminación de datos KB','Puntos de recuperación','Grupos de logs'];
  rows=v.rows.map(r=>{const u=r.unit,o=retentionObservation(u,report);
   const countObserved=(a:any[]|null,key:string)=>a===null?null:a.length>0?a.length:u.indicators?.some(i=>i.key===key&&i.status==='MEASURED')||u.status==='MEASURED'?0:null;
   const version=o.version==='Enabled'?'Habilitado':o.version==='Suspended'?'Suspendido':o.version==='not_configured'?'No configurado':o.version;
   return {...make(r),cells:applicable(u)?[o.rules?.length??null,version,o.lock===null?null:o.lock?'Habilitado':'No habilitado',o.deletion==='DELETE'?'Eliminar':o.deletion==='RETAIN'?'Conservar':o.deletion,countObserved(o.backups,'backup_retention_observed'),countObserved(o.logs,'associated_delivery_count')]:[null,null,null,null,null,null],categories:applicable(u)?[...(o.isStorage?o.states.map((s,i)=>retentionControls[i]+' · '+s):[]),...(o.isLogs?['Retención de logs']:[]),...(o.backups?.length?['Respaldos observados']:[]),...(!o.isStorage&&!o.isLogs?['Sin verificar']:[])]:['No aplica']};
  });
 }
 return {heading:tableTitles[id]??'Recursos evaluados',columns,rows};
}

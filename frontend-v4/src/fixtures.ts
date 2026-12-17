import {CATALOG,PILLARS,type Report,type Scan,type Unit,type Status,type Resource,type Account,aggregate} from './model.ts';
const M:Status='MEASURED',P:Status='PARTIALLY_MEASURED',N:Status='NOT_MEASURED';
export const accounts:Account[]=[{id:'demo-real',name:'Escenario de cobertura parcial',state:'unverified'},{id:'demo-sim',name:'Laboratorio simulado',state:'unverified'},{id:'demo-scale',name:'Escenario multibase',state:'unverified'}];
function make(mode:'real'|'sim'|'scale'):Scan{
 const real=mode==='real',scale=mode==='scale';const acc=accounts[real?0:scale?2:1].id;const kb='kb-1',source='source-1',bucket='s3-1',vec='vector-1',idx='index-1';
 const r=(resource_id:string,type:string,name:string,region='us-east-1'):Resource=>({resource_id,type,name,region});
 const resources=[r(kb,'knowledge_base',real?'Base documental':'Documentación corporativa'),r(source,'data_source','Origen documental'),r(bucket,'s3_bucket','Documentos S3'),...(real||scale?[r(vec,'vector_bucket','Almacenamiento vectorial'),r(idx,'vector_index','Índice documental')]:[]),{...r('role-1','iam_role','Rol de consulta'),region:null},...(!real?[r('key-1','kms_key','Clave documental'),r('log-1','log_group','Registros de Bedrock'),r('vault-1','backup_vault','Respaldo documental',scale?'eu-west-1':'us-east-1')]:[]),...(scale?[r('agent-1','agent','Asistente comercial'),r('agent-2','agent','Asistente de soporte'),r('kb-2','knowledge_base','Catálogo comercial','eu-west-1'),r('source-2','data_source','Origen comercial','eu-west-1'),r('s3-2','s3_bucket','Catálogo S3','eu-west-1'),...Array.from({length:44},(_,i)=>r('asset-'+i,'s3_bucket',`Documentos ${String(i+2).padStart(2,'0')}`))]:[])];
 const edges=[[kb,source,'has_data_source'],[source,bucket,'reads_from_bucket'],[kb,'role-1','uses_role'],...(real||scale?[[kb,vec,'uses_vector_storage'],[vec,idx,'contains_index']]:[]),...(!real?[[bucket,'key-1','encrypted_by'],[kb,'log-1','delivers_logs_to'],[bucket,'vault-1','backup_destination']]:[]),...(scale?[['agent-1',kb,'uses_kb'],['agent-2',kb,'uses_kb'],['agent-1','kb-2','uses_kb'],['kb-2','source-2','has_data_source'],['source-2','s3-2','reads_from_bucket'],...Array.from({length:44},(_,i)=>[source,'asset-'+i,'reads_from_bucket'])]:[])];
 const tags=scale?resources.filter(r=>['knowledge_base','s3_bucket','vector_bucket','vector_index'].includes(r.type)).slice(0,50):resources.filter(r=>[kb,bucket,vec,idx].includes(r.resource_id));
 const units=(id:string,rows:{refs?:string[];f:Record<string,any>;s?:Status;reason?:string[]}[]):Unit[]=>rows.map((x,i)=>({unit_id:id+'-'+i,scope_refs:x.refs??[kb,source,bucket],status:x.s??M,facts:x.f,reason_codes:x.reason??[],evidence_refs:[],limitations:[]}));
 const data:Record<string,Unit[]>={
 'RES-01-M01':units('res',tags.map((a,i)=>({refs:[a.resource_id],f:{resource_ref:a.resource_id,tags_read:!scale||i<46,custom_tag_count:scale&&i>=46?null:real?(i===0?1:0):scale&&i>=28?0:2,custom_tag_keys:real?(i===0?['Project']:[]):scale&&i>=28?[]:['Project','Environment']},s:scale&&i>=46?N:M}))),
 'VIS-02-M01':units('vis1',[kb,source].map(x=>({refs:[x],f:{resource_ref:x,additional_present_count:real?0:1,basic_fields:['name','type','status'],optional_fields:[{key:'description',present:!real}]}}))),
 'VIS-02-M02':units('vis2',[{f:{source_ref:source,eligible_pdf_count:real?3:2,matched_pdf_count:real?1:1,unmatched_pdf_count:real?2:1,orphan_sidecar_count:real?0:1,listing_complete:true,filter_resolution:'resolved'}}]),
 'VIS-04-M01':units('vis4',[{f:{kb_ref:kb,source_ref:source,kb_type:real?'VECTOR':'MANAGED',source_type:'S3',formats:real?[]:['PDF'],embeddings:real?{model_arn:'amazon.titan-embed-text-v2:0',dimensions:1024,data_type:'FLOAT32',origin:'explicit'}:{origin:'managed'},parsing:{origin:real?'unknown':'managed'},chunking:{origin:real?'unknown':'managed'}}}]),
 'VIS-05-M02':units('vis5',[{refs:[kb],s:real?N:M,reason:real?['NOT_AUTHORIZED']:[],f:{kb_ref:kb,logging_destinations:real?null:[{resource_ref:'log-1',retention_days:30}],alarms:real?null:[{metric:'Invocations',actions_enabled:true}],association_complete:!real}}]),
 'CAL-02':units('cal2',[{f:{source_ref:source,hours_since_complete:real?360:48,eligible_pdf_count:real?3:2,modified_after_finish_count:real?1:1,listing_complete:true}}]),
 'CAL-04':units('cal4',[{f:{source_ref:source,eligible_pdf_count:real?3:2,indexed_count:real?2:1,status_verified_count:real?2:1,status_unknown_count:real?1:1,unmatched_bedrock_count:real?1:0}}]),
 'CAL-07':units('cal7',[{f:{source_ref:source,jobs:real?[]:[{status:'COMPLETE',duration_seconds:3600,documents_scanned:2,documents_failed:1}],job_count:real?0:1,complete_job_count:real?0:1,documents_scanned:real?0:2,documents_failed:real?0:1,window_days:30}}]),
 'CAL-08':units('cal8',[{refs:[kb,...(real?[idx]:[])],s:real?P:M,f:{kb_ref:kb,storage_type:real?'S3_VECTORS':'MANAGED',dimensions:real?1024:null,vector_count:null,configuration_status:real?'Dimensiones coincidentes':'Administrado',data_type:real?'float32':null},reason:real?['NOT_AUTHORIZED']:['UNSUPPORTED_CAPABILITY']}]),
 'SEG-01-06':units('seg1',(real?[bucket,vec,idx]:[kb,bucket]).map((x,i)=>({refs:[x],f:{resource_ref:x,algorithm:real?'AES256':i?'aws:kms':'AWS_OWNED',key_management:!real&&i?'customer_managed':'service_owned',rotation:!real&&i?'Habilitada':null}}))),
 'SEG-02':units('seg2',[{refs:[bucket],f:{resource_ref:bucket,explicit_deny_insecure_transport:!real}}]),
 'SEG-03':units('seg3',[{refs:[bucket],f:{resource_ref:bucket,public_access_block:true,policy_public:real?null:false}},{refs:[real?vec:kb],s:real?P:M,f:{resource_ref:real?vec:kb,public_access_block:real?true:null,policy_public:null,policy_present:real?null:true}}]),
 'SEG-04':units('seg4',[{refs:['role-1',kb],f:{resource_ref:'role-1',policy_count:real?3:1,wildcard_statement_count:real?3:1}}]),
 'SEG-07':units('seg7',(real?[kb,bucket,vec,idx]:[kb,bucket]).map(x=>({refs:[x],f:{resource_ref:x,trail_refs:real?[]:['trail-demo'],management_read:!real,management_write:!real,data_read:!real&&x===bucket,data_write:!real&&x===bucket}}))),
 'SEG-08':units('seg8',[{f:{source_ref:source,coverage:real?'none':'full',plans:real?[]:[{status:'ACTIVE',prefix:'docs/'}]}}]),
 'CUM-01':units('cum1',[{refs:[bucket],s:real?P:M,f:{resource_ref:bucket,classification_tags:real?[]:['Classification'],macie:{availability:real?'unknown':'available',finding_count:real?null:1,unique_documents:real?null:1,occurrences_by_data_type:real?null:{EMAIL_ADDRESS:2}}}}]),
 'CUM-02':units('cum2',[{s:real?P:M,refs:[kb,source,bucket,...(real?[vec,idx]:['vault-1','log-1'])],f:{locations:(real?[kb,bucket,vec,idx]:[kb,bucket,'vault-1','log-1']).map(x=>({resource_ref:x,role:x===kb?'kb':x===bucket?'source':x==='vault-1'?'backup':x==='log-1'?'log':'vector',region:resources.find(r=>r.resource_id===x)?.region,country:scale&&x==='vault-1'?'Irlanda':'Estados Unidos',certainty:x==='log-1'?'configured':'verified'})),replication_rules:[],backup_destinations:real?null:[{resource_ref:'vault-1'}],log_destinations:real?null:[{resource_ref:'log-1'}],processing_profiles:null}}]),
 'CUM-06':units('cum6',[{s:P,f:{source_ref:source,s3_lifecycle:{rules:real?[]:[{expiration:{days:365},filters:{prefix:'docs/'}}],versioning_status:real?'not_configured':'Enabled',object_lock:false},kb_deletion_policy:real?'DELETE':null,backup_retention:real?null:[{delete_after_days:45}],logs_retention:real?null:[{retention_days:30}]}}])};
 if(scale){data['VIS-04-M01'].push(...units('vis4b',[{refs:['kb-2','source-2','s3-2'],f:{kb_ref:'kb-2',source_ref:'source-2',kb_type:'VECTOR',source_type:'S3',embeddings:{dimensions:1024}}}]));data['CUM-02'][0].facts.locations.push({resource_ref:'kb-2',region:'eu-west-1',country:'Irlanda',role:'kb',certainty:'verified'});}
 const report:Report={schema_version:'1.0',catalog_version:'18+2',scan_id:`${acc}-01`,started_at:'2026-11-30T15:00:00Z',finished_at:'2026-11-30T15:09:00Z',scan_status:real?'partial':'completed',scope:{account_ref:acc,regions:scale?['us-east-1','eu-west-1']:['us-east-1']},resources,relationships:edges.map(([from_resource_id,to_resource_id,relation_type],i)=>({relationship_id:'e'+i,from_resource_id,to_resource_id,relation_type,certainty:relation_type==='backup_destination'?'configured':'verified'})),measurements:CATALOG.map(([id,p,title])=>({measurement_id:id,pillar:PILLARS[p],title,status:data[id].some(u=>u.status===P||u.status===N)?data[id].every(u=>u.status===N)?N:P:M,units:data[id],summary:{},reason_codes:data[id].flatMap(u=>u.reason_codes??[]),limitations:[]})),enrichments:[],evidence:[],summary:{},limitations:['Escenario ficticio para revisión pública.']};
 return {report,name:real?'Escenario de cobertura parcial (ficticio)':scale?'Prueba de escala (sintética)':'Escenario administrado (ficticio)',source:'synthetic',aiStatus:scale?'completed':'disabled',recommendations:scale?[{id:'demo-rec-tags',finding:'En el escenario sintético hay recursos sin etiquetas propias.',action:'Incorporar etiquetas de gestión',reason:'Facilitar la identificación de recursos; comprobar responsables por separado.',priority:'medium',measurement_refs:['RES-01-M01'],unit_refs:data['RES-01-M01'].filter(u=>u.facts.tags_read&&u.facts.custom_tag_count===0).map(u=>u.unit_id),resource_refs:data['RES-01-M01'].filter(u=>u.facts.tags_read&&u.facts.custom_tag_count===0).flatMap(u=>u.scope_refs),origin:'illustrative'},{id:'demo-rec-meta',finding:'Ejemplo de revisión de metadatos de documentos en un escenario sintético.',action:'Verificar los archivos de metadatos asociados',reason:'Revisar la cobertura de archivos JSON sin asumir su uso efectivo.',priority:'low',measurement_refs:['VIS-02-M02'],unit_refs:data['VIS-02-M02'].map(u=>u.unit_id),resource_refs:[source,bucket],origin:'illustrative'}]:[]};
}
const baseline=make('real');const historic:Scan={...baseline,name:'Fotografía anterior (sintética)',source:'synthetic',report:{...baseline.report,scan_id:'demo-real-00',started_at:'2026-11-20T10:00:00Z',finished_at:'2026-11-20T10:09:00Z',limitations:['Fotografía sintética para probar navegación histórica.']}};export const scans:Scan[]=[baseline,make('sim'),make('scale'),historic];

/** Synthetic presentation cases, never real AWS data. */
const metadataAccount:Account={id:'demo-metadata',name:'Laboratorio · metadata.json',state:'unverified'};
accounts.push(metadataAccount);
function metadataCase(kind:'complete'|'partial'|'denied'):Scan{
 const complete=kind==='complete',partial=kind==='partial';
 const status:Status=complete?M:partial?P:N;
 const reasons=complete?[]:partial?['PAGINATION_INCOMPLETE']:['ACCESS_DENIED'];
 const ref='demo-meta-evidence-'+kind;
 const title=complete?'01 · 87 de 100 (medida)':partial?'02 · 87 observados (parcial)':'03 · Acceso denegado (no medida)';
 const base=make('real');
 const measurements=base.report.measurements.map(m=>{
  if(m.measurement_id!=='VIS-02-M02')return m;
  const u=m.units[0];
  return {...m,status,reason_codes:reasons,evidence_refs:[ref],limitations:complete?[]:[partial?'Listado interrumpido; universo completo desconocido.':'La consulta de objetos no fue autorizada.'],units:[{...u,status,reason_codes:reasons,evidence_refs:[ref],limitations:complete?[]:[partial?'Listado parcial.':'Acceso denegado.'],facts:{...u.facts,eligible_pdf_count:complete?100:partial?87:null,matched_pdf_count:kind==='denied'?null:87,unmatched_pdf_count:complete?13:null,orphan_sidecar_count:complete?0:null,listing_complete:complete,filter_resolution:'resolved'},indicators:[{key:'matched_pdf_count',value:kind==='denied'?null:87,unit:'documents',status,reason_codes:reasons,evidence_refs:[ref]},{key:'sidecar_coverage_pct',value:complete?87:null,numerator:kind==='denied'?null:87,denominator:complete?100:null,unit:'percent',status:complete?M:N,reason_codes:reasons,evidence_refs:[ref]}]}]};
 });
 return {...base,name:title,report:{...base.report,scan_id:'demo-metadata-'+kind,started_at:complete?'2026-12-03T12:00:00Z':partial?'2026-12-03T11:00:00Z':'2026-12-03T10:00:00Z',finished_at:complete?'2026-12-03T12:01:00Z':partial?'2026-12-03T11:01:00Z':'2026-12-03T10:01:00Z',scope:{...base.report.scope,account_ref:metadataAccount.id},measurements,evidence:[{evidence_id:ref,service:'s3',operation:'list_objects_v2',scope_refs:['kb-1','source-1','s3-1'],outcome:complete?'success':partial?'error':'access_denied',pagination_complete:complete,error_code:complete?null:partial?'PaginationLimit':'AccessDenied'}],limitations:['Escenario completamente ficticio para probar presentación; no evidencia AWS real.']}};
}
scans.push(metadataCase('complete'),metadataCase('partial'),metadataCase('denied'));

/** Responsibility laboratory: all identifiers and evidence are fictitious. */
const taggingAccount:Account={id:'demo-tagging',name:'Laboratorio · Etiquetado',state:'unverified'};
accounts.unshift(taggingAccount);
const taggingScenarios=[
 {id:'all',title:'01 · Todas con etiquetas',tagged:4,untagged:0,unknown:0},
 {id:'empty',title:'02 · Todas sin etiquetas',tagged:0,untagged:4,unknown:0},
 {id:'denied',title:'03 · Todas sin verificar',tagged:0,untagged:0,unknown:4},
 {id:'complete',title:'04 · Predominan las etiquetadas',tagged:3,untagged:1,unknown:0},
 {id:'mostly-untagged',title:'05 · Predominan las sin etiquetas',tagged:1,untagged:3,unknown:0},
 {id:'tie',title:'06 · Mitad con y mitad sin etiquetas',tagged:2,untagged:2,unknown:0},
 {id:'partial',title:'07 · Parcial, tres categorías',tagged:2,untagged:1,unknown:1},
 {id:'mostly-unknown',title:'08 · Predominan las sin verificar',tagged:1,untagged:0,unknown:3},
 {id:'partial-zero',title:'09 · Sin etiquetas observadas, lectura parcial',tagged:0,untagged:2,unknown:2},
 {id:'no-eligible',title:'10 · Sin recursos elegibles',tagged:0,untagged:0,unknown:0}
];
function taggingCase(config:typeof taggingScenarios[number],index:number):Scan{
 const {id:kind,title,tagged:expectedTagged,untagged:expectedUntagged,unknown:expectedUnknown}=config;
 const base=make('real');
 const n=expectedTagged+expectedUntagged+expectedUnknown;
 const status:Status=n===0?'NOT_APPLICABLE':expectedUnknown===n?N:expectedUnknown>0?P:M;
 const evidence:Report['evidence']=[];
 const measurements=base.report.measurements.map(m=>{
  if(m.measurement_id!=='RES-01-M01')return m;
  const units=m.units.slice(0,n).map((u,i)=>{
   const denied=i>=expectedTagged+expectedUntagged;
   const tagged=i<expectedTagged;
   const keys=tagged?['Project','Environment']:denied?null:[];
   const count=keys===null?null:keys.length;
   const resource=base.report.resources.find(r=>r.resource_id===u.scope_refs[0]);
   const reason=denied?['ACCESS_DENIED']:resource?.type==='s3_bucket'&&!tagged?['ABSENT_CONFIRMED']:[];
   const ref='demo-tag-'+kind+'-'+i;
   evidence.push({evidence_id:ref,service:resource?.type==='s3_bucket'?'s3':resource?.type==='knowledge_base'?'bedrock-agent':'s3vectors',operation:resource?.type==='s3_bucket'?'get_bucket_tagging':'list_tags_for_resource',scope_refs:u.scope_refs,outcome:denied?'error':reason.includes('ABSENT_CONFIRMED')?'not_found':'success',error_code:denied?'AccessDenied':reason.includes('ABSENT_CONFIRMED')?'NoSuchTagSet':null,queried_at:'2026-12-03T12:00:00Z'});
   return {...u,status:denied?N:M,reason_codes:reason,evidence_refs:[ref],facts:{...u.facts,resource_ref:u.scope_refs[0],tag_support:true,tags_read:!denied,custom_tag_count:count,custom_tag_keys:keys,aws_generated_tag_keys:denied?null:[],ownership_candidates:denied?null:[]},indicators:[{key:'custom_tag_count',value:count,status:denied?N:M,reason_codes:reason,evidence_refs:[ref]}]};
  });
  const eligible=units.length,verified=units.filter(u=>u.facts.tags_read).length,tagged=units.filter(u=>u.facts.tags_read&&typeof u.facts.custom_tag_count==='number'&&u.facts.custom_tag_count>0).length;
  return {...m,status,units,summary:{eligible_resources:eligible,queried_resources:verified,tagged_resources:tagged,untagged_resources:verified-tagged,tagging_pct:verified?100*tagged/verified:null,query_coverage_pct:eligible?100*verified/eligible:null},reason_codes:n===0?['OUT_OF_SCOPE']:[...new Set(units.flatMap(u=>u.reason_codes))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['Las etiquetas no acreditan responsabilidad formal. Valores de etiquetas omitidos.']};
 });
 const stamp=new Date(Date.UTC(2026,11,3,15,59-index)).toISOString();
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:taggingAccount.id},scan_id:'demo-tagging-'+kind,started_at:stamp,finished_at:stamp,measurements,evidence,limitations:['Escenario ficticio de presentación. No constituye una prueba real de AWS.']}};
}
scans.push(...taggingScenarios.map(taggingCase));

/** Each laboratory owns its cases; general snapshots remain independent. */
export const visualLabMetric:Record<string,string>={'demo-tagging':'RES-01-M01','demo-descriptions':'VIS-02-M01','demo-metadata':'VIS-02-M02','demo-processing':'VIS-04-M01','demo-observability':'VIS-05-M02','demo-freshness':'CAL-02','demo-indexing':'CAL-04','demo-ingestion':'CAL-07','demo-vector':'CAL-08','demo-encryption':'SEG-01-06','demo-transport':'SEG-02','demo-exposure':'SEG-03','demo-identity':'SEG-04','demo-audit':'SEG-07','demo-malware':'SEG-08','demo-sensitivity':'CUM-01','demo-location':'CUM-02','demo-retention':'CUM-06'};
const descriptionsAccount:Account={id:'demo-descriptions',name:'Laboratorio · Descripción de recursos',state:'unverified'};
accounts.push(descriptionsAccount);
const descriptionScenarios=[
 {id:'all',title:'01 · Todos con descripción',values:[1,1,1,1]},
 {id:'none',title:'02 · Todos solo con campos básicos',values:[0,0,0,0]},
 {id:'unknown',title:'03 · Todos sin verificar',values:[null,null,null,null]},
 {id:'mostly-present',title:'04 · Predominan con descripción',values:[1,1,1,0]},
 {id:'mostly-basic',title:'05 · Predominan sin descripción',values:[1,0,0,0]},
 {id:'partial',title:'06 · Tres categorías',values:[1,1,0,null]},
 {id:'mostly-unknown',title:'07 · Predominan sin verificar',values:[1,null,null,null]},
 {id:'not-applicable',title:'08 · No hay campos compatibles',values:[]}
];
function descriptionCase(config:typeof descriptionScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,values}=config;
 const resources:Resource[]=[...base.report.resources,{resource_id:'kb-desc-2',name:'Base de soporte',type:'knowledge_base',region:'us-east-1'},{resource_id:'source-desc-2',name:'Origen de soporte',type:'data_source',region:'us-east-1'}];
 const refs=['kb-1','source-1','kb-desc-2','source-desc-2'];
 const evidence:Report['evidence']=[];
 const units:Unit[]=refs.map((ref,i)=>{
  const value=values[i]??null,supported=values.length>0,status:Status=!supported?'NOT_APPLICABLE':value===null?N:M;
  const reasons=!supported?['UNSUPPORTED_CAPABILITY']:value===null?['ACCESS_DENIED']:[];
  const ev='demo-desc-'+id+'-'+i;
  if(supported)evidence.push({evidence_id:ev,service:'bedrock-agent',operation:i%2?'get_data_source':'get_knowledge_base',scope_refs:[ref],outcome:value===null?'error':'success',error_code:value===null?'AccessDenied':null});
  return {unit_id:'desc-'+id+'-'+i,scope_refs:[ref],status,facts:{resource_ref:ref,field_support:supported?['description']:[],basic_fields:['name','type','status'],optional_fields:supported?[{key:'description',present:value===null?null:value===1,value_preview:null}]:[],additional_present_count:value},reason_codes:reasons,evidence_refs:supported?[ev]:[],limitations:[]};
 });
 const status:Status=values.length===0?'NOT_APPLICABLE':values.every(v=>v===null)?N:values.some(v=>v===null)?P:M;
 const measurements=base.report.measurements.map(m=>m.measurement_id==='VIS-02-M01'?{...m,status,units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['Solo se evalúan descripciones de recursos; los metadatos internos de objetos quedan fuera del nuevo alcance.']}:m);
 const stamp=new Date(Date.UTC(2026,11,3,16,59-index)).toISOString();
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:descriptionsAccount.id},scan_id:'demo-descriptions-'+id,started_at:stamp,finished_at:stamp,resources,relationships:[...base.report.relationships,{relationship_id:'demo-desc-link',from_resource_id:'kb-desc-2',to_resource_id:'source-desc-2',relation_type:'has_data_source',certainty:'verified'}],measurements,evidence,limitations:['Escenario ficticio aislado de presentación; las demás mediciones son ilustrativas.']}};
}
scans.push(...descriptionScenarios.map(descriptionCase));

const processingAccount:Account={id:'demo-processing',name:'Laboratorio · Configuración del procesamiento',state:'unverified'};
accounts.push(processingAccount);
const processingScenarios=[
 {id:'explicit',title:'01 · Configuración explícita',modes:['explicit']},
 {id:'managed',title:'02 · Configuración administrada',modes:['managed']},
 {id:'omitted',title:'03 · Parámetros no informados',modes:['omitted']},
 {id:'mixed',title:'04 · Vectorial y administrada',modes:['explicit','managed']},
 {id:'multi-source',title:'05 · Una KB, múltiples orígenes',modes:['explicit','semantic','hierarchical']},
 {id:'partial',title:'06 · Listado documental parcial',modes:['partial']},
 {id:'denied',title:'07 · Todas las consultas denegadas',modes:['denied','denied']},
 {id:'mixed-coverage',title:'08 · Medida y no medida',modes:['explicit','denied']},
 {id:'no-source',title:'09 · Knowledge Base sin origen identificado',modes:['no-source']},
 {id:'na',title:'10 · Fuera del alcance',modes:['na']}
];
function processingCase(config:typeof processingScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,modes}=config;
 const resources=base.report.resources.filter(r=>!['knowledge_base','data_source','s3_bucket'].includes(r.type));
 const relationships=base.report.relationships.filter(e=>resources.some(r=>r.resource_id===e.from_resource_id)&&resources.some(r=>r.resource_id===e.to_resource_id));
 const evidence:Report['evidence']=[];
 const units:Unit[]=modes.map((mode,i)=>{
  const kb='kb-'+(id==='multi-source'?1:i+1),source='source-'+(i+1),bucket='s3-'+(i+1);
  const managed=mode==='managed',explicit=['explicit','semantic','hierarchical','partial'].includes(mode);
  const denied=mode==='denied',na=mode==='na',noSource=mode==='no-source';
  if(!resources.some(r=>r.resource_id===kb))resources.push({resource_id:kb,type:'knowledge_base',name:'Base documental '+(id==='multi-source'?1:i+1),region:'us-east-1'});
  if(!denied&&!na&&!noSource){resources.push({resource_id:source,type:'data_source',name:'Origen '+(i+1),region:'us-east-1'},{resource_id:bucket,type:'s3_bucket',name:'Documentos '+(i+1),region:'us-east-1'});relationships.push({relationship_id:'proc-kb-'+i,from_resource_id:kb,to_resource_id:source,relation_type:'has_data_source',certainty:'verified'},{relationship_id:'proc-s3-'+i,from_resource_id:source,to_resource_id:bucket,relation_type:'reads_from_bucket',certainty:'verified'});}
  const refs=denied||na||noSource?[kb]:[kb,source,bucket];
  const status:Status=na?'NOT_APPLICABLE':denied?N:mode==='partial'||noSource?P:M;
  const reasons=na?['OUT_OF_SCOPE']:denied?['ACCESS_DENIED']:mode==='partial'?['PAGINATION_INCOMPLETE']:noSource?['UNKNOWN_APPLICABILITY']:[];
  const ev='proc-api-'+i;
  if(!na)evidence.push({evidence_id:ev,service:'bedrock-agent',operation:'get_knowledge_base',scope_refs:[kb],outcome:denied?'error':'success',error_code:denied?'AccessDenied':null});
  if(!denied&&!na&&!noSource)evidence.push({evidence_id:ev+'-source',service:'bedrock-agent',operation:'get_data_source',scope_refs:[kb,source],outcome:'success'},{evidence_id:ev+'-s3',service:'s3',operation:'list_objects_v2',scope_refs:refs,outcome:mode==='partial'?'error':'success',pagination_complete:mode!=='partial',error_code:mode==='partial'?'PaginationLimit':null});
  const chunk=mode==='semantic'?{strategy:'SEMANTIC',parameters:{semanticChunkingConfiguration:{maxTokens:300,bufferSize:1,breakpointPercentileThreshold:95}},origin:'explicit'}:mode==='hierarchical'?{strategy:'HIERARCHICAL',parameters:{hierarchicalChunkingConfiguration:{levelConfigurations:[{maxTokens:1500},{maxTokens:300}],overlapTokens:60}},origin:'explicit'}:explicit?{strategy:'FIXED_SIZE',parameters:{fixedSizeChunkingConfiguration:{maxTokens:300,overlapPercentage:20}},origin:'explicit'}:{strategy:null,parameters:null,origin:managed?'managed':'unknown'};
  const facts=denied||na?{}:{kb_ref:kb,source_ref:noSource?null:source,kb_type:managed?'MANAGED':'VECTOR',source_type:noSource?null:'S3',formats:noSource?null:['PDF'],parsing:explicit?{strategy:'BEDROCK_FOUNDATION_MODEL',origin:'explicit',parameters:null}:{strategy:null,origin:managed?'managed':'unknown',parameters:null},chunking:chunk,embeddings:{model_arn:managed?null:'arn:aws:bedrock:us-east-1::foundation-model/amazon.titan-embed-text-v2:0',dimensions:explicit?1024:null,data_type:explicit?'FLOAT32':null,origin:managed?'managed':'explicit'},transformations:noSource?null:[],managed_configuration:managed};
  const er=na?[]:denied||noSource?[ev]:[ev,ev+'-source',ev+'-s3'];
  return {unit_id:'proc-'+id+'-'+i,scope_refs:refs,status,facts,reason_codes:reasons,evidence_refs:er,limitations:[],indicators:[{key:'processing_configuration_observed',value:denied||na?null:true,status:denied?N:na?'NOT_APPLICABLE':M,reason_codes:denied||na?reasons:[],evidence_refs:er}]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='VIS-04-M01'?{...m,units,status:aggregate(units),summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['Las opciones omitidas por AWS conservan origen desconocido o administrado.']}:m);
 const stamp=new Date(Date.UTC(2026,11,3,17,59-index)).toISOString();
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:processingAccount.id},scan_id:'demo-processing-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...processingScenarios.map(processingCase));

const observabilityAccount:Account={id:'demo-observability',name:'Laboratorio · Observabilidad de las Knowledge Bases',state:'unverified'};
accounts.push(observabilityAccount);
type ObsInput=[number|null,number|null,boolean,boolean];
const observationScenarios:{id:string;title:string;values:ObsInput[];na?:boolean}[]=[
 {id:'all',title:'01 · Todas con registros y alarmas',values:[[1,1,true,true],[2,3,true,true],[1,1,true,true]]},
 {id:'none',title:'02 · Sin asociaciones observadas',values:[[0,0,true,true],[0,0,true,true]]},
 {id:'mixed',title:'03 · Cobertura mixta',values:[[2,3,true,true],[1,0,true,true],[0,1,true,true],[0,0,true,true]]},
 {id:'logging-only',title:'04 · Registros sin alarmas',values:[[1,0,true,true],[2,0,true,true]]},
 {id:'alarms-only',title:'05 · Alarmas sin registros',values:[[0,2,true,true],[0,1,true,true]]},
 {id:'partial',title:'06 · Consulta de alarmas denegada',values:[[1,null,true,false],[0,1,true,true]]},
 {id:'partial-empty',title:'07 · Listado parcial sin resultados',values:[[0,0,false,false],[0,1,true,true]]},
 {id:'partial-positive',title:'08 · Asociaciones observadas en listado parcial',values:[[1,2,false,false],[0,0,true,true]]},
 {id:'denied',title:'09 · Todas las consultas denegadas',values:[[null,null,false,false],[null,null,false,false]]},
 {id:'concentrated',title:'10 · Alarmas concentradas en una KB',values:[[1,10,true,true],[1,0,true,true],[1,0,true,true],[0,0,true,true]]},
 {id:'na',title:'11 · Fuera del alcance',values:[[null,null,false,false]],na:true}
];
function observationCase(config:typeof observationScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,values}=config;
 const resources:Resource[]=base.report.resources.filter(r=>r.type!=='knowledge_base');
 const relationships=base.report.relationships.filter(e=>resources.some(r=>r.resource_id===e.from_resource_id)&&resources.some(r=>r.resource_id===e.to_resource_id));
 const evidence:Report['evidence']=[];
 const units:Unit[]=values.map(([logs,alarms,logComplete,alarmComplete],i)=>{
  const kb='kb-'+(i+1),name='Base documental '+(i+1);
  resources.push({resource_id:kb,type:'knowledge_base',name,region:'us-east-1'});
  const indicators=[{key:'logging_destination_count',value:logs,status:config.na?'NOT_APPLICABLE':logs===null?N:logComplete?M:P},{key:'associated_alarm_count',value:alarms,status:config.na?'NOT_APPLICABLE':alarms===null?N:alarmComplete?M:P}];
  const reason_codes=config.na?['OUT_OF_SCOPE']:[...new Set([logs===null||alarms===null?'ACCESS_DENIED':null,logs!==null&&!logComplete||alarms!==null&&!alarmComplete?'PAGINATION_INCOMPLETE':null].filter((v):v is string=>v!==null))];
  const status:Status=config.na?'NOT_APPLICABLE':logs===null&&alarms===null?N:logComplete&&alarmComplete?M:P;
  const deliveries=logs===null?null:Array.from({length:logs},(_,j)=>{
   const ref='log-obs-'+i+'-'+j;
   resources.push({resource_id:ref,type:'log_group',name:'Registros '+(i+1)+'-'+(j+1),region:'us-east-1'});
   relationships.push({relationship_id:'obs-link-'+i+'-'+j,from_resource_id:kb,to_resource_id:ref,relation_type:'delivers_logs_to',certainty:'configured'});
   return {resource_ref:ref,type:'CWL',configuration_status:'configured',log_group_observed:true,retention_days:30};
  });
  const alarmRows=alarms===null?null:Array.from({length:alarms},(_,j)=>({alarm_ref:'arn:aws:cloudwatch:us-east-1:000000000000:alarm:kb-'+(i+1)+'-'+(j+1),namespace:'AWS/Bedrock',metric_name:'Invocations',dimensions:[{Name:'KnowledgeBaseId',Value:kb}],state:'OK',comparison_operator:'GreaterThanThreshold',threshold:10,period_seconds:300,evaluation_periods:1,actions_enabled:j%2===0,action_refs:[]}));
  const er=config.na?[]:['obs-log-'+i,'obs-alarm-'+i];
  if(!config.na)evidence.push({evidence_id:er[0],service:'logs',operation:'describe_delivery_sources',scope_refs:[kb],outcome:logComplete?'success':'error',pagination_complete:logComplete,error_code:logComplete?null:logs===null?'AccessDenied':'PaginationLimit'},{evidence_id:er[1],service:'cloudwatch',operation:'describe_alarms',scope_refs:[kb],outcome:alarmComplete?'success':'error',pagination_complete:alarmComplete,error_code:alarmComplete?null:alarms===null?'AccessDenied':'PaginationLimit'});
  return {unit_id:'obs-'+id+'-'+i,scope_refs:[kb],status,facts:config.na?{}:{logging_destinations:deliveries,alarms:alarmRows,association_complete:logComplete&&alarmComplete,linked_ingestion_window_ref:{measurement_id:'CAL-07'}},indicators:indicators.map((v,j)=>({...v,reason_codes:v.status===M?[]:config.na?['OUT_OF_SCOPE']:v.value===null?['ACCESS_DENIED']:['PAGINATION_INCOMPLETE'],evidence_refs:er[j]?[er[j]]:[]})),reason_codes,evidence_refs:er,limitations:[]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='VIS-05-M02'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['Alarmas atribuibles por dimensión explícita de KB. Alarmas compuestas, dimensiones externas y otros sistemas quedan fuera.']}:m);
 const stamp=new Date(Date.UTC(2026,11,3,19,59-index)).toISOString();
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:observabilityAccount.id},scan_id:'demo-observability-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...observationScenarios.map(observationCase));

const freshnessAccount:Account={id:'demo-freshness',name:'Laboratorio · Frescura de datos',state:'unverified'};
accounts.push(freshnessAccount);
type FreshInput=[number|null,number|null,number|null,boolean,boolean,string?];
const freshnessScenarios:{id:string;title:string;values:FreshInput[];na?:boolean}[]=[
 {id:'recent',title:'01 · Ingesta reciente sin cambios',values:[[4,100,0,true,true]]},
 {id:'old',title:'02 · Ingesta antigua sin cambios',values:[[720,100,0,true,true]]},
 {id:'changed',title:'03 · Documentos modificados después de la ingesta',values:[[48,100,8,true,true]]},
 {id:'mixed',title:'04 · Múltiples orígenes y cobertura mixta',values:[[360,100,5,true,true],[48,50,3,true,true],[2,20,0,true,true],[72,25,0,true,true],[null,30,null,false,true,'NO_HISTORY']]},
 {id:'no-history',title:'05 · Sin ingesta completa registrada',values:[[null,100,null,true,true,'NO_HISTORY']]},
 {id:'partial-list',title:'06 · Listado documental incompleto',values:[[48,30,3,true,false,'PAGINATION_INCOMPLETE']]},
 {id:'partial-history',title:'07 · Historial de ingesta incompleto',values:[[48,100,8,false,true,'PAGINATION_INCOMPLETE']]},
 {id:'denied',title:'08 · Consultas denegadas',values:[[null,null,null,false,false,'ACCESS_DENIED']]},
 {id:'empty',title:'09 · Sin PDF elegibles',values:[[24,0,0,true,true]]},
 {id:'na',title:'10 · Fuera del alcance',values:[[null,null,null,false,false]],na:true}
];
function freshnessCase(config:typeof freshnessScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,values}=config;
 const resources=base.report.resources.filter(r=>!['knowledge_base','data_source','s3_bucket'].includes(r.type));
 const relationships=base.report.relationships.filter(e=>resources.some(r=>r.resource_id===e.from_resource_id)&&resources.some(r=>r.resource_id===e.to_resource_id));
 const evidence:Report['evidence']=[];
 const started=Date.UTC(2026,11,3,20,59-index),stamp=new Date(started).toISOString();
 const units:Unit[]=values.map(([age,d,n,historyComplete,listingComplete,reason],i)=>{
  const kb='kb-'+(Math.floor(i/2)+1),source='source-'+(i+1),bucket='s3-'+(i+1);
  if(!resources.some(r=>r.resource_id===kb))resources.push({resource_id:kb,type:'knowledge_base',name:'Base documental '+(Math.floor(i/2)+1),region:'us-east-1'});
  resources.push({resource_id:source,type:'data_source',name:'Origen '+(i+1),region:'us-east-1'},{resource_id:bucket,type:'s3_bucket',name:'Documentos '+(i+1),region:'us-east-1'});
  relationships.push({relationship_id:'fresh-kb-'+i,from_resource_id:kb,to_resource_id:source,relation_type:'has_data_source',certainty:'verified'},{relationship_id:'fresh-s3-'+i,from_resource_id:source,to_resource_id:bucket,relation_type:'reads_from_bucket',certainty:'verified'});
  const scope_refs=[kb,source,bucket],ev='fresh-history-'+i,ev2='fresh-list-'+i;
  const finish=age===null?null:new Date(started-age*3600000).toISOString();
  const historyReason=reason&&(!historyComplete||age===null)?reason:null,listReason=reason&&!listingComplete?reason:null;
  const ratioReason=historyReason??listReason??(d===0?'ZERO_DENOMINATOR':null);
  const ratio=!ratioReason&&d!==null&&d>0&&n!==null?n/d*100:null;
  const reasons=config.na?['OUT_OF_SCOPE']:[...new Set([historyReason,listReason,ratioReason].filter((v):v is string=>v!==null))];
  const indicator=(key:string,value:unknown,status:Status,why:string|null,refs:string[],extra:Record<string,unknown>={})=>({key,value,status:config.na?'NOT_APPLICABLE':status,reason_codes:config.na?['OUT_OF_SCOPE']:why?[why]:[],evidence_refs:config.na?[]:refs,...extra});
  const indicators=[indicator('hours_since_complete',age,age===null?N:historyReason?P:M,historyReason,[ev],{unit:'hours'}),indicator('eligible_pdf_count',d,d===null?N:listReason?P:M,listReason,[ev2]),indicator('modified_after_finish_pct',ratio,ratioReason==='ZERO_DENOMINATOR'?'NOT_APPLICABLE':ratio===null?N:M,ratioReason,[ev,ev2],{unit:'percent',numerator:n,denominator:d})];
  const status:Status=config.na?'NOT_APPLICABLE':indicators.every(x=>x.status===N)?N:indicators.some(x=>x.status===N||x.status===P)?P:M;
  if(!config.na)evidence.push({evidence_id:ev,service:'bedrock-agent',operation:'list_ingestion_jobs',scope_refs,outcome:historyComplete?'success':'error',pagination_complete:historyComplete},{evidence_id:ev2,service:'s3',operation:'list_objects_v2',scope_refs,outcome:listingComplete?'success':'error',pagination_complete:listingComplete});
  return {unit_id:'fresh-'+id+'-'+i,scope_refs,status,facts:config.na?{}:{source_ref:source,latest_complete_job:finish?{job_id:'ingestion-'+i,finished_at:finish,started_at:new Date(Date.parse(finish)-3600000).toISOString(),finished_at_basis:'updatedAt'}:null,hours_since_complete:age,eligible_pdf_count:d,modified_after_finish_count:n,modified_during_job_count:d===null||age===null?null:0,listing_complete:d===null?null:listingComplete,filters_resolved:d===null?null:true,history_complete:age===null&&reason==='ACCESS_DENIED'?null:historyComplete,active_job_count:age===null?null:0},indicators,reason_codes:reasons,evidence_refs:config.na?[]:[ev,ev2],limitations:[]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='CAL-02'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['updatedAt aproxima el fin de la ingesta. Las fechas S3 no confirman versiones indexadas ni eliminaciones.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:freshnessAccount.id},scan_id:'demo-freshness-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...freshnessScenarios.map(freshnessCase));

const indexingAccount:Account={id:'demo-indexing',name:'Laboratorio · Cobertura e indexación',state:'unverified'};
accounts.push(indexingAccount);
type IndexInput=[number|null,number|null,number|null,boolean,boolean,string?];
const indexingScenarios:{id:string;title:string;values:IndexInput[];na?:boolean}[]=[
 {id:'all',title:'01 · Todos indexados',values:[[100,100,100,true,true]]},
 {id:'mixed',title:'02 · Indexados, otros estados y desconocidos',values:[[100,75,85,true,true]]},
 {id:'other',title:'03 · Otros estados verificados',values:[[100,0,100,true,true]]},
 {id:'unknown',title:'04 · Ningún estado documental verificable',values:[[100,0,0,true,true,'INSUFFICIENT_EVIDENCE']]},
 {id:'partial-bedrock',title:'05 · Listado de Bedrock parcial',values:[[100,40,50,true,false,'PAGINATION_INCOMPLETE']]},
 {id:'denied-bedrock',title:'06 · Consulta Bedrock denegada',values:[[100,null,null,true,false,'ACCESS_DENIED']]},
 {id:'partial-s3',title:'07 · Listado S3 parcial',values:[[40,25,30,false,true,'PAGINATION_INCOMPLETE']]},
 {id:'denied-s3',title:'08 · Consulta S3 denegada',values:[[null,null,null,false,true,'ACCESS_DENIED']]},
 {id:'multi',title:'09 · Múltiples orígenes',values:[[100,75,85,true,true],[50,50,50,true,true],[30,null,null,true,false,'ACCESS_DENIED']]},
 {id:'empty',title:'10 · Sin PDF elegibles',values:[[0,0,0,true,true]]},
 {id:'na',title:'11 · Fuera del alcance',values:[[null,null,null,false,false]],na:true}
];
function indexingCase(config:typeof indexingScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,values}=config;
 const resources=base.report.resources.filter(r=>!['knowledge_base','data_source','s3_bucket'].includes(r.type));
 const relationships=base.report.relationships.filter(e=>resources.some(r=>r.resource_id===e.from_resource_id)&&resources.some(r=>r.resource_id===e.to_resource_id));
 const evidence:Report['evidence']=[];
 const stamp=new Date(Date.UTC(2026,11,3,21,59-index)).toISOString();
 const units:Unit[]=values.map(([d,i,v,s3Complete,bedrockComplete,reason],j)=>{
  const kb='kb-'+(Math.floor(j/2)+1),source='source-'+(j+1),bucket='s3-'+(j+1);
  if(!resources.some(r=>r.resource_id===kb))resources.push({resource_id:kb,type:'knowledge_base',name:'Base documental '+(Math.floor(j/2)+1),region:'us-east-1'});
  resources.push({resource_id:source,type:'data_source',name:'Origen '+(j+1),region:'us-east-1'},{resource_id:bucket,type:'s3_bucket',name:'Documentos '+(j+1),region:'us-east-1'});
  relationships.push({relationship_id:'index-kb-'+j,from_resource_id:kb,to_resource_id:source,relation_type:'has_data_source',certainty:'verified'},{relationship_id:'index-s3-'+j,from_resource_id:source,to_resource_id:bucket,relation_type:'reads_from_bucket',certainty:'verified'});
  const scope_refs=[kb,source,bucket],ev='index-source-'+j,ev2='index-bedrock-'+j;
  const unknown=d!==null&&v!==null?d-v:null;
  const other=i!==null&&v!==null?v-i:null;
  const issue=reason??null,problem=!s3Complete||!bedrockComplete?issue:null;
  const ratio=(n:number|null,den:number|null)=>n!==null&&den!==null&&den>0?n/den*100:null;
  const indicator=(key:string,value:unknown,status:Status,why:string|null,extra:Record<string,unknown>={})=>({key,value,status:config.na?'NOT_APPLICABLE':status,reason_codes:config.na?['OUT_OF_SCOPE']:why?[why]:[],evidence_refs:config.na?[]:[ev,ev2],...extra});
  const ratioIndicator=(key:string,n:number|null,den:number|null,err:string|null)=>indicator(key,err?null:ratio(n,den),err?N:den===0?'NOT_APPLICABLE':n===null||den===null?N:M,err??(den===0?'ZERO_DENOMINATOR':null),{unit:'percent',numerator:n,denominator:den});
  const indicators=[indicator('status_verified_count',v,v===null?N:problem?P:M,problem),ratioIndicator('verified_pct',v,d,problem),ratioIndicator('indexed_pct_of_verified',i,v,problem),ratioIndicator('indexed_minimum_pct_of_eligible',i,d,s3Complete&&i!==null?null:problem)];
  if(d&&v===0||d&&v===null)indicators.push(indicator('document_status_available',null,N,issue??'INSUFFICIENT_EVIDENCE'));
  const status:Status=config.na?'NOT_APPLICABLE':indicators.every(x=>x.status===N)?N:indicators.some(x=>x.status===N||x.status===P)?P:M;
  if(!config.na)evidence.push({evidence_id:ev,service:'s3',operation:'list_objects_v2',scope_refs,outcome:s3Complete?'success':'error',pagination_complete:s3Complete},{evidence_id:ev2,service:'bedrock-agent',operation:'list_knowledge_base_documents',scope_refs,outcome:bedrockComplete?'success':'error',pagination_complete:bedrockComplete});
  const facts=config.na?{}:{source_ref:source,eligible_pdf_count:d,indexed_count:i,status_verified_count:v,status_unknown_count:unknown,status_counts:other===null||unknown===null?null:{INDEXED:i,...(other>0?{FAILED:other}:{}),UNKNOWN:unknown},source_listing_complete:d===null?null:s3Complete,bedrock_listing_complete:bedrockComplete,filters_resolved:d===null?null:true,unmatched_bedrock_count:v===null?null:0,document_status_sample:v===null?null:Array.from({length:Math.min(d??0,5)},(_,k)=>({document_ref:'pdf-demo-'+j+'-'+k,status:k<(i??0)?'INDEXED':k<v?'FAILED':null,updated_at:k<v?stamp:null}))};
  return {unit_id:'index-'+id+'-'+j,scope_refs,status,facts,indicators,reason_codes:[...new Set(indicators.flatMap(x=>x.reason_codes))],evidence_refs:config.na?[]:[ev,ev2],limitations:[]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='CAL-04'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['Un PDF sin estado verificable permanece UNKNOWN. No hay prueba de extracción o recuperación.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:indexingAccount.id},scan_id:'demo-indexing-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...indexingScenarios.map(indexingCase));

const ingestionAccount:Account={id:'demo-ingestion',name:'Laboratorio · Fiabilidad de ingestas',state:'unverified'};
accounts.push(ingestionAccount);
type JobSpec=[string,number|null,number|null];
type IngestionInput={jobs:JobSpec[]|null;complete:boolean;issue?:string};
const ingestionScenarios:{id:string;title:string;origins:IngestionInput[];na?:boolean}[]=[
 {id:'all',title:'01 · Ingestas completas sin errores',origins:[{jobs:[['COMPLETE',100,0],['COMPLETE',50,0]],complete:true}]},
 {id:'doc-errors',title:'02 · Ingestas completas con errores documentales',origins:[{jobs:[['COMPLETE',100,5],['COMPLETE',50,2]],complete:true}]},
 {id:'mixed',title:'03 · Ejecuciones de distintos estados',origins:[{jobs:[['COMPLETE',100,5],['FAILED',50,10],['STOPPED',10,0],['IN_PROGRESS',null,null]],complete:true}]},
 {id:'failed',title:'04 · Ejecuciones fallidas',origins:[{jobs:[['FAILED',20,20],['FAILED',30,30]],complete:true}]},
 {id:'empty',title:'05 · Sin ejecuciones en la ventana',origins:[{jobs:[],complete:true}]},
 {id:'active',title:'06 · Solo ingestas activas',origins:[{jobs:[['STARTING',null,null],['IN_PROGRESS',null,null]],complete:true}]},
 {id:'missing-stats',title:'07 · Estadísticas documentales no disponibles',origins:[{jobs:[['COMPLETE',null,null],['COMPLETE',100,3]],complete:true}]},
 {id:'partial',title:'08 · Historial parcial',origins:[{jobs:[['COMPLETE',100,2],['FAILED',20,3]],complete:false,issue:'PAGINATION_INCOMPLETE'}]},
 {id:'denied',title:'09 · Consulta denegada',origins:[{jobs:null,complete:false,issue:'ACCESS_DENIED'}]},
 {id:'multi',title:'10 · Múltiples orígenes',origins:[{jobs:[['COMPLETE',100,0]],complete:true},{jobs:[['FAILED',50,10]],complete:true},{jobs:null,complete:false,issue:'ACCESS_DENIED'}]},
 {id:'na',title:'11 · Fuera del alcance',origins:[{jobs:null,complete:false}],na:true}
];
function ingestionCase(config:typeof ingestionScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,origins}=config;
 const resources=base.report.resources.filter(r=>!['knowledge_base','data_source','s3_bucket'].includes(r.type));
 const relationships=base.report.relationships.filter(e=>resources.some(r=>r.resource_id===e.from_resource_id)&&resources.some(r=>r.resource_id===e.to_resource_id));
 const evidence:Report['evidence']=[];
 const scanTime=Date.UTC(2026,11,3,22,59-index),stamp=new Date(scanTime).toISOString();
 const window={from:new Date(scanTime-30*86400000).toISOString(),to:stamp};
 const units:Unit[]=origins.map(({jobs:specs,complete,issue},j)=>{
  const kb='kb-'+(Math.floor(j/2)+1),source='source-'+(j+1),bucket='s3-'+(j+1);
  if(!resources.some(r=>r.resource_id===kb))resources.push({resource_id:kb,type:'knowledge_base',name:'Base documental '+(Math.floor(j/2)+1),region:'us-east-1'});
  resources.push({resource_id:source,type:'data_source',name:'Origen '+(j+1),region:'us-east-1'},{resource_id:bucket,type:'s3_bucket',name:'Documentos '+(j+1),region:'us-east-1'});
  relationships.push({relationship_id:'ing-kb-'+j,from_resource_id:kb,to_resource_id:source,relation_type:'has_data_source',certainty:'verified'},{relationship_id:'ing-s3-'+j,from_resource_id:source,to_resource_id:bucket,relation_type:'reads_from_bucket',certainty:'verified'});
  const scope_refs=[kb,source,bucket],ev='ing-history-'+j;
  const jobs=specs?.map(([status,scanned,failed],i)=>{const terminal=['COMPLETE','FAILED','STOPPED'].includes(status),start=scanTime-(i+1)*86400000;return {job_id:'ingestion-'+j+'-'+i,status,started_at:new Date(start).toISOString(),finished_at:terminal?new Date(start+3600000).toISOString():null,duration_seconds:terminal?3600:null,statistics:scanned===null||failed===null?null:{numberOfDocumentsScanned:scanned,numberOfDocumentsFailed:failed},failure_reasons:status==='FAILED'?['MOTIVO_LIBRE_OMITIDO']:[]}})??null;
  const count=(state:string)=>jobs?.filter(x=>x.status===state).length??null;
  const c=count('COMPLETE'),f=count('FAILED'),comparable=jobs?.filter(x=>['COMPLETE','FAILED','STOPPED'].includes(x.status)&&x.statistics!==null)??[];
  const scanned=comparable.length?comparable.reduce((n,x)=>n+x.statistics!.numberOfDocumentsScanned,0):null,failed=comparable.length?comparable.reduce((n,x)=>n+x.statistics!.numberOfDocumentsFailed,0):null;
  const statsUnknown=jobs?.filter(x=>x.status==='COMPLETE'&&x.statistics===null).length??null;
  const err=issue??null;
  const indicator=(key:string,value:unknown,status:Status,why:string|null,extra:Record<string,unknown>={})=>({key,value,status:config.na?'NOT_APPLICABLE':status,reason_codes:config.na?['OUT_OF_SCOPE']:why?[why]:[],evidence_refs:config.na?[]:[ev],...extra});
  const ratio=(key:string,n:number|null,d:number|null,why:string|null)=>indicator(key,!why&&n!==null&&d!==null&&d>0?n/d*100:null,why?N:d===0?'NOT_APPLICABLE':n===null||d===null?N:M,why??(d===0?'ZERO_DENOMINATOR':null),{unit:'percent',numerator:n,denominator:d});
  const indicators=[indicator('jobs_in_window',jobs?.length??null,jobs===null?N:err?P:M,err),ratio('complete_execution_pct',c,c===null||f===null?null:c+f,err),jobs?.length===0&&complete?indicator('document_errors_pct_in_comparable_executions',null,'NOT_APPLICABLE','ZERO_DENOMINATOR',{unit:'percent',coverage:{comparable_jobs_count:0}}):ratio('document_errors_pct_in_comparable_executions',failed,scanned,jobs?.length&&!comparable.length?'STATISTICS_UNAVAILABLE':err)];
  if(statsUnknown)indicators.push(indicator('job_details_complete',null,N,'STATISTICS_UNAVAILABLE'));
  const status:Status=config.na?'NOT_APPLICABLE':aggregate(indicators as unknown as Unit[]);
  if(!config.na)evidence.push({evidence_id:ev,service:'bedrock-agent',operation:'list_ingestion_jobs',scope_refs,outcome:complete?'success':'error',pagination_complete:complete,error_code:err});
  const facts=config.na?{}:{window,history_complete:jobs===null?null:complete,jobs,status_counts:jobs===null?null:Object.fromEntries([...new Set(jobs.map(x=>x.status))].map(s=>[s,count(s)])),complete_with_doc_errors:jobs?.filter(x=>x.status==='COMPLETE'&&(x.statistics?.numberOfDocumentsFailed??0)>0).length??null,complete_without_doc_errors:jobs?.filter(x=>x.status==='COMPLETE'&&x.statistics?.numberOfDocumentsFailed===0).length??null,complete_stats_unknown:statsUnknown,comparable_jobs_count:jobs===null?null:comparable.length,scanned_sum:scanned,failed_sum:failed,recurring_reasons:jobs===null?null:f?[{reason:'MOTIVO_LIBRE_OMITIDO',count:f}]:[],active_count:jobs?.filter(x=>['STARTING','IN_PROGRESS','STOPPING'].includes(x.status)).length??null,stopped_count:count('STOPPED')};
  return {unit_id:'ing-'+id+'-'+j,scope_refs,status,facts,indicators,reason_codes:[...new Set(indicators.flatMap(x=>x.reason_codes))],evidence_refs:config.na?[]:[ev],limitations:[]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='CAL-07'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['Las estadísticas se suman por ejecución, no por documentos únicos.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:ingestionAccount.id},scan_id:'demo-ingestion-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...ingestionScenarios.map(ingestionCase));

const vectorAccount:Account={id:'demo-vector',name:'Laboratorio · Salud del índice vectorial',state:'unverified'};
accounts.push(vectorAccount);
type VectorSpec={type:'S3_VECTORS'|'AOSS'|'MANAGED';compatibility:'match'|'mismatch'|'unknown'|'not_applicable';presence?:string;metrics?:'observed'|'empty'|'denied';denied?:boolean};
const vectorScenarios:{id:string;title:string;specs:VectorSpec[];na?:boolean}[]=[
 {id:'match',title:'01 · S3 Vectors con configuración coincidente',specs:[{type:'S3_VECTORS',compatibility:'match',presence:'nonempty'}]},
 {id:'mismatch',title:'02 · Dimensiones distintas',specs:[{type:'S3_VECTORS',compatibility:'mismatch',presence:'nonempty'}]},
 {id:'empty',title:'03 · Índice vacío observado',specs:[{type:'S3_VECTORS',compatibility:'match',presence:'empty'}]},
 {id:'partial',title:'04 · Configuración conocida, presencia no verificada',specs:[{type:'S3_VECTORS',compatibility:'match',presence:'unknown'}]},
 {id:'unknown',title:'05 · Compatibilidad sin verificar',specs:[{type:'S3_VECTORS',compatibility:'unknown',presence:'nonempty'}]},
 {id:'aoss',title:'06 · OpenSearch con métricas disponibles',specs:[{type:'AOSS',compatibility:'match',metrics:'observed'}]},
 {id:'aoss-no-metrics',title:'07 · OpenSearch sin datos de métricas',specs:[{type:'AOSS',compatibility:'match',metrics:'empty'}]},
 {id:'managed',title:'08 · Knowledge Base administrada',specs:[{type:'MANAGED',compatibility:'not_applicable',metrics:'observed'}]},
 {id:'managed-denied',title:'09 · Administrada sin métricas verificables',specs:[{type:'MANAGED',compatibility:'not_applicable',metrics:'denied'}]},
 {id:'mixed',title:'10 · Tecnologías y configuraciones mixtas',specs:[{type:'S3_VECTORS',compatibility:'match',presence:'nonempty'},{type:'S3_VECTORS',compatibility:'mismatch',presence:'nonempty'},{type:'S3_VECTORS',compatibility:'unknown',presence:'nonempty'},{type:'AOSS',compatibility:'match',metrics:'observed'},{type:'AOSS',compatibility:'match',metrics:'observed'},{type:'MANAGED',compatibility:'not_applicable',metrics:'observed'}]},
 {id:'denied',title:'11 · Consultas del índice denegadas',specs:[{type:'S3_VECTORS',compatibility:'unknown',denied:true}]},
 {id:'na',title:'12 · Fuera del alcance',specs:[{type:'MANAGED',compatibility:'not_applicable'}],na:true}
];
function vectorCase(config:typeof vectorScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,specs}=config;
 const resources=base.report.resources.filter(r=>!['knowledge_base','data_source','s3_bucket','vector_bucket','vector_index','aoss_collection'].includes(r.type));
 const relationships=base.report.relationships.filter(e=>resources.some(r=>r.resource_id===e.from_resource_id)&&resources.some(r=>r.resource_id===e.to_resource_id));
 const evidence:Report['evidence']=[];
 const stamp=new Date(Date.UTC(2026,11,3,23,59-index)).toISOString();
 const units:Unit[]=specs.map((s,j)=>{
  const kb='kb-'+(j+1),store='storage-'+(j+1),idx='index-'+(j+1),managed=s.type==='MANAGED';
  resources.push({resource_id:kb,type:'knowledge_base',name:'Base documental '+(j+1),region:'us-east-1'});
  if(!managed){resources.push({resource_id:store,type:s.type==='AOSS'?'aoss_collection':'vector_bucket',name:'Almacenamiento '+(j+1),region:'us-east-1'},{resource_id:idx,type:'vector_index',name:'Índice '+(j+1),region:'us-east-1'});relationships.push({relationship_id:'vec-store-'+j,from_resource_id:kb,to_resource_id:store,relation_type:'uses_vector_storage',certainty:'verified'},{relationship_id:'vec-index-'+j,from_resource_id:store,to_resource_id:idx,relation_type:'contains_index',certainty:'verified'})}
  const scope_refs=managed?[kb]:[kb,store,idx],ev='vec-config-'+j,ev2='vec-data-'+j;
  const expected=managed?null:1024,actual=managed||s.compatibility==='unknown'||s.denied?null:s.compatibility==='mismatch'?512:1024;
  const metricRows=s.metrics==='denied'||!s.metrics?null:[{namespace:managed?'AWS/Bedrock/KnowledgeBases':'AWS/AOSS',name:managed?'Invocations':'SearchableDocuments',statistic:'Sum',unit:'Count',granularity:managed?'knowledge_base':'index',period_seconds:managed?86400:60,datapoints:s.metrics==='observed'?[{timestamp:stamp,value:managed?25:400}]:[],coverage:s.metrics==='observed'?'observed':'no_datapoints'}];
  const indicator=(key:string,value:unknown,status:Status,why:string|null,refs:string[])=>({key,value,status:config.na?'NOT_APPLICABLE':status,reason_codes:config.na?['OUT_OF_SCOPE']:why?[why]:[],evidence_refs:config.na?[]:refs});
  const indicators=[indicator('index_configuration_observed',managed||s.denied?null:true,managed?'NOT_APPLICABLE':s.denied?N:M,managed?'UNSUPPORTED_CAPABILITY':s.denied?'ACCESS_DENIED':null,[ev]),indicator('compatibility',s.compatibility==='unknown'?null:s.compatibility,managed?'NOT_APPLICABLE':s.compatibility==='unknown'?N:M,s.compatibility==='unknown'?'FIELD_NOT_EXPOSED':null,[ev])];
  if(s.type==='S3_VECTORS')indicators.push(indicator('presence',s.presence==='nonempty'||s.presence==='empty'?s.presence:null,s.presence==='nonempty'||s.presence==='empty'?M:N,s.presence==='nonempty'||s.presence==='empty'?null:'ACCESS_DENIED',[ev2]));
  else {if(s.type==='AOSS')indicators.push(indicator('collection_reported_state','ACTIVE',M,null,[ev]));indicators.push(indicator('historical_metric_series',s.metrics==='observed'?1:null,s.metrics==='observed'?M:N,s.metrics==='observed'?null:s.metrics==='denied'?'ACCESS_DENIED':'NO_DATAPOINTS',[ev2]));if(s.type==='AOSS'&&s.metrics==='observed')indicators.push(indicator('searchable_documents_observed',400,M,null,[ev2]));}
  const status:Status=config.na?'NOT_APPLICABLE':aggregate(indicators as unknown as Unit[]);
  if(!config.na)evidence.push({evidence_id:ev,service:managed?'bedrock-agent':s.type==='AOSS'?'aoss':'s3vectors',operation:managed?'get_knowledge_base':s.type==='AOSS'?'batch_get_collection':'get_index',scope_refs,outcome:s.denied?'error':'success'},{evidence_id:ev2,service:s.type==='S3_VECTORS'?'s3vectors':'cloudwatch',operation:s.type==='S3_VECTORS'?'list_vectors':'get_metric_data',scope_refs,outcome:s.denied||s.metrics==='denied'||s.presence==='unknown'?'error':'success'});
  return {unit_id:'vec-'+id+'-'+j,scope_refs,status,facts:config.na?{}:{storage_type:s.type,storage_ref:managed?kb:store,index_ref:managed?null:idx,reported_state:managed||s.type==='AOSS'?'ACTIVE':null,configuration:managed||s.denied?null:{dimension:actual,data_type:actual===null?null:'float32',distance_metric:s.type==='S3_VECTORS'?'cosine':null},expected_dimensions:expected,observed_dimensions:actual,expected_data_type:managed?null:'FLOAT32',observed_data_type:actual===null?null:'float32',compatibility:s.compatibility,presence:managed?'not_exposed':s.presence??'unknown',count:s.type==='AOSS'&&s.metrics==='observed'?{value:400,meaning:'AOSS SearchableDocuments (Sum de 60 segundos)',granularity:'index',observed_at:stamp}:null,metrics:metricRows,direct_visibility:!managed&&!s.denied},indicators,reason_codes:[...new Set(indicators.flatMap(x=>x.reason_codes))],evidence_refs:config.na?[]:[ev,ev2],limitations:[]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='CAL-08'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['Managed KB expone métricas indirectas. Las series de AOSS no se convierten en un conteo de vectores.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:vectorAccount.id},scan_id:'demo-vector-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...vectorScenarios.map(vectorCase));

const encryptionAccount:Account={id:'demo-encryption',name:'Laboratorio · Cifrado y claves',state:'unverified'};
accounts.push(encryptionAccount);
type CryptoSpec={management:'customer_managed'|'aws_managed'|'service_owned'|'unknown';algorithm:string|null;status:Status;configured?:boolean|null};
const cryptoScenarios:{id:string;title:string;specs:CryptoSpec[];key?:boolean}[]=[
 {id:'aws',title:'01 · Gestión AWS y del servicio',specs:[{management:'service_owned',algorithm:'AES256',status:M},{management:'aws_managed',algorithm:'aws:kms',status:M}],key:true},
 {id:'customer',title:'02 · Claves gestionadas por cliente',specs:[{management:'customer_managed',algorithm:'aws:kms',status:M},{management:'customer_managed',algorithm:'SSE-KMS',status:M}],key:true},
 {id:'mixed',title:'03 · Gestión mixta',specs:[{management:'customer_managed',algorithm:'aws:kms',status:M},{management:'service_owned',algorithm:'AES256',status:M},{management:'aws_managed',algorithm:'SSE-KMS',status:M},{management:'unknown',algorithm:'SSE-KMS',status:P}],key:true},
 {id:'partial',title:'04 · Algoritmo conocido y gestión desconocida',specs:[{management:'unknown',algorithm:'aws:kms',status:P}]},
 {id:'denied',title:'05 · Consultas denegadas',specs:[{management:'unknown',algorithm:null,status:N},{management:'unknown',algorithm:null,status:N}]},
 {id:'absent',title:'06 · Configuración no observada (ausencia confirmada)',specs:[{management:'unknown',algorithm:null,status:M,configured:false}]},
 {id:'na',title:'07 · Fuera del alcance',specs:[{management:'unknown',algorithm:null,status:'NOT_APPLICABLE'}]}
];
function encryptionCase(config:typeof cryptoScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,specs}=config;
 const resources=base.report.resources.filter(r=>!['s3_bucket','vector_bucket','vector_index','kms_key'].includes(r.type));
 const relationships=base.report.relationships.filter(e=>resources.some(r=>r.resource_id===e.from_resource_id)&&resources.some(r=>r.resource_id===e.to_resource_id));
 const evidence:Report['evidence']=[];
 const stamp=new Date(Date.UTC(2026,11,3,23,39-index)).toISOString();
 const units:Unit[]=[];
 const add=(scope_refs:string[],facts:Record<string,any>,status:Status,key:string,value:unknown,reason:string|null,ev:string)=>{
  units.push({unit_id:'crypto-'+id+'-'+units.length,scope_refs,status,facts,indicators:[{key,value,status,reason_codes:reason?[reason]:[],evidence_refs:[ev]}],reason_codes:reason?[reason]:[],evidence_refs:[ev],limitations:[]});
 };
 specs.forEach((s,j)=>{
  const ref='crypto-store-'+j,ev='crypto-config-'+j,keyRef=s.management==='customer_managed'||s.management==='aws_managed'?'crypto-key-'+j:null;
  resources.push({resource_id:ref,type:j%2?'vector_bucket':'s3_bucket',name:j%2?'Almacenamiento vectorial '+(j+1):'Documentos S3 '+(j+1),region:'us-east-1'});
  const reason=s.status===N?'ACCESS_DENIED':s.status===P?'FIELD_NOT_EXPOSED':s.status==='NOT_APPLICABLE'?'OUT_OF_SCOPE':s.configured===false?'ABSENT_CONFIRMED':null;
  const configured=s.configured!==undefined?s.configured:s.algorithm!==null?true:null;
  if(keyRef){
   resources.push({resource_id:keyRef,type:'kms_key',name:'Clave '+(j+1),region:'us-east-1'});
   relationships.push({relationship_id:'crypto-key-link-'+j,from_resource_id:ref,to_resource_id:keyRef,relation_type:'encrypted_with',certainty:'verified'});
   if(config.key){const e='crypto-key-evidence-'+j;add([keyRef],{resource_ref:keyRef,encryption_scope:'key',algorithm:null,key_ref:keyRef,key_management:s.management,key_details:{state:'Enabled',enabled:true,origin:'AWS_KMS',key_spec:'SYMMETRIC_DEFAULT',key_usage:'ENCRYPT_DECRYPT',rotation_supported:true,rotation_enabled:true,policy_summary:s.management==='customer_managed'?[]:null,grants_summary:s.management==='customer_managed'?[]:null}},M,'key_state','Enabled',null,e);evidence.push({evidence_id:e,service:'kms',operation:'describe_key',scope_refs:[keyRef],outcome:'success'});}
  }
  add([ref],{resource_ref:ref,encryption_scope:'storage',algorithm:s.algorithm,encryption_configured:configured,key_ref:keyRef,key_management:s.management,key_details:null,object_sample:null,configured_rules:s.algorithm?[{SSEAlgorithm:s.algorithm,KMSMasterKeyID:keyRef}]:s.configured===false?[]:null},s.status,'encryption_configuration_observed',configured,reason,ev);
  evidence.push({evidence_id:ev,service:j%2?'s3vectors':'s3',operation:j%2?'get_vector_bucket':'get_bucket_encryption',scope_refs:[ref],outcome:s.status===N?'error':'success'});
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='SEG-01-06'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['La configuración predeterminada no acredita el cifrado histórico de cada objeto.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:encryptionAccount.id},scan_id:'demo-encryption-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...cryptoScenarios.map(encryptionCase));

const transportAccount:Account={id:'demo-transport',name:'Laboratorio · Transporte seguro',state:'unverified'};
accounts.push(transportAccount);
type TransportSpec={policy:boolean|null;deny:boolean|null;bucket:boolean|null;objects:boolean|null;tls?:boolean;na?:boolean};
const transportScenarios:{id:string;title:string;specs:TransportSpec[]}[]=[
 {id:'full',title:'01 · Denegación en bucket y objetos',specs:[{policy:true,deny:true,bucket:true,objects:true}]},
 {id:'objects-only',title:'02 · Denegación observada solo para objetos',specs:[{policy:true,deny:true,bucket:false,objects:true}]},
 {id:'bucket-only',title:'03 · Denegación observada solo para bucket',specs:[{policy:true,deny:true,bucket:true,objects:false}]},
 {id:'policy-no-deny',title:'04 · Política sin denegación explícita',specs:[{policy:true,deny:false,bucket:false,objects:false}]},
 {id:'no-policy',title:'05 · Ausencia de política confirmada',specs:[{policy:false,deny:false,bucket:false,objects:false}]},
 {id:'tls',title:'06 · Restricción de versión TLS observada',specs:[{policy:true,deny:false,bucket:false,objects:false,tls:true}]},
 {id:'denied',title:'07 · Consulta de política denegada',specs:[{policy:null,deny:null,bucket:null,objects:null}]},
 {id:'mixed',title:'08 · Múltiples buckets',specs:[{policy:true,deny:true,bucket:true,objects:true},{policy:true,deny:true,bucket:false,objects:true},{policy:true,deny:false,bucket:false,objects:false},{policy:false,deny:false,bucket:false,objects:false},{policy:null,deny:null,bucket:null,objects:null}]},
 {id:'na',title:'09 · Fuera del alcance',specs:[{policy:null,deny:null,bucket:null,objects:null,na:true}]}
];
function transportCase(config:typeof transportScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,specs}=config;
 const resources=base.report.resources.filter(r=>r.type!=='s3_bucket');
 const relationships=base.report.relationships.filter(e=>resources.some(r=>r.resource_id===e.from_resource_id)&&resources.some(r=>r.resource_id===e.to_resource_id));
 const evidence:Report['evidence']=[];
 const stamp=new Date(Date.UTC(2026,11,3,23,19-index)).toISOString();
 const units:Unit[]=specs.map((s,j)=>{
  const ref='transport-bucket-'+j,ev='transport-policy-'+j,arn='arn:aws:s3:::demo-bucket-'+j;
  resources.push({resource_id:ref,type:'s3_bucket',name:'Documentos S3 '+(j+1),region:'us-east-1'});
  relationships.push({relationship_id:'transport-source-'+j,from_resource_id:'source-1',to_resource_id:ref,relation_type:'reads_from_bucket',certainty:'verified'});
  const status:Status=s.na?'NOT_APPLICABLE':s.deny===null?N:M;
  const reasons=s.na?['OUT_OF_SCOPE']:s.deny===null?['ACCESS_DENIED']:s.policy===false?['ABSENT_CONFIRMED']:[];
  const scope_refs=[ref];
  const statements=s.deny===null?null:s.deny?[{statement_ref:'statement-1',actions:[...(s.bucket?['s3:ListBucket']:[]),...(s.objects?['s3:GetObject']:[])],resource_refs:[...(s.bucket?[arn]:[]),...(s.objects?[arn+'/*']:[])],principals_summary:'*',condition_summary:[{operator:'Bool',key:'aws:SecureTransport',value:'false'}],coverage_scope:'ver condiciones y recursos de la sentencia',exceptions:[]}]:[];
  const tls=s.deny===null?null:s.tls?[{statement_ref:'statement-2',operator:'NumericLessThan',value:1.2}]:[];
  if(!s.na)evidence.push({evidence_id:ev,service:'s3',operation:'get_bucket_policy',scope_refs,outcome:s.deny===null?'error':s.policy===false?'absent':'success'});
  return {unit_id:'transport-'+id+'-'+j,scope_refs,status,facts:s.na?{}:{policy_present:s.policy,secure_transport_deny_statements:statements,bucket_scope_covered:s.bucket,object_scope_covered:s.objects,tls_version_restrictions:tls,interpretation:s.deny===null?'indeterminate':s.deny?'explicit_deny_identified':'no_explicit_deny_identified',native_transport_context:null},indicators:[{key:'explicit_transport_deny_observed',value:s.deny,status,reason_codes:reasons,evidence_refs:s.na?[]:[ev]}],reason_codes:reasons,evidence_refs:s.na?[]:[ev],limitations:[]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='SEG-02'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['La política no describe tráfico real.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:transportAccount.id},scan_id:'demo-transport-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...transportScenarios.map(transportCase));

const exposureAccount:Account={id:'demo-exposure',name:'Laboratorio · Exposición pública',state:'unverified'};
accounts.push(exposureAccount);
type ExposureSpec={type:'s3_bucket'|'aoss_collection'|'vector_bucket'|'knowledge_base';flags?:(boolean|null)[];publicPolicy?:boolean|null;policy?:boolean|null;network?:string;native?:boolean;status:Status};
const exposureScenarios:{id:string;title:string;specs:ExposureSpec[]}[]=[
 {id:'blocked',title:'01 · S3 con bloqueo completo',specs:[{type:'s3_bucket',flags:[true,true,true,true],publicPolicy:false,policy:true,status:M}]},
 {id:'partial-block',title:'02 · S3 con bloqueos mixtos',specs:[{type:'s3_bucket',flags:[true,false,true,false],publicPolicy:false,policy:true,status:M}]},
 {id:'unblocked',title:'03 · S3 sin bloqueo y sin política',specs:[{type:'s3_bucket',flags:[false,false,false,false],policy:false,publicPolicy:null,status:M}]},
 {id:'public-blocked',title:'04 · Política pública y bloqueo completo',specs:[{type:'s3_bucket',flags:[true,true,true,true],policy:true,publicPolicy:true,status:M}]},
 {id:'unknown-block',title:'05 · Bloqueos parcialmente verificables',specs:[{type:'s3_bucket',flags:[true,true,null,null],policy:true,publicPolicy:false,status:P}]},
 {id:'denied',title:'06 · Consultas denegadas',specs:[{type:'s3_bucket',status:N},{type:'aoss_collection',status:N}]},
 {id:'network-public',title:'07 · OpenSearch con regla pública',specs:[{type:'aoss_collection',network:'public_rule_observed',status:M}]},
 {id:'network-private',title:'08 · OpenSearch con reglas restringidas',specs:[{type:'aoss_collection',network:'restricted_rules_observed',status:M}]},
 {id:'native',title:'09 · S3 Vectors con bloqueo nativo',specs:[{type:'vector_bucket',native:true,policy:false,status:M}]},
 {id:'managed',title:'10 · Knowledge Base administrada',specs:[{type:'knowledge_base',policy:true,status:M}]},
 {id:'mixed',title:'11 · Tecnologías mixtas',specs:[{type:'s3_bucket',flags:[true,true,true,true],publicPolicy:true,policy:true,status:M},{type:'s3_bucket',flags:[true,false,true,false],publicPolicy:false,policy:true,status:M},{type:'s3_bucket',flags:[false,false,false,false],policy:false,status:M},{type:'s3_bucket',status:N},{type:'aoss_collection',network:'public_rule_observed',status:M},{type:'aoss_collection',network:'restricted_rules_observed',status:M},{type:'vector_bucket',native:true,policy:false,status:M},{type:'knowledge_base',policy:true,status:M}]},
 {id:'na',title:'12 · Fuera del alcance',specs:[{type:'knowledge_base',status:'NOT_APPLICABLE'}]}
];
function exposureCase(config:typeof exposureScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,specs}=config;
 const resources=base.report.resources.filter(r=>!['s3_bucket','vector_bucket','vector_index','aoss_collection'].includes(r.type));
 const relationships=base.report.relationships.filter(e=>resources.some(r=>r.resource_id===e.from_resource_id)&&resources.some(r=>r.resource_id===e.to_resource_id));
 const evidence:Report['evidence']=[];
 const stamp=new Date(Date.UTC(2026,11,3,23,9-index)).toISOString(),keys=['BlockPublicAcls','IgnorePublicAcls','BlockPublicPolicy','RestrictPublicBuckets'];
 const units:Unit[]=specs.map((s,j)=>{
  const ref='exposure-'+j,ev='exposure-evidence-'+j,scope_refs=[ref],status=s.status;
  resources.push({resource_id:ref,type:s.type,name:({'s3_bucket':'Bucket documental','aoss_collection':'Colección OpenSearch','vector_bucket':'Bucket vectorial','knowledge_base':'Base administrada'})[s.type]+' '+(j+1),region:'us-east-1'});
  const reason=status===N?'ACCESS_DENIED':status===P?'FIELD_NOT_EXPOSED':status==='NOT_APPLICABLE'?'OUT_OF_SCOPE':null;
  const indicator=(key:string,value:unknown,state:Status=status)=>({key,value,status:state,reason_codes:reason?[reason]:[],evidence_refs:[ev]});
  const combined=Object.fromEntries(keys.map((k,i)=>[k,s.flags?.[i]??null]));
  const facts:Record<string,any>={resource_ref:ref,policy_present:s.policy??null,policy_statements:s.policy===false?[]:null,external_account_refs:s.policy===false?[]:null};
  const indicators=[];
  if(s.type==='s3_bucket'){
   facts.public_access_block={bucket:s.flags?combined:null,account:s.flags?Object.fromEntries(keys.map(k=>[k,false])):null,combined};
   facts.policy_is_public=s.publicPolicy??null;
   facts.object_ownership=status===N?null:'BucketOwnerEnforced';
   facts.acl_grants=status===N?null:[{type:'CanonicalUser',permission:'FULL_CONTROL',group_uri:null}];
   indicators.push(indicator('bucket_public_access_block',facts.public_access_block.bucket),indicator('account_public_access_block',facts.public_access_block.account),indicator('policy_present',facts.policy_present),indicator('policy_is_public',facts.policy_is_public));
  }else if(s.type==='aoss_collection'){
   facts.matched_network_exposure=s.network??'indeterminate';
   facts.network_rules=s.network?[{resource_type:'collection_or_index',patterns:['collection/demo'],public_access:s.network==='public_rule_observed',source_vpce:s.network==='restricted_rules_observed'?['vpce-demo']:null,source_services:null}]:null;
   facts.data_access_rules=s.network?[{principals:['role-demo'],permissions:['aoss:ReadDocument'],resource_patterns:['index/demo/*']}]:null;
   indicators.push(indicator('matched_network_rules',s.network?1:null),indicator('matched_data_rules',s.network?1:null));
  }else{
   if(s.type==='vector_bucket')facts.native_public_block=s.native??null;
   indicators.push(indicator('policy_present',facts.policy_present));
  }
  if(status!=='NOT_APPLICABLE')evidence.push({evidence_id:ev,service:s.type==='s3_bucket'?'s3':s.type==='aoss_collection'?'aoss':s.type==='vector_bucket'?'s3vectors':'bedrock-agent',operation:s.type==='s3_bucket'?'get_public_access_block':s.type==='aoss_collection'?'get_security_policy':s.type==='vector_bucket'?'get_vector_bucket_policy':'get_resource_policy',scope_refs,outcome:status===N?'error':'success'});
  return {unit_id:'exp-'+id+'-'+j,scope_refs,status,facts,indicators,reason_codes:reason?[reason]:[],evidence_refs:status==='NOT_APPLICABLE'?[]:[ev],limitations:[]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='SEG-03'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['No se calcula acceso efectivo.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:exposureAccount.id},scan_id:'demo-exposure-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...exposureScenarios.map(exposureCase));

const identityAccount:Account={id:'demo-identity',name:'Laboratorio · Identidades y permisos',state:'unverified'};
accounts.push(identityAccount);
type IdentitySpec={patterns:number;policies:number;complete:boolean;denied?:boolean;boundary?:boolean;na?:boolean};
const identityScenarios:{id:string;title:string;specs:IdentitySpec[]}[]=[
 {id:'explicit',title:'01 · Políticas sin comodines ni exclusiones',specs:[{patterns:0,policies:2,complete:true}]},
 {id:'wildcards',title:'02 · Comodines de acción y recurso',specs:[{patterns:2,policies:2,complete:true}]},
 {id:'exclusions',title:'03 · NotAction y NotResource',specs:[{patterns:2,policies:2,complete:true}]},
 {id:'empty',title:'04 · Rol sin políticas asociadas',specs:[{patterns:0,policies:0,complete:true}]},
 {id:'partial-positive',title:'05 · Consulta parcial con comodines observados',specs:[{patterns:1,policies:2,complete:false}]},
 {id:'partial-zero',title:'06 · Consulta parcial sin comodines observados',specs:[{patterns:0,policies:2,complete:false}]},
 {id:'denied',title:'07 · Consultas denegadas',specs:[{patterns:0,policies:0,complete:false,denied:true}]},
 {id:'boundary',title:'08 · Rol con límite de permisos',specs:[{patterns:1,policies:1,complete:true,boundary:true}]},
 {id:'mixed',title:'09 · Múltiples roles',specs:[{patterns:2,policies:2,complete:true},{patterns:0,policies:1,complete:true},{patterns:0,policies:2,complete:false},{patterns:1,policies:2,complete:false},{patterns:0,policies:0,complete:false,denied:true}]},
 {id:'na',title:'10 · Fuera del alcance',specs:[{patterns:0,policies:0,complete:false,na:true}]}
];
function identityCase(config:typeof identityScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,specs}=config;
 const resources=base.report.resources.filter(r=>r.type!=='iam_role');
 const relationships=base.report.relationships.filter(e=>resources.some(r=>r.resource_id===e.from_resource_id)&&resources.some(r=>r.resource_id===e.to_resource_id));
 const evidence:Report['evidence']=[];
 const stamp=new Date(Date.UTC(2026,11,3,22,39-index)).toISOString();
 const units:Unit[]=specs.map((s,j)=>{
  const ref='identity-role-'+j,ev='identity-evidence-'+j,scope_refs=[ref];
  resources.push({resource_id:ref,type:'iam_role',name:'Rol de ejecución '+(j+1),region:null});
  relationships.push({relationship_id:'identity-link-'+j,from_resource_id:'kb-1',to_resource_id:ref,relation_type:'uses_role',certainty:'verified'});
  const status:Status=s.na?'NOT_APPLICABLE':s.denied?N:s.complete?M:P,reason=s.na?'OUT_OF_SCOPE':s.denied?'ACCESS_DENIED':s.complete?null:'PAGINATION_INCOMPLETE';
  const stmt=(i:number,pattern:boolean)=>({statement_ref:'statement-'+(i+1),effect:'Allow',actions:id==='exclusions'&&pattern?null:[pattern?'s3:Get*':'s3:GetObject'],not_actions:id==='exclusions'&&pattern?['s3:DeleteObject']:null,resource_patterns:pattern&&id!=='exclusions'?'arn:aws:s3:::demo/*':'arn:aws:s3:::demo/document.pdf',not_resources:id==='exclusions'&&pattern?['arn:aws:s3:::demo/private.pdf']:null,principals:null,conditions:{},permissions_categories:['read']});
  const policies=s.denied?null:Array.from({length:s.policies},(_,i)=>({policy_ref:'demo-policy-'+j+'-'+i,type:i%2?'inline':'managed',version:i%2?null:'v1',statements:!s.complete&&i===s.policies-1?null:[stmt(i,i<s.patterns)]}));
  const wildcards=s.denied?null:policies!.flatMap(p=>(p.statements??[]).filter(x=>x.actions?.some(a=>a.includes('*'))||x.not_actions||x.not_resources).map(x=>({policy_ref:p.policy_ref,statement_ref:x.statement_ref,action_wildcard:id!=='exclusions',resource_wildcard:id!=='exclusions',not_action:id==='exclusions',not_resource:id==='exclusions',has_conditions:false})));
  const indicators=['role_observed','trust_policy_observed','policies_observed'].map(key=>({key,value:s.denied?null:key==='policies_observed'?policies?.length??null:true,status:s.na?'NOT_APPLICABLE':s.denied?N:key==='policies_observed'&&!s.complete?P:M,reason_codes:reason?[reason]:[],evidence_refs:s.na?[]:[ev]}));
  if(!s.na)evidence.push({evidence_id:ev,service:'iam',operation:'list_attached_role_policies',scope_refs,outcome:s.denied?'error':'success',pagination_complete:s.complete});
  return {unit_id:'identity-'+id+'-'+j,scope_refs,status,facts:s.na?{}:{role_ref:ref,linked_functions:[],shared_role:null,policies,trust_statements:s.denied?null:[{statement_ref:'statement-1',effect:'Allow',actions:['sts:AssumeRole'],principals:{Service:'bedrock.amazonaws.com'},conditions:{StringEquals:['aws:SourceAccount']}}],permissions_boundary_ref:s.boundary?'arn:aws:iam::123456789012:policy/demo-boundary':null,boundary_statements:s.boundary?[stmt(0,false)]:null,wildcard_statements:wildcards,trust_condition_keys:s.denied?null:['aws:SourceAccount']},indicators,reason_codes:reason?[reason]:[],evidence_refs:s.na?[]:[ev],limitations:[]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='SEG-04'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['No se calcula acceso efectivo.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:identityAccount.id},scan_id:'demo-identity-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...identityScenarios.map(identityCase));

const auditAccount:Account={id:'demo-audit',name:'Laboratorio · Auditoría de actividades',state:'unverified'};
accounts.push(auditAccount);
type AuditSpec={values:(boolean|null)[];type?:string;na?:boolean;trail?:'active'|'inactive'|'none'|'denied'};
const auditScenarios:{id:string;title:string;specs:AuditSpec[]}[]=[
 {id:'full',title:'01 · Gestión y datos cubiertos',specs:[{values:[true,true,true,true],trail:'active'}]},
 {id:'management',title:'02 · Solo eventos de gestión cubiertos',specs:[{values:[true,true,false,false],trail:'active'}]},
 {id:'read',title:'03 · Cobertura de lectura',specs:[{values:[true,false,true,false],trail:'active'}]},
 {id:'none',title:'04 · Sin trails observados',specs:[{values:[false,false,false,false],trail:'none'}]},
 {id:'inactive',title:'05 · Trail inactivo',specs:[{values:[false,false,false,false],trail:'inactive'}]},
 {id:'unknown',title:'06 · Selectores no resueltos',specs:[{values:[true,true,null,null],trail:'active'}]},
 {id:'denied',title:'07 · Consultas denegadas',specs:[{values:[null,null,null,null],trail:'denied'}]},
 {id:'no-data',title:'08 · Sin clase de datos contemplada',specs:[{values:[true,true],type:'vector_index',trail:'active'}]},
 {id:'mixed',title:'09 · Coberturas mixtas',specs:[{values:[true,true,true,true],trail:'active'},{values:[true,true,false,false],trail:'active'},{values:[true,true,null,null],trail:'active'},{values:[true,true],type:'vector_index',trail:'active'},{values:[null,null,null,null],trail:'denied'}]},
 {id:'na',title:'10 · Fuera del alcance',specs:[{values:[],na:true}]}
];
function auditCase(config:typeof auditScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,specs}=config,resources=base.report.resources.filter(r=>!['s3_bucket','vector_index','trail'].includes(r.type));
 const relationships=base.report.relationships.filter(e=>resources.some(r=>r.resource_id===e.from_resource_id)&&resources.some(r=>r.resource_id===e.to_resource_id));
 const evidence:Report['evidence']=[];
 const stamp=new Date(Date.UTC(2026,11,3,22,19-index)).toISOString();
 const units:Unit[]=specs.map((s,j)=>{
  const ref='audit-resource-'+j,tr='audit-trail-'+j,ev='audit-evidence-'+j,scope_refs=[ref],type=s.type??'s3_bucket';
  resources.push({resource_id:ref,type,name:type==='s3_bucket'?'Documentos S3 '+(j+1):'Índice '+(j+1),region:'us-east-1'});
  const status:Status=s.na?'NOT_APPLICABLE':s.values.every(v=>v===null)?N:s.values.some(v=>v===null)?P:M;
  const reason=s.na?'OUT_OF_SCOPE':s.trail==='denied'?'ACCESS_DENIED':status===P?'SELECTOR_SCOPE_UNRESOLVED':null;
  const classes=['management_read','management_write','data_read','data_write'];
  const event_coverage=s.values.map((configured,i)=>({resource_ref:ref,event_category:i<2?'Management':'Data',operation_class:i%2?'write':'read',configured,active_trail_refs:configured===true?[tr]:[],selector_match_reason:configured===true?'selector_covers_entire_class':null,granularity:i<2?'regional':'source_prefixes'}));
  const trails=s.trail==='denied'?null:s.trail==='none'||s.na?[]:[{trail_ref:tr,home_region:'us-east-1',is_multi_region:true,is_organization_trail:false,is_logging:s.trail==='active',integrity_validation_enabled:true,destination_refs:[],last_delivery_at:s.trail==='active'?stamp:null,last_delivery_error:false,selectors:[{type:'EventSelectors',selectors:[{ReadWriteType:s.values[0]===true&&s.values[1]===false?'ReadOnly':'All',IncludeManagementEvents:true,DataResources:s.values[2]===true||s.values[3]===true?[{Type:'AWS::S3::Object',Values:['arn:aws:s3:::demo/']}]:[]}]}]}];
  if(trails?.length)resources.push({resource_id:tr,type:'trail',name:'Trail '+(j+1),region:'us-east-1'});
  if(!s.na)evidence.push({evidence_id:ev,service:'cloudtrail',operation:'get_event_selectors',scope_refs,outcome:s.trail==='denied'?'error':'success'});
  const indicators=s.values.map((v,i)=>({key:classes[i],value:v,status:s.na?'NOT_APPLICABLE':v===null?N:M,reason_codes:v===null&&reason?[reason]:[],evidence_refs:s.na?[]:[ev]}));
  return {unit_id:'audit-'+id+'-'+j,scope_refs,status,facts:s.na?{}:{trails,event_coverage,coverage_scope:'CloudTrail trails observables en la región'},indicators,reason_codes:reason?[reason]:[],evidence_refs:s.na?[]:[ev],limitations:[]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='SEG-07'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['Solo se clasifican selectores de alcance completo.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:auditAccount.id},scan_id:'demo-audit-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...auditScenarios.map(auditCase));

const malwareAccount:Account={id:'demo-malware',name:'Laboratorio · Protección frente a malware',state:'unverified'};
accounts.push(malwareAccount);
type MalwareSpec={coverage:'full'|'partial'|'none'|'unknown';prefixes:string[];plans:({status:string;prefixes:string[]})[]|null;issue?:string;na?:boolean};
const malwareScenarios:{id:string;title:string;specs:MalwareSpec[]}[]=[
 {id:'full',title:'01 · Cobertura completa',specs:[{coverage:'full',prefixes:['docs/'],plans:[{status:'ACTIVE',prefixes:['docs/']}]}]},
 {id:'whole-bucket',title:'02 · Plan para bucket completo',specs:[{coverage:'full',prefixes:['docs/','reports/'],plans:[{status:'ACTIVE',prefixes:['']}]}]},
 {id:'partial',title:'03 · Solo algunos prefijos cubiertos',specs:[{coverage:'partial',prefixes:['docs/','reports/'],plans:[{status:'ACTIVE',prefixes:['docs/']}]}]},
 {id:'none',title:'04 · Sin planes',specs:[{coverage:'none',prefixes:['docs/'],plans:[]}]},
 {id:'outside',title:'05 · Plan fuera del prefijo',specs:[{coverage:'none',prefixes:['docs/'],plans:[{status:'ACTIVE',prefixes:['other/']}]}]},
 {id:'warning',title:'06 · Plan con advertencia',specs:[{coverage:'full',prefixes:['docs/'],plans:[{status:'WARNING',prefixes:['docs/']}]}]},
 {id:'error',title:'07 · Plan en error',specs:[{coverage:'none',prefixes:['docs/'],plans:[{status:'ERROR',prefixes:['docs/']}]}]},
 {id:'denied',title:'08 · Consulta denegada',specs:[{coverage:'unknown',prefixes:['docs/'],plans:null,issue:'ACCESS_DENIED'}]},
 {id:'partial-query',title:'09 · Consulta incompleta',specs:[{coverage:'unknown',prefixes:['docs/','reports/'],plans:[{status:'ACTIVE',prefixes:['docs/']}],issue:'PAGINATION_INCOMPLETE'}]},
 {id:'mixed',title:'10 · Múltiples orígenes',specs:[{coverage:'full',prefixes:['docs/'],plans:[{status:'ACTIVE',prefixes:['']}]},{coverage:'partial',prefixes:['docs/','reports/'],plans:[{status:'ACTIVE',prefixes:['docs/']}]},{coverage:'none',prefixes:['docs/'],plans:[]},{coverage:'unknown',prefixes:['docs/'],plans:null,issue:'ACCESS_DENIED'}]},
 {id:'na',title:'11 · Fuera del alcance',specs:[{coverage:'unknown',prefixes:[],plans:null,na:true}]}
];
function malwareCase(config:typeof malwareScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,specs}=config,resources=base.report.resources.filter(r=>!['data_source','s3_bucket'].includes(r.type));
 const relationships=base.report.relationships.filter(e=>resources.some(r=>r.resource_id===e.from_resource_id)&&resources.some(r=>r.resource_id===e.to_resource_id));
 const evidence:Report['evidence']=[];
 const stamp=new Date(Date.UTC(2026,11,3,22,0-index)).toISOString();
 const kb=resources.find(r=>r.type==='knowledge_base')?.resource_id??'kb-1';
 const units:Unit[]=specs.map((s,j)=>{
  const source='malware-source-'+j,bucket='malware-bucket-'+j,ev='malware-evidence-'+j,scope_refs=[kb,source,bucket];
  resources.push({resource_id:source,type:'data_source',name:'Origen documental '+(j+1),region:'us-east-1'},{resource_id:bucket,type:'s3_bucket',name:'Bucket '+(j+1),region:'us-east-1'});
  relationships.push({relationship_id:'malware-link-'+j,from_resource_id:kb,to_resource_id:source,relation_type:'has_data_source',certainty:'verified'},{relationship_id:'malware-store-'+j,from_resource_id:source,to_resource_id:bucket,relation_type:'reads_from_bucket',certainty:'verified'});
  const status:Status=s.na?'NOT_APPLICABLE':s.plans===null?N:s.issue?P:M,reason=s.na?'OUT_OF_SCOPE':s.issue;
  const plans=s.plans?.map((p,i)=>({plan_ref:'demo-plan-'+j+'-'+i,status:p.status,status_reasons:p.status==='WARNING'?['DEMO_WARNING']:p.status==='ERROR'?['DEMO_ERROR']:[],bucket_ref:bucket,prefix_filters:p.prefixes,tagging_status:'ENABLED'}))??null;
  const indicators=[{key:'relevant_plan_count',value:plans?.length??null,status:s.na?'NOT_APPLICABLE':s.plans===null?N:s.issue?P:M,reason_codes:reason?[reason]:[],evidence_refs:s.na?[]:[ev]},{key:'prefix_coverage',value:s.coverage==='unknown'?null:s.coverage,status:s.na?'NOT_APPLICABLE':s.coverage==='unknown'?N:M,reason_codes:reason?[reason]:[],evidence_refs:s.na?[]:[ev]}];
  if(!s.na)evidence.push({evidence_id:ev,service:'guardduty',operation:'list_malware_protection_plans',scope_refs,outcome:s.plans===null?'error':'success',pagination_complete:!s.issue});
  return {unit_id:'malware-'+id+'-'+j,scope_refs,status,facts:s.na?{}:{service_availability:plans===null?'unknown':'available',plans,relevant_plan_count:plans?.length??null,prefix_coverage:s.coverage,coverage_reason:s.issue??null,source_prefixes:s.prefixes},indicators,reason_codes:reason?[reason]:[],evidence_refs:s.na?[]:[ev],limitations:[]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='SEG-08'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['No se consultan resultados de escaneo.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:malwareAccount.id},scan_id:'demo-malware-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...malwareScenarios.map(malwareCase));

const sensitivityAccount:Account={id:'demo-sensitivity',name:'Laboratorio · Clasificación y sensibilidad',state:'unverified'};
accounts.push(sensitivityAccount);
type SensSpec={tags?:number|null;macie?:'available'|'disabled'|'unknown';findings?:number|null;complete?:boolean;na?:boolean};
const sensitivityScenarios:{id:string;title:string;specs:SensSpec[]}[]=[
 {id:'tags',title:'01 · Claves de clasificación presentes',specs:[{tags:2}]},
 {id:'no-tags',title:'02 · Sin claves de clasificación',specs:[{tags:0}]},
 {id:'tags-denied',title:'03 · Etiquetas sin verificar',specs:[{tags:null}]},
 {id:'findings',title:'04 · Hallazgos de Macie',specs:[{macie:'available',findings:3,complete:true}]},
 {id:'zero',title:'05 · Consulta completa sin hallazgos',specs:[{macie:'available',findings:0,complete:true}]},
 {id:'disabled',title:'06 · Macie deshabilitado',specs:[{macie:'disabled'}]},
 {id:'denied',title:'07 · Macie sin verificar',specs:[{macie:'unknown'}]},
 {id:'partial',title:'08 · Hallazgos parciales',specs:[{macie:'available',findings:2,complete:false}]},
 {id:'partial-zero',title:'09 · Consulta incompleta sin hallazgos',specs:[{macie:'available',findings:0,complete:false}]},
 {id:'mixed',title:'10 · Evidencias mixtas',specs:[{tags:1},{tags:0},{tags:null},{macie:'available',findings:3,complete:true},{macie:'disabled'},{macie:'available',findings:0,complete:true},{macie:'unknown'}]},
 {id:'na',title:'11 · Fuera del alcance',specs:[{na:true}]}
];
function sensitivityCase(config:typeof sensitivityScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,specs}=config,resources=[...base.report.resources],relationships=[...base.report.relationships],evidence:Report['evidence']=[];
 const stamp=new Date(Date.UTC(2026,11,3,21,39-index)).toISOString(),kb=resources.find(r=>r.type==='knowledge_base')?.resource_id??'kb-1';
 const units:Unit[]=specs.map((s,j)=>{
  const ref='sens-resource-'+j,bucket='sens-bucket-'+j,ev='sens-evidence-'+j,isMacie=s.macie!==undefined;
  const scope_refs=isMacie?[kb,ref,bucket]:[ref];
  resources.push({resource_id:ref,type:isMacie?'data_source':'s3_bucket',name:isMacie?'Origen documental '+(j+1):'Bucket '+(j+1),region:'us-east-1'});
  if(isMacie)resources.push({resource_id:bucket,type:'s3_bucket',name:'Bucket documental '+(j+1),region:'us-east-1'});
  const status:Status=s.na?'NOT_APPLICABLE':isMacie?s.macie==='unknown'?N:s.macie==='disabled'||s.complete?M:P:s.tags===null?N:M;
  const reason=s.na?'OUT_OF_SCOPE':status===N?'ACCESS_DENIED':status===P?'PAGINATION_INCOMPLETE':s.macie==='disabled'?'SERVICE_NOT_ENABLED':null;
  const tags=s.tags===null||s.tags===undefined?null:Array.from({length:s.tags},(_,i)=>({resource_ref:ref,key:['Classification','Sensitivity'][i],value:null,match_reason:'nombre de clave indicativo'}));
  const findings=s.findings===undefined||s.findings===null?null:Array.from({length:s.findings},(_,i)=>({finding_ref:'finding-'+j+'-'+i,document_ref:'pdf-'+j+'-'+Math.floor(i/2),type:'SensitiveData:S3Object/Personal',severity:'Medium',occurrence_count:2,updated_at:stamp,detections:[{type:'EMAIL_ADDRESS',occurrence_count:2}]}));
  const macie=isMacie?{availability:s.macie,query_complete:s.complete??null,findings,finding_count:findings?.length??null,unique_documents:findings?new Set(findings.map(r=>r.document_ref)).size:null,occurrences_by_data_type:findings?.length?{EMAIL_ADDRESS:findings.length*2}:findings?{}:null,coverage:s.macie==='available'?{scope:'bucket',observed_value:50,observed_at:stamp}:null}:null;
  const indicators=isMacie?[{key:'macie_available',value:s.macie==='unknown'?null:s.macie==='available',status:s.macie==='unknown'?N:M},{key:'macie_findings_observed',value:findings?.length??null,status:s.macie==='disabled'?'NOT_APPLICABLE':status}]:[{key:'classification_tags_observed',value:tags?.length??null,status}];
  if(!s.na)evidence.push({evidence_id:ev,service:isMacie?'macie2':'s3',operation:isMacie?'list_findings':'get_bucket_tagging',scope_refs,outcome:status===N?'error':'success'});
  return {unit_id:'sens-'+id+'-'+j,scope_refs,status,facts:s.na?{}:{classification_tags:tags,macie},indicators,reason_codes:reason?[reason]:[],evidence_refs:s.na?[]:[ev],limitations:[]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='CUM-01'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:evidence.map(e=>e.evidence_id),limitations:['Cero hallazgos no acredita ausencia de datos sensibles.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:sensitivityAccount.id},scan_id:'demo-sensitivity-'+id,started_at:stamp,finished_at:stamp,resources,relationships,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...sensitivityScenarios.map(sensitivityCase));

const locationAccount:Account={id:'demo-location',name:'Laboratorio · Residencia y localización',state:'unverified'};
accounts.push(locationAccount);
type LocSpec={role:string;region:string|null;certainty:string;ref?:string;country?:string|null};
const locationScenarios:{id:string;title:string;loc:LocSpec[];unresolved?:boolean;na?:boolean;empty?:boolean}[]=[
 {id:'single',title:'01 · Almacenamiento en una región',loc:[{role:'source',region:'us-east-1',certainty:'verified'},{role:'vector_store',region:'us-east-1',certainty:'verified'}]},
 {id:'multi',title:'02 · Almacenamiento multirregión',loc:[{role:'source',region:'us-east-1',certainty:'verified'},{role:'vector_store',region:'eu-west-1',certainty:'verified'}]},
 {id:'replica',title:'03 · Réplica configurada',loc:[{role:'source',region:'us-east-1',certainty:'verified'},{role:'replica',region:'us-west-2',certainty:'configured'}]},
 {id:'backup',title:'04 · Respaldo observado',loc:[{role:'source',region:'us-east-1',certainty:'verified'},{role:'backup',region:'eu-west-1',certainty:'verified'}]},
 {id:'processing',title:'05 · Inferencia con regiones posibles',loc:[{role:'processing',region:'us-east-1',certainty:'potential',ref:'profile'},{role:'processing',region:'us-west-2',certainty:'potential',ref:'profile'}]},
 {id:'unknown',title:'06 · Región sin resolver',loc:[{role:'replica',region:null,certainty:'unresolved'}]},
 {id:'denied',title:'07 · Consulta sin evidencia',loc:[],unresolved:true},
 {id:'empty',title:'08 · Sin destinos adicionales observados',loc:[],empty:true},
 {id:'mixed',title:'09 · Localizaciones y certezas mixtas',loc:[{role:'source',region:'us-east-1',certainty:'verified'},{role:'vector_store',region:'us-east-1',certainty:'verified'},{role:'replica',region:'eu-west-1',certainty:'configured'},{role:'log',region:'us-east-1',certainty:'configured'},{role:'processing',region:'us-west-2',certainty:'potential',ref:'profile'},{role:'replica',region:null,certainty:'unresolved'}],unresolved:true},
 {id:'na',title:'10 · Fuera del alcance',loc:[],na:true}
];
function locationCase(config:typeof locationScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,loc}=config,resources=[...base.report.resources],evidence:Report['evidence']=[];
 const stamp=new Date(Date.UTC(2026,11,3,21,19-index)).toISOString(),kb=resources.find(r=>r.type==='knowledge_base')?.resource_id??'kb-1';
 const units:Unit[]=[];
 const locations=loc.map((l,j)=>{
  const ref='loc-'+(l.ref??j),type=l.role==='processing'?'inference_profile':l.role==='backup'?'backup_vault':l.role==='log'?'log_group':l.role==='vector_store'?'vector_bucket':'s3_bucket';
  if(!resources.some(r=>r.resource_id===ref))resources.push({resource_id:ref,type,name:l.role==='processing'?'Perfil de inferencia':l.role==='backup'?'Bóveda de respaldo':l.role==='log'?'Grupo de logs':l.role==='vector_store'?'Bucket vectorial':l.role==='replica'?'Réplica '+j:'Bucket documental',region:l.role==='processing'?null:l.region});
  const country=l.country??(l.region?.startsWith('us-')?'US':l.region==='eu-west-1'?'IE':null);
  return {resource_ref:ref,role:l.role,region:l.region,country,certainty:l.certainty,location_basis:l.role==='processing'?'GetInferenceProfile':l.role==='replica'?'GetBucketReplication y GetBucketLocation':l.role==='backup'?'AWS Backup':l.role==='log'?'CloudWatch Logs delivery':'ARN o configuración E5'};
 });
 const facts={locations,replication_rules:locations.filter(l=>l.role==='replica').map(l=>({source_ref:locations.find(r=>r.role==='source')?.resource_ref??kb,destination_ref:l.resource_ref,destination_region:l.region,enabled:true,prefix_filter:'docs/',scope_applicability:'overlap'})),backup_destinations:locations.filter(l=>l.role==='backup').map(l=>({resource_ref:l.resource_ref,region:l.region,observed_recovery_point:true})),log_destinations:locations.filter(l=>l.role==='log').map(l=>({destination_ref:l.resource_ref,source_ref:kb,region:l.region})),processing_profiles:locations.some(l=>l.role==='processing')?[{profile_ref:'loc-profile',operation:'embedding',profile_type:'SYSTEM_DEFINED',possible_regions:locations.filter(l=>l.role==='processing').map(l=>l.region)}]:[],geo_edges:[]};
 if(locations.length||config.empty){const status=locations.some(l=>!l.region)?P:M;units.push({unit_id:'location-'+id,scope_refs:[kb,...new Set(locations.map(l=>l.resource_ref))],status,facts,indicators:locations.map(l=>({key:'region',value:l.region,status:l.region?M:N})),evidence_refs:[],reason_codes:status===P?['ASSOCIATION_UNRESOLVED']:[],limitations:[]})}
 if(config.unresolved||config.na)units.push({unit_id:'location-missing-'+id,scope_refs:[kb],status:config.na?'NOT_APPLICABLE':N,facts:{locations:[]},indicators:[],reason_codes:[config.na?'OUT_OF_SCOPE':'ACCESS_DENIED'],evidence_refs:[],limitations:[]});
 const measurements=base.report.measurements.map(m=>m.measurement_id==='CUM-02'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:[],limitations:['La región configurada no acredita tránsito efectivo.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:locationAccount.id},scan_id:'demo-location-'+id,started_at:stamp,finished_at:stamp,resources,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...locationScenarios.map(locationCase));

const retentionAccount:Account={id:'demo-retention',name:'Laboratorio · Retención y ciclo de vida',state:'unverified'};
accounts.push(retentionAccount);
type RetSpec={rules?:number|null;version?:string|null;lock?:boolean|null;backups?:number|null;logs?:('configured'|'indefinite'|'unknown')[]|null;isLogs?:boolean;na?:boolean;deletion?:string};
const retentionScenarios:{id:string;title:string;specs:RetSpec[]}[]=[
 {id:'full',title:'01 · Configuración S3 observada',specs:[{rules:2,version:'Enabled',lock:true,backups:1,deletion:'RETAIN'}]},
 {id:'none',title:'02 · Sin reglas ni controles habilitados',specs:[{rules:0,version:'not_configured',lock:false,backups:0,deletion:'DELETE'}]},
 {id:'suspended',title:'03 · Versionado suspendido',specs:[{rules:1,version:'Suspended',lock:false,backups:0}]},
 {id:'partial',title:'04 · Lecturas parciales',specs:[{rules:1,version:null,lock:null,backups:null}]},
 {id:'denied',title:'05 · Configuración sin verificar',specs:[{rules:null,version:null,lock:null,backups:null}]},
 {id:'logs',title:'06 · Retención de logs configurada',specs:[{isLogs:true,logs:['configured']}]},
 {id:'indefinite',title:'07 · Logs con retención indefinida',specs:[{isLogs:true,logs:['indefinite']}]},
 {id:'logs-unknown',title:'08 · Retención de logs sin verificar',specs:[{isLogs:true,logs:['unknown']}]},
 {id:'mixed',title:'09 · Retención por capas',specs:[{rules:1,version:'Enabled',lock:true,backups:2,deletion:'RETAIN'},{rules:0,version:'Suspended',lock:false,backups:0},{rules:null,version:null,lock:null,backups:null},{isLogs:true,logs:['configured','indefinite']}]},
 {id:'na',title:'10 · Fuera del alcance',specs:[{na:true}]}
];
function retentionCase(config:typeof retentionScenarios[number],index:number):Scan{
 const base=make('real'),{id,title,specs}=config,resources=[...base.report.resources],evidence:Report['evidence']=[];
 const stamp=new Date(Date.UTC(2026,11,3,21,0-index)).toISOString();
 const units:Unit[]=specs.map((s,j)=>{
  const ref='ret-'+j,kb='ret-kb-'+j,bucket='ret-bucket-'+j,scope_refs=s.isLogs?[kb]:[kb,ref,bucket];
  resources.push({resource_id:kb,type:'knowledge_base',name:'Knowledge Base '+(j+1),region:'us-east-1'});
  if(!s.isLogs)resources.push({resource_id:ref,type:'data_source',name:'Origen documental '+(j+1),region:'us-east-1'},{resource_id:bucket,type:'s3_bucket',name:'Bucket '+(j+1),region:'us-east-1'});
  const rules=s.rules===null||s.rules===undefined?null:Array.from({length:s.rules},(_,i)=>({rule_ref:'rule-'+i,enabled:i===0,filters:{Prefix:'docs/'},expiration:{Days:365},transitions:[{Days:90,StorageClass:'GLACIER'}]}));
  const backups=s.backups===null||s.backups===undefined?null:Array.from({length:s.backups},(_,i)=>({recovery_point_ref:'ret-backup-'+j+'-'+i,delete_after_days:45,move_to_cold_after_days:null,basis:'observed_recovery_point'}));
  const logs=s.logs?.map((mode,i)=>({destination_ref:'ret-log-'+j+'-'+i,retention_mode:mode,retention_days:mode==='configured'?30:null}))??null;
  backups?.forEach(r=>resources.push({resource_id:r.recovery_point_ref,type:'recovery_point',name:'Punto de recuperación '+r.recovery_point_ref,region:'us-east-1'}));
  logs?.forEach(r=>resources.push({resource_id:r.destination_ref,type:'log_group',name:'Grupo de logs '+r.destination_ref,region:'us-east-1'}));
  const indicators=s.isLogs?[{key:'associated_delivery_count',value:logs?.length??null,status:logs?M:N},...(logs??[]).map((l,i)=>({key:'log_retention_mode_'+i,value:l.retention_mode==='unknown'?null:l.retention_mode,status:l.retention_mode==='unknown'?N:M}))]:[{key:'lifecycle_rules_observed',value:rules?.length??null,status:rules===null?N:M},{key:'versioning_status',value:s.version??null,status:s.version==null?N:M},{key:'object_lock_enabled',value:s.lock??null,status:s.lock==null?N:M},{key:'backup_retention_observed',value:backups?.length??null,status:backups===null?N:M}];
  const status:Status=s.na?'NOT_APPLICABLE':indicators.every(i=>i.status===M)?M:indicators.some(i=>i.status===M)?P:N;
  return {unit_id:'retention-'+id+'-'+j,scope_refs,status,facts:s.na?{}:{s3_lifecycle:s.isLogs?null:{rules,versioning_status:s.version??null,object_lock:s.lock==null?null:{enabled:s.lock,default_mode:s.lock?'GOVERNANCE':null,default_retention_days:s.lock?30:null}},kb_deletion_policy:s.deletion??null,replication_delete_marker_status:s.isLogs?null:[],backup_retention:backups,logs_retention:logs,links_to_freshness:s.isLogs?[]:['CAL-02']},indicators:s.na?[]:indicators,reason_codes:status===N||status===P?['ACCESS_DENIED']:[],evidence_refs:[],limitations:[]};
 });
 const measurements=base.report.measurements.map(m=>m.measurement_id==='CUM-06'?{...m,status:aggregate(units),units,summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:[],limitations:['Los plazos se registran por capa.']}:m);
 return {...base,name:title,report:{...base.report,scope:{...base.report.scope,account_ref:retentionAccount.id},scan_id:'demo-retention-'+id,started_at:stamp,finished_at:stamp,resources,measurements,evidence,limitations:['Escenario ficticio de presentación.']}};
}
scans.push(...retentionScenarios.map(retentionCase));

const multiformatBase=make('sim');
const multiformatReport:Report={...multiformatBase.report,scan_id:'demo-sim-multiformato-01',scan_status:'partial',schema_version:'1.1',catalog_version:'2026-12-03',scope:{...multiformatBase.report.scope,source_format:'MULTIFORMAT'}};
for(const measurement of multiformatReport.measurements){
 if(['VIS-02-M02','CAL-02','CAL-04'].includes(measurement.measurement_id)){
  measurement.units=measurement.units.map((unit)=>{
   const facts={...unit.facts};
   const eligible=Object.hasOwn(facts,'eligible_pdf_count')?facts.eligible_pdf_count:2;
   const matched=Object.hasOwn(facts,'matched_pdf_count')?facts.matched_pdf_count:1;
   const unmatched=Object.hasOwn(facts,'unmatched_pdf_count')?facts.unmatched_pdf_count:1;
   delete facts.eligible_pdf_count;delete facts.matched_pdf_count;delete facts.unmatched_pdf_count;
   return {...unit,facts:{...facts,eligible_document_count:eligible,matched_document_count:matched,unmatched_document_count:unmatched,
    objects_discovered_count:4,unknown_eligibility_count:1,unsupported_format_count:0,auxiliary_object_count:1,excluded_object_count:0,
    eligibility_complete:false,
    documents:[{document_ref:'doc-fixture-1',role:'document',format:'PDF',eligibility:'eligible',reason_code:null,sidecar_ref:'doc-fixture-2'}]}};
  });
 }
 if(measurement.measurement_id==='VIS-04-M01')measurement.units=measurement.units.map(unit=>({...unit,facts:{...unit.facts,
  parsing:{strategy:null,origin:'default'},
  chunking:{strategy:null,origin:'unknown'},
  embeddings:{...unit.facts.embeddings,origin:'managed'},
  observations:[
   {parameter:'parsing',origin:'default',status:'MEASURED',reason_code:'AWS_DOCUMENTED_DEFAULT',applicability:'applicable'},
   {parameter:'chunking',origin:'unknown',status:'NOT_MEASURED',reason_code:'FIELD_NOT_EXPOSED',applicability:'applicable'},
   {parameter:'embeddings',origin:'managed',status:'MEASURED',reason_code:null,applicability:'applicable'}
  ]
 }}));
}
scans.push({...multiformatBase,name:'Fixture multiformato E6 1.1',source:'synthetic',report:multiformatReport});


/** Integrated visual fixture, never an AWS or LLM execution. */
const integratedAccount:Account={id:'demo-integral',name:'Asistente documental RAG',state:'unverified'};
const integratedReport:Report={...structuredClone(baseline.report),scan_id:'demo-integral-02',started_at:'2026-12-09T14:00:00Z',finished_at:'2026-12-09T14:09:00Z',scope:{...baseline.report.scope,account_ref:integratedAccount.id},resources:[{resource_id:'demo-agent-1',type:'agent',name:'Asistente documental',region:'us-east-1'},...baseline.report.resources],relationships:[{relationship_id:'demo-agent-link',from_resource_id:'demo-agent-1',to_resource_id:'kb-1',relation_type:'uses_kb',certainty:'verified'},...baseline.report.relationships],limitations:['Datos sintéticos de demostración; no corresponden a una cuenta AWS real.','Las recomendaciones y referencias documentales son ejemplos preparados, no una inferencia Bedrock/MCP.']};
type Example={id:string;metric:string;match:(u:Unit)=>boolean;finding:string;action:string;reason:string;priority:'high'|'medium'|'low';service:string;operation:string;title:string;url:string};
const examples:Example[]=[
{id:'tags',metric:'RES-01-M01',match:u=>u.facts.tags_read&&u.facts.custom_tag_count===0,finding:'Se observaron recursos sin etiquetas personalizadas.',action:'Definir etiquetas de gestión para los recursos sin clasificar',reason:'Facilita el inventario y la identificación de responsables. Validar primero la política de etiquetado de la organización.',priority:'medium',service:'s3',operation:'get_bucket_tagging',title:'Etiquetado de recursos AWS',url:'https://docs.aws.amazon.com/tag-editor/latest/userguide/tagging.html'},
{id:'meta',metric:'VIS-02-M02',match:u=>u.facts.unmatched_pdf_count>0,finding:'Dos de tres PDF no tienen archivo de metadatos asociado.',action:'Evaluar metadatos documentales para mejorar el filtrado',reason:'Los metadatos pueden apoyar la recuperación filtrada. Confirmar qué campos requiere el caso RAG; su ausencia no implica por sí sola una falla.',priority:'medium',service:'s3',operation:'list_objects_v2',title:'Fuentes S3 en Bedrock',url:'https://docs.aws.amazon.com/bedrock/latest/userguide/s3-data-source-connector.html'},
{id:'fresh',metric:'CAL-02',match:u=>u.facts.modified_after_finish_count>0,finding:'Un documento se modificó después de la última ingesta registrada.',action:'Revisar la frecuencia de sincronización documental',reason:'Los cambios podrían no estar disponibles para recuperación. Definir la frecuencia según el negocio y verificar la indexación.',priority:'medium',service:'s3',operation:'list_objects_v2',title:'Sincronizar una fuente de datos',url:'https://docs.aws.amazon.com/bedrock/latest/userguide/kb-data-source-sync-ingest.html'},
{id:'transport',metric:'SEG-02',match:u=>u.facts.explicit_deny_insecure_transport===false,finding:'No se observó una denegación explícita del transporte inseguro.',action:'Revisar la exigencia de HTTPS en el bucket documental',reason:'Evaluar una política que deniegue solicitudes sin transporte seguro, considerando excepciones de servicios. Esto no demuestra tráfico inseguro efectivo.',priority:'high',service:'s3',operation:'get_bucket_policy',title:'Buenas prácticas de seguridad S3',url:'https://docs.aws.amazon.com/AmazonS3/latest/userguide/security-best-practices.html'},
{id:'iam',metric:'SEG-04',match:u=>u.facts.wildcard_statement_count>0,finding:'Se observaron tres sentencias con comodines en las políticas del rol.',action:'Revisar el alcance de los permisos del rol de consulta',reason:'Aplicar mínimo privilegio tras identificar acciones, recursos y condiciones requeridas. Los comodines no prueban por sí solos acceso excesivo efectivo.',priority:'high',service:'iam',operation:'get_policy_version',title:'Buenas prácticas de IAM',url:'https://docs.aws.amazon.com/IAM/latest/UserGuide/best-practices.html'},
{id:'logs',metric:'VIS-05-M02',match:u=>u.status==='NOT_MEASURED',finding:'La consulta de observabilidad quedó sin autorización.',action:'Verificar la configuración de observabilidad de Bedrock',reason:'No es posible concluir que falten alarmas o entregas de logs. Completar la evidencia autorizada antes de recomendar cambios.',priority:'low',service:'logs',operation:'describe_log_groups',title:'Logging de Knowledge Bases',url:'https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-bases-logging.html'}
];
export const integratedRecommendations:Scan['recommendations']=examples.map(s=>{
 const m=integratedReport.measurements.find(m=>m.measurement_id===s.metric)!;
 const units=m.units.filter(s.match), refs=[...new Set(units.flatMap(u=>u.scope_refs))], eid='demo-evidence-'+s.id;
 integratedReport.evidence.push({evidence_id:eid,service:s.service,operation:s.operation,scope_refs:refs,outcome:s.id==='logs'?'not_authorized':'success',synthetic:true});
 m.units=m.units.map(u=>units.includes(u)?{...u,evidence_refs:[...(u.evidence_refs??[]),eid]}:u);
 return {id:'demo-integral-rec-'+s.id,finding:s.finding,action:s.action,reason:s.reason,priority:s.priority,measurement_refs:[s.metric],unit_refs:units.map(u=>u.unit_id),resource_refs:refs,evidence_refs:[eid],practices:[{id:'demo-doc-'+s.id,title:s.title,url:s.url}],origin:'illustrative'};
});
export const integratedDemoScan:Scan={report:integratedReport,name:'Diagnóstico integral · Con recomendaciones',recommendations:integratedRecommendations,aiStatus:'completed',source:'synthetic'};
const withoutAi:Scan={...integratedDemoScan,name:'Diagnóstico integral · Sin recomendaciones',report:{...integratedReport,scan_id:'demo-integral-01',started_at:'2026-12-08T14:00:00Z',finished_at:'2026-12-08T14:09:00Z'},recommendations:[],aiStatus:'disabled'};
accounts.unshift(integratedAccount);
scans.push(integratedDemoScan,withoutAi);

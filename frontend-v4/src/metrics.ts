import {type Measurement,type Report,type Unit,fmt,pct,ratio,sumKnown,isNum,label,unique,aggregate,documentCountField,hasMultiformatDocumentFacts,isMultiformatReport} from './model.ts';
export type Cell=string|number|null|boolean;
export interface Row {name:string;cells:Cell[];unit:Unit;ref?:string;category?:string}
export interface MetricView {stats:{label:string;value:Cell;note?:string}[];columns:string[];rows:Row[];segments?:{name:string;value:number;color:string}[];center?:string;note?:string;kind?:'donut'|'bar'|'table'}
const blue='#285bd7',muted='#a7b5ca',amber='#d09a3c',grey='#e3e8f2';
const obj=(v:any):Record<string,any>=>v&&typeof v==='object'&&!Array.isArray(v)?v:{};
const array=(v:any):any[]=>Array.isArray(v)?v:[];
const knownCount=(v:any)=>Array.isArray(v)?v.length:null;
const sourceMeasurements=new Set(['CAL-02','CAL-04','CAL-07','SEG-08','CUM-01','CUM-06']);
export function metricResourceRef(m:Measurement,u:Unit,report:Report):string {
 const f=u.facts;
 const source=sourceMeasurements.has(m.measurement_id)
  ?u.scope_refs.find(id=>report.resources.some(r=>r.resource_id===id&&r.type==='data_source')):undefined;
 return f.resource_ref??f.source_ref??f.role_ref??f.index_ref??f.storage_ref??f.kb_ref??source??u.scope_refs[0]??'';
}
const unitExplicitRef=(u:Unit)=>u.facts.resource_ref??u.facts.source_ref??u.facts.kb_ref??u.facts.role_ref??u.facts.index_ref??(u.scope_refs.length===1?u.scope_refs[0]:null);
export function unitDescribesResource(m:Measurement,u:Unit,id:string,report?:Report):boolean{
 if(!id)return false;
 if(m.measurement_id==='CUM-02')return array(u.facts.locations).some(x=>x?.resource_ref===id);
 if(m.measurement_id==='VIS-04-M01')return u.facts.kb_ref===id||u.facts.source_ref===id;
 if(m.measurement_id==='CAL-08')return [u.facts.resource_ref,u.facts.kb_ref,u.facts.storage_ref,u.facts.index_ref].some(x=>x===id)||u.scope_refs.length===1&&u.scope_refs[0]===id;
 if(m.measurement_id==='SEG-07'&&Array.isArray(u.facts.event_coverage))return u.facts.event_coverage.some((x:any)=>x?.resource_ref===id);
 // A unit mentioning several resources is not automatically evidence about every resource.
 const explicit=unitExplicitRef(u);
 if(explicit)return explicit===id;
 return !!report&&['CAL-04','CAL-07','SEG-08','CUM-01','CUM-06'].includes(m.measurement_id)
  &&report.resources.some(r=>r.resource_id===id&&r.type==='data_source')&&metricResourceRef(m,u,report)===id;
}
const applicable=(u:Unit)=>u.status!=='NOT_APPLICABLE';
const readable=(u:Unit)=>applicable(u)&&u.status!=='NOT_MEASURED';
const ind=(u:Unit,key:string)=>u.indicators?.find(i=>i.key===key)?.value;
const observed=(u:Unit,field:string,key=field)=>u.facts[field]!==undefined?u.facts[field]:ind(u,key);
const sumVals=(values:any[])=>values.length&&values.every(isNum)?values.reduce((a,b)=>a+b,0):null;
function aggPct(units:Unit[],key:string) {
 let numerator=0,denominator=0;
 for(const unit of units.filter(applicable)){
  const i=unit.indicators?.find(indicator=>indicator.key===key);
  if(i?.status==='NOT_APPLICABLE'&&i.reason_codes?.includes('ZERO_DENOMINATOR'))continue;
  if(!i||!isNum(i.value)||!isNum(i.numerator)||!isNum(i.denominator))return null;
  numerator+=i.numerator;
  denominator+=i.denominator;
 }
 return ratio(numerator,denominator);
}
const block=(f:any)=>{const b=f.public_access_block;if(b===null||b===undefined)return f.native_public_block??null;if(typeof b==='boolean')return b;const combined=b.combined;if(!combined||typeof combined!=='object')return null;const v=Object.values(combined);return v.length===4&&v.every(x=>typeof x==='boolean')?v.every(Boolean):null};
export const wildcardCount=(u:Unit)=>u.facts.wildcard_statements!==undefined?knownCount(u.facts.wildcard_statements):u.facts.wildcard_statement_count??ind(u,'wildcard_statement_count')??null;
const coverage=(u:Unit)=>u.facts.prefix_coverage??u.facts.coverage??ind(u,'prefix_coverage')??null;
const count=(u:Unit[],pred:(x:Unit)=>boolean)=>u.filter(x=>x.status!=='NOT_APPLICABLE'&&pred(x)).length;
/** View-only projection: reset aggregates when changing the selected universe. */
export function filteredMeasurement(m:Measurement,unitIds:ReadonlySet<string>):Measurement{
 const units=m.units.filter(u=>unitIds.has(u.unit_id));
 if(units.length===m.units.length)return m;
 return {...m,units,status:units.length?aggregate(units):'NOT_APPLICABLE',summary:{},reason_codes:[...new Set(units.flatMap(u=>u.reason_codes??[]))],evidence_refs:[...new Set(units.flatMap(u=>u.evidence_refs??[]))]};
}
export function processingInventory(m:Measurement,report:Report){
 const refs=(u:Unit,type:string,key:string)=>{const f=u.facts[key];return typeof f==='string'&&report.resources.some(r=>r.resource_id===f&&r.type===type)?f:u.scope_refs.find(id=>report.resources.some(r=>r.resource_id===id&&r.type===type));};
 const units=m.units.filter(applicable);
 const kbIds=new Set(units.map(u=>refs(u,'knowledge_base','kb_ref')).filter(Boolean));
 const sourceIds=new Set(units.map(u=>refs(u,'data_source','source_ref')).filter(Boolean));
 return {bases:kbIds.size,sources:sourceIds.size};
}
export type ProcessingGroup={label:string;scope:string;total:number;items:{label:string;count:number}[]};
const processingLabels:Record<string,string>={BEDROCK_FOUNDATION_MODEL:'Modelo fundacional',BEDROCK_DATA_AUTOMATION:'Data Automation',FIXED_SIZE:'Tamaño fijo',SEMANTIC:'Semántico',HIERARCHICAL:'Jerárquico',NONE:'Sin fragmentación',DEFAULT:'Predeterminado'};
function processingValue(u:Unit,key:'parsing'|'chunking'|'embeddings'):string{
 if(!readable(u))return 'Sin verificar';
 const raw=u.facts[key],f=obj(raw);
 const value=key==='embeddings'?f.model_arn??f.model_id:typeof raw==='string'?raw:f.strategy??f.type;
 if(typeof value==='string'&&value&&value!=='unknown'&&value!=='managed'){
  const name=value.split('/').pop()??value;
  return processingLabels[name]??(name==='amazon.titan-embed-text-v2:0'?'Titan Text v2':name);
 }
 return f.origin==='managed'||value==='managed'?'Administrado':f.origin==='default'?'Predeterminado':f.origin==='not_applicable'?'No aplica':'No informado';
}
export function processingComposition(m:Measurement,report:Report):ProcessingGroup[]{
 const sourceGroups=new Map<string,Unit[]>(),kbGroups=new Map<string,Unit[]>();
 const findRef=(u:Unit,key:string,type:string)=>[u.facts[key],...u.scope_refs].find(id=>typeof id==='string'&&report.resources.some(r=>r.resource_id===id&&r.type===type)) as string|undefined;
 const add=(map:Map<string,Unit[]>,id:string,u:Unit)=>map.set(id,[...(map.get(id)??[]),u]);
 for(const u of m.units.filter(applicable)){
  const kb=findRef(u,'kb_ref','knowledge_base'),source=findRef(u,'source_ref','data_source');
  if(kb)add(kbGroups,kb,u);
  if(source)add(sourceGroups,JSON.stringify([kb??null,source]),u);
 }
 const group=(label:string,scope:string,groups:Map<string,Unit[]>,key:'parsing'|'chunking'|'embeddings'):ProcessingGroup=>{
  const counts=new Map<string,number>();
  for(const units of groups.values()){
   const values=[...new Set(units.map(u=>processingValue(u,key)))];
   const observed=values.filter(v=>v!=='Sin verificar'&&v!=='No informado');
   const name=observed.length>1?'Valores distintos':observed[0]??(values.includes('No informado')?'No informado':'Sin verificar');
   counts.set(name,(counts.get(name)??0)+1);
  }
  return {label,scope,total:groups.size,items:[...counts].map(([label,count])=>({label,count})).sort((a,b)=>b.count-a.count||a.label.localeCompare(b.label,'es'))};
 };
 return [group('Parsing','orígenes',sourceGroups,'parsing'),group('Chunking','orígenes',sourceGroups,'chunking'),group('Embeddings','KB',kbGroups,'embeddings')];
}
export type ObservationKind='logging_destinations'|'alarms';
export type AssociationState='present'|'absent'|'unknown';
export function associationObservation(u:Unit,key:ObservationKind):{state:AssociationState;count:number|null;complete:boolean}{
 const unavailable={state:'unknown' as const,count:null,complete:false};
 if(!readable(u))return unavailable;
 const raw=u.facts[key];
 if(!Array.isArray(raw))return unavailable;
 const indicator=u.indicators?.find(i=>i.key===(key==='logging_destinations'?'logging_destination_count':'associated_alarm_count'));
 const complete=indicator?indicator.status==='MEASURED'&&indicator.value===raw.length:u.facts.association_complete===true;
 if(raw.length>0)return {state:'present',count:raw.length,complete};
 return complete?{state:'absent',count:0,complete:true}:unavailable;
}
export function associationCount(u:Unit,key:ObservationKind):Cell{
 const x=associationObservation(u,key);
 return x.count===null?null:x.complete?x.count:'≥ '+x.count;
}
export const observabilityCategory=(key:ObservationKind,state:AssociationState)=> (key==='logging_destinations'?'Registros':'Alarmas')+' · '+({present:'Con asociación',absent:'Sin asociación',unknown:'Sin verificar'}[state]);
export function observabilityComposition(m:Measurement,report:Report){
 const byBase=new Map<string,Unit[]>();
 for(const u of m.units.filter(applicable)){
  const ref=[u.facts.kb_ref,...u.scope_refs].find(id=>typeof id==='string'&&report.resources.some(r=>r.resource_id===id&&r.type==='knowledge_base'));
  if(ref)byBase.set(ref,[...(byBase.get(ref)??[]),u]);
 }
 const keys:ObservationKind[]=['logging_destinations','alarms'];
 return keys.map(key=>{
  const counts={present:0,absent:0,unknown:0};
  for(const units of byBase.values()){
   const states=units.map(u=>associationObservation(u,key).state);
   const state=states.includes('present')?'present':states.every(s=>s==='absent')?'absent':'unknown';
   counts[state]++;
  }
  return {key,label:key==='logging_destinations'?'Destinos de registro':'Alarmas asociadas',total:byBase.size,counts};
 });
}
export type FreshnessCategory='Con cambios'|'Sin cambios'|'Sin verificar'|'Sin PDF'|'Sin documentos elegibles';
export const freshnessCategories:FreshnessCategory[]=['Con cambios','Sin cambios','Sin verificar','Sin PDF'];
export const freshnessAge=(v:unknown):string|null=>isNum(v)&&v>=0?fmt(v>=24?Math.round(v/24*10)/10:Math.round(v*10)/10)+(v>=24?' días':' h'):null;
export function freshnessObservation(u:Unit){
 const f=u.facts;
 const n=readable(u)&&validTagCount(f.modified_after_finish_count)?f.modified_after_finish_count:null;
 const eligibleCount=documentCountField(f,'eligible');
 const d=readable(u)&&validTagCount(eligibleCount)?eligibleCount:null;
 const age=readable(u)&&isNum(f.hours_since_complete)&&f.hours_since_complete>=0?f.hours_since_complete:null;
 const i=u.indicators?.find(i=>i.key==='modified_after_finish_pct');
 const eligibilityComplete=hasMultiformatDocumentFacts(f)?f.eligibility_complete===true:f.listing_complete===true&&f.filters_resolved===true;
 const complete=readable(u)&&eligibilityComplete&&f.history_complete===true&&age!==null;
 const ratio=complete&&n!==null&&d!==null&&d>0&&n<=d&&(i?i.status==='MEASURED'&&isNum(i.value)&&i.numerator===n&&i.denominator===d&&Math.abs(i.value-n/d*100)<1e-6:false)?n/d*100:null;
 const category:FreshnessCategory=d===0&&eligibilityComplete?(hasMultiformatDocumentFacts(f)?'Sin documentos elegibles':'Sin PDF'):ratio===null?'Sin verificar':n!>0?'Con cambios':'Sin cambios';
 return {n,d,age,ratio,category};
}
export function freshnessComposition(m:Measurement){
 const observations=m.units.filter(applicable).map(freshnessObservation);
 const ages=observations.map(o=>o.age).filter((n):n is number=>n!==null);
 const changes=observations.map(o=>o.n).filter((n):n is number=>n!==null);
 const emptyName=observations.some(o=>o.category==='Sin documentos elegibles')?'Sin documentos elegibles':'Sin PDF';
 const categories=[...freshnessCategories.filter(name=>name!=='Sin PDF'),emptyName];
 return {total:observations.length,maxAge:ages.length?Math.max(...ages):null,changes:changes.length?changes.reduce((a,b)=>a+b,0):null,counts:categories.map(name=>({name,count:observations.filter(o=>o.category===name).length}))};
}
export function indexingObservation(u:Unit){
 const f=u.facts;
 const read=(key:string)=>readable(u)&&validTagCount(f[key])?f[key] as number:null;
 // S3 inventory is independent of Bedrock status coverage. Preserve the count even when no document status was measured.
 const eligibleCount=documentCountField(f,'eligible');
 const d=applicable(u)&&validTagCount(eligibleCount)?eligibleCount as number:null,i=read('indexed_count'),v=read('status_verified_count'),unknown=read('status_unknown_count');
 const complete=d!==null&&(hasMultiformatDocumentFacts(f)?f.eligibility_complete===true:f.source_listing_complete===true&&f.filters_resolved===true);
 const consistent=d!==null&&i!==null&&v!==null&&unknown!==null&&i<=v&&v<=d&&unknown===d-v;
 const allUnknown=complete&&d!==null&&i===null&&v===null&&unknown===null;
 const other=consistent?v!-i!:null;
 const indicator=u.indicators?.find(row=>row.key==='indexed_minimum_pct_of_eligible');
 const backendRatio=hasMultiformatDocumentFacts(f)&&complete&&indicator?.status==='MEASURED'&&isNum(indicator.value)&&indicator.value>=0&&indicator.value<=100&&indicator.numerator===i&&indicator.denominator===d?indicator.value:null;
 return {d,i,v,unknown:allUnknown?d:consistent?unknown:null,other,complete,consistent,allUnknown,ratio:hasMultiformatDocumentFacts(f)?backendRatio:complete&&consistent&&d!>0?i!/d!*100:null};
}
export function indexingComposition(m:Measurement){
 const rows=m.units.filter(applicable).map(indexingObservation);
 const knownSum=(a:(number|null)[])=>a.length&&a.every(x=>x!==null)?a.reduce<number>((s,x)=>s+(x??0),0):null;
 const complete=rows.length>0&&rows.every(o=>o.complete&&(o.consistent||o.allUnknown||o.d===0&&o.i===null&&o.v===null&&o.unknown===null));
 const total=knownSum(rows.map(o=>o.d));
 const hasEvidence=rows.some(o=>o.consistent&&o.v!==null&&o.v>0);
 const indexed=knownSum(rows.map(o=>o.consistent?o.i:o.allUnknown||o.complete&&o.d===0?0:null));
 const other=knownSum(rows.map(o=>o.consistent?o.other:o.allUnknown||o.complete&&o.d===0?0:null));
 const unknown=knownSum(rows.map(o=>o.complete&&o.d===0?0:o.unknown));
 return {total,complete,hasEvidence,indexed,other,unknown,verified:indexed!==null&&other!==null?indexed+other:null,denominator:complete?total:null,observedIndexed:rows.some(o=>o.i!==null)?rows.reduce((n,o)=>n+(o.i??0),0):null};
}
export const ingestionStates=['Completas','Fallidas','Detenidas','Activas','Estado desconocido'] as const;
export const ingestionState=(s:unknown):typeof ingestionStates[number]=>s==='COMPLETE'?'Completas':s==='FAILED'?'Fallidas':s==='STOPPED'?'Detenidas':['STARTING','IN_PROGRESS','STOPPING'].includes(String(s))?'Activas':'Estado desconocido';
export function ingestionObservation(u:Unit){
 const f=u.facts;
 const jobs=applicable(u)&&Array.isArray(f.jobs)?f.jobs:null;
 const counts=jobs===null?null:ingestionStates.map(name=>jobs.filter(j=>ingestionState(j.status)===name).length);
 const historyComplete=jobs!==null&&f.history_complete===true;
 const comparable=applicable(u)&&validTagCount(f.comparable_jobs_count)?f.comparable_jobs_count:null;
 const scanned=applicable(u)&&validTagCount(f.scanned_sum)?f.scanned_sum:null;
 const failed=applicable(u)&&validTagCount(f.failed_sum)?f.failed_sum:null;
 const pair=scanned!==null&&failed!==null&&failed<=scanned&&comparable!==null&&comparable>0;
 const indicator=u.indicators?.find(i=>i.key==='document_errors_pct_in_comparable_executions');
 const ratio=pair&&scanned!>0&&indicator?.status==='MEASURED'&&isNum(indicator.value)&&indicator.numerator===failed&&indicator.denominator===scanned&&Math.abs(indicator.value-failed!/scanned!*100)<1e-6?indicator.value as number:null;
 return {jobs,counts,historyComplete,comparable,scanned:pair?scanned:null,failed:pair?failed:null,ratio};
}
export function ingestionComposition(m:Measurement){
 const rows=m.units.filter(applicable).map(ingestionObservation);
 const observed=rows.filter(r=>r.jobs!==null);
 const total=observed.length?observed.reduce((n,r)=>n+r.jobs!.length,0):null;
 const counts=ingestionStates.map((name,i)=>({name,count:observed.reduce((n,r)=>n+r.counts![i],0)}));
 const comparableRows=rows.filter(r=>r.scanned!==null&&r.failed!==null);
 const scanned=comparableRows.length?comparableRows.reduce((n,r)=>n+r.scanned!,0):null;
 const failed=comparableRows.length?comparableRows.reduce((n,r)=>n+r.failed!,0):null;
 const comparable=comparableRows.length?comparableRows.reduce((n,r)=>n+(r.comparable??0),0):null;
 const ratio=scanned!==null&&scanned>0&&failed!==null&&comparableRows.every(r=>r.ratio!==null||r.scanned===0)?failed/scanned*100:null;
 return {total,counts,scanned,failed,comparable,ratio,origins:rows.length,historyComplete:rows.length>0&&rows.every(r=>r.historyComplete)};
}
export const vectorCompatibilityStates=['Coincidente','Distinta','Sin verificar','No aplica'] as const;
export function vectorObservation(u:Unit){
 const f=u.facts,read=applicable(u),type=read&&typeof f.storage_type==='string'?f.storage_type:read&&typeof f.vector_store_type==='string'?f.vector_store_type:null;
 const compatibility=!read||type==='MANAGED'||f.compatibility==='not_applicable'?'No aplica':f.compatibility==='match'?'Coincidente':f.compatibility==='mismatch'?'Distinta':'Sin verificar';
 const technology=type==='S3_VECTORS'?'S3 Vectors':type==='AOSS'||type==='OPENSEARCH_SERVERLESS'?'OpenSearch':type==='MANAGED'?'Administrado':type??'Sin verificar';
 const presence=!read?null:f.presence==='nonempty'?'Vectores observados':f.presence==='empty'?'Vacío observado':f.presence==='not_exposed'?'No expuesta':null;
 const c=obj(f.count);
 const searchable=read&&(type==='AOSS'||type==='OPENSEARCH_SERVERLESS')&&validTagCount(c.value)&&['index','collection'].includes(c.granularity)?{value:c.value as number,granularity:c.granularity as string,observedAt:c.observed_at??null,meaning:c.meaning??null}:null;
 return {technology,type,compatibility,presence,searchable,expectedDimensions:read&&validTagCount(f.expected_dimensions)?f.expected_dimensions as number:null,observedDimensions:read&&validTagCount(f.observed_dimensions)?f.observed_dimensions as number:null,expectedType:read&&typeof f.expected_data_type==='string'?f.expected_data_type:null,observedType:read&&typeof f.observed_data_type==='string'?f.observed_data_type:null};
}
export function vectorComposition(m:Measurement){
 const rows=m.units.filter(applicable).map(vectorObservation);
 const technologies=[...new Set(rows.map(o=>o.technology))].map(name=>({name,count:rows.filter(o=>o.technology===name).length})).sort((a,b)=>b.count-a.count||a.name.localeCompare(b.name));
 const counts=vectorCompatibilityStates.map(name=>({name,count:rows.filter(o=>o.compatibility===name).length}));
 return {total:rows.length,technologies,counts,comparable:rows.length-counts[3].count,notApplicable:counts[3].count};
}
export const isObjectMetadataUnit=(u:Unit)=>Object.hasOwn(u.facts,'document_metadata');
export function descriptionComposition(m:Measurement){
 const eligible=m.units.filter(u=>applicable(u)&&!isObjectMetadataUnit(u)&&(Array.isArray(u.facts.field_support)?u.facts.field_support.length>0:typeof u.facts.resource_ref==='string'||Object.hasOwn(u.facts,'additional_present_count')));
 const verified=eligible.filter(u=>readable(u)&&validTagCount(u.facts.additional_present_count));
 const yes=verified.filter(u=>u.facts.additional_present_count>0).length;
 return {eligible:eligible.length,verified:verified.length,yes,no:verified.length-yes,unknown:eligible.length-verified.length};
}
const validTagCount=(v:unknown):v is number=>isNum(v)&&Number.isInteger(v)&&v>=0;
export function taggingComposition(view:MetricView){
 const considered=view.stats.find(s=>s.label==='Recursos considerados')?.value;
 const verified=view.stats.find(s=>s.label==='Verificados')?.value;
 const segments=view.segments??[];
 const tagged=segments.find(s=>s.name==='Con etiquetas')?.value;
 const untagged=segments.find(s=>s.name==='Sin etiquetas')?.value;
 const unknown=segments.find(s=>s.name==='Sin verificar')?.value;
 const complete=validTagCount(considered)&&considered>0&&validTagCount(verified)&&validTagCount(tagged)&&validTagCount(untagged)&&validTagCount(unknown)&&tagged+untagged===verified&&verified+unknown===considered;
 return {considered,verified,segments,complete,noVerification:complete&&verified===0,total:complete?considered:0};
}
const stats=(...pairs:[string,Cell,string?][])=>pairs.map(([label,value,note])=>({label,value,note}));
const seg=(...s:[string,number|null,string][])=>s.every(a=>isNum(a[1]))?s.map(([name,value,color])=>({name,value:value as number,color})):undefined;
export function metricView(m:Measurement,report:Report):MetricView{
 const u=m.units, valid=u.filter(applicable), f=valid.map(x=>x.facts), sm=m.summary??{}, total=(k:string)=>valid.every(readable)?sumKnown(valid,k):null, summary=(k:string,derive:()=>Cell)=>sm[k]!==undefined?sm[k]:derive();
 const nameRef=(unit:Unit)=>metricResourceRef(m,unit,report);
 const canonical=report.catalog_version==='2026-11-28'||isMultiformatReport(report);
 const row=(x:Unit,cells:Cell[],category?:string,ref?:string):Row=>({name:label(report,ref??nameRef(x)),cells,unit:x,category,ref:ref??nameRef(x)});
 const rows=(fn:(x:Unit)=>Cell[])=>u.map(x=>row(x,fn(x)));
 switch(m.measurement_id){
 case 'RES-01-M01':{
 const eligible=u.filter(x=>applicable(x)&&(x.facts.tag_support===true||(x.facts.tag_support!==false&&typeof x.facts.resource_ref==='string'&&Object.hasOwn(x.facts,'tags_read'))));
 const checked=eligible.filter(x=>readable(x)&&x.facts.tags_read===true&&validTagCount(x.facts.custom_tag_count));
 const considered=summary('eligible_resources',()=>eligible.length),verified=summary('queried_resources',()=>checked.length),tagged=summary('tagged_resources',()=>checked.filter(x=>x.facts.custom_tag_count>0).length),untagged=summary('untagged_resources',()=>checked.filter(x=>x.facts.custom_tag_count===0).length);
 const unknown=validTagCount(considered)&&validTagCount(verified)&&verified<=considered?considered-verified:null;
 const verifiedSet=new Set(checked.map(x=>x.unit_id));
 return {stats:stats(['Recursos considerados',considered],['Verificados',verified],['Con etiquetas propias',verified===0?null:tagged]),columns:['Etiquetas propias'],rows:u.map(x=>row(x,[verifiedSet.has(x.unit_id)?x.facts.custom_tag_count:null],x.status==='NOT_APPLICABLE'?'No aplica':!verifiedSet.has(x.unit_id)?'Sin verificar':x.facts.custom_tag_count>0?'Con etiquetas':'Sin etiquetas')),segments:seg(['Con etiquetas',num(tagged),blue],['Sin etiquetas',num(untagged),muted],['Sin verificar',unknown,amber]),center:verified===0?'—':pct(ratio(tagged,considered)),kind:'donut',note:'Las etiquetas son indicios de gestión, no prueba de propietario formal.'}
 }
 case 'VIS-02-M01':{const d=descriptionComposition(m);return {stats:stats(['Recursos descriptivos verificados',d.verified],['Con campos adicionales',d.verified?d.yes:null]),columns:['Campos adicionales','Tipo de evidencia'],rows:rows(x=>[x.facts.additional_present_count??null,isObjectMetadataUnit(x)?'Muestra de objetos':'Descripción del recurso']),segments:seg(['Con campos adicionales',d.yes,blue],['Solo campos básicos',d.no,muted],['Sin verificar',d.unknown,amber]),kind:'donut',center:d.verified?pct(ratio(d.yes,d.eligible)):'—',note:u.some(isObjectMetadataUnit)?'Los metadatos de objetos y los archivos JSON se tratan por separado.':'Alcance actual: descripciones de recursos; los archivos JSON se evalúan en su propio indicador.'}}
 case 'VIS-02-M02':{const val=(x:Unit,key:'eligible'|'matched'|'unmatched')=>documentCountField(x.facts,key),d=valid.every(readable)?sumVals(valid.map(x=>val(x,'eligible'))):null,yes=valid.every(readable)?sumVals(valid.map(x=>val(x,'matched'))):null,no=valid.every(readable)?sumVals(valid.map(x=>val(x,'unmatched'))):null;const share=canonical?aggPct(u,'sidecar_coverage_pct'):ratio(yes,d),doc=isMultiformatReport(report)?'Documentos':'PDF';return {stats:stats([doc+' elegibles',d],['Con archivo asociado',yes]),columns:[doc+' elegibles','Con JSON','Sin JSON'],rows:rows(x=>[val(x,'eligible'),val(x,'matched'),val(x,'unmatched')]),segments:canonical&&share===null?undefined:seg(['Con JSON',yes,blue],['Sin JSON',no,muted]),kind:'donut',center:d===0&&no===0?(isMultiformatReport(report)?'Sin documentos elegibles':'Sin PDF'):pct(share),note:'Solo existencia por nombre exacto; no se verifica contenido o uso.'}}
 case 'VIS-04-M01':{const d=processingInventory(m,report);return {stats:stats(['Knowledge Bases identificadas',d.bases],['Orígenes identificados',d.sources]),columns:['Tipo','Origen','Embeddings'],rows:u.map(x=>row(x,[x.facts.kb_type??null,x.facts.source_ref?label(report,x.facts.source_ref):null,obj(x.facts.embeddings).model_arn??obj(x.facts.embeddings).origin??null],undefined,x.facts.kb_ref??x.scope_refs[0])),note:'Configuración declarada, no evidencia de uso efectivo.'}}
 case 'VIS-05-M02':return {stats:stats(['Destinos de registro',f.length&&f.every(x=>Array.isArray(x.logging_destinations))?f.reduce((a,x)=>a+x.logging_destinations.length,0):null],['Alarmas asociadas',f.length&&f.every(x=>Array.isArray(x.alarms))?f.reduce((a,x)=>a+x.alarms.length,0):null]),columns:['Destinos','Alarmas'],rows:rows(x=>[knownCount(x.facts.logging_destinations),knownCount(x.facts.alarms)]),note:'La asociación de alarma no acredita cobertura de errores de ingesta.'};
 case 'CAL-02':{const ages=valid.filter(x=>readable(x)&&isNum(x.facts.hours_since_complete)).sort((a,b)=>b.facts.hours_since_complete-a.facts.hours_since_complete);const val=(x:Unit)=>documentCountField(x.facts,'eligible'),d=valid.every(readable)?sumVals(valid.map(val)):null,changed=total('modified_after_finish_count'),doc=isMultiformatReport(report)?'documentos':'PDF';return {stats:stats(['Mayor antigüedad de ingesta',ages.length?`${fmt(ages[0].facts.hours_since_complete)} h`:null,ages.length?label(report,nameRef(ages[0])):undefined],['Cambios posteriores',changed],['Proporción de cambios',pct(canonical?aggPct(u,'modified_after_finish_pct'):ratio(changed,d))]),columns:['Horas desde ingesta',doc+' elegibles','Cambios posteriores'],rows:rows(x=>[x.facts.hours_since_complete??null,val(x),x.facts.modified_after_finish_count??null]),note:'Antigüedad referida al escaneo; no prueba versión efectiva del índice.'}}
 case 'CAL-04':{const val=(x:Unit)=>documentCountField(x.facts,'eligible'),d=valid.every(readable)?sumVals(valid.map(val)):null,i=total('indexed_count'),v=total('status_verified_count'),unknown=total('status_unknown_count'),share=canonical?aggPct(u,'indexed_minimum_pct_of_eligible'):ratio(i,d),doc=isMultiformatReport(report)?'documentos':'PDF';return {stats:stats([doc+' elegibles',d],['Estados verificados',v],['Indexados confirmados',i]),columns:[doc+' elegibles','Indexados','Desconocidos'],rows:rows(x=>[val(x),x.facts.indexed_count??null,x.facts.status_unknown_count??null]),segments:canonical&&share===null?undefined:seg(['Indexados',i,blue],['Otros verificados',isNum(v)&&isNum(i)&&v>=i?v-i:null,muted],['Desconocidos',unknown,amber]),kind:'donut',center:pct(share),note:'Mínimo confirmado sobre elegibles; desconocido no significa fallo.'}}
 case 'CAL-07':{const jc=(x:Unit)=>observed(x,'job_count','jobs_in_window')??knownCount(x.facts.jobs),cc=(x:Unit)=>x.facts.complete_job_count??obj(x.facts.status_counts).COMPLETE??(Array.isArray(x.facts.jobs)?x.facts.jobs.filter((j:any)=>j.status==='COMPLETE').length:null),sc=(x:Unit)=>x.facts.documents_scanned??x.facts.scanned_sum??null,fc=(x:Unit)=>x.facts.documents_failed??x.facts.failed_sum??null;const jobs=valid.every(readable)?sumVals(valid.map(jc)):null,complete=sumVals(valid.map(cc)),scanned=sumVals(valid.map(sc)),failed=sumVals(valid.map(fc));return {stats:stats(['Ejecuciones',jobs],['Ejecuciones completas',pct(canonical?aggPct(u,'complete_execution_pct'):ratio(complete,jobs))],['Errores documentales',pct(canonical?aggPct(u,'document_errors_pct_in_comparable_executions'):ratio(failed,scanned))]),columns:['Ejecuciones','Completas','Documentos fallidos'],rows:rows(x=>[jc(x),cc(x),fc(x)]),note:'La proporción de ejecuciones completas usa las completas y fallidas. Los errores documentales se calculan en ejecuciones comparables.'}}
 case 'CAL-08':return {stats:stats(['Unidades evaluadas',u.length]),columns:['Almacenamiento','Dimensiones','Vectores','Configuración'],rows:rows(x=>[x.facts.storage_type??x.facts.vector_store_type??null,x.facts.observed_dimensions??x.facts.dimensions??x.facts.configuration?.dimension??null,x.facts.count??x.facts.vector_count??null,x.facts.compatibility??x.facts.configuration_status??x.facts.reported_state??null]),note:'La visibilidad depende de la tecnología vectorial.'};
 case 'SEG-01-06':{const eligible=u.filter(x=>x.facts.encryption_scope==='storage'||x.facts.encryption_scope===undefined&&(x.facts.key_management!==undefined||x.facts.algorithm!==undefined));const cmk=count(eligible,x=>x.facts.key_management==='customer_managed'),managed=count(eligible,x=>['service_owned','aws_managed','aws_owned'].includes(x.facts.key_management));return {stats:stats(['Claves gestionadas por cliente',eligible.length?cmk:null],['Gestión AWS / servicio',eligible.length?managed:null],['Gestión no verificada',eligible.length?eligible.length-cmk-managed:null]),columns:['Algoritmo','Gestión de clave','Rotación'],rows:rows(x=>[x.facts.algorithm??x.facts.encryption_algorithm??null,x.facts.key_management??null,x.facts.rotation??x.facts.key_details?.rotation_enabled??null]),note:'Distinguir configuración por defecto, claves y muestras de objetos.'}}
 case 'SEG-02':{const y=count(u,x=>observed(x,'explicit_deny_insecure_transport','explicit_transport_deny_observed')===true),n=count(u,x=>observed(x,'explicit_deny_insecure_transport','explicit_transport_deny_observed')===false);return {stats:stats(['Denegación explícita observada',y],['Sin denegación observada',n],['Desconocido',u.length-y-n]),columns:['Denegación de transporte inseguro'],rows:rows(x=>[observed(x,'explicit_deny_insecure_transport','explicit_transport_deny_observed')??null]),segments:seg(['Denegación',y,blue],['No observada',n,muted],['Desconocido',u.length-y-n,amber]),kind:'bar',note:'No acredita tráfico sin cifrar ni transporte real.'}}
 case 'SEG-03':return {stats:stats(['Recursos consultados',u.length]),columns:['Bloqueo público','Política pública','Política presente'],rows:rows(x=>[block(x.facts),x.facts.policy_is_public??x.facts.policy_public??null,x.facts.policy_present??null]),note:'La configuración no acredita acceso efectivo.'};
 case 'SEG-04':return {stats:stats(['Roles considerados',u.length],['Políticas',valid.every(readable)?sumVals(valid.map(x=>x.facts.policy_count??knownCount(x.facts.policies))):null],['Declaraciones con comodines o exclusiones',valid.every(readable)?sumVals(valid.map(wildcardCount)):null]),columns:['Políticas','Comodines o exclusiones'],rows:rows(x=>[x.facts.policy_count??knownCount(x.facts.policies),wildcardCount(x)]),note:'Las declaraciones con comodines, NotAction o NotResource requieren interpretar acciones, condiciones y recursos.'};
 case 'SEG-07':return {stats:stats(['Recursos considerados',u.length],['Trails observados',f.length&&f.every(x=>Array.isArray(x.trail_refs??x.trails))?new Set(f.flatMap(x=>(x.trail_refs??x.trails).map((t:any)=>typeof t==='string'?t:t.trail_ref??t.arn??t.trail_arn??JSON.stringify(t)))).size:null]),columns:['Gestión lectura','Gestión escritura','Datos lectura','Datos escritura'],rows:rows(x=>['management_read','management_write','data_read','data_write'].map(k=>observed(x,k)??null)),note:'Cobertura de selectores observados; no prueba entrega de todos los eventos.'};
 case 'SEG-08':{const full=count(u,x=>coverage(x)==='full'),partial=count(u,x=>coverage(x)==='partial'),none=count(u,x=>coverage(x)==='none');return {stats:stats(['Orígenes considerados',u.length],['Cobertura completa',full]),columns:['Cobertura','Planes'],rows:rows(x=>[coverage(x),knownCount(x.facts.plans)]),segments:seg(['Completa',full,blue],['Parcial',partial,amber],['Ninguna',none,muted],['Desconocida',u.length-full-partial-none,grey]),kind:'bar',note:'No acredita ausencia de malware.'}}
 case 'CUM-01':{const tagUnits=u.filter(x=>Array.isArray(x.facts.classification_tags));const macie=f.map(x=>obj(x.macie)).filter(x=>Object.keys(x).length);return {stats:stats(['Con claves de clasificación',tagUnits.length?`${tagUnits.filter(x=>x.facts.classification_tags.length>0).length} / ${tagUnits.length}`:null],['Hallazgos Macie',macie.length&&macie.every(x=>isNum(x.finding_count))?macie.reduce((a,x)=>a+x.finding_count,0):null]),columns:['Clasificación declarada','Hallazgos','Documentos'],rows:rows(x=>[knownCount(x.facts.classification_tags),obj(x.facts.macie).finding_count??null,obj(x.facts.macie).unique_documents??null]),note:'No se muestran datos personales; cero hallazgos no prueba ausencia de sensibilidad.'}}
 case 'CUM-02':{const loc=unique(u.flatMap(x=>array(x.facts.locations).map(l=>({l,u:x}))),x=>`${x.l.resource_ref}|${x.l.role}|${x.l.region}|${x.l.certainty}`);const resolved=loc.filter(x=>typeof x.l.region==='string'&&x.l.region);return {stats:stats(['Regiones identificadas',new Set(resolved.map(x=>x.l.region)).size],['Localizaciones observadas',resolved.length]),columns:['Rol','Región','Certeza'],rows:[...loc.map(({l,u})=>row(u,[l.role??null,l.region??null,l.certainty??null],undefined,l.resource_ref)),...u.filter(x=>!array(x.facts.locations).length).map(x=>row(x,[null,null,null]))],note:'Localización configurada no demuestra transferencia real ni cumplimiento jurídico.'}}
 case 'CUM-06':return {stats:stats(['Unidades consideradas',u.length]),columns:['Reglas S3','Versionado','Eliminación KB','Respaldos','Logs'],rows:rows(x=>[knownCount(obj(x.facts.s3_lifecycle).rules),obj(x.facts.s3_lifecycle).versioning_status??null,x.facts.kb_deletion_policy??null,knownCount(x.facts.backup_retention),knownCount(x.facts.logs_retention)]),note:'Los períodos de retención corresponden a capas distintas.'};
 default:return {stats:stats(['Unidades',u.length]),columns:['Estado'],rows:rows(x=>[x.status]),note:'Medición adicional del catálogo; consultar evidencia.'};
 }
}
function num(v:unknown){return isNum(v)?v:null}

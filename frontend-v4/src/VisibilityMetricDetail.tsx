import Input from '@cloudscape-design/components/input';
import Button from '@cloudscape-design/components/button';
import Box from '@cloudscape-design/components/box';
import Table from '@cloudscape-design/components/table';
import {MeasurementStatus} from './MeasurementStatus.tsx';
import {MeasurementBar,MeasurementDonut} from './MeasurementCharts.tsx';
import {MetricRecommendations} from './RecommendationContext.tsx';
import React,{useEffect,useState} from 'react';
import {type Measurement,type Report,type Unit,type Recommendation,type Scan,fmt,isNum,STATES,TYPES,label,documentCountField,hasMultiformatDocumentFacts,isMultiformatReport} from './model.ts';
import {metricResourceRef,metricView,descriptionComposition,processingInventory,observabilityComposition,associationObservation,associationCount,observabilityCategory,freshnessComposition,freshnessAge,indexingComposition,ingestionComposition,vectorComposition,isObjectMetadataUnit,filteredMeasurement,type Cell,type AssociationState} from './metrics.ts';
import {Glyph,pillarColors,EvidenceComparison,TableFilter,TablePagination} from './ui.tsx';
import {remainingSummary,remainingTable,exposureComposition,exposureCategory,exposureOverview,identityComposition,auditComposition,sensitivityComposition,locationComposition,retentionComposition,type EvidenceRow,type EvidenceSummary} from './RemainingMetricViews.ts';

const colors={blue:'#285bd7',slate:'#a7b5ca',amber:'#d09a3c',unknown:'#64748b'};
const distributionColors:Record<string,string>={
 present:colors.blue,complete:colors.blue,absent:colors.slate,stopped:colors.slate,
 unknown:colors.amber,unverified:colors.amber,active:colors.amber,
 empty:'#718399',other:'#718399',failed:'#c56b60','public-signal':'#c56b60','location-configured':'#8da9d1',
};
function DistributionBar({label,items,total,selected}:{label:string;items:{name:string;count:number;tone:string}[];total:number;selected?:string}){
 return <MeasurementBar label={label} total={total} selected={selected}
  segments={items.map(item=>({name:item.name,value:item.count,color:distributionColors[item.tone]}))}/>;
}
const validCount=(v:unknown):v is number=>isNum(v)&&v>=0&&Number.isInteger(v);
const asCount=(v:unknown)=>validCount(v)?v:null;
const obj=(v:unknown):Record<string,any>=>v&&typeof v==='object'&&!Array.isArray(v)?v as Record<string,any>:{};
const arr=(v:unknown):any[]=>Array.isArray(v)?v:[];
const refOf=(u:Unit):string=>u.facts.resource_ref??u.facts.source_ref??u.facts.kb_ref??u.scope_refs[0]??'';
const eligible=(u:Unit)=>u.status!=='NOT_APPLICABLE';
const readable=(u:Unit)=>eligible(u)&&u.status!=='NOT_MEASURED';
const textValue=(v:unknown):string|null=>typeof v==='string'&&v.length?v:null;
const configValue=(v:unknown,keys:string[]):string|null=>{
 if(typeof v==='string')return v==='unknown'?'No informado':v==='managed'?'Administrado':v;
 const data=obj(v);
 for(const k of keys){const x=textValue(data[k]);if(x)return x;}
 return data.origin==='explicit'?'Configuración observada':data.origin==='managed'?'Administrado':data.origin==='default'?'Predeterminado':data.origin==='not_applicable'?'No aplica':data.origin==='unknown'?'No informado':null;
};
const modelName=(v:unknown)=>{const t=textValue(v);return t?t.split('/').pop()??t:null};
type VisSummary=EvidenceSummary;
export function visibilitySummary(m:Measurement,report:Report):VisSummary{
 if(!m.measurement_id.startsWith('VIS-'))return remainingSummary(m,report);
 const v=metricView(m,report),units=m.units.filter(eligible);
 switch(m.measurement_id){
  case 'VIS-02-M01':{
   const d=descriptionComposition(m);
   return {kind:'donut',heading:'Descripción de recursos',categories:[{name:'Con campos adicionales',value:d.yes,tone:'blue'},{name:'Solo campos básicos',value:d.no,tone:'slate'},{name:'Sin verificar',value:d.unknown,tone:'amber'}],denominator:d.eligible,scope:fmt(d.eligible)+' recursos considerados · '+fmt(d.verified)+' verificados',note:'Se evalúa la presencia de descripciones, no el contenido ni los metadatos internos de documentos.'};
  }
  case 'VIS-02-M02':{
   const field=(u:Unit,k:'eligible'|'matched'|'unmatched')=>{const v=documentCountField(u.facts,k);return readable(u)&&validCount(v)?v:null;};
   const sumField=(k:'eligible'|'matched'|'unmatched')=>units.length&&units.every(u=>field(u,k)!==null)?units.reduce((n,u)=>n+(field(u,k)??0),0):null;
   const d=sumField('eligible'),yes=sumField('matched'),no=sumField('unmatched');
   const complete=units.length>0&&units.every(u=>readable(u)&&(hasMultiformatDocumentFacts(u.facts)?u.facts.eligibility_complete===true:u.facts.listing_complete===true&&u.facts.filter_resolution==='resolved'));
   const docs=isMultiformatReport(report)?'documentos':'PDF';
   return {kind:'donut',heading:'Archivos metadata.json',categories:[{name:'Con metadata.json',value:yes,tone:'blue'},{name:'Sin metadata.json',value:no,tone:'slate'}],denominator:complete?d:null,scope:fmt(d)+' '+docs+' elegibles · '+fmt(units.length)+' orígenes considerados',note:d===0&&complete?'No hay '+docs+' elegibles.':!complete?'No se acredita la elegibilidad completa del origen.':'Se comprueba la existencia por nombre, no el contenido ni su uso.'};
  }
  case 'VIS-04-M01':{const d=processingInventory(m,report);return {kind:'counts',heading:'Configuración observada',categories:[{name:'Knowledge Bases identificadas',value:d.bases,tone:'blue'},{name:'Orígenes identificados',value:d.sources,tone:'slate'}],scope:'',note:'Configuración declarada, no evidencia de uso efectivo.'};}
  default:{
   const bases=new Set(units.map(u=>metricResourceRef(m,u,report)).filter(id=>report.resources.some(r=>r.resource_id===id&&r.type==='knowledge_base')));
   return {kind:'counts',heading:'Observabilidad de Knowledge Bases',categories:[{name:'Destinos de registro asociados',value:asCount(v.stats[0]?.value),tone:'blue'},{name:'Alarmas asociadas',value:asCount(v.stats[1]?.value),tone:'slate'}],scope:fmt(bases.size)+' Knowledge Bases identificadas',note:'Una asociación no acredita cobertura de errores de ingesta.'};
  }
 }
}
function RetentionDistribution({measurement,report,selected='all',onSelect}:{measurement:Measurement;report:Report;selected?:string;onSelect?:(s:string)=>void}){
 const d=retentionComposition(measurement,report),tones=['complete','stopped','unverified'];
 const legend=d.groups[0].counts.map((c,i)=>({...c,tone:tones[i],count:d.groups.reduce((n,g)=>n+g.counts[i].count,0)})).filter(c=>c.count>0);
 if(!d.applicable)return <div className="metric-rec-empty">Sin ámbitos considerados</div>;
 return <div className="exposure-composition audit-composition">
 {d.total>0&&<section className="audit-group"><div className="observability-preview-heading"><b>Configuración S3</b><small>{d.total} ámbitos</small></div>
 {d.groups.map(g=><div className="audit-group" key={g.name}><div className="retention-bar-heading"><small>{g.name}</small><div className="metric-bar-counts">{g.counts.map((c,i)=>{const key=g.name+' · '+c.name;if(!c.count)return null;const content=<><i className={tones[i]}/>{c.count}</>;return onSelect?<button key={key} type="button" title={c.name} aria-label={key+': '+c.count} aria-pressed={selected===key} onClick={()=>onSelect(selected===key?'all':key)}>{content}</button>:<span key={key} title={c.name}>{content}</span>})}</div></div><DistributionBar label={g.name} total={d.total} items={g.counts.map((c,i)=>({...c,tone:tones[i]}))} selected={selected.startsWith(g.name+' · ')?selected.slice(g.name.length+3):selected}/></div>)}
 <div className="exposure-chips">{legend.map(c=><span className="exposure-chip" key={c.name}><i className={c.tone}/><span>{c.name}</span></span>)}</div></section>}
 <div className="freshness-values"><div><small>Puntos de recuperación observados</small><strong>{d.backups===null?'—':fmt(d.backups)}</strong></div><div><small>Grupos de logs observados</small><strong>{d.logs===null?'—':fmt(d.logs)}</strong></div></div>
 </div>;
}
function LocationDistribution({measurement,report,rows,selected='all',onSelect}:{measurement:Measurement;report:Report;rows?:EvidenceRow[];selected?:string;onSelect?:(s:string)=>void}){
 const d=locationComposition(rows??remainingTable(measurement,report).rows);
 const items=d.counts.map((c,i)=>({...c,tone:['complete','location-configured','stopped','unverified'][i]})).filter(c=>c.count>0);
 if(!d.total&&!d.unresolvedQueries)return <div className="metric-rec-empty">Sin localizaciones registradas</div>;
 const chips=[...items,...(d.unresolvedQueries?[{name:'Consulta sin resolver',count:d.unresolvedQueries,tone:'unverified'}]:[])];
 return <div className="exposure-composition location-composition">
 <div className="freshness-values"><div><small>Regiones identificadas</small><strong>{d.regions?fmt(d.regions):'—'}</strong></div><div><small>Localizaciones registradas</small><strong>{d.total?fmt(d.total):'—'}</strong></div></div>
 {d.total>0&&<DistributionBar label="Localizaciones registradas" total={d.total} items={items}/>}
 <div className="exposure-chips">{chips.map(c=>{const content=<><i className={c.tone} style={{background:c.tone==='location-configured'?'#8da9d1':undefined}}/><span>{c.name}</span><b>{c.count}</b></>;return onSelect?<button type="button" key={c.name} className={'exposure-chip'+(selected===c.name?' active':'')} aria-pressed={selected===c.name} onClick={()=>onSelect(selected===c.name?'all':c.name)}>{content}</button>:<span className="exposure-chip" key={c.name}>{content}</span>})}</div>
 </div>;
}
function SensitivityDistribution({measurement,report,selected='all',onSelect}:{measurement:Measurement;report:Report;selected?:string;onSelect?:(s:string)=>void}){
 const d=sensitivityComposition(measurement,report);
 const chips=(items:{name:string;count:number}[],prefix:string,tones:string[])=>items.map((c,i)=>({...c,tone:tones[i]})).filter(c=>c.count>0).map(c=>{const key=prefix+' · '+c.name,content=<><i className={c.tone}/><span>{c.name}</span><b>{c.count}</b></>;return onSelect?<button type="button" key={key} className={'exposure-chip'+(selected===key?' active':'')} aria-pressed={selected===key} onClick={()=>onSelect(selected===key?'all':key)}>{content}</button>:<span className="exposure-chip" key={key}>{content}</span>});
 if(!d.tagTotal&&!d.macieTotal)return <div className="metric-rec-empty">Sin recursos aplicables</div>;
 return <div className="exposure-composition">
 {d.tagTotal>0&&<section className="exposure-group"><div className="observability-preview-heading"><b>Clasificación declarada</b><small>{d.tagTotal} recursos</small></div><DistributionBar label="Clasificación declarada" total={d.tagTotal} items={d.tagCounts.map((c,i)=>({...c,tone:['complete','stopped','unverified'][i]}))}/><div className="exposure-chips">{chips(d.tagCounts,'Clasificación',['complete','stopped','unverified'])}</div></section>}
 {d.macieTotal>0&&<section className="exposure-group"><div className="observability-preview-heading"><b>Sensibilidad detectada · Macie</b><small>{d.macieTotal} orígenes</small></div><div className="freshness-values"><div><small>Hallazgos observados</small><strong>{d.findings===null?'—':!d.complete&&d.findings>0?'≥ '+fmt(d.findings):!d.complete?'—':fmt(d.findings)}</strong></div><div><small>Documentos identificados</small><strong>{d.documents===null?'—':!d.complete&&d.documents>0?'≥ '+fmt(d.documents):!d.complete?'—':fmt(d.documents)}</strong></div></div><div className="exposure-chips">{chips(d.macieCounts,'Macie',['public-signal','complete','stopped','unverified'])}</div></section>}
 </div>;
}
function AuditDistribution({measurement,report,selected='all',onSelect}:{measurement:Measurement;report:Report;selected?:string;onSelect?:(s:string)=>void}){
 const d=auditComposition(measurement,report);
 if(!d.total)return <div className="metric-rec-empty">Sin ámbitos considerados</div>;
 const tones=['complete','stopped','unverified'];
 const legend=d.groups[0].counts.map((c,i)=>({...c,tone:tones[i],count:d.groups.reduce((n,g)=>n+g.counts[i].count,0)})).filter(c=>c.count>0);
 const groups=[{label:'Eventos de gestión',rows:d.groups.slice(0,2)},{label:'Eventos de datos',rows:d.groups.slice(2,4)}];
 return <div className="exposure-composition audit-composition">{groups.map(g=>{
  const sameTotal=g.rows.every(r=>r.total===g.rows[0].total);
  const total=g.rows[0].total;
  return <section className="audit-group" key={g.label}>
   <div className="observability-preview-heading"><b>{g.label}</b>{sameTotal&&<small>{total?total+' ámbitos':'No aplica'}</small>}</div>
   {g.rows.map(r=><div key={r.key} className="audit-series">
    <span className="audit-series-label">{r.operation==='read'?'Lectura':'Escritura'}</span>
    {r.total>0?<><DistributionBar label={r.label} total={r.total} items={r.counts.map((c,i)=>({...c,tone:tones[i]}))} selected={selected}/><div className="metric-bar-counts">{r.counts.map((c,i)=>c.count>0?<span key={c.name} title={c.name}><i className={tones[i]}/>{c.count}</span>:null)}</div></>:<small className="audit-series-na">No aplica</small>}
    {!sameTotal&&<small className="audit-series-total">{r.total}</small>}
   </div>)}
  </section>
 })}
 <div className="exposure-chips">{legend.map(c=>{const content=<><i className={c.tone}/><span>{c.name}</span></>;return onSelect?<button type="button" key={c.name} className={'exposure-chip'+(selected===c.name?' active':'')} aria-pressed={selected===c.name} onClick={()=>onSelect(selected===c.name?'all':c.name)}>{content}</button>:<span className="exposure-chip" key={c.name}>{content}</span>})}</div>
 </div>;
}
function IdentityDistribution({measurement,report,selected='all',onSelect}:{measurement:Measurement;report:Report;selected?:string;onSelect?:(s:string)=>void}){
 const d=identityComposition(measurement,report);
 if(!d.total)return <div className="metric-rec-empty">Sin roles considerados</div>;
 const items=d.counts.map((c,i)=>({...c,tone:['complete','stopped','unverified'][i]})).filter(c=>c.count>0);
 return <div className="exposure-composition identity-composition">
  <div className="freshness-values"><div><small>Roles considerados</small><strong>{fmt(d.total)}</strong></div><div><small>Políticas observadas</small><strong>{fmt(d.policyCount)}</strong></div></div>
  <DistributionBar label="Roles considerados" total={d.total} items={items}/>
  <div className="exposure-chips">{items.map(c=>{const content=<><i className={c.tone}/><span>{c.name}</span><b>{c.count}</b></>;return onSelect?<button type="button" key={c.name} className={'exposure-chip'+(selected===c.name?' active':'')} aria-pressed={selected===c.name} onClick={()=>onSelect(selected===c.name?'all':c.name)}>{content}</button>:<span key={c.name} className="exposure-chip">{content}</span>})}</div>
 </div>;
}
function ExposureOverview({measurement,report,selected='all',onSelect}:{measurement:Measurement;report:Report;selected?:string;onSelect?:(s:string)=>void}){
 const d=exposureOverview(measurement,report);
 if(!d.total)return <div className="metric-rec-empty">Sin recursos aplicables</div>;
 const items=d.counts.map((c,i)=>({...c,tone:['public-signal','complete','unverified','stopped'][i]})).filter(c=>c.count>0);
 return <div className="exposure-composition exposure-overview">
  <div className="observability-preview-heading"><b>Recursos considerados</b><strong>{fmt(d.total)}</strong></div>
  <DistributionBar label="Recursos considerados" total={d.total} items={items}/>
  <div className="exposure-chips">{items.map(c=>{const content=<><i className={c.tone}/><span>{c.name}</span><b>{c.count}</b></>;return onSelect?<button type="button" key={c.name} className={'exposure-chip'+(selected===c.name?' active':'')} aria-pressed={selected===c.name} onClick={()=>onSelect(selected===c.name?'all':c.name)}>{content}</button>:<span key={c.name} className="exposure-chip">{content}</span>})}</div>
 </div>;
}
function ExposureDistribution({measurement,report,selected='all',onSelect}:{measurement:Measurement;report:Report;selected?:string;onSelect?:(s:string)=>void}){
 const groups=exposureComposition(measurement,report);
 if(!groups.length)return <div className="metric-rec-empty">Sin recursos aplicables</div>;
 return <div className="exposure-composition">{groups.map(g=>{
  const items=g.counts.map((c,i)=>({...c,tone:c.name==='Sin verificar'?'unverified':i===0?'complete':i===1?'stopped':'other'})).filter(c=>c.count>0);
  return <section key={g.id} className="exposure-group">
   <div className="observability-preview-heading"><b>{g.heading}</b><small>{g.total}</small></div>
   {g.id==='block'&&<DistributionBar label={g.heading} total={g.total} items={items}/>}
   <div className="exposure-chips">{items.map(c=>{const key=exposureCategory(g.id,c.name),content=<><i className={c.tone}/><span>{c.name}</span><b>{c.count}</b></>;return onSelect?<button type="button" key={key} className={'exposure-chip'+(selected===key?' active':'')} aria-pressed={selected===key} onClick={()=>onSelect(selected===key?'all':key)}>{content}</button>:<span key={key} className="exposure-chip">{content}</span>})}</div>
  </section>
 })}</div>;
}
function VectorDistribution({measurement,selected='all',onSelect}:{measurement:Measurement;selected?:string;onSelect?:(s:string)=>void}){
 const d=vectorComposition(measurement);
 const items=d.counts.slice(0,3).map((x,i)=>({...x,tone:['complete','failed','active'][i]}));
 if(!d.total)return <div className="metric-rec-empty">Sin almacenamientos considerados</div>;
 return <div className="freshness-composition ingestion-composition">
  <div className="observability-preview-heading"><b>Almacenamiento vectorial</b><small>{d.total} unidades</small></div>
  <div className="processing-preview-values">{d.technologies.map(t=><span key={t.name} className={'processing-chip'+(t.name==='Sin verificar'?' processing-unknown':'')}><span>{t.name}</span><b>{t.count}</b></span>)}</div>
  <div className="observability-preview-heading"><b>Compatibilidad de configuración</b></div>
  {d.comparable>0?<><DistributionBar label="Compatibilidad de configuración" total={d.comparable} items={items}/>
  <div className="freshness-key">{items.map(x=>{const content=<><i className={x.tone}/><b>{x.count}</b><span>{x.name}</span></>;return onSelect?<button type="button" key={x.name} className={'freshness-key-item'+(selected===x.name?' active':'')} aria-pressed={selected===x.name} onClick={()=>onSelect(selected===x.name?'all':x.name)}>{content}</button>:<span key={x.name} className="freshness-key-item">{content}</span>})}</div></>:<small className="muted">No aplica</small>}
  {d.notApplicable>0&&<small className="muted">{d.notApplicable} {d.notApplicable===1?'unidad no aplicable':'unidades no aplicables'}</small>}
 </div>;
}
function IngestionDistribution({measurement,selected='all',onSelect}:{measurement:Measurement;selected?:string;onSelect?:(s:string)=>void}){
 const d=ingestionComposition(measurement),tones=['complete','failed','stopped','active','unverified'];
 const items=d.counts.map((x,i)=>({...x,tone:tones[i]})).filter((x,i)=>i<4||x.count>0);
 if(!d.origins)return <div className="metric-rec-empty">Sin orígenes considerados</div>;
 return <div className="freshness-composition ingestion-composition">
  <div className="observability-preview-heading"><b>Ejecuciones observadas</b><strong>{fmt(d.total)}</strong></div>
  {d.total!==null&&d.total>0?<><DistributionBar label="Ejecuciones observadas" total={d.total} items={items.map(item=>({...item,tone:item.tone==='unverified'?'other':item.tone}))}/>
  <div className="freshness-key">{items.map(x=>{const content=<><i className={x.tone}/><b>{x.count}</b><span>{x.name}</span></>;return onSelect?<button type="button" key={x.name} className={'freshness-key-item'+(selected===x.name?' active':'')} aria-pressed={selected===x.name} onClick={()=>onSelect(selected===x.name?'all':x.name)}>{content}</button>:<span key={x.name} className="freshness-key-item">{content}</span>})}</div></>:<small className="muted">{d.total===0&&d.historyComplete?'Sin ejecuciones en la ventana':'Historial no verificable'}</small>}
  {!d.historyComplete&&d.total!==null&&d.total>0&&<small className="muted">Historial incompleto</small>}
  <div className="freshness-values"><div><small>Documentos fallidos</small><strong>{fmt(d.failed)}</strong></div><div><small>Proporción de errores</small><strong>{d.ratio===null?'—':fmt(Math.round(d.ratio*10)/10)+' %'}</strong></div></div>
  {d.scanned!==null&&<small className="muted">{fmt(d.scanned)} documentos consultados · {fmt(d.comparable)} ejecuciones comparables</small>}
 </div>;
}
function FreshnessDistribution({measurement,selected='all',onSelect}:{measurement:Measurement;selected?:string;onSelect?:(s:string)=>void}){
 const d=freshnessComposition(measurement),tones=['present','absent','unknown','empty'];
 const items=d.counts.map((x,i)=>({...x,tone:tones[i]})).filter(x=>!['Sin PDF','Sin documentos elegibles'].includes(x.name)||x.count>0);
 if(!d.total)return <div className="metric-rec-empty">Sin orígenes considerados</div>;
 return <div className="freshness-composition">
  <div className="freshness-values"><div><small>Mayor antigüedad observada</small><strong>{freshnessAge(d.maxAge)??'—'}</strong></div><div><small>Cambios posteriores observados</small><strong>{fmt(d.changes)}</strong></div></div>
  <div className="observability-preview-heading"><b>Cambios por origen</b><small>{d.total} orígenes</small></div>
  <DistributionBar label="Cambios por origen" total={d.total} items={items}/>
  <div className="freshness-key">{items.map(x=>{const content=<><i className={x.tone}/><b>{x.count}</b><span>{x.name}</span></>;return onSelect?<button type="button" className={'freshness-key-item'+(selected===x.name?' active':'')} key={x.name} aria-pressed={selected===x.name} onClick={()=>onSelect(selected===x.name?'all':x.name)}>{content}</button>:<span key={x.name} className="freshness-key-item">{content}</span>})}</div>
 </div>;
}
function ObservabilityDistribution({measurement,report,selected='all',onSelect,preview=false}:{measurement:Measurement;report:Report;selected?:string;onSelect?:(s:string)=>void;preview?:boolean}){
 const groups=observabilityComposition(measurement,report);
 const states:AssociationState[]=['present','absent','unknown'];
 const names={present:'Con asociación',absent:'Sin asociación',unknown:'Sin verificar'};
 if(!groups[0]?.total)return <div className="metric-rec-empty">Sin Knowledge Bases consideradas</div>;
 if(preview)return <div className="observability-preview-compact">
  <div className="observability-preview-scope"><small>{groups[0].total} Knowledge Bases</small></div>
  {groups.map(g=><div key={g.key} className="observability-preview-row">
   <div className="observability-preview-heading"><b>{g.label}</b><div className="observability-preview-counts">{states.map(s=><span key={s} className={s} title={names[s]+': '+g.counts[s]} aria-label={names[s]+': '+g.counts[s]}>{fmt(g.counts[s])}</span>)}</div></div>
   <DistributionBar label={g.label} total={g.total} items={states.map(tone=>({name:names[tone],count:g.counts[tone],tone}))}/>
  </div>)}
  <div className="observability-preview-key">{states.map(s=><span key={s}><i className={s}/>{names[s]}</span>)}</div>
 </div>;
 return <div className="observability-composition">{groups.map(g=><section key={g.key} className="observability-group">
  <div className="processing-preview-heading"><b>{g.label}</b><small>{g.total} KB</small></div>
  <DistributionBar label={g.label} total={g.total} items={states.map(tone=>({name:names[tone],count:g.counts[tone],tone}))}/>
  <div className="observability-legend">{states.map(s=>{
   const category=observabilityCategory(g.key,s),active=selected===category;
   const contents=<><i className={s}/><span>{names[s]}</span><b>{g.counts[s]}</b></>;
   return onSelect?<button key={s} type="button" aria-pressed={active} className={'observability-legend-item'+(active?' active':'')} onClick={()=>onSelect(active?'all':category)}>{contents}</button>:<div key={s} className="observability-legend-item">{contents}</div>;
  })}</div>
 </section>)}</div>;
}
export function VisibilitySummary({measurement,report,compact=false,selected='all',onSelect,exposureByType=false}:{measurement:Measurement;report:Report;compact?:boolean;selected?:string;onSelect?:(s:string)=>void;exposureByType?:boolean}){
 if(measurement.measurement_id==='CUM-06')return <RetentionDistribution measurement={measurement} report={report} selected={selected} onSelect={onSelect}/>;
 if(measurement.measurement_id==='CUM-02')return <LocationDistribution measurement={measurement} report={report} selected={selected} onSelect={onSelect}/>;
 if(measurement.measurement_id==='CUM-01')return <SensitivityDistribution measurement={measurement} report={report} selected={selected} onSelect={onSelect}/>;
 if(measurement.measurement_id==='SEG-07')return <AuditDistribution measurement={measurement} report={report} selected={selected} onSelect={onSelect}/>;
 if(measurement.measurement_id==='SEG-04')return <IdentityDistribution measurement={measurement} report={report} selected={selected} onSelect={onSelect}/>;
 if(measurement.measurement_id==='SEG-03')return exposureByType?<ExposureDistribution measurement={measurement} report={report} selected={selected} onSelect={onSelect}/>:<ExposureOverview measurement={measurement} report={report} selected={selected} onSelect={onSelect}/>;
 if(measurement.measurement_id==='CAL-08')return <VectorDistribution measurement={measurement} selected={selected} onSelect={onSelect}/>;
 if(measurement.measurement_id==='CAL-07')return <IngestionDistribution measurement={measurement} selected={selected} onSelect={onSelect}/>;
 if(measurement.measurement_id==='CAL-02')return <FreshnessDistribution measurement={measurement} selected={selected} onSelect={onSelect}/>;
 if(measurement.measurement_id==='VIS-05-M02')return <ObservabilityDistribution measurement={measurement} report={report} selected={selected} onSelect={onSelect} preview={!compact&&!onSelect}/>;
 const s=visibilitySummary(measurement,report);
 const d=s.denominator;
 if(measurement.units.length===0)return <div className="metric-rec-empty">No hay unidades para el conjunto seleccionado.</div>;
 const complete=s.kind==='donut'&&validCount(d)&&d>0&&s.categories.every(c=>validCount(c.value))&&s.categories.reduce((a,c)=>a+(validCount(c.value)?c.value:0),0)===d;
 const noDescriptionEvidence=measurement.measurement_id==='VIS-02-M01'&&complete&&descriptionComposition(measurement).verified===0;
 const noIndexEvidence=measurement.measurement_id==='CAL-04'&&complete&&!indexingComposition(measurement).hasEvidence;
 const noTransportEvidence=measurement.measurement_id==='SEG-02'&&complete&&s.categories.find(c=>c.name==='Sin verificar')?.value===d;
 const noMalwareEvidence=measurement.measurement_id==='SEG-08'&&complete&&s.categories.find(c=>c.name==='Sin verificar')?.value===d;
 const noEvidence=noDescriptionEvidence||noIndexEvidence||noTransportEvidence||noMalwareEvidence;
 const current=s.categories.find(c=>c.name===selected)??s.categories[0];
 const pct=(v:Cell)=>complete&&validCount(v)?fmt(Math.round(v/d!*1000)/10)+'%':'—';
 return <div className={'tag-composition visibility-composition '+(compact?'tag-composition-detail':'tag-composition-preview')+(s.kind==='counts'?' vis-counts':'')+(!measurement.measurement_id.startsWith('VIS-')?' extended-composition':'')}>
  <div className="tag-composition-body">
   {s.kind==='donut'&&<div className="tag-composition-chart">
    <MeasurementDonut label={s.heading} selected={selected}
     segments={complete?s.categories.map(c=>({name:c.name,value:Number(c.value),color:colors[c.tone]})):[]}
     value={noEvidence?'—':pct(current?.value??null)}
     description={noEvidence?'No verificado':complete&&current?`${fmt(current.value)} de ${fmt(d)}`:d===0?'Sin elementos':'No calculable'}/>
   </div>}
   <div className="tag-composition-categories">{s.categories.filter(c=>measurement.measurement_id!=='SEG-08'||!validCount(c.value)||c.value>0).map(c=>{
    const unobserved=noEvidence&&c.name!=='Sin verificar';
    const contents=<><strong className="tag-composition-number">{unobserved?'—':fmt(c.value)}</strong><span className="tag-composition-copy"><b>{c.name}</b><small>{unobserved?'Sin evidencia':s.kind==='donut'?(complete?pct(c.value)+' del total':c.value===null?'Sin evidencia':'Conteo observado'):c.value===null?'Sin evidencia':typeof c.value==='string'?'Valor observado':'Conteo observado'}</small></span></>;
    return onSelect&&s.kind==='donut'?<button type="button" className={'tag-composition-category '+c.tone+(selected===c.name?' active':'')} key={c.name} aria-pressed={selected===c.name} onClick={()=>onSelect(selected===c.name?'all':c.name)}>{contents}</button>:<div className={'tag-composition-category '+c.tone} key={c.name}>{contents}</div>;
   })}</div>
  </div>
  <div className="tag-composition-scope">{s.scope}</div>
  {s.kind==='donut'&&!complete&&<small className="tag-composition-note">{s.note??'Distribución no calculable.'}</small>}
 </div>
}
type VisRow={unit:Unit;ref:string;name:string;type:string;region:string;cells:Cell[];categories:string[];kbName?:string|null};
function visibilityRows(m:Measurement,report:Report):{heading:string;columns:string[];rows:VisRow[]}{
 if(!m.measurement_id.startsWith('VIS-'))return remainingTable(m,report);
 const make=(u:Unit,cells:Cell[],categories:string[]=[],ref=refOf(u)):VisRow=>{const r=report.resources.find(x=>x.resource_id===ref);return {unit:u,ref,name:label(report,ref),type:TYPES[r?.type??'']??r?.type??'No identificado',region:r?.region??'Región no informada',cells,categories}};
 const units=m.units;
 switch(m.measurement_id){
  case 'VIS-02-M01':return {heading:'Recursos evaluados',columns:['Campos adicionales','Metadatos observados'],rows:units.filter(u=>!isObjectMetadataUnit(u)).map(u=>{
   const n=readable(u)?asCount(u.facts.additional_present_count):null;
   const fields=readable(u)&&Array.isArray(u.facts.optional_fields)?arr(u.facts.optional_fields).filter(x=>x?.present===true).map(x=>textValue(x.field??x.key)).filter(Boolean):null;
   return make(u,[n,fields?.length?fields.join(', '):n===0?'Ninguno observado':null],[!eligible(u)?'No aplica':n===null?'Sin verificar':n>0?'Con campos adicionales':'Solo campos básicos']);
  })};
  case 'VIS-02-M02':return {heading:'Orígenes documentales',columns:[isMultiformatReport(report)?'Documentos elegibles':'PDF elegibles','Con metadata.json','Sin metadata.json','JSON huérfanos'],rows:units.map(u=>{
   const c=(k:'eligible'|'matched'|'unmatched')=>{const v=documentCountField(u.facts,k);return readable(u)?asCount(v):null;};
   const yes=c('matched'),no=c('unmatched');
   return make(u,[c('eligible'),yes,no,readable(u)?asCount(u.facts.orphan_sidecar_count):null],[...(yes!==null&&yes>0?['Con metadata.json']:[]),...(no!==null&&no>0?['Sin metadata.json']:[]),...(!eligible(u)?['No aplica']:yes===null||no===null?['Sin verificar']:[])]);
  })};
  case 'VIS-04-M01':return {heading:'Configuración por Knowledge Base y origen',columns:['Origen','Tipo de KB','Parsing','Chunking','Embeddings','Dimensiones'],rows:units.map(u=>{
   const f=u.facts,e=obj(f.embeddings);
   return make(u,readable(u)?[textValue(f.source_ref)?label(report,f.source_ref):null,f.kb_type==='MANAGED'?'Administrada':f.kb_type==='VECTOR'?'Vectorial':textValue(f.kb_type),configValue(f.parsing,['strategy','type','parsing_strategy']),configValue(f.chunking,['strategy','type','chunking_strategy']),modelName(e.model_arn)??configValue(e,['model_id']),asCount(e.dimensions)]:[null,null,null,null,null,null],[],textValue(f.kb_ref)??refOf(u));
  })};
  default:return {heading:'Knowledge Bases evaluadas',columns:['Destinos de registro','Alarmas asociadas'],rows:units.map(u=>make(u,[associationCount(u,'logging_destinations'),associationCount(u,'alarms')],eligible(u)?[observabilityCategory('logging_destinations',associationObservation(u,'logging_destinations').state),observabilityCategory('alarms',associationObservation(u,'alarms').state)]:['No aplica'],metricResourceRef(m,u,report)))};
 }
}
type DetailProps={measurement:Measurement;report:Report;title:string;question:string;recommendations:Recommendation[];aiStatus:Scan['aiStatus'];onBack:()=>void;onOpenUnit:(m:Measurement,u:Unit,ref?:string)=>void;onOpenRecommendation:(r:Recommendation)=>void;recommendationContent?:React.ReactNode;onOpenSovereignty?:()=>void};
function IngestionHistory({measurement:m,report,onOpenUnit}:{measurement:Measurement;report:Report;onOpenUnit:DetailProps['onOpenUnit']}){
 const [page,setPage]=useState(0);
 const rows=m.units.filter(eligible).flatMap(u=>arr(u.facts.jobs).map((j,i)=>({u,j,i,ref:metricResourceRef(m,u,report)})));
 const pages=Math.max(1,Math.ceil(rows.length/8)),p=Math.min(page,pages-1);
 return <section className="tag-resource-section">
  <div className="resource-heading"><h2>Historial de ejecuciones observado ({rows.length})</h2></div>
  <Table className="measurement-evidence-table" variant="embedded" contentDensity="compact" wrapLines items={rows.slice(p*8,(p+1)*8)} trackBy={({u,i})=>`${u.unit_id}-${i}`}
   ariaLabels={{tableLabel:'Historial de ejecuciones observado'}}
   columnDefinitions={[
    {id:'source',header:'Origen',isRowHeader:true,cell:({u,ref})=><button type="button" className="link" onClick={()=>onOpenUnit(m,u,ref)}>{label(report,ref)}</button>},
    {id:'job',header:'Ejecución',cell:({j})=>fmt(j.job_id??j.ingestion_job_id??null)},
    {id:'start',header:'Inicio',cell:({j})=>fmt(j.started_at??null)},
    {id:'status',header:'Estado',cell:({j})=>fmt(j.status)},
    {id:'duration',header:'Duración (s)',cell:({j})=>fmt(j.duration_seconds)},
    {id:'scanned',header:'Documentos consultados',cell:({j})=>fmt(j.statistics?.numberOfDocumentsScanned??j.documents_scanned)},
    {id:'failed',header:'Fallidos',cell:({j})=>fmt(j.statistics?.numberOfDocumentsFailed??j.documents_failed)},
   ]}
   pagination={<TablePagination page={p} pages={pages} onChange={setPage}/>}
  />
 </section>;
}
export function VisibilityMetricDetail({measurement:m,report,title,question,onBack,onOpenUnit,recommendations,aiStatus,onOpenRecommendation,onOpenSovereignty}:DetailProps){
 const table=visibilityRows(m,report);
 const processing=m.measurement_id==='VIS-04-M01';
 const observability=m.measurement_id==='VIS-05-M02';
 const freshness=m.measurement_id==='CAL-02';
 const indexing=m.measurement_id==='CAL-04',reliability=m.measurement_id==='CAL-07',vector=m.measurement_id==='CAL-08',encryption=m.measurement_id==='SEG-01-06',transport=m.measurement_id==='SEG-02',exposure=m.measurement_id==='SEG-03',identity=m.measurement_id==='SEG-04',audit=m.measurement_id==='SEG-07',malware=m.measurement_id==='SEG-08',sensitivity=m.measurement_id==='CUM-01',location=m.measurement_id==='CUM-02',retention=m.measurement_id==='CUM-06',sourceQuality=freshness||indexing||reliability||malware;
 const synchronized=['VIS-02-M01','VIS-02-M02','VIS-05-M02','CAL-02','CAL-04','CAL-07','CAL-08','SEG-01-06','SEG-02','SEG-03','SEG-04','SEG-07','SEG-08','CUM-01','CUM-02','CUM-06'].includes(m.measurement_id);
 const [query,setQuery]=useState(''),[category,setCategory]=useState('all'),[type,setType]=useState('all'),[state,setState]=useState('all'),[page,setPage]=useState(0),[kb,setKb]=useState('all');
 useEffect(()=>setPage(0),[query,category,type,state,kb]);
 const bases=report.resources.filter(r=>r.type==='knowledge_base'&&m.units.some(u=>u.scope_refs.includes(r.resource_id)||u.facts.kb_ref===r.resource_id));
 const inBase=(u:Unit)=>kb==='all'||u.scope_refs.includes(kb)||u.facts.kb_ref===kb;
 const matching=table.rows.filter(r=>(type==='all'||r.type===type)&&(state==='all'||r.unit.status===state)&&inBase(r.unit)&&[r.name,r.type,r.region,r.kbName??'',...r.cells.map(fmt)].join(' ').toLocaleLowerCase('es').includes(query.toLocaleLowerCase('es')));
 const exposureStates=exposure&&type==='all'?exposureOverview(filteredMeasurement(m,new Set(matching.map(r=>r.unit.unit_id))),report).states:null;
 const categoryForRow=(r:typeof matching[number])=>exposureStates?[exposureStates.get(r.ref)??'No aplica']:r.categories;
 const filtered=matching.filter(r=>category==='all'||categoryForRow(r).includes(category));
 const chartFiltered=(synchronized||processing)&&(type!=='all'||state!=='all'||query.trim()!==''||kb!=='all');
 const chartMeasurement=chartFiltered?filteredMeasurement(m,new Set(matching.map(r=>r.unit.unit_id))):m;
 const summary=visibilitySummary(chartMeasurement,report);
 const categories=[...new Set([...summary.categories.filter(()=>summary.kind==='donut').map(x=>x.name),...(exposureStates?matching.flatMap(categoryForRow):table.rows.flatMap(r=>r.categories))])];
 const types=[...new Set(table.rows.map(r=>r.type))];
 const states=[...new Set(table.rows.map(r=>r.unit.status))];
 const pages=Math.max(1,Math.ceil(filtered.length/8)),p=Math.min(page,pages-1);
 const unavailable=m.status==='NOT_MEASURED'||m.status==='NOT_APPLICABLE';
 const samples=m.measurement_id==='VIS-02-M01'?m.units.filter(isObjectMetadataUnit):[];
 const pillar=m.measurement_id.startsWith('VIS-')?1:m.measurement_id.startsWith('CAL-')?2:m.measurement_id.startsWith('SEG-')?3:4;
 const pillarName=['Responsabilidad','Visibilidad','Calidad','Seguridad','Cumplimiento y privacidad'][pillar];
 const icon=pillar===1?(m.measurement_id==='VIS-04-M01'?'layers':m.measurement_id==='VIS-05-M02'?'quality':'file'):pillar===2?'quality':pillar===3?'shield':'privacy';
 return <section className={'responsibility-detail visibility-detail standard-metric-detail pillar-detail-'+pillar} style={{'--pillar':pillarColors[pillar],'--metric-accent':pillarColors[pillar]} as React.CSSProperties}>
  <nav className="detail-breadcrumb"><Button variant="inline-link" iconName="arrow-left" onClick={onBack}> Diagnóstico · {pillarName}</Button><span>/</span><b>{title}</b></nav>
  <header className="responsibility-hero"><div className="responsibility-title"><span className="responsibility-icon"><Glyph name={icon} size={22}/></span><div><span className="eyebrow">{pillarName.toLocaleUpperCase('es')}</span><h1>{title}</h1><p>{question}</p></div></div><MeasurementStatus s={m.status}/></header>
  <section className="metric-recommendations-section tag-recommendations-top"><div className="detail-section-heading"><div><h2>Acciones de mejora</h2><p>Qué se propone hacer y qué resultados de esta medición lo justifican.</p></div></div><MetricRecommendations items={recommendations} aiStatus={aiStatus} report={report} onOpen={onOpenRecommendation} onOpenUnit={onOpenUnit}/></section>
  {!synchronized&&!processing&&(!unavailable||(m.measurement_id==='VIS-02-M01'&&m.status==='NOT_MEASURED'&&descriptionComposition(m).eligible>0)||(m.measurement_id==='VIS-02-M02'&&m.status==='NOT_MEASURED'&&m.units.length>0))&&<section className="tag-distribution-section compact-tag-distribution"><div className="compact-tag-heading"><h2>{summary.heading}</h2>{!processing&&summary.kind!=='donut'&&<p>{summary.note}</p>}{category!=='all'&&<button className="link" onClick={()=>setCategory('all')}>Mostrar todos</button>}</div>{location?<LocationDistribution measurement={chartMeasurement} report={report} rows={matching} selected={category} onSelect={setCategory}/>:<VisibilitySummary measurement={chartMeasurement} report={report} compact selected={category} onSelect={setCategory} exposureByType={exposure&&type!=='all'}/>}</section>}
  {unavailable&&!synchronized&&!processing&&<section className="panel detail-unavailable"><h2>{m.status==='NOT_APPLICABLE'?'No aplica al alcance':'Evidencia no disponible'}</h2><p>{m.reason_codes?.join(' · ')||'No se dispone de evidencia suficiente para esta medición.'}</p>{m.limitations?.map((x,i)=><small key={i}>{x}</small>)}</section>}
  {location&&onOpenSovereignty&&<div className="row" style={{display:'flex',justifyContent:'flex-end'}}><button type="button" className="secondary" onClick={onOpenSovereignty}><Glyph name="globe" size={16}/> Explorar soberanía digital <Glyph name="arrow" size={15}/></button></div>}
  <section className={"tag-resource-section"+(synchronized?" synchronized-evidence":"")}>
   <div className="detail-section-heading resource-heading"><div><h2>{table.heading} <span className="tag-table-count">({filtered.length})</span></h2><p>Resultados observados · abre un recurso para consultar su ficha técnica. Los filtros cambian esta vista, no las recomendaciones archivadas.</p></div></div>
   <div className="tag-table-tools vis-table-tools">
    <div className="table-search"><Input type="search" ariaLabel="Buscar recursos" placeholder="Buscar recursos…" value={query} onChange={({detail})=>setQuery(detail.value)}/></div>
    {categories.length>0&&<TableFilter label="Categoría" icon="filter" value={category} onChange={setCategory} options={[{value:'all',label:'Todas las categorías'},...categories.map(x=>({value:x,label:x}))]}/>}
    {!processing&&!observability&&!sourceQuality&&!vector&&<TableFilter label="Tipo de recurso" icon="layers" value={type} onChange={v=>{setType(v);if(exposure)setCategory('all')}} options={[{value:'all',label:'Todos los tipos'},...types.map(x=>({value:x,label:x}))]}/>}
    {(m.measurement_id==='VIS-02-M02'||processing||observability||sourceQuality||vector)&&bases.length>0&&<TableFilter label="Knowledge Base" icon="database" value={kb} onChange={setKb} options={[{value:'all',label:'Todas las KB'},...bases.map(r=>({value:r.resource_id,label:r.name??r.resource_id}))]}/>}
    <TableFilter label="Verificación" icon="check" value={state} onChange={setState} options={[{value:'all',label:'Todos los estados'},...states.map(x=>({value:x,label:STATES[x]}))]}/>
   </div>
   <EvidenceComparison storageKey={m.measurement_id} chart={synchronized&&(!unavailable||(m.measurement_id==='VIS-02-M01'&&m.status==='NOT_MEASURED'&&descriptionComposition(m).eligible>0)||(m.measurement_id==='VIS-02-M02'&&m.status==='NOT_MEASURED'&&m.units.length>0)||((observability||sourceQuality||vector||encryption||transport||exposure||identity||audit||sensitivity||location||retention)&&m.status==='NOT_MEASURED'&&m.units.length>0))&&<section className="tag-distribution-section compact-tag-distribution"><div className="compact-tag-heading"><h2>{observability?'Asociaciones por Knowledge Base':summary.heading}</h2>{chartFiltered&&<small>Alcance filtrado</small>}{category!=='all'&&<button className="link" onClick={()=>setCategory('all')}>Mostrar todos</button>}</div>{location?<LocationDistribution measurement={chartMeasurement} report={report} rows={matching} selected={category} onSelect={setCategory}/>:<VisibilitySummary measurement={chartMeasurement} report={report} compact selected={category} onSelect={setCategory} exposureByType={exposure&&type!=='all'}/>}</section>}>
    <div className="evidence-table-content">
   <Table<VisRow> className="measurement-evidence-table" variant="embedded" contentDensity="compact" wrapLines items={filtered.slice(p*8,(p+1)*8)}
    ariaLabels={{tableLabel:table.heading}}
    onRowClick={({detail})=>onOpenUnit(m,detail.item.unit,detail.item.ref)}
    columnDefinitions={[
     {id:'resource',header:processing||observability?'Knowledge Base':sourceQuality?'Origen documental':vector?'Almacenamiento / índice':'Recurso',
      isRowHeader:true,minWidth:128,cell:r=><>
       <button type="button" className="link" onClick={e=>{e.stopPropagation();onOpenUnit(m,r.unit,r.ref)}}>{r.name}</button>
       {r.region&&<small className="cell-state">{r.region}</small>}
      </>},
     ...(sourceQuality||vector?[{id:'kb',header:'Knowledge Base',cell:(r:VisRow)=>r.kbName??'—'}]
      :processing||observability?[]:[{id:'type',header:'Tipo',cell:(r:VisRow)=>r.type}]),
     ...table.columns.map((header,index)=>({id:`result-${index}`,header,cell:(r:VisRow)=>fmt(r.cells[index])})),
     {id:'status',header:'Verificación',minWidth:108,cell:r=><MeasurementStatus s={r.unit.status}/>},
     {id:'actions',header:'Acciones',width:72,cell:r=><Button variant="icon" iconName="angle-right"
      ariaLabel={'Abrir '+r.name} onClick={e=>{e.stopPropagation();onOpenUnit(m,r.unit,r.ref)}}/>},
    ]}
    empty={<Box textAlign="center" padding="m" color="text-body-secondary">No hay unidades que coincidan con los filtros.</Box>}
    pagination={<TablePagination page={p} pages={pages} onChange={setPage}/>}
   />
   {!synchronized&&!processing&&<small className="vis-table-note">— = información no disponible. {summary.note}</small>}
    </div>
   </EvidenceComparison>
  </section>
  {!reliability&&!vector&&!encryption&&!transport&&!exposure&&!identity&&!audit&&!malware&&!sensitivity&&!location&&!retention&&(synchronized||processing||!unavailable)&&Boolean(m.reason_codes?.length||m.limitations?.length||(synchronized||processing)&&summary.note)&&<details className="panel detail-unavailable"><summary>Motivos y limitaciones</summary>{(synchronized||processing)&&summary.note&&<p>{summary.note}</p>}{m.reason_codes?.length?<p>{m.reason_codes.join(' · ')}</p>:null}{m.limitations?.map((x,i)=><p key={i}>{x}</p>)}</details>}
  {reliability&&chartMeasurement.units.some(u=>eligible(u)&&Array.isArray(u.facts.jobs)&&u.facts.jobs.length>0)&&<IngestionHistory measurement={chartMeasurement} report={report} onOpenUnit={onOpenUnit}/>}

  {samples.length>0&&<section className="tag-resource-section">
   <div className="resource-heading"><h2>Muestras históricas de metadatos de objetos</h2><small>Fuera del alcance de nuevos diagnósticos.</small></div>
   <Table className="measurement-evidence-table" variant="embedded" contentDensity="compact" wrapLines items={samples} trackBy="unit_id"
    ariaLabels={{tableLabel:'Muestras históricas de metadatos de objetos'}}
    columnDefinitions={[
     {id:'source',header:'Origen',isRowHeader:true,cell:u=><button type="button" className="link" onClick={()=>onOpenUnit(m,u,refOf(u))}>{label(report,refOf(u))}</button>},
     {id:'sample',header:'Muestra',cell:u=>fmt(u.facts.sample_size)},
     {id:'queried',header:'Consultados',cell:u=>fmt(u.facts.queried_count)},
     {id:'metadata',header:'Con metadatos propios',cell:u=>fmt(u.facts.documents_with_custom_metadata)},
     {id:'status',header:'Verificación',cell:u=><MeasurementStatus s={u.status}/>},
    ]}
   />
  </section>}
 </section>
}

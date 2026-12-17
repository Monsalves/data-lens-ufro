import Button from '@cloudscape-design/components/button';
import KeyValuePairs from '@cloudscape-design/components/key-value-pairs';
import {MeasurementStatus} from './MeasurementStatus.tsx';
import {MeasurementBar,MeasurementDonut} from './MeasurementCharts.tsx';
import React from 'react';
import {type Measurement,type Report,fmt,isMultiformatReport} from './model.ts';
import {metricView,taggingComposition,descriptionComposition,processingInventory,processingComposition,observabilityComposition,type MetricView} from './metrics.ts';
import {Glyph} from './ui.tsx';
import {VisibilitySummary} from './VisibilityMetricDetail.tsx';

// Copy describes the measurement, never a finding. Values always come from the existing E6 view adapter.
export const metricPresentation:Record<string,{icon:string;question:string;labels?:string[];columns?:number[];bar?:boolean}>={
 'RES-01-M01':{icon:'tag',question:'¿Qué recursos tienen etiquetas personalizadas registradas?',labels:['Recursos considerados','Verificados','Con etiquetas propias']},
 'VIS-02-M01':{icon:'file',question:'¿Los recursos tienen descripciones o campos adicionales a los básicos?',labels:['Recursos verificados','Con campos adicionales']},
 'VIS-02-M02':{icon:'filepair',question:'¿Los PDF de origen tienen su archivo metadata.json asociado?',labels:['PDF elegibles','Con metadata.json']},
 'VIS-04-M01':{icon:'settings',question:'¿Cómo se configura el procesamiento y los embeddings de cada KB?',labels:['Knowledge Bases'],columns:[0,1]},
 'VIS-05-M02':{icon:'activity',question:'¿Qué destinos de registro y alarmas están asociados a las KB?',labels:['Destinos de registro','Alarmas asociadas']},
 'CAL-02':{icon:'clock',question:'¿Cuánto tiempo ha pasado desde la ingesta y qué documentos cambiaron?',labels:['Mayor antigüedad','Cambios posteriores','Proporción de cambios']},
 'CAL-04':{icon:'index',question:'¿Cuántos PDF elegibles están confirmados como indexados?',labels:['PDF elegibles','Estados verificados','Indexados confirmados'],bar:true},
 'CAL-07':{icon:'ingest',question:'¿Cómo terminaron las ingestas de la ventana evaluada?',labels:['Ejecuciones','Completas','Errores documentales']},
 'CAL-08':{icon:'layers',question:'¿Qué configuración y estado del almacenamiento vectorial se pudieron observar?',labels:['Unidades evaluadas'],columns:[0,1,3]},
 'SEG-01-06':{icon:'lock',question:'¿Quién gestiona las claves de cifrado en reposo?',labels:['Gestión cliente','Gestión AWS / servicio','Sin verificar']},
 'SEG-02':{icon:'shield',question:'¿Se observó una denegación explícita del transporte inseguro?',labels:['Con denegación explícita','Sin denegación explícita','Desconocido']},
 'SEG-03':{icon:'eye',question:'¿Qué bloqueos y políticas de acceso público se observaron?',labels:['Unidades consultadas'],columns:[0,1]},
 'SEG-04':{icon:'key',question:'¿Qué roles, políticas y declaraciones con comodines existen?',labels:['Roles observados','Políticas','Declaraciones con comodines']},
 'SEG-07':{icon:'audit',question:'¿Qué trails y selectores de eventos cubren los recursos?',labels:['Recursos considerados','Trails observados']},
 'SEG-08':{icon:'shield',question:'¿Qué cobertura de prefijos tienen los planes de protección frente a malware?',labels:['Orígenes considerados','Cobertura completa'],bar:true},
 'CUM-01':{icon:'privacy',question:'¿Qué clasificación se declaró y qué sensibilidad detectó Macie?',labels:['Con claves de clasificación','Hallazgos Macie']},
 'CUM-02':{icon:'globe',question:'¿En qué regiones se localizaron los recursos y sus destinos?',labels:['Regiones identificadas','Localizaciones observadas'],columns:[1]},
 'CUM-06':{icon:'archive',question:'¿Qué reglas de retención, versionado y eliminación se observaron?',labels:['Orígenes considerados'],columns:[0,1,2]}
};
const icons:Record<string,string>={tag:'M3 3h10l8 8-10 10-8-8V3 M7 7h.01',file:'M5 3h9l5 5v13H5z M14 3v5h5 M8 12h8 M8 16h8',filepair:'M3 3h6l3 3v13H3z M9 3v4h3 M14 6h4l3 3v12h-7 M6 11h3 M6 14h3 M16 12h2 M16 15h2',settings:'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M12 2v3 M12 19v3 M2 12h3 M19 12h3 M5 5l2 2 M17 17l2 2 M19 5l-2 2 M7 17l-2 2',activity:'M2 12h5l3-7 4 14 3-7h5',clock:'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20 M12 6v6l4 3',index:'M4 4h16v4H4z M4 10h16v4H4z M4 16h10v4H4z M17 18l2 2 4-4',ingest:'M4 5h16v14H4z M7 9h10 M7 12h6 M14 16l2 2 4-4',lock:'M5 10h14v11H5z M8 10V6a4 4 0 0 1 8 0v4 M12 14v3',key:'M8 3a5 5 0 1 0 0 10 5 5 0 0 0 0-10 M12 11l9 9 M17 16l3-3 M19 18l3-3',audit:'M5 3h14v18H5z M8 7h8 M8 12h8 M8 17h5',archive:'M3 4h18v4H3z M5 8v13h14V8 M10 12h4'};
export function MetricGlyph({name}:{name:string}){return icons[name]?<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={icons[name]}/></svg>:<Glyph name={name} size={20}/>}
// One visual language for the responsibility preview and the compact detail.
export function TagDistribution({view,variant='preview',selected='all',onSelect}:{view:MetricView;variant?:'preview'|'detail';selected?:string;onSelect?:(name:string)=>void}){
 const {considered,verified,segments,total,complete,noVerification}=taggingComposition(view);
 const current=segments.find(s=>s.name===selected)??segments.find(s=>s.name==='Con etiquetas')??segments[0];
 const percent=(n:number)=>complete?fmt(Math.round(n/total*1000)/10)+'%':'—';
 return <div className={'tag-composition tag-composition-'+variant}>
  <div className="tag-composition-body">
   <div className="tag-composition-chart">
    <MeasurementDonut label="Distribución del etiquetado" segments={complete?segments:[]} selected={selected}
     value={current&&complete&&!noVerification?percent(current.value):'—'}
     description={noVerification?'No verificado':complete&&current?current.name:considered===0?'Sin recursos':'Sin distribución'}/>
   </div>
   <div className="tag-composition-categories">
    {segments.length?segments.map(s=>{
     const tone=s.name==='Con etiquetas'?'blue':s.name==='Sin etiquetas'?'slate':'amber';
     const active=selected===s.name;
     const unobserved=noVerification&&s.name!=='Sin verificar';
     const contents=<><strong className="tag-composition-number">{unobserved?'—':fmt(s.value)}</strong><span className="tag-composition-copy"><b>{s.name}</b><small>{unobserved?'Sin evidencia':complete?percent(s.value)+' del total': 'Conteo observado'}</small></span></>;
     return onSelect?<button type="button" className={'tag-composition-category '+tone+(active?' active':'')} key={s.name} aria-pressed={active} onClick={()=>onSelect(active?'all':s.name)}>{contents}</button>:<div className={'tag-composition-category '+tone} key={s.name}>{contents}</div>;
    }):<p className="muted">No hay datos suficientes para distribuir los recursos.</p>}
   </div>
  </div>
  <div className="tag-composition-scope"><span><b>{fmt(considered)}</b> recursos considerados</span><span aria-hidden="true" className="scope-separator">·</span><span><b>{fmt(verified)}</b> verificados</span></div>
  {!complete&&segments.length>0&&<small className="tag-composition-note">{considered===0?'No hay recursos elegibles.':'No se puede calcular una distribución completa sobre los recursos considerados.'}</small>}
 </div>
}
function ProcessingPreview({measurement,report}:{measurement:Measurement;report:Report}){
 const groups=processingComposition(measurement,report);
 return <div className="processing-preview-groups">{groups.map(g=><section key={g.label} className="processing-preview-group"><div className="processing-preview-heading"><b>{g.label}</b><small>{g.total} {g.scope}</small></div><div className="processing-preview-values">{g.items.slice(0,3).map(item=><span key={item.label} className={'processing-chip'+(['Sin verificar','No informado','Valores distintos'].includes(item.label)?' processing-unknown':'')} title={item.label}><span>{item.label}</span><b>{fmt(item.count)}</b></span>)}{g.items.length>3&&<span className="processing-more">+{g.items.length-3} configuraciones</span>}{!g.items.length&&<span className="muted">—</span>}</div></section>)}</div>;
}
const compactEnumLabels:Record<string,string>={
 customer_managed:'Gestionada por cliente',aws_managed:'Gestionada por AWS',aws_owned:'Propiedad de AWS',
 service_owned:'Gestionada por el servicio',managed:'Administrado',MANAGED:'Administrado',
 unknown:'Sin verificar',not_configured:'No configurado',applicable:'Aplica',not_applicable:'No aplica',
 full:'Completa',partial:'Parcial',none:'Ninguna',match:'Coincidente',mismatch:'Distinta',
 verified:'Verificada',configured:'Configurada',potential:'Potencial',unresolved:'Sin resolver',
 VECTOR:'Vectorial',S3_VECTORS:'S3 Vectors',OPENSEARCH_SERVERLESS:'OpenSearch Serverless',
 DELETE:'Eliminar',RETAIN:'Conservar',Enabled:'Activado',Suspended:'Suspendido',
};
function formatCompactValue(value:unknown):string{
 if(value===null||value===undefined||value==='')return '—';
 if(typeof value==='string'){
  if(compactEnumLabels[value])return compactEnumLabels[value];
  return value.includes('/')&&value.startsWith('arn:')?value.split('/').pop()??value:value;
 }
 return fmt(value);
}
const compactBarPalette:Record<string,string>={
 '#285bd7':'#0972d3','#0972d3':'#0972d3','#a7b5ca':'#8c9bab','#d09a3c':'#e07941',
 '#c56b60':'#d91515','#e3e8f2':'#d1d5db',
};
function compactCardData(v:MetricView,labels?:string[]){
 const segs=(v.segments??[]).filter(s=>s.value>0);
 const segTotal=segs.reduce((n,s)=>n+s.value,0);
 const bar=segTotal>0?segs.map(s=>({
  name:s.name,value:s.value,pct:(s.value/segTotal)*100,color:compactBarPalette[s.color.toLowerCase()]??s.color,
 })):[];

 if(v.rows.length===1&&v.columns.length>0){
  const row=v.rows[0];
  const pairs=v.columns.map((col,i)=>({label:col,raw:row.cells[i],value:formatCompactValue(row.cells[i])}));
  const populated=pairs.filter(item=>item.raw!==null&&item.raw!==undefined&&item.raw!=='');
  const chosen=(populated.length?populated:pairs).slice(0,3);
  const [lead,...rest]=chosen;
  return {lead,rest,bar};
 }

 const statPairs=v.stats.map((s,i)=>({label:labels?.[i]??s.label,value:formatCompactValue(s.value)}));
 const hasCenter=typeof v.center==='string'&&v.center!==''&&v.center!=='—'&&v.center!=='No calculable';
 if(hasCenter){
  return {
   lead:{label:statPairs[statPairs.length-1]?.label??'Proporción observada',value:v.center!},
   rest:statPairs.slice(0,2),
   bar,
  };
 }
 const [lead,...rest]=statPairs.slice(0,3);
 return {lead,rest,bar};
}
export function MetricPreview({m,report,title,id,onOpen,recCount=0,compactResource=false,accent}:{m?:Measurement;report:Report;title:string;id:string;onOpen:()=>void;recCount?:number;compactResource?:boolean;accent?:string}){
 const base=metricPresentation[id]??{icon:'file',question:'Consultar el resultado técnico de esta medición.'};
 const p=isMultiformatReport(report)&&id==='VIS-02-M02'?{...base,question:'¿Los documentos de origen tienen su archivo metadata.json asociado?',labels:['Documentos elegibles','Con metadata.json']}:isMultiformatReport(report)&&id==='CAL-04'?{...base,question:'¿Cuántos documentos elegibles están confirmados como indexados?',labels:['Documentos elegibles','Estados verificados','Indexados confirmados']}:base;
 const v=m?metricView(m,report):null;
 const available=m&&m.status!=='NOT_MEASURED'&&m.status!=='NOT_APPLICABLE';
 const accentStyle=accent?({'--pillar':accent} as React.CSSProperties):undefined;
 if(compactResource){
  const card=available&&v?compactCardData(v,p.labels):null;
  return <article className={'metric-preview metric-preview-compact '+(m?.status==='NOT_MEASURED'?'hatched':'')} style={accentStyle}>
   <div className="preview-heading"><span className="preview-symbol"><MetricGlyph name={p.icon}/></span><div><h3>{title}</h3></div></div>
   <p className="preview-question">{p.question}</p>
   {card&&card.lead?(
    <div className="compact-metric-body">
     <div className="compact-kpi">
      <strong className="compact-kpi-value" title={card.lead.value}>{card.lead.value}</strong>
      <span className="compact-kpi-label">{card.lead.label}</span>
     </div>
     {card.bar.length>0&&<div className="compact-kpi-bar" role="img" aria-label={card.bar.map(s=>`${s.name}: ${fmt(s.value)}`).join(', ')}>
      {card.bar.map(s=><span key={s.name} style={{width:`${s.pct}%`,background:s.color}} title={`${s.name}: ${fmt(s.value)} (${fmt(s.pct)} %)`}/>)}
     </div>}
     {card.rest.length>0&&<div className="compact-metric-kv"><KeyValuePairs columns={Math.min(card.rest.length,2)} items={card.rest}/></div>}
    </div>
   ):<div className="preview-empty compact-empty"><span>{!m?'No incluida en esta evaluación':m.status==='NOT_APPLICABLE'?'No aplica al alcance':'Sin evidencia suficiente'}</span><small>{m?.status==='NOT_MEASURED'?'Consulta los motivos en el detalle.':'No se muestran valores estimados.'}</small></div>}
   <div className="preview-footer"><MeasurementStatus s={m?.status}/><Button variant="inline-link" disabled={!m} onClick={onOpen}>Ver detalle{recCount>0?' · '+recCount:''}</Button></div>
  </article>;
 }
 const segments=v?.segments??[];
 const total=segments.reduce((n,s)=>n+s.value,0);
 const isResponsibility=id==='RES-01-M01';
 const showUnverifiedTagging=isResponsibility&&m?.status==='NOT_MEASURED'&&v!==null&&taggingComposition(v).noVerification;
 const isVisibility=/^(VIS|CAL|SEG|CUM)-/.test(id);
 const showProcessingInventory=id==='VIS-04-M01'&&m?.status==='NOT_MEASURED'&&processingInventory(m,report).bases>0;
 const showUnverifiedObservability=id==='VIS-05-M02'&&m?.status==='NOT_MEASURED'&&observabilityComposition(m,report).some(g=>g.total>0);
 const showUnverifiedFreshness=id==='CAL-02'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE');
 const showUnverifiedIndexing=id==='CAL-04'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE');
 const showUnverifiedIngestion=id==='CAL-07'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE');
 const showUnverifiedVector=id==='CAL-08'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE');
 const showUnverifiedEncryption=id==='SEG-01-06'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE'&&u.facts.encryption_scope==='storage');
 const showUnverifiedTransport=id==='SEG-02'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE');
 const showUnverifiedExposure=id==='SEG-03'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE');
 const showUnverifiedIdentity=id==='SEG-04'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE');
 const showUnverifiedAudit=id==='SEG-07'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE');
 const showUnverifiedMalware=id==='SEG-08'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE');
 const showUnverifiedSensitivity=id==='CUM-01'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE');
 const showUnverifiedLocation=id==='CUM-02'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE');
 const showUnverifiedRetention=id==='CUM-06'&&m?.status==='NOT_MEASURED'&&m.units.some(u=>u.status!=='NOT_APPLICABLE');
 const showUnverifiedDescription=id==='VIS-02-M01'&&m?.status==='NOT_MEASURED'&&descriptionComposition(m).eligible>0;
 return <article className={'metric-preview '+(isResponsibility?'responsibility-preview ':isVisibility?'responsibility-preview visibility-preview ':'')+(m?.status==='NOT_MEASURED'&&!showUnverifiedTagging&&!showUnverifiedDescription&&!showProcessingInventory&&!showUnverifiedObservability&&!showUnverifiedFreshness&&!showUnverifiedIndexing&&!showUnverifiedIngestion&&!showUnverifiedVector&&!showUnverifiedEncryption&&!showUnverifiedTransport&&!showUnverifiedExposure&&!showUnverifiedIdentity&&!showUnverifiedAudit&&!showUnverifiedMalware&&!showUnverifiedSensitivity&&!showUnverifiedLocation&&!showUnverifiedRetention?'hatched':'')}>
  <div className="preview-heading"><span className="preview-symbol"><MetricGlyph name={p.icon}/></span><div><h3>{title}</h3></div></div>
  <p className="preview-question">{p.question}</p>
  {(available||showUnverifiedTagging||showUnverifiedDescription||showProcessingInventory||showUnverifiedObservability||showUnverifiedFreshness||showUnverifiedIndexing||showUnverifiedIngestion||showUnverifiedVector||showUnverifiedEncryption||showUnverifiedTransport||showUnverifiedExposure||showUnverifiedIdentity||showUnverifiedAudit||showUnverifiedMalware||showUnverifiedSensitivity||showUnverifiedLocation||showUnverifiedRetention)&&v?isResponsibility?(
   <TagDistribution view={v}/>
  ):id==='VIS-04-M01'&&m?<ProcessingPreview measurement={m} report={report}/>:isVisibility&&m?<VisibilitySummary measurement={m} report={report}/>:(
   <>
    <div className={'preview-values count-'+v.stats.length}>{v.stats.map((s,i)=><div key={s.label}><strong title={s.note}>{s.value===null||s.value===undefined?'—':fmt(s.value)}</strong><span>{p.labels?.[i]??s.label}</span></div>)}</div>
    {p.bar&&segments.length>0&&total>0&&<div className="preview-distribution"><MeasurementBar label={title} segments={segments} total={total}/><div className="preview-legend">{segments.map(s=><span key={s.name}><i style={{background:s.color}}/>{s.name}: <b>{fmt(s.value)}</b></span>)}</div></div>}
    {p.columns&&v.rows.length>0&&<div className="preview-observations"><span className="preview-caption">Detalle observado{v.rows.length>1?' · muestra':''}</span>{v.rows.slice(0,1).map((r,i)=><div key={i}>{p.columns!.map(j=><span key={j}><small>{v.columns[j]}</small><b>{fmt(r.cells[j])}</b></span>)}</div>)}{v.rows.length>1&&<small>Ver las {v.rows.length} filas en el detalle.</small>}</div>}
   </>
  ):<div className="preview-empty"><span>{!m?'No incluida en esta evaluación':m.status==='NOT_APPLICABLE'?'No aplica al alcance seleccionado':'Sin evidencia suficiente'}</span><small>{m?.status==='NOT_MEASURED'?'Consulta los motivos en el detalle.':'No se muestran valores estimados.'}</small></div>}
  <div className="preview-footer"><MeasurementStatus s={m?.status}/><Button variant="inline-link" disabled={!m} onClick={onOpen}>Ver detalle{recCount>0?' · '+recCount:''}</Button></div>
 </article>;
}

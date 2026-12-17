import Input from '@cloudscape-design/components/input';
import Button from '@cloudscape-design/components/button';
import Box from '@cloudscape-design/components/box';
import StatusIndicator from '@cloudscape-design/components/status-indicator';
import Table from '@cloudscape-design/components/table';
import {MeasurementStatus} from './MeasurementStatus.tsx';
import {MetricRecommendations} from './RecommendationContext.tsx';
import React,{useEffect,useMemo,useState} from 'react';
import {
 type Measurement,type Report,type Recommendation,type Unit,type Scan,
 TYPES,fmt,
} from './model.ts';
import {metricView,taggingComposition,filteredMeasurement} from './metrics.ts';
import {MetricGlyph,TagDistribution} from './MetricPreview.tsx';
import {EvidenceComparison,TableFilter,TablePagination,type Choice} from './ui.tsx';

type Props={
 measurement:Measurement;
 report:Report;
 recommendations:Recommendation[];
 aiStatus:Scan['aiStatus'];
 onBack:()=>void;
 onOpenUnit:(m:Measurement,u:Unit,ref?:string)=>void;
 onOpenRecommendation:(r:Recommendation)=>void;
};

const categoryIcon:Record<string,string>={'Con etiquetas':'layers','Sin etiquetas':'info','Sin verificar':'info','No aplica':'info'};
const reasonLabels:Record<string,string>={ACCESS_DENIED:'Permiso de consulta denegado',NOT_AUTHORIZED:'Consulta no autorizada',API_ERROR:'Error en la consulta AWS',PAGINATION_INCOMPLETE:'Listado incompleto',ASSOCIATION_UNRESOLVED:'Asociación del recurso no resuelta',RESOURCE_NOT_FOUND:'Recurso no encontrado',UNSUPPORTED_CAPABILITY:'Consulta no soportada',FIELD_NOT_EXPOSED:'Campo no disponible',NOT_ATTEMPTED:'Consulta no realizada',ABSENT_CONFIRMED:'Ausencia confirmada'};
const reasonText=(code:string)=>reasonLabels[code]??code;
const categoryLabel:Record<string,string>={'Con etiquetas':'Con etiquetas','Sin etiquetas':'Sin etiquetas','Sin verificar':'No verificado','No aplica':'No aplica'};

export function ResponsibilityMetricDetail({measurement,report,recommendations,aiStatus,onBack,onOpenUnit,onOpenRecommendation}:Props){
 const view=metricView(measurement,report);
 const [query,setQuery]=useState('');
 const [tagFilter,setTagFilter]=useState('all');
 const [typeFilter,setTypeFilter]=useState('all');
 const [page,setPage]=useState(0);
 const pageSize=8;
 const resources=useMemo(()=>new Map<string,Report['resources'][number]>(report.resources.map(r=>[r.resource_id,r] as const)),[report.resources]);
 const categories=useMemo(()=>['Con etiquetas','Sin etiquetas','Sin verificar','No aplica'].filter(c=>view.rows.some(r=>r.category===c)||view.segments?.some(s=>s.name===c)),[view.rows]);
 const filterOptions:Choice[]=[{value:'all',label:'Todos los estados',icon:'layers'},...categories.map(c=>({value:c,label:categoryLabel[c]??c,icon:categoryIcon[c]??'layers'}))];
 const resourceTypes=useMemo(()=>[...new Set(view.rows.map(row=>resources.get(row.ref??'')?.type??'unknown'))].sort((a,b)=>(TYPES[a]??'No identificado').localeCompare(TYPES[b]??'No identificado','es')),[view.rows,resources]);
 const typeOptions:Choice[]=[{value:'all',label:'Todos los tipos',icon:'layers'},...resourceTypes.map(type=>({value:type,label:TYPES[type]??(type==='unknown'?'No identificado':type),icon:type==='knowledge_base'?'database':type.includes('bucket')?'folder':type==='vector_index'?'layers':'file'}))];
 const matching=view.rows.filter(row=>{
  const resource=resources.get(row.ref??'');
  const keys=Array.isArray(row.unit.facts.custom_tag_keys)?row.unit.facts.custom_tag_keys.join(' '):'';
  const haystack=[row.name,TYPES[resource?.type??'']??resource?.type??'',resource?.region??'',keys,row.ref??''].join(' ').toLocaleLowerCase('es');
  return (typeFilter==='all'||(resource?.type??'unknown')===typeFilter)&&haystack.includes(query.toLocaleLowerCase('es'));
 });
 const filtered=matching.filter(row=>tagFilter==='all'||row.category===tagFilter);
 const chartFiltered=typeFilter!=='all'||query.trim()!=='';
 const chartView=chartFiltered?metricView(filteredMeasurement(measurement,new Set(matching.map(r=>r.unit.unit_id))),report):view;
 const pages=Math.max(1,Math.ceil(filtered.length/pageSize));
 const currentPage=Math.min(page,pages-1);
 const pageRows=filtered.slice(currentPage*pageSize,currentPage*pageSize+pageSize);
 useEffect(()=>setPage(0),[query,tagFilter,typeFilter]);
 const unavailable=measurement.status==='NOT_MEASURED'||measurement.status==='NOT_APPLICABLE';
 return <section className="responsibility-detail" style={{'--metric-accent':'#7951bd'} as React.CSSProperties}>
  <nav className="detail-breadcrumb" aria-label="Ruta de navegación">
   <Button variant="inline-link" iconName="arrow-left" onClick={onBack}> Diagnóstico · Responsabilidad</Button>
   <span>/</span><b>Etiquetado de recursos</b>
  </nav>
  <header className="responsibility-hero">
   <div className="responsibility-title">
    <span className="responsibility-icon"><MetricGlyph name="tag"/></span>
    <div><span className="eyebrow">RESPONSABILIDAD</span><h1>Etiquetado de recursos</h1><p>Identifica qué recursos tienen etiquetas personalizadas registradas y cuáles no pudieron verificarse.</p></div>
   </div>
   <MeasurementStatus s={measurement.status}/>
  </header>
  <section className="metric-recommendations-section tag-recommendations-top"><div className="detail-section-heading"><div><h2>Acciones de mejora</h2><p>Qué se propone hacer y qué resultados del etiquetado lo justifican.</p></div></div><MetricRecommendations items={recommendations} aiStatus={aiStatus} report={report} onOpen={onOpenRecommendation} onOpenUnit={onOpenUnit}/></section>

  {unavailable&&!taggingComposition(view).noVerification&&<div className="metric-rec-empty">{measurement.status==='NOT_APPLICABLE'?'No aplica al alcance':'Evidencia no disponible'}</div>}
  {measurement.status!=='NOT_APPLICABLE'&&view.rows.length>0&&<section className="tag-resource-section synchronized-evidence">
   <div className="detail-section-heading resource-heading"><div><h2>Recursos evaluados <span className="tag-table-count">({fmt(filtered.length)})</span></h2></div></div>
   <div className="tag-table-tools">
    <div className="table-search"><Input type="search" ariaLabel="Buscar recursos" placeholder="Buscar recursos…" value={query} onChange={({detail})=>setQuery(detail.value)}/></div>
    <TableFilter label="Etiquetado" icon="tag" value={tagFilter} onChange={setTagFilter} options={filterOptions}/>
    <TableFilter label="Tipo de recurso" icon="layers" value={typeFilter} onChange={setTypeFilter} options={typeOptions}/>
   </div>
   <EvidenceComparison storageKey={measurement.measurement_id} chart={(!unavailable||(measurement.status==='NOT_MEASURED'&&taggingComposition(view).noVerification))&&<section className="tag-distribution-section compact-tag-distribution">
   <div className="compact-tag-heading"><h2>Distribución del etiquetado</h2>{chartFiltered&&<small>Alcance filtrado</small>}{tagFilter!=='all'&&<button type="button" className="link" onClick={()=>setTagFilter('all')}>Mostrar todos los recursos</button>}</div>
   <TagDistribution view={chartView} variant="detail" selected={tagFilter} onSelect={setTagFilter}/>
  </section>}>
    <div className="evidence-table-content">
   <Table className="measurement-evidence-table" variant="embedded" contentDensity="compact" wrapLines items={pageRows} trackBy={row=>row.unit.unit_id}
    ariaLabels={{tableLabel:'Recursos evaluados'}}
    onRowClick={({detail})=>onOpenUnit(measurement,detail.item.unit,detail.item.ref)}
    columnDefinitions={[
     {id:'resource',header:'Recurso',isRowHeader:true,minWidth:128,cell:row=><>
      <button type="button" className="link" onClick={e=>{e.stopPropagation();onOpenUnit(measurement,row.unit,row.ref)}}>{row.name}</button>
      <small className="cell-state">{resources.get(row.ref??'')?.region??'Región no informada'}</small>
     </>},
     {id:'type',header:'Tipo',cell:row=>{
      const type=resources.get(row.ref??'')?.type;
      return TYPES[type??'']??type??'No identificado';
     }},
     {id:'tags',header:'Etiquetas personalizadas',cell:row=>{
      if(row.category!=='Con etiquetas'){
       return row.category==='No aplica'?'No aplica':row.category==='Sin etiquetas'?'Sin etiquetas':'No verificadas';
      }
      const {custom_tag_keys:keys,custom_tag_count:count}=row.unit.facts;
      const names=Array.isArray(keys)?keys.filter((key):key is string=>typeof key==='string'):[];
      const visible=names.slice(0,Math.min(3,typeof count==='number'?Math.max(0,count):3));
      const extra=Math.max(0,(typeof count==='number'?count:names.length)-visible.length);
      return <div className="tag-chips">{visible.length?visible.map(key=><span key={key}>{key}</span>):<span>{fmt(count)} etiquetas</span>}{extra>0&&<small>+{extra}</small>}</div>;
     }},
     {id:'status',header:'Verificación',minWidth:108,cell:row=>{
      const {status}=row.unit;
      if(status==='NOT_MEASURED')return <StatusIndicator type="stopped">No medido</StatusIndicator>;
      if(status!=='MEASURED')return <MeasurementStatus s={status}/>;
      return row.category==='Con etiquetas'||row.category==='Sin etiquetas'
       ?<StatusIndicator type="success">Verificado</StatusIndicator>
       :<StatusIndicator type="pending">Sin verificar</StatusIndicator>;
     }},
     {id:'actions',header:'Acciones',width:72,cell:row=><Button variant="icon" iconName="angle-right"
      ariaLabel={'Abrir '+row.name} onClick={e=>{e.stopPropagation();onOpenUnit(measurement,row.unit,row.ref)}}/>},
    ]}
    empty={<Box textAlign="center" padding="m" color="text-body-secondary">No hay recursos que coincidan con los filtros seleccionados.</Box>}
    pagination={<TablePagination page={currentPage} pages={pages} onChange={setPage}/>}
   />
    </div>
   </EvidenceComparison>
  </section>}
  {Boolean(measurement.reason_codes?.length||measurement.limitations?.length)&&<details className="panel detail-unavailable"><summary>Motivos y limitaciones</summary>{measurement.reason_codes?.length?<p>{measurement.reason_codes.map(reasonText).join(' · ')}</p>:null}{measurement.limitations?.map((x,i)=><p key={i}>{x}</p>)}</details>}
 </section>;
}

import StatusIndicator from '@cloudscape-design/components/status-indicator';
import {PriorityMark,PriorityIcon} from './RecommendationPriority.tsx';
import React,{useEffect,useMemo,useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {accounts as initialAccounts,scans as initialScans,visualLabMetric,integratedDemoScan,integratedRecommendations} from './fixtures.ts';
import {
 CATALOG,EVIDENCE_CONFIDENCE_LABELS,PILLARS,RECOMMENDATION_PRIORITY_LABELS,RECOMMENDATION_PRIORITY_ORDER,RECOMMENDATION_TYPE_LABELS,
 STATES,TYPES,counts,fmt,label,scopeIds,scopeReport,
 type Scan,type Account,type Report,type Measurement,type Unit,type Recommendation,type Status,
} from './model.ts';
import {metricResourceRef,metricView,type MetricView,type Row} from './metrics.ts';
import {AWS_CREDENTIALS_UNAVAILABLE_EVENT,dataLens,errorMessage,importE6,exportE6,type ArchivedRecommendation,type Connection,type InferenceConnection,type RecommendationOptions,type ConnectedScan,type ReviewEvent,type ScanSummary} from './services.ts';
import {authSnapshot,initializeAuth,logout,startLogin,subscribeAuth,type AuthSnapshot} from './auth.ts';
import {isProductionDeployment} from './runtimeConfig.ts';
import {ConnectedWizard} from './ConnectedWizard.tsx';
import {VisualWizard,VisualConnectionForm} from './VisualWizard.tsx';
import {ConnectionForm,connectionStates} from './Connections.tsx';
import {Explorer} from './Explorer.tsx';
import Alert from '@cloudscape-design/components/alert';
import BarChart from '@cloudscape-design/components/bar-chart';
import Container from '@cloudscape-design/components/container';
import FormField from '@cloudscape-design/components/form-field';
import Header from '@cloudscape-design/components/header';
import Input from '@cloudscape-design/components/input';
import Select from '@cloudscape-design/components/select';
import {MeasurementStatus as State} from './MeasurementStatus.tsx';
import {MeasurementBar,MeasurementDonut} from './MeasurementCharts.tsx';
import I18nProvider from '@cloudscape-design/components/i18n';
import messages from '@cloudscape-design/components/i18n/messages/all.es';
import Tabs from '@cloudscape-design/components/tabs';
import ExpandableSection from '@cloudscape-design/components/expandable-section';
import Modal from '@cloudscape-design/components/modal';
import Tiles from '@cloudscape-design/components/tiles';
import Table, {type TableProps} from '@cloudscape-design/components/table';
import AppLayout from '@cloudscape-design/components/app-layout';
import TopNavigation,{type TopNavigationProps} from '@cloudscape-design/components/top-navigation';
import SideNavigation from '@cloudscape-design/components/side-navigation';
import Flashbar from '@cloudscape-design/components/flashbar';
import Button from '@cloudscape-design/components/button';
import Box from '@cloudscape-design/components/box';
import './design-system.css';
import {printDiagnostic} from './printDiagnostic.ts';
import {morrisOpazoLogo} from './assets/morrisOpazoLogo.ts';
import {ObservedEvidence} from './RecommendationContext.tsx';
import {MetricPreview,metricPresentation} from './MetricPreview.tsx';
import {ResponsibilityMetricDetail} from './ResponsibilityMetricDetail.tsx';
import {ResourceTechnicalSheet} from './ResourceTechnicalSheet.tsx';
import {filterDiagnosticCatalog,filterRecommendationsByResource,filterReportByResource,openResourceDiagnosticState,returnToMapState} from './resourceDiagnostic.ts';
import {VisibilityMetricDetail} from './VisibilityMetricDetail.tsx';
import {RecommendationGenerator,RecommendationWorkspace,useScanRecommendations,type RecommendationRequestState,type RecommendationWorkspaceView} from './RecommendationGenerator.tsx';
import {InferenceConnections} from './InferenceConnections.tsx';
import {Glyph,pillarColors,pillarGlyphs,Sortable,ViewSwitch,AccessArt,TableFilter,TablePagination,type Choice} from './ui.tsx';
const demoMode = import.meta.env.MODE === 'visual'; // Explicit build mode: the public laboratory never connects to AWS.
const accountKey = (report: Report) => report.scope.account_ref ?? `sin-cuenta:${report.scan_id}`;
type Snapshot = {key:string;id:string;accountId:string;name:string;startedAt:string;regions:string[];status:string;source:Scan['source']|ConnectedScan['source'];provenance?:ScanSummary['provenance'];local?:Scan};
const snapshotKey = (source:Snapshot['source'],accountId:string,id:string) => JSON.stringify([source,accountId,id]);
const localSnapshot=(scan:Scan):Snapshot=>{
 const {report,source,name}=scan,accountId=accountKey(report),id=report.scan_id;
 return {key:snapshotKey(source,accountId,id),id,accountId,name,startedAt:report.started_at,regions:report.scope.regions,status:report.scan_status,source,local:scan};
};
const remoteSnapshot=(row:ScanSummary):Snapshot=>({key:snapshotKey('api',row.account_id,row.id),id:row.id,accountId:row.account_id,name:row.name,startedAt:row.started_at,regions:row.provenance?.reported_regions??[row.region],status:row.status,source:'api',provenance:row.provenance});
const snapshotStatusLabel:Record<string,string>={completed:'Completado',partial:'Parcial',failed:'Fallido'};
const snapshotSources:Record<Snapshot['source'],string>={api:'API Data Lens',imported:'Importado E6',reconstructed:'Reconstrucción',synthetic:'Ejemplo sintético'};
const snapshotAccountLabel=(snapshot:Snapshot)=>snapshot.provenance?.reported_account_ref??(snapshot.source==='api'?'Sin dato de procedencia':snapshot.source==='imported'?'Importado · cuenta sin verificar':snapshot.accountId);
const snapshotRegionLabel=(snapshot:Snapshot)=>snapshot.provenance?.reported_regions?.join(', ')||(snapshot.provenance||snapshot.source==='api'?'Sin dato de procedencia':snapshot.source==='imported'?'Importado · región sin verificar':snapshot.regions.join(', '));
const snapshotProvenanceLabel=(snapshot:Snapshot)=>snapshot.provenance?(snapshot.provenance.source==='synthetic_scenario'?'Escenario sintético':snapshot.provenance.source==='aws_live'&&snapshot.provenance.verified?'AWS verificado':'Origen importado, sin verificar'):(snapshot.source==='api'?'Origen anterior sin registrar':snapshot.source==='imported'?'Origen importado, sin verificar':snapshotSources[snapshot.source]);

type Page='Resumen'|'Diagnóstico'|'Explorador'|'Recomendaciones'|'Conexiones'|'Nuevo diagnóstico'|'Historial'|'Laboratorio';
const iconPaths:Record<string,string>={Resumen:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',Diagnóstico:'M4 19V5 M4 19h16 M8 15v-4 M12 15V7 M16 15v-2 M20 15V4',Explorador:'M3 3h6v6H3z M15 15h6v6h-6z M15 3h6v6h-6z M9 6h6 M6 9v9h9',Recomendaciones:'M12 3l2.4 6.6L21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4L12 3 M20 2v4 M18 4h4',Conexiones:'M9 3v5 M15 3v5 M6 8h12v3a6 6 0 0 1-12 0z M12 17v4',Historial:'M3 12a9 9 0 1 1 9 9 M3 5v7h7 M12 7v5l3 3',Laboratorio:'M9 3h6 M10 3v5l-5 9a2 2 0 0 0 1.7 3h10.6a2 2 0 0 0 1.7-3l-5-9V3 M8 14h8','Nuevo diagnóstico':'M12 5v14 M5 12h14',chevron:'M9 5l7 7-7 7',close:'M6 6l12 12 M18 6L6 18',search:'M21 21l-5-5 M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0',back:'M19 12H5 M12 5l-7 7 7 7',info:'M12 11v6 M12 7h.01 M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18',globe:'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20 M2 12h20 M12 2c-6 5-6 15 0 20 M12 2c6 5 6 15 0 20'};
function Icon({name,size=18}:{name:string;size?:number}){return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={iconPaths[name]??iconPaths.info}/></svg>}
function Stat({label:caption,value,note,onClick}:{label:string;value:any;note?:string;onClick?:()=>void}){const inner=<><small>{caption}</small><strong>{fmt(value)}</strong>{note&&<span className="muted">{note}</span>}</>;return onClick?<button className="stat clickable" onClick={onClick}>{inner}</button>:<div className="stat">{inner}</div>}
function Empty({text='No hay datos disponibles para este alcance.'}:{text?:string}){return <Box textAlign="center" padding="m" color="text-body-secondary">{text}</Box>}
function PillarRecommendations({items,aiStatus,open,all,resourceScoped=false}:{items:Recommendation[];aiStatus:Scan['aiStatus'];open:(r:Recommendation)=>void;all:boolean;resourceScoped?:boolean}){
 const [limit,setLimit]=useState(3);
 const visible=Math.min(limit,items.length);
 return <section className="panel pillar-recs">
  <div className="panel-heading"><h3><Glyph name="spark"/> {all?(resourceScoped?'Recomendaciones del recurso':'Recomendaciones del diagnóstico'):'Recomendaciones del pilar'}</h3></div>
  <RecList items={items} aiStatus={aiStatus} open={open} limit={limit}/>
  {items.length>3&&<div className="pillar-recs-footer">
   <small role="status">{visible} de {items.length} recomendaciones</small>
    <div className="pillar-recs-actions">
     {visible>3&&<Button variant="inline-link" iconName="angle-up" iconAlign="right" onClick={()=>setLimit(3)}>Ver menos</Button>}
     {visible<items.length&&<Button variant="inline-link" iconName="angle-down" iconAlign="right" onClick={()=>setLimit(current=>current+3)}>Ver más</Button>}
    </div>
  </div>}
 </section>;
}
function Paged<T>({rows,columns,keyFor,searchText,filters,category,externalFilter,onExternalFilter,emptyText}:{
 rows:T[]; columns:TableProps.ColumnDefinition<T>[]; keyFor?:(row:T)=>string; searchText:(row:T)=>string;
 filters?:string[]; category?:(row:T)=>string; externalFilter?:string; onExternalFilter?:(value:string)=>void; emptyText?:string;
}) {
 const [query,setQuery]=useState(''), [filter,setFilter]=useState('all'), [page,setPage]=useState(0);
 const current=externalFilter??filter;
 const matches=rows.filter(row=>(current==='all'||category?.(row)===current)&&searchText(row).toLowerCase().includes(query.toLowerCase()));
 const pages=Math.max(1,Math.ceil(matches.length/5));
 const activePage=Math.min(page,pages-1);
 useEffect(()=>setPage(0),[query,current]);
 return <Table variant="embedded" wrapLines columnDefinitions={columns} items={matches.slice(activePage*5,activePage*5+5)}
  trackBy={keyFor} ariaLabels={{tableLabel:columns.map(column=>column.header).join(', ')}}
  filter={<div className="collection-filters">
   <Input type="search" ariaLabel="Buscar en tabla" placeholder="Buscar…" value={query} onChange={({detail})=>setQuery(detail.value)}/>
   {filters&&<TableFilter label="Filtrar tabla" value={current} onChange={onExternalFilter??setFilter} options={[{value:'all',label:'Todas las categorías'},...filters.map(value=>({value,label:value}))]}/>}
  </div>}
  pagination={<TablePagination page={activePage} pages={pages} onChange={setPage}/>}
  empty={<Empty text={rows.length?'No hay resultados para los filtros actuales.':emptyText}/>}/>;
}
function Distribution({view,onFilter}:{view:MetricView;onFilter:(v:string)=>void}){const s=view.segments??[],total=s.reduce((a,b)=>a+b.value,0);return <div className={'distribution '+(view.kind==='bar'?'bar-layout':'')}>{view.kind==='bar'?<MeasurementBar label="Distribución de la medición" segments={s} total={total}/>:<div className="tag-composition-chart"><MeasurementDonut label="Distribución de la medición" segments={s} value={String(view.center??'—')} description={total?'Distribución':'Sin universo calculable'}/></div>}<div className="legend">{s.length?s.map(x=><button key={x.name} onClick={()=>onFilter(x.name)}><i style={{background:x.color}}/><span>{x.name}</span><b>{fmt(x.value)}</b></button>):<span className="muted">Datos insuficientes para calcular la distribución.</span>}</div></div>}
function RecList({items,aiStatus,open,limit}:{items:Recommendation[];aiStatus:Scan['aiStatus'];open:(r:Recommendation)=>void;limit?:number}){const sorted=items.every(item=>item.origin==='ai')?items:[...items].sort((a,b)=>RECOMMENDATION_PRIORITY_ORDER.indexOf(a.priority)-RECOMMENDATION_PRIORITY_ORDER.indexOf(b.priority));return <div className="rec-list">{sorted.slice(0,limit??sorted.length).map(r=><button className="rec-row" key={r.id} onClick={()=>open(r)}><PriorityMark priority={r.priority}/><span><span className="rec-meta"><span className={'priority '+r.priority}><PriorityIcon priority={r.priority}/>{RECOMMENDATION_PRIORITY_LABELS[r.priority]}</span>{r.type&&<span className="rec-badge rec-type">{RECOMMENDATION_TYPE_LABELS[r.type]}</span>}{r.evidence_confidence&&<span className="rec-badge rec-confidence">Evidencia: {EVIDENCE_CONFIDENCE_LABELS[r.evidence_confidence]}</span>}<span className="rec-badge rec-origin">{r.origin==='ai'?'IA':'Ilustrativa'}</span></span><b>{r.action}</b><small>{r.title??r.finding}</small></span><Icon name="chevron"/></button>)}{!sorted.length&&<Empty text={aiStatus==='disabled'?'No se generaron recomendaciones en esta ejecución.':aiStatus==='pending'?'Generación de recomendaciones pendiente.':aiStatus==='error'?'La generación no pudo finalizar.':'No hay recomendaciones para este alcance.'}/>}</div>}
function MetricCard({m,report,openUnit,openMetric,recCount,showFooterAction=true}:{m:Measurement;report:Report;openUnit:(m:Measurement,u:Unit,ref?:string)=>void;openMetric:(m:Measurement)=>void;recCount:number;showFooterAction?:boolean}){const [filter,setFilter]=useState('all');const v=metricView(m,report);const unavailable=m.status==='NOT_MEASURED'||m.status==='NOT_APPLICABLE';const chart=v.kind==='donut'||v.kind==='bar';return <section className={'panel metric '+(['RES-01-M01','VIS-04-M01','VIS-05-M02','CAL-07','CAL-08','SEG-03','SEG-07','SEG-08','CUM-02','CUM-06'].includes(m.measurement_id)?'wide ':'')+(m.status==='NOT_MEASURED'?'hatched':'')}><div className="panel-heading"><div><h3>{m.title}</h3></div><State s={m.status}/></div>{unavailable?<><Empty text={m.status==='NOT_APPLICABLE'?'No corresponde al alcance evaluado.':'No se dispone de evidencia suficiente.'}/><p className="muted">{m.reason_codes?.join(' · ')||'Consultar detalle y limitaciones.'}</p></>:<><div className="metric-stats">{v.stats.map(s=><Stat key={s.label} {...s}/>)}</div>{chart&&<Distribution view={v} onFilter={f=>setFilter(v.rows.some(r=>r.category===f)?filter===f?'all':f:'all')}/>}<Paged rows={v.rows} columns={[
     {header:'Recurso / unidad',cell:r=><><button className="link" onClick={()=>openUnit(m,r.unit,r.ref)}>{r.name}</button><small className="cell-state">{STATES[r.unit.status]}</small></>},
     ...v.columns.map((header,i)=>({header,cell:(row:Row)=>typeof row.cells[i]==='boolean'?<span className={row.cells[i]?'tick':'muted'}>{row.cells[i]?'✓':'—'}</span>:fmt(row.cells[i])})),
     {header:'Acciones',cell:r=><><button className="icon-button" aria-label="Abrir detalle" onClick={()=>openUnit(m,r.unit,r.ref)}><Icon name="chevron" size={15}/></button></>}
    ]} searchText={r=>r.name+' '+r.cells.map(fmt).join(' ')} category={r=>r.category??''} filters={v.rows.some(r=>r.category)?[...new Set(v.rows.map(r=>r.category??'').filter(Boolean))]:undefined} externalFilter={filter} onExternalFilter={setFilter}/></>}<div className="metric-footer"><span>{v.note}</span>{showFooterAction&&<button className="link" onClick={()=>openMetric(m)}>Ver detalle{recCount?` · ${recCount} recomendaciones`:''} <Icon name="chevron" size={14}/></button>}</div></section>}
type Drawer={kind:'metric';measurement:Measurement}|{kind:'unit';measurement:Measurement;unit:Unit;ref?:string}|{kind:'resource';id:string;mode?:'all'|'sovereignty'}|{kind:'recommendation';rec:Recommendation}|{kind:'coverage';title:string;measurements:Measurement[]};
function SummaryScope({report,measurements,openCoverage}:{report:Report;measurements:Measurement[];openCoverage:(drawer:Extract<Drawer,{kind:'coverage'}>)=>void}){
 const resources=[
  {icon:'bot',label:'Agentes',count:report.resources.filter(r=>['agent','runtime','harness'].includes(r.type)).length},
  {icon:'database',label:'Knowledge Bases',count:report.resources.filter(r=>r.type==='knowledge_base').length},
  {icon:'folder',label:'Orígenes de datos',count:report.resources.filter(r=>r.type==='data_source').length},
  {icon:'layers',label:'Recursos identificados',count:report.resources.length},
  {icon:'globe',label:'Regiones',count:report.scope.regions.length},
 ];
 const summary=counts(measurements);
 const coverage=[
  {status:'all',label:'Consideradas',count:summary.total},
  {status:'MEASURED',label:'Medidas',count:summary.measured},
  {status:'PARTIALLY_MEASURED',label:'Parcialmente medidas',count:summary.partial},
  {status:'NOT_MEASURED',label:'No medidas',count:summary.missing},
  {status:'NOT_APPLICABLE',label:'No aplicables',count:summary.na},
 ];
 return <section className="panel summary-scope">
  <header className="summary-scope-heading">
   <h2>Mediciones y recursos</h2>
   <small>{report.scope.regions.length>1?'Regiones del escaneo':'Región del escaneo'}: {report.scope.regions.join(', ')||'Sin dato'}</small>
  </header>
  <div className="summary-scope-row">
   <h3>Recursos</h3>
   <ul className="summary-scope-grid">
    {resources.map(item=><li className="summary-scope-fact" key={item.label}>
     <Glyph name={item.icon} size={16}/><span>{item.label}</span><strong>{fmt(item.count)}</strong>
    </li>)}
   </ul>
  </div>
  <div className="summary-scope-row">
   <h3>Mediciones</h3>
   <ul className="summary-scope-grid">
    {coverage.map(item=><li key={item.status}><button type="button" className={'summary-scope-count '+item.status}
     onClick={()=>openCoverage({kind:'coverage',title:item.status==='all'?'Mediciones consideradas':item.label,measurements:item.status==='all'?measurements:measurements.filter(m=>m.status===item.status)})}>
     <strong>{fmt(item.count)}</strong><span>{item.label}</span><Glyph name="next" size={13}/>
    </button></li>)}
   </ul>
  </div>
 </section>;
}
function PillarCoverage({measurements}:{measurements:Measurement[]}){
 const chartHeight=180;
 const byPillar=new Map(PILLARS.map((name,index)=>[
  name,counts(measurements.filter(m=>CATALOG.find(c=>c[0]===m.measurement_id)?.[1]===index)),
 ]));
 const states=[
  {key:'measured',title:'Medidas',color:'#0972d3'},
  {key:'partial',title:'Parcialmente medidas',color:'#d8a54d'},
  {key:'missing',title:'No medidas',color:'#8495ab'},
  {key:'na',title:'No aplicables',color:'#d7e0ea'},
 ] as const;
 const series=states.map(({key,title,color})=>({
  type:'bar' as const,title,color,
  data:Array.from(byPillar,([x,coverage])=>({x,y:coverage.total?100*coverage[key]/coverage.total:0})),
  valueFormatter:(_percent:number,pillar:string)=>fmt(byPillar.get(pillar)?.[key]??0),
 }));
 return <Container className="coverage-panel" header={<Header variant="h2" description="Disponibilidad de evidencia">Cobertura por pilar</Header>}>
  {Array.from(byPillar.values()).some(coverage=>coverage.total>0)?<div className="pillar-coverage-chart">
   <ul className="pillar-coverage-labels" style={{height:chartHeight}}>
    {Array.from(byPillar,([pillar,coverage],index)=><li key={pillar}>
     <span className="pillar-coverage-icon" style={{color:pillarColors[index]}}><Glyph name={pillarGlyphs[index]} size={16}/></span>
     <span><b>{pillar}</b> <small>{coverage.measured}/{coverage.total}</small></span>
    </li>)}
   </ul>
   <BarChart
   ariaLabel="Cobertura por pilar"
   ariaDescription="Distribución porcentual por estado. Junto al nombre de cada pilar se indican las mediciones completas sobre el total."
   i18nStrings={{legendAriaLabel:'Estados de medición',detailPopoverDismissAriaLabel:'Cerrar detalle',chartAriaRoleDescription:'Gráfico de barras'}}
   series={series} horizontalBars stackedBars hideFilter height={chartHeight}
   xDomain={PILLARS} yDomain={[0,100]}
   xTickFormatter={pillar=>{
    const coverage=byPillar.get(pillar);
    return coverage?`${coverage.measured}/${coverage.total} · ${pillar}`:pillar;
   }}
   yTickFormatter={value=>value%20===0?`${fmt(value)} %`:''}
   />
  </div>:<Empty text="No hay mediciones para mostrar la cobertura por pilar."/>}
 </Container>;
}
const date=(v?:string|null)=>v?new Date(v).toLocaleString('es-CL',{dateStyle:'medium',timeStyle:'short'}):'—';
const reviewActions:Record<ReviewEvent['action'],string>={confirm:'Confirmar vínculo',reject:'Rechazar vínculo',manual:'Vincular manualmente',no_rag:'Declarar sin RAG',reopen:'Reabrir ámbito'};
function ArchivedReview({events}:{events:ReviewEvent[]}){
 if(!events.length)return null;
 return <details><summary>Decisiones de revisión · {events.length}</summary><div className="table-scroll">
  <table><thead><tr><th>Acción</th><th>Motivo</th><th>Responsable y fecha</th><th>Referencia</th></tr></thead><tbody>
   {events.map((event,i)=><tr key={i}><td>{reviewActions[event.action]}</td><td>{event.reason}</td><td>{event.actor}<small>{date(event.timestamp_utc)}</small></td><td>{[event.link_id,event.agent_scope_id,event.knowledge_base_id].filter(Boolean).join(' · ')||'—'}</td></tr>)}
  </tbody></table>
 </div></details>;
}
function RecommendationDetail({rec,report,limitations,openMetric,openUnit,openResource}:{
 rec:Recommendation&Partial<Pick<ArchivedRecommendation,'evidence_refs'|'practices'>>;report:Report;limitations?:string[];
 openMetric:(measurement:Measurement)=>void;openUnit:(measurement:Measurement,unit:Unit,ref?:string)=>void;openResource:(id:string)=>void;
}) {
 const measurements=report.measurements.filter(measurement=>rec.measurement_refs.includes(measurement.measurement_id));
 const units=measurements.flatMap(measurement=>measurement.units.filter(unit=>rec.unit_refs.includes(unit.unit_id)).map(unit=>({measurement,unit})));
 const evidenceById=new Map(report.evidence.map(evidence=>[evidence.evidence_id,evidence]));
 const awsDomain=/^https:\/\/(?:docs\.aws\.amazon\.com|aws\.amazon\.com)\//;
 const displayTitle=rec.title??rec.finding;
 return <>
  <div className="rec-meta">
   <span className={'priority '+rec.priority}>{RECOMMENDATION_PRIORITY_LABELS[rec.priority]}</span>
   {rec.type&&<span className="rec-badge rec-type">{RECOMMENDATION_TYPE_LABELS[rec.type]}</span>}
   {rec.evidence_confidence&&<span className="rec-badge rec-confidence">Confianza de evidencia: {EVIDENCE_CONFIDENCE_LABELS[rec.evidence_confidence]}</span>}
   <span className="rec-badge rec-origin">{rec.origin==='ai'?'IA':'Ilustrativa'}</span>
  </div>
  <h2>{rec.action}</h2>
  <h4>Hallazgo</h4><p>{displayTitle}</p>{rec.title&&rec.finding&&rec.finding!==rec.title&&<p>{rec.finding}</p>}
  <h4>Fundamento</h4><p>{rec.rationale??rec.reason}</p><h4>Resultados técnicos</h4><ObservedEvidence rec={rec} report={report} onOpenUnit={openUnit} onOpenMetric={openMetric}/>
  {rec.expected_benefit&&<><h4>Beneficio esperado</h4><p>{rec.expected_benefit}</p></>}
  {!!rec.conditions?.length&&<><h4>Condiciones</h4><ul>{rec.conditions.map((item,index)=><li key={index}>{item}</li>)}</ul></>}
  {!!rec.limitations?.length&&<><h4>Limitaciones de la recomendación</h4><ul>{rec.limitations.map((item,index)=><li key={index}>{item}</li>)}</ul></>}
  {!!rec.alternatives?.length&&<><h4>Alternativas condicionadas</h4><div className="rec-detail-cards">{rec.alternatives.map((alt,index)=><div className="rec-alternative" key={index}><b>{alt.action}</b><small><strong>Condición:</strong> {alt.condition}</small><small><strong>Trade-off:</strong> {alt.tradeoff}</small></div>)}</div></>}
  {!!rec.prerequisites?.length&&<><h4>Prerrequisitos</h4><ul>{rec.prerequisites.map((item,index)=><li key={index}>{item}</li>)}</ul></>}
  {!!rec.tradeoffs?.length&&<><h4>Trade-offs</h4><ul>{rec.tradeoffs.map((item,index)=><li key={index}>{item}</li>)}</ul></>}
  {!!rec.missing_context?.length&&<><h4>Contexto faltante</h4><ul>{rec.missing_context.map((item,index)=><li key={index}>{item}</li>)}</ul></>}
  {!!rec.validation_steps?.length&&<><h4>Pasos de validación</h4><ol>{rec.validation_steps.map((item,index)=><li key={index}>{item}</li>)}</ol></>}
  {!!limitations?.length&&<><h4>Limitaciones</h4><ul>{limitations.map((item,index)=><li key={index}>{item}</li>)}</ul></>}
  <details className="rec-story-trace"><summary>Trazabilidad completa</summary>{measurements.length>0&&<><h4>Mediciones</h4>{measurements.map(measurement=>
   <button className="drawer-list" key={measurement.measurement_id} onClick={()=>openMetric(measurement)}>{measurement.title} · {measurement.measurement_id}<Icon name="chevron"/></button>,
  )}</>}
  {units.length>0&&<><h4>Unidades de medición</h4>{units.map(({measurement,unit})=>{
   const ref=metricResourceRef(measurement,unit,report);
   return <button className="drawer-list" key={measurement.measurement_id+':'+unit.unit_id} onClick={()=>openUnit(measurement,unit,ref)}>
    <span>{ref?label(report,ref)+' · ':''}{unit.unit_id}</span><Icon name="chevron"/>
   </button>;
  })}</>}
  {rec.resource_refs.length>0&&<><h4>Recursos afectados</h4>{rec.resource_refs.map(id=><button className="drawer-list" key={id} onClick={()=>openResource(id)}>{label(report,id)}<Icon name="chevron"/></button>)}</>}
  {!!rec.evidence_refs?.length&&<><h4>Evidencia E6</h4><ul>{rec.evidence_refs.map(id=>{
   const evidence=evidenceById.get(id);
   return <li key={id}>{[evidence?.service,evidence?.operation,id].filter(Boolean).join(' · ')}</li>;
  })}</ul></>}
  {!!rec.practices?.length&&<><h4>Buenas prácticas y fuentes canónicas</h4><ul>{rec.practices.map((practice,index)=><li key={practice.id+':'+index}>
   {awsDomain.test(practice.url)?<a href={practice.url} target="_blank" rel="noreferrer">{practice.title}</a>:practice.title}
  </li>)}</ul></>}
  </details>{!!rec.knowledge_ids?.length&&<><h4>Fichas de conocimiento</h4><div className="rec-meta">{rec.knowledge_ids.map(id=><span className="rec-badge" key={id}>{id}</span>)}</div></>}
 </>;
}
function Fields({data}:{data:Record<string,any>}){return <dl className="fields">{Object.entries(data).map(([k,v])=><React.Fragment key={k}><dt>{k.replaceAll('_',' ')}</dt><dd>{v&&typeof v==='object'?<details><summary>{Array.isArray(v)?`${v.length} elementos`:'Ver configuración'}</summary><pre>{JSON.stringify(v,null,2)}</pre></details>:fmt(v)}</dd></React.Fragment>)}</dl>}
// A saved API snapshot is printable only after its recommendation state has been read.
function recommendationSnapshot<T extends Scan|ConnectedScan>(snapshot:T,state?:RecommendationRequestState){
 const result=state?.result;
 const ready=snapshot.source!=='api'||Boolean(result&&!state?.reading&&!state?.generating&&!state?.readError);
 const recommendations=result?(['completed','partial'].includes(result.status)?result.items:[]):snapshot.recommendations;
 const aiStatus:Scan['aiStatus']=state?.wizardError&&!state.selectedRunId?'error':result?.status==='completed'||result?.status==='completed_empty'||result?.status==='partial'||result?.status==='no_findings'?'completed'
  :state?.generating||result?.status==='in_progress'?'pending'
  :state?.generationError||result?.status==='failed'?'error'
  :result&&!result.enabled?'disabled'
  :result?.status==='not_generated'?'pending':snapshot.aiStatus;
 return {...snapshot,recommendations,aiStatus,ready,limitations:result?.limitations??[],readError:state?.readError};
}
function PdfReadState({error,retry}:{error?:string;retry:()=>void}){
 return error?<p role="alert">No se pudieron cargar las recomendaciones para el PDF: {error} <button className="link" onClick={retry}>Reintentar</button></p>:<p role="status">Cargando recomendaciones para el PDF…</p>;
}
function useConnectedHistory(){
 const [connections,setConnections]=useState<Connection[]>([]);
 const [history,setHistory]=useState<Record<string,ScanSummary[]>>({});
 const [update,setUpdate]=useState(0),[apiError,setApiError]=useState(''),[historyError,setHistoryError]=useState(''),[loading,setLoading]=useState(!demoMode);
 const refresh=React.useCallback(()=>setUpdate(value=>value+1),[]);
 useEffect(()=>{
  if (demoMode) return;
  const controller=new AbortController();
  const load=async()=>{
   setLoading(true);setApiError('');setHistoryError('');
   try {
    const rows=await dataLens.listConnections(controller.signal);
    if (controller.signal.aborted) return;
    setConnections(rows);
    try {
     const scans=await dataLens.listAllScans(controller.signal);
     if(controller.signal.aborted)return;
     const grouped:Record<string,ScanSummary[]>={};
     for(const scan of scans)(grouped[scan.account_id]??=[]).push(scan);
     setHistory(grouped);
    } catch(error) {if(!controller.signal.aborted)setHistoryError(errorMessage(error));}
   } catch (error) {
    if (!controller.signal.aborted) setApiError(errorMessage(error));
   } finally {
    if (!controller.signal.aborted) setLoading(false);
   }
  };
  void load();
  return ()=>controller.abort();
 },[update]);
 return {connections,setConnections,history,setHistory,apiError,historyError,loading,refresh};
}
function App({auth,onLogout}:{auth?:AuthSnapshot;onLogout?:()=>void}={}){
 const [localScans,setScans]=useState<Scan[]>(demoMode?initialScans:[]),[localAccounts,setAccounts]=useState<Account[]>(demoMode?initialAccounts:[]);
 const [selectedAccount,setAccount]=useState(demoMode?initialAccounts[0].id:''),[selectedSnapshot,setSnapshot]=useState('');
 const [page,setPage]=useState<Page>(demoMode?'Diagnóstico':'Resumen'),[pillar,setPillar]=useState<'all'|number>('all'),[pillarQuery,setPillarQuery]=useState(''),[focusedMetric,setFocusedMetric]=useState<string>(demoMode?(visualLabMetric[initialAccounts[0].id]??''):''),[scope,setScope]=useState('all'),[tab,setTab]=useState<'graph'|'geo'>('graph'),[drawers,setDrawers]=useState<Drawer[]>([]);
 const [connectionKind,setConnectionKind]=useState<'diagnosis'|'inference'>('diagnosis'),[inferenceAlias,setInferenceAlias]=useState('Cuenta de inferencia demo'),[inferenceRegion,setInferenceRegion]=useState('us-east-1'),[inferenceSaved,setInferenceSaved]=useState(false);
 const [localPreview,setLocalPreview]=useState(false),[demoModel,setDemoModel]=useState('Claude Haiku 4.5');
 const [historyId,setHistoryId]=useState(''),[historyOrigin,setHistoryOrigin]=useState(false),[connId,setConnId]=useState(''),[newConn,setNewConn]=useState(false),[connTab,setConnTab]=useState('Resumen'),[notice,setNotice]=useState('');
 const [explorerExpanded,setExplorerExpanded]=useState(false);
 const [diagnosticResourceId,setDiagnosticResourceId]=useState(''),[explorerSelectedId,setExplorerSelectedId]=useState('');
 const [executionView,setExecutionView]=useState<RecommendationWorkspaceView>();
 const executionOriginScroll=useRef(0);
 const [wizardOpened,setWizardOpened]=useState(false),[wizardConnection,setWizardConnection]=useState({id:'',attempt:0});
 const [remoteScans,setRemoteScans]=useState<Record<string,ConnectedScan>>({});
 const [exporting,setExporting]=useState(false);
 const [snapshotError,setSnapshotError]=useState<{key:string;message:string}>(),[retrySnapshot,setRetrySnapshot]=useState(0);
 useEffect(()=>{
  if(demoMode)return;
  const handler=()=>setNotice('La conexión AWS ya no dispone de credenciales válidas. Renueva la conexión AWS con credenciales temporales desde Conexiones.');
  window.addEventListener(AWS_CREDENTIALS_UNAVAILABLE_EVENT,handler);
  return()=>window.removeEventListener(AWS_CREDENTIALS_UNAVAILABLE_EVENT,handler);
 },[]);
 const [recPriority,setRecPriority]=useState('all'),[recQuery,setRecQuery]=useState('');
 const [watchedRuns,setWatchedRuns]=useState<Record<string,{connectionId:string;runId:string}>>({});
 const [inferenceConnections,setInferenceConnections]=useState<InferenceConnection[]>([]),[inferenceError,setInferenceError]=useState(''),[inferenceRevision,setInferenceRevision]=useState(0);
 const refreshInference=()=>setInferenceRevision(v=>v+1);
 useEffect(()=>{if(demoMode)return;const c=new AbortController();dataLens.listInferenceConnections(c.signal).then(rows=>{setInferenceConnections(rows);setInferenceError('')},e=>{if(!c.signal.aborted)setInferenceError(errorMessage(e))});return()=>c.abort()},[inferenceRevision]);
 const wizardOrigin=useRef<Page>('Resumen');
 const fileRef=useRef<HTMLInputElement>(null),explorerOrigin=useRef<Page>('Resumen'),explorerMetricOrigin=useRef(''),currentPage=useRef(page);
 currentPage.current=page;
 const {connections,setConnections,history,setHistory,apiError,historyError,loading,refresh}=useConnectedHistory();
 const accounts=useMemo(()=>{
  const byId=new Map(localAccounts.map(row=>[row.id,row]));
  for (const id of Object.keys(history)) if(!byId.has(id)) byId.set(id,{id,name:id,state:'unverified'});
  for (const connection of [...connections].reverse()) {
   byId.set(connection.account_id,{id:connection.account_id,name:connection.name,state:connection.state,region:connection.region,arn:connection.identity_arn??undefined,verifiedAt:connection.verified_at??undefined});
  }
  return [...byId.values()];
 },[localAccounts,connections,history]);
 const account=accounts.some(row=>row.id===selectedAccount)?selectedAccount:accounts[0]?.id??'';
 const snapshots=useMemo(()=>[...localScans.map(localSnapshot),...Object.values(history).flatMap(rows=>rows.map(remoteSnapshot))]
  .sort((a,b)=>b.startedAt.localeCompare(a.startedAt)||(a.source==='api'?-1:0)-(b.source==='api'?-1:0)),[localScans,history]);
 const available=snapshots.filter(row=>row.accountId===account);
 const activeEntry=available.find(row=>row.key===selectedSnapshot)??available[0];
 const results=['Resumen','Diagnóstico','Explorador','Recomendaciones'].includes(page);
 const historyEntry=snapshots.find(row=>row.key===historyId);
 const requested=page==='Historial'?historyEntry:results?activeEntry:undefined;
 const recommendationEntry=requested?.source==='api'&&remoteScans[requested.key]?requested:undefined;
 const {states:recommendationStates,generate,cancel:cancelRecommendation,select:selectRecommendation,refresh:refreshRecommendations}=useScanRecommendations(recommendationEntry,recommendationEntry?watchedRuns[recommendationEntry.key]:undefined);
 const generateForSnapshot=(options:RecommendationOptions)=>{if(recommendationEntry)setWatchedRuns(old=>{const next={...old};delete next[recommendationEntry.key];return next});return generate(options)};
 const openExecutionWorkspace=(view:RecommendationWorkspaceView)=>{
  executionOriginScroll.current=window.scrollY;
  setExecutionView(view);
 };
 const closeExecutionWorkspace=()=>{
  setExecutionView(undefined);
  const id=executionView==='track'?'track-recommendations':'configure-recommendations';
  requestAnimationFrame(()=>{
   window.scrollTo(0,executionOriginScroll.current);
   const trigger=document.getElementById(id) as HTMLButtonElement|null;
   if(trigger&&!trigger.disabled){
    const details=trigger.closest('details');
    if(details)details.open=true;
    trigger.focus({preventScroll:true});
   }
   else document.querySelector<HTMLElement>('main h1')?.focus({preventScroll:true});
  });
 };
 const storedScan=activeEntry?.local??(activeEntry?remoteScans[activeEntry.key]:undefined);
 const recommendationState=activeEntry?.source==='api'?recommendationStates[activeEntry.key]:undefined;
 const recommendationResult=recommendationState?.result;
 const resolvedScan=storedScan?recommendationSnapshot(storedScan,recommendationState):undefined;
 const scan=resolvedScan;
 const original=scan?.report;
 const activeScope=page==='Diagnóstico'?'all':scope;
 const report=useMemo(()=>original?scopeReport(original,activeScope):undefined,[original,activeScope]);
 const historical=activeEntry&&available[0]?.key!==activeEntry.key;
 const recs=scan?.recommendations.filter(r=>activeScope==='all'||r.resource_refs.some(id=>report?.resources.some(x=>x.resource_id===id))||r.unit_refs.some(id=>report?.measurements.some(m=>m.units.some(u=>u.unit_id===id))))??[];
 const allMeasures=report?.measurements??[];
 const activeDiagnosticResourceId=page==='Diagnóstico'&&diagnosticResourceId&&report?.resources.some(r=>r.resource_id===diagnosticResourceId)?diagnosticResourceId:'';
 const diagnosticResource=activeDiagnosticResourceId?report?.resources.find(r=>r.resource_id===activeDiagnosticResourceId):undefined;
 const diagnosticReport=useMemo(()=>report&&activeDiagnosticResourceId?filterReportByResource(report,activeDiagnosticResourceId):report,[report,activeDiagnosticResourceId]);
 const diagnosticRecs=useMemo(()=>report&&activeDiagnosticResourceId?filterRecommendationsByResource(report,recs,activeDiagnosticResourceId):recs,[report,recs,activeDiagnosticResourceId]);
 const diagnosticMeasures=diagnosticReport?.measurements??[];
 const focused=diagnosticMeasures.find(m=>m.measurement_id===focusedMetric&&CATALOG.find(c=>c[0]===m.measurement_id)?.[1]===pillar);
 const drawer=drawers.at(-1);
 const [sidebarCollapsed,setSidebarCollapsed]=useState(()=>window.matchMedia('(max-width: 768px)').matches);
 const remoteRequested=requested?.source==='api'&&!remoteScans[requested.key]?requested:undefined;
 const requestedKey=remoteRequested?.key,requestedAccount=remoteRequested?.accountId,requestedId=remoteRequested?.id;
 useEffect(()=>{
  if (!requestedKey||!requestedAccount||!requestedId) return;
  const controller=new AbortController();
  setSnapshotError(undefined);
  dataLens.getScan(requestedAccount,requestedId,controller.signal).then(
   value=>{if (!controller.signal.aborted) setRemoteScans(old=>({...old,[requestedKey]:value}));},
   error=>{if (!controller.signal.aborted) setSnapshotError({key:requestedKey,message:errorMessage(error)});},
  );
  return ()=>controller.abort();
 },[requestedKey,requestedAccount,requestedId,retrySnapshot]);
 const renderSnapshotLoad=(entry:Snapshot)=>snapshotError?.key===entry.key
  ?<section className="panel"><p role="alert">{snapshotError.message}</p><button className="secondary" onClick={()=>{setSnapshotError(undefined);setRetrySnapshot(v=>v+1);}}>Reintentar diagnóstico</button></section>
  :<p role="status" className="muted">Cargando diagnóstico E6…</p>;
 const addDrawer=(d:Drawer)=>setDrawers(v=>[...v,d]);
 const nav=(p:Page)=>{
  if(window.matchMedia('(max-width: 768px)').matches)setSidebarCollapsed(true);
  setExecutionView(undefined);
  if(p!=='Explorador')setExplorerExpanded(false);
  if(demoMode&&p==='Nuevo diagnóstico'&&page!=='Nuevo diagnóstico')wizardOrigin.current=page;
  if(p==='Explorador'&&page!=='Explorador'){explorerOrigin.current=page;explorerMetricOrigin.current=page==='Diagnóstico'?focusedMetric:'';}
  setDiagnosticResourceId('');
  setFocusedMetric('');setPage(p);setDrawers([]);
  if(p!=='Explorador')setScope('all');
  if(p==='Historial'){setHistoryId('');if(!demoMode)refresh();}
  if(p==='Conexiones'){setConnId('');setNewConn(false);}
  if(p==='Nuevo diagnóstico'){
   setWizardOpened(true);
  }
 };
 const resourceDiagnosticOrigin=useRef<'map'|{page:Page;pillar:'all'|number;focusedMetric:string}>('map');
 const openResourceDiagnostic=(resourceId:string,fromMap=true)=>{
  resourceDiagnosticOrigin.current=fromMap?'map':{page,pillar,focusedMetric};
  const next=openResourceDiagnosticState(resourceId);
  setExecutionView(undefined);
  setExplorerExpanded(next.explorerExpanded);
  if(fromMap)setExplorerSelectedId(next.explorerSelectedId);
  setDiagnosticResourceId(next.diagnosticResourceId);
  setPillar(next.pillar);
  setPillarQuery(next.pillarQuery);
  setFocusedMetric(next.focusedMetric);
  setDrawers([]);
  setPage(next.page);
 };
 const returnToMapFromDiagnostic=()=>{
  const origin=resourceDiagnosticOrigin.current;
  setExecutionView(undefined);
  setDrawers([]);
  if(origin==='map'){
   const next=returnToMapState({
    page:'Diagnóstico',tab,diagnosticResourceId,explorerSelectedId,pillar,pillarQuery,focusedMetric,explorerExpanded,
   });
   setExplorerSelectedId(next.explorerSelectedId);
   setDiagnosticResourceId(next.diagnosticResourceId);
   setFocusedMetric(next.focusedMetric);
   setTab(next.tab);
   setPage(next.page);
   return;
  }
  setDiagnosticResourceId('');
  setPillar(origin.pillar);
  setFocusedMetric(origin.focusedMetric);
  setPage(origin.page);
 };
 const openSovereigntyFromLocation=()=>{nav('Explorador');explorerMetricOrigin.current='CUM-02';setScope('all');setTab('geo');};
 const returnFromExplorer=()=>{
  const origin=explorerOrigin.current;
  const metric=CATALOG.find(([id])=>id===explorerMetricOrigin.current);
  explorerMetricOrigin.current='';
  nav(origin);
  if(origin==='Diagnóstico'&&metric){setPillar(metric[1]);setFocusedMetric(metric[0]);}
 };
 const changeScan=(key:string)=>{setExecutionView(undefined);explorerMetricOrigin.current='';setDiagnosticResourceId('');setExplorerSelectedId('');setFocusedMetric('');setSnapshot(key);setScope('all');setDrawers([])};
 const changeAccount=(id:string)=>{setAccount(id);changeScan('');setHistoryOrigin(false);
  const metric=demoMode?CATALOG.find(c=>c[0]===visualLabMetric[id]):undefined;
  if(metric){setPage('Diagnóstico');setPillar(metric[1]);setFocusedMetric(metric[0]);}
 };
 const selectLabCase=(key:string)=>{changeScan(key);const metric=CATALOG.find(c=>c[0]===visualLabMetric[account]);if(metric){setPage('Diagnóstico');setPillar(metric[1]);setFocusedMetric(metric[0]);}};
 const labOptions:Choice[]=accounts.filter(a=>!visualLabMetric[a.id]).map(a=>({value:a.id,label:a.name,group:'Escenarios generales'}));
 for(const [id,p,title] of CATALOG){const a=accounts.find(a=>visualLabMetric[a.id]===id);if(a)labOptions.push({value:a.id,label:title,group:PILLARS[p]});}

 const openResource=(id:string)=>addDrawer({kind:'resource',id,mode:page==='Explorador'&&tab==='geo'?'sovereignty':'all'});
 const openRec=(rec:Recommendation)=>addDrawer({kind:'recommendation',rec});
 const openDemoResult=(ai:boolean)=>{
  const stamp=new Date().toISOString(),id='demo-integral-'+crypto.randomUUID();
  const sample:Scan={...integratedDemoScan,name:'Simulación · '+(ai?'Con IA':'Sin IA'),report:{...integratedDemoScan.report,scan_id:id,started_at:stamp,finished_at:stamp},recommendations:ai?integratedRecommendations:[],aiStatus:ai?'completed':'disabled'};
  setScans(old=>[...old,sample]);setAccount('demo-integral');changeScan(localSnapshot(sample).key);nav('Resumen');
 };
 const openMetric=(measurement:Measurement)=>addDrawer({kind:'metric',measurement});
 const openUnit=(measurement:Measurement,unit:Unit,ref?:string)=>addDrawer({kind:'unit',measurement,unit,ref});
 const openSnapshot=(entry:Snapshot,fromHistory:boolean)=>{setAccount(entry.accountId);changeScan(entry.key);setPage('Resumen');setHistoryOrigin(fromHistory)};
 const openRunSnapshot=async(accountId:string,region:string,id:string,signal:AbortSignal,watch?:{connectionId:string;runId:string})=>{
  const value=await dataLens.getScan(accountId,id,signal);
  if (signal.aborted) return;
  const {report}=value;
  const summary:ScanSummary={id,account_id:accountId,name:value.name,region,status:report.scan_status,started_at:report.started_at,finished_at:report.finished_at};
  const entry=remoteSnapshot(summary);
  if(watch)setWatchedRuns(old=>({...old,[entry.key]:watch}));
  setRemoteScans(old=>({...old,[entry.key]:value}));
  setHistory(old=>({...old,[accountId]:[...(old[accountId]??[]).filter(row=>row.id!==id),summary]}));
  if (currentPage.current==='Nuevo diagnóstico') openSnapshot(entry,false);
 };
 const startFromConnection=(id:string)=>{
  setWizardConnection(old=>({id,attempt:old.attempt+1}));nav('Nuevo diagnóstico');
 };

 const exportSanitized=async(entry:Snapshot,scan:Scan|ConnectedScan)=>{
  if (demoMode) return;
  setExporting(true);setNotice('');
  try {
   const sanitized=entry.source==='api'
    ? await dataLens.sanitizedScan(entry.accountId,entry.id)
    : await dataLens.sanitizeImportedScan(scan.report);
   exportE6(sanitized,true);
   setNotice('JSON saneado exportado. Los campos desconocidos y el texto libre pueden haberse omitido.');
  } catch (error) {
   setNotice(errorMessage(error));
  } finally {
   setExporting(false);
  }
 };
 const importFile = async (file: File) => {
  try {
   const imported = importE6(await file.text());
   const {report: snapshot} = imported;
   if (!demoMode) {
    try {
     const saved = await dataLens.importScan(snapshot, imported.name);
     const entry = remoteSnapshot(saved);
     setHistory(old => ({
      ...old,
      [saved.account_id]: [saved, ...(old[saved.account_id] ?? []).filter(item => item.id !== saved.id)],
     }));
     setRemoteScans(old => ({
      ...old,
      [entry.key]: {
       id: saved.id,
       name: saved.name,
       accountId: saved.account_id,
       source: 'api',
       aiStatus: 'disabled',
       report: snapshot,
       recommendations: [],
       reviewEvents: [],
      },
     }));
     setAccount(saved.account_id);
     changeScan(entry.key);
     setHistoryOrigin(false);
     setPage('Resumen');
     setNotice('Diagnóstico E6 importado en el historial local. Ya puedes generar recomendaciones con IA.');
     refresh();
     return;
    } catch (apiErr) {
     setNotice('No se pudo guardar en el servidor local (' + errorMessage(apiErr) + '). Se abrió solo en memoria.');
    }
   }
   const id = accountKey(snapshot);
   const entry=localSnapshot(imported);
   setScans(old => [...old.filter(item => localSnapshot(item).key !== entry.key), imported]);
   setAccounts(old => old.some(item => item.id === id) ? old : [...old, {
    id,
    name: snapshot.scope.account_ref ? `Cuenta importada ${snapshot.scope.account_ref.slice(-6)}` : 'Cuenta no identificada',
    state: 'unverified',
   }]);
   setAccount(id);
   changeScan(entry.key);
   setHistoryOrigin(false);
   setPage('Resumen');
   if (demoMode) setNotice('JSON E6 importado en memoria. No se realizaron consultas AWS.');
  } catch (error) {
   setNotice(error instanceof Error ? error.message : 'Archivo inválido.');
  }
 };
 const scopeOptions = useMemo<Choice[]>(() => {
  const choices: Choice[] = [{value:'all',label:'Toda la evaluación',icon:'layers'}];
  if (!original) return choices;
  const agents = original.resources.filter(resource => ['agent','runtime','harness'].includes(resource.type));
  const bases = original.resources.filter(resource => resource.type === 'knowledge_base');
  for (const agent of agents) {
   const ids = scopeIds(original, agent.resource_id);
   choices.push({value:agent.resource_id,label:agent.name??agent.resource_id,group:'Agentes y casos',icon:'bot'});
   for (const base of bases.filter(resource => ids.has(resource.resource_id))) {
    choices.push({value:base.resource_id,label:base.name??base.resource_id,group:'Agentes y casos',icon:'database',indent:true});
   }
  }
  for (const base of bases) {
   choices.push({value:base.resource_id,label:base.name??base.resource_id,group:'Knowledge Bases',icon:'database'});
  }
  return choices;
 }, [original]);
 const hs=historyEntry?.local??(historyEntry?remoteScans[historyEntry.key]:undefined);
 const registerVisualConnection=(row:Account)=>{setAccounts(old=>[...old,row]);setAccount(row.id);changeScan('');setHistoryOrigin(false);};
 if(demoMode&&page==='Nuevo diagnóstico')return <VisualWizard accounts={accounts.filter(a=>!visualLabMetric[a.id])} account={visualLabMetric[account]?accounts.find(a=>!visualLabMetric[a.id])?.id??account:account} onAccount={changeAccount} onRegister={registerVisualConnection} onExit={()=>nav(wizardOrigin.current==='Nuevo diagnóstico'?'Resumen':wizardOrigin.current)} onOpenResults={openDemoResult} inferenceLabel={inferenceAlias+' · '+inferenceRegion+' · '+demoModel+' (simulado)'}/>;
 const ca=connections.find(row=>row.id===connId);
 const demoAccount=demoMode?accounts.find(a=>a.id===connId):undefined;
 const explorerFocus=Boolean((page==='Explorador'&&report&&explorerExpanded));
 const resourceDiagnosticFocus=Boolean(page==='Diagnóstico'&&diagnosticResource);
 const fullFocus=explorerFocus||resourceDiagnosticFocus;
 const labelOf=(options:{value:string;label:string}[],value:string,fallback:string)=>options.find(o=>o.value===value)?.label??fallback;
 const diagLabel=(s:any,i:number)=>s.name+' · '+date(s.startedAt)+(s.source==='imported'?' · Importado':'')+(i===0?' · Último':'');
 const diagItems=available.map((s,i)=>({id:s.key,text:demoMode&&visualLabMetric[account]?s.name:diagLabel(s,i)}));
 const activeDiagText=activeEntry?diagItems.find(i=>i.id===activeEntry.key)?.text??activeEntry.name:'Sin diagnósticos';
 const baseUtilities:TopNavigationProps.Utility[]=executionView&&recommendationEntry?[
  {type:'button',text:'Diagnóstico: '+recommendationEntry.name,iconName:'status-info'}
 ]:demoMode?[
  {type:'menu-dropdown',text:labelOf(labOptions,account,'Laboratorio'),description:'Laboratorio / medición',items:labOptions.map(o=>({id:o.value,text:o.label})),onItemClick:e=>changeAccount(e.detail.id)},
  {type:'menu-dropdown',text:activeDiagText,description:'Caso de prueba',items:diagItems.length?diagItems:[{id:'',text:'Sin diagnósticos',disabled:true}],onItemClick:e=>selectLabCase(e.detail.id)},
  {type:'button',text:'Modo: '+(localPreview?'Local simulado':'Demo'),onClick:()=>setLocalPreview(!localPreview)}
 ]:[
  {type:'menu-dropdown',text:accounts.find(a=>a.id===account)?.name??'Sin cuentas',description:'Cuenta',items:accounts.length?accounts.map(a=>({id:a.id,text:a.name})):[{id:'',text:'Sin cuentas',disabled:true}],onItemClick:e=>changeAccount(e.detail.id)},
  {type:'menu-dropdown',text:activeDiagText,description:'Diagnóstico activo',items:diagItems.length?diagItems:[{id:'',text:'Sin diagnósticos',disabled:true}],onItemClick:e=>changeScan(e.detail.id)},
  {type:'button',text:'Importar E6',iconName:'upload',onClick:()=>fileRef.current?.click()}
 ];
 const utilities:TopNavigationProps.Utility[]=auth?[...baseUtilities,{
  type:'menu-dropdown',text:auth.displayName??auth.subject??'Sesión activa',description:'Sesión',iconName:'user-profile',
  items:[{id:'logout',text:'Cerrar sesión'}],onItemClick:()=>onLogout?.()
 }]:baseUtilities;
 const navGroups:{title:string;pages:Page[]}[]=[{title:'Evaluación',pages:['Resumen','Diagnóstico','Explorador','Recomendaciones']},{title:'Administración',pages:['Conexiones','Historial']}];
 const sideNav=<div>
  <SideNavigation activeHref={'#'+encodeURIComponent(page)}
   items={[...navGroups.map(g=>({type:'section-group' as const,title:g.title,items:g.pages.map(p=>({type:'link' as const,text:p,href:'#'+encodeURIComponent(p)}))})),
    ...((demoMode&&localPreview)?[{type:'link' as const,text:'Laboratorio',href:'#Laboratorio'}]:[])]}
   onFollow={e=>{e.preventDefault();nav(decodeURIComponent(e.detail.href.slice(1)) as Page)}}/>
  <Box padding={{horizontal:'l',top:'s',bottom:'m'}}><Button variant="primary" iconName="add-plus" fullWidth onClick={()=>nav('Nuevo diagnóstico')}>Nuevo diagnóstico</Button></Box>
 </div>;
 return <div className={'app-root '+(explorerFocus?'explorer-focus':'')}>
  <div id="top-nav" hidden={fullFocus}><TopNavigation identity={{href:'#',title:'Data Lens',logo:{src:morrisOpazoLogo,alt:'Morris & Opazo'},onFollow:e=>{e.preventDefault();nav('Resumen')}}} utilities={utilities}/>
   <input ref={fileRef} type="file" accept=".json,application/json" hidden onChange={e=>{const f=e.target.files?.[0];if(f)void importFile(f);e.target.value=''}}/></div>
  <AppLayout headerSelector="#top-nav" navigation={sideNav} navigationOpen={!sidebarCollapsed} navigationHide={fullFocus} toolsHide
   onNavigationChange={e=>setSidebarCollapsed(!e.detail.open)} maxContentWidth={Number.MAX_VALUE} disableContentPaddings={explorerFocus}
   notifications={notice?<Flashbar items={[{
    id:'notice',type:'info',content:notice,dismissible:true,onDismiss:()=>setNotice(''),
    ...(notice.startsWith('La conexión AWS')?{action:<Button onClick={()=>{setNotice('');setConnectionKind('diagnosis');nav('Conexiones')}}>Ir a Conexiones</Button>}:{}),
   }]}/>:undefined}
   content={<div className={'workspace'+(page==='Diagnóstico'?' diagnosis-workspace':'')} style={page==='Diagnóstico'?({'--diagnosis-pillar':pillarColors[pillar==='all'?0:pillar]} as React.CSSProperties):undefined}>
  {!executionView&&!resourceDiagnosticFocus&&results&&scan&&<div className={'snapshot '+(historical?'historical':'')}><Icon name="Historial" size={16}/><b>{historical?'Consultando diagnóstico histórico':'Último diagnóstico registrado'}</b><span>{scan.name} · {date(scan.report.finished_at??scan.report.started_at)}</span><span>{scan.report.scan_status==='completed'?'Completado':scan.report.scan_status==='partial'?'Parcial':'Error'}</span><span className="snapshot-source">{snapshotSources[scan.source]}</span>{historical&&<button className="link" onClick={()=>changeScan(available[0].key)}>Ir al último</button>}{historyOrigin&&<button className="link" onClick={()=>{setPage('Historial');setHistoryId(activeEntry?.key??'')}}>Volver al historial</button>}</div>}
 <main className={'main'+(page==='Diagnóstico'?' diagnosis-main':'')+(resourceDiagnosticFocus?' resource-diagnostic-main':'')}>
 {executionView&&recommendationEntry?<RecommendationWorkspace key={recommendationEntry.key+executionView}
  view={executionView} snapshot={recommendationEntry} state={recommendationStates[recommendationEntry.key]} connections={inferenceConnections}
  returnLabel={page==='Historial'?'Volver al historial':'Volver a recomendaciones'}
  onGenerate={generateForSnapshot} onCancel={cancelRecommendation} onRefresh={refreshRecommendations} onClose={closeExecutionWorkspace}
  onSummary={()=>openSnapshot(recommendationEntry,page==='Historial')}/>:<>
 {!focused&&page!=='Nuevo diagnóstico'&&!resourceDiagnosticFocus&&<Header variant="h1" actions={page==='Resumen'&&report&&scan?<div className="actions">{scan.ready?<Button iconName="download" onClick={()=>printDiagnostic(report,recs,scan.name,scan.source,scopeOptions.find(option=>option.value===scope)?.label??'Evaluación completa',scan.aiStatus,scan.limitations,recommendationResult)}>Exportar PDF</Button>:<PdfReadState error={scan.readError} retry={refreshRecommendations}/>}</div>:undefined}>{page==='Resumen'?'Resumen del diagnóstico':page}</Header>}
 {results&&!report&&(activeEntry?.source==='api'?renderSnapshotLoad(activeEntry):loading?<p role="status" className="muted">Cargando diagnósticos registrados…</p>:<Empty text={connections.length?'Inicia un diagnóstico o importa un JSON E6.':'Conecta una cuenta AWS o importa un JSON E6 para consultar el diagnóstico.'}/>)}
 {page==='Resumen'&&report&&scan&&<Sortable storageKey="summary" columns={1} items={[
 {id:'scope',node:<SummaryScope report={report} measurements={allMeasures} openCoverage={addDrawer}/>},
 {id:'coverage',node:<PillarCoverage measurements={allMeasures}/>},
 {id:'access',node:<section className="access-section"><h3>Explorar e investigar</h3><div className="quick-grid">{([{p:'Diagnóstico',t:'Diagnóstico',d:'Mediciones y evidencia por pilar.',k:'diagnosis',foot:'Ver diagnóstico',glyph:'quality'},{p:'Explorador',t:'Mapa de activos',d:'Recursos y relaciones del caso RAG.',k:'map',foot:'Explorar activos',glyph:'layers'},{p:'Explorador',t:'Soberanía digital',d:'Ubicación de datos y destinos.',k:'geo',foot:'Explorar soberanía',glyph:'globe'}] as {p:Page;t:string;d:string;k:'diagnosis'|'map'|'geo';foot:string;glyph:string}[]).map(x=><button className={'access-card access-'+x.k} key={x.k} onClick={()=>{nav(x.p);if(x.p==='Explorador')setTab(x.k==='geo'?'geo':'graph')}}><span className="access-icon"><Glyph name={x.glyph} size={22}/></span><span className="access-arrow"><Glyph name="arrow" size={18}/></span><span className="access-title">{x.t}</span><span className="access-description">{x.d}</span><span className="access-foot">{x.foot} →</span><AccessArt kind={x.k}/></button>)}</div></section>},
 {id:'limits',node:<section className="panel limits-panel"><div className="panel-heading"><div><h3>Observaciones y limitaciones del diagnóstico</h3><p className="muted">Alcance de la evaluación completa</p></div><span className="status">{original?.limitations.length?`${original.limitations.length} ${original.limitations.length===1?'observación':'observaciones'}`:'Sin limitaciones'}</span></div>
 {original?.limitations.length ? <ul className="limits-list">{original.limitations.map((limit,i)=><li key={i}><span className="limits-icon"><Glyph name="info" size={16}/></span><span>{limit}</span></li>)}</ul> : <Empty text="Sin limitaciones adicionales registradas."/>}
 {Boolean(original?.enrichments.length) && <details className="limits-enrichments"><summary>Consultas adicionales del diagnóstico ({original?.enrichments.length})</summary>
 <div className="limits-enrichment-list">{original?.enrichments.map((item,i)=><details className="limits-enrichment-item" key={i}><summary><b>{item.enrichment_id}</b><State s={item.status as Status}/></summary><Fields data={item}/></details>)}</div>
 </details>}
 </section>},
 {id:'actions',node:<Container className="priority-panel" header={<Header variant="h2" actions={<Button onClick={()=>nav('Recomendaciones')}>{recs.length?'Ver todas':'Generar recomendaciones'}</Button>}>Acciones prioritarias</Header>}><RecList items={recs} aiStatus={scan.aiStatus} open={openRec} limit={3}/></Container>}
 ]}/>}
 {page==='Diagnóstico'&&diagnosticReport&&scan&&<>
  {!focused&&diagnosticResource&&<header className="resource-diagnostic-header">
   <button type="button" className="resource-diagnostic-back" onClick={returnToMapFromDiagnostic} aria-label={resourceDiagnosticOrigin.current==='map'?'Volver al mapa de activos':'Volver a la vista anterior'} title={resourceDiagnosticOrigin.current==='map'?'Volver al mapa':'Volver'}><Glyph name="back" size={19}/></button>
   <div className="resource-diagnostic-title">
    <h1>{label(diagnosticReport,activeDiagnosticResourceId)}</h1>
    <small>{[TYPES[diagnosticResource.type]??diagnosticResource.type,diagnosticResource.region].filter(Boolean).join(' · ')}</small>
   </div>
  </header>}
  {focused?(focused.measurement_id==='RES-01-M01'?<ResponsibilityMetricDetail key={activeEntry?.key+scope+activeDiagnosticResourceId+focused.measurement_id} measurement={focused} report={diagnosticReport} recommendations={diagnosticRecs.filter(r=>r.measurement_refs.includes(focused.measurement_id))} aiStatus={scan.aiStatus} onBack={()=>setFocusedMetric('')} onOpenUnit={openUnit} onOpenRecommendation={openRec}/>:/^(VIS|CAL|SEG|CUM)-/.test(focused.measurement_id)?<VisibilityMetricDetail key={activeEntry?.key+scope+activeDiagnosticResourceId+focused.measurement_id} measurement={focused} report={diagnosticReport} title={CATALOG.find(c=>c[0]===focused.measurement_id)?.[2]??focused.title} question={metricPresentation[focused.measurement_id]?.question??''} recommendations={diagnosticRecs.filter(r=>r.measurement_refs.includes(focused.measurement_id))} aiStatus={scan.aiStatus} onBack={()=>setFocusedMetric('')} onOpenUnit={openUnit} onOpenRecommendation={openRec} onOpenSovereignty={openSovereigntyFromLocation} recommendationContent={<RecList items={diagnosticRecs.filter(r=>r.measurement_refs.includes(focused.measurement_id))} aiStatus={scan.aiStatus} open={openRec}/>}/>:<section className="metric-detail-screen" style={{'--pillar':pillarColors[pillar==='all'?0:pillar]} as React.CSSProperties}><nav className="detail-breadcrumb"><button className="link" onClick={()=>setFocusedMetric('')}><Icon name="back" size={14}/> Diagnóstico · {pillar==='all'?'Todos los pilares':PILLARS[pillar]}</button><span>/</span><b>{CATALOG.find(c=>c[0]===focused.measurement_id)?.[2]??focused.title}</b></nav><header className="generic-metric-header"><div><h1>{CATALOG.find(c=>c[0]===focused.measurement_id)?.[2]??focused.title}</h1><p>{metricPresentation[focused.measurement_id]?.question??'Detalle de la medición y su evidencia disponible.'}</p></div><State s={focused.status}/></header><MetricCard key={activeEntry?.key+scope+activeDiagnosticResourceId+focused.measurement_id} m={{...focused,title:CATALOG.find(c=>c[0]===focused.measurement_id)?.[2]??focused.title}} report={diagnosticReport} openUnit={openUnit} openMetric={openMetric} recCount={diagnosticRecs.filter(r=>r.measurement_refs.includes(focused.measurement_id)).length} showFooterAction={false}/><section className="metric-recommendations-section"><div className="detail-section-heading"><div><h2>Recomendaciones de esta medición</h2><p>Acciones asociadas a esta medición, no al pilar completo.</p></div><span className="ai-marker"><Glyph name="spark" size={14}/> IA</span></div><RecList items={diagnosticRecs.filter(r=>r.measurement_refs.includes(focused.measurement_id))} aiStatus={scan.aiStatus} open={openRec}/></section></section>):<><div className="pillar-tabs"><ViewSwitch className="pillar-view-switch" label="Pilares de gobernanza" value={pillar} onChange={v=>{setPillar(v);setPillarQuery('');}} options={[{value:'all',label:'Todos',icon:'layers',accent:'#315fba'},...PILLARS.map((label,i)=>({value:i,label,icon:pillarGlyphs[i],accent:pillarColors[i]}))]}/><div className="pillar-search"><Input type="search" ariaLabel="Buscar medición" placeholder="Buscar medición…" value={pillarQuery} onChange={({detail})=>setPillarQuery(detail.value)}/></div></div><section className="pillar-workspace" style={{'--pillar':pillarColors[pillar==='all'?0:pillar]} as React.CSSProperties}><PillarRecommendations key={JSON.stringify([activeEntry?.key,activeDiagnosticResourceId,pillar])} all={pillar==='all'} resourceScoped={Boolean(diagnosticResource)}
   items={diagnosticRecs.filter(r=>pillar==='all'||r.measurement_refs.some(id=>CATALOG.find(c=>c[0]===id)?.[1]===pillar))}
   aiStatus={scan.aiStatus} open={openRec}/><div className="metric-overview-heading"><h3>Mediciones</h3><small>Vista rápida · selecciona una medición para profundizar</small></div>{(()=>{const catalogItems=filterDiagnosticCatalog(diagnosticReport,pillar,pillarQuery,Boolean(activeDiagnosticResourceId));return catalogItems.length?<Sortable key={'pillar-'+pillar+'-'+pillarQuery+'-'+activeDiagnosticResourceId} storageKey={'pillar-'+pillar+(resourceDiagnosticFocus?'-resource':'')} columns={3} items={catalogItems.map(([id,p,title])=>{const m=diagnosticMeasures.find(x=>x.measurement_id===id);return {id,node:<MetricPreview m={m} report={diagnosticReport} title={title} id={id} onOpen={()=>{setPillar(p);setFocusedMetric(id);}} recCount={diagnosticRecs.filter(r=>r.measurement_refs.includes(id)).length} compactResource accent={pillarColors[p]}/>}})}/>:<Empty text={activeDiagnosticResourceId?'No hay mediciones asociadas a este recurso para los filtros actuales.':'No hay mediciones que coincidan con la búsqueda actual.'}/>})()}</section></>}
 </>}
 {page==='Explorador'&&report&&scan&&<Explorer key={activeEntry?.key+scope} report={report} tab={tab} setTab={setTab} recommendations={recs} aiStatus={scan.aiStatus} selectedId={explorerSelectedId} onSelectResourceId={setExplorerSelectedId} onOpenResourceDiagnostic={openResourceDiagnostic} onBack={returnFromExplorer} expanded={explorerExpanded} onToggleExpanded={()=>setExplorerExpanded(expanded=>!expanded)} context={scan.name+' · '+(scopeOptions.find(option=>option.value===scope)?.label??'Evaluación completa')} scope={scope} scopeOptions={scopeOptions} onScopeChange={v=>{setScope(v);setDrawers([])}}/>}
 {page==='Recomendaciones'&&scan&&<>
  {activeEntry?.source==='api'&&<RecommendationGenerator key={activeEntry.key} snapshot={activeEntry} state={recommendationState} onOpen={openExecutionWorkspace} onRefresh={refreshRecommendations} onSelect={selectRecommendation}/>}
  {(scan.source!=='api'||scan.recommendations.length>0)&&<><div className="rec-priority-tiles" role="group" aria-label="Filtrar por prioridad"><button type="button" aria-pressed={recPriority==='all'} className={'stat clickable rec-tile rec-tile-all'+(recPriority==='all'?' active':'')} onClick={()=>setRecPriority('all')}><small>Total</small><strong>{recs.length}</strong></button>{RECOMMENDATION_PRIORITY_ORDER.map(p=><button type="button" key={p} aria-pressed={recPriority===p} className={'stat clickable rec-tile rec-tile-'+p+(recPriority===p?' active':'')} onClick={()=>setRecPriority(p)}><small>{RECOMMENDATION_PRIORITY_LABELS[p]}</small><strong>{recs.filter(r=>r.priority===p).length}</strong></button>)}</div><section className="panel"><div className="panel-heading"><h3>Acciones de mejora</h3><span className="muted">Ordenadas por prioridad</span></div><div className="table-tools"><Input type="search" ariaLabel="Buscar recomendación" placeholder="Buscar recomendación…" value={recQuery} onChange={({detail})=>setRecQuery(detail.value)}/></div><RecList items={recs.filter(r=>(recPriority==='all'||r.priority===recPriority)&&(r.action+' '+r.finding+' '+(r.title??'')+' '+(r.rationale??'')+' '+r.reason).toLowerCase().includes(recQuery.toLowerCase()))} aiStatus={scan.aiStatus} open={openRec}/></section></>}
 </>}
 {page==='Conexiones'&&!newConn&&!connId&&<Tiles ariaLabel="Tipo de conexión" value={connectionKind} onChange={({detail})=>setConnectionKind(detail.value as typeof connectionKind)} columns={2} items={[
  {value:'diagnosis',label:'Diagnóstico AWS',description:'Inventario y mediciones · Solo lectura'},
  {value:'inference',label:'Inferencia Bedrock',description:'Recomendaciones IA · Misma cuenta permitida en local'}
 ]}/>}
 {page==='Conexiones'&&demoMode&&connectionKind==='inference'&&!newConn&&!demoAccount?<section className="panel inference-config"><Header variant="h2" description="No se ingresan credenciales ni se conecta a AWS desde Pages.">Conexión de inferencia simulada</Header><div className="inference-form"><FormField label="Alias"><Input value={inferenceAlias} onChange={({detail})=>{setInferenceAlias(detail.value);setInferenceSaved(false)}}/></FormField><FormField label="Región"><Select selectedOption={{label:inferenceRegion,value:inferenceRegion}} options={['us-east-1','us-west-2','eu-west-1','sa-east-1'].map(x=>({label:x,value:x}))} onChange={({detail})=>{if(detail.selectedOption.value){setInferenceRegion(detail.selectedOption.value);setInferenceSaved(false)}}}/></FormField><FormField label="Modelo simulado"><Select selectedOption={{label:demoModel,value:demoModel}} options={['Claude Haiku 4.5','Claude Sonnet 5.5'].map(x=>({label:x,value:x}))} onChange={({detail})=>{if(detail.selectedOption.value)setDemoModel(detail.selectedOption.value)}}/></FormField></div><div><Button variant="primary" onClick={()=>setInferenceSaved(true)}>Guardar configuración simulada</Button></div>{inferenceSaved&&<Alert type="success">Configuración simulada guardada en memoria.</Alert>}</section>:page==='Conexiones'&&!demoMode&&connectionKind==='inference'&&!newConn&&!connId?<><InferenceConnections connections={inferenceConnections} onRefresh={refreshInference}/>{inferenceError&&<p role="alert">{inferenceError} <button className="link" onClick={refreshInference}>Reintentar</button></p>}</>:page==='Conexiones'&&(
  newConn&&demoMode?<VisualConnectionForm onCancel={()=>setNewConn(false)} onSaved={row=>{registerVisualConnection(row);setNewConn(false);setConnId(row.id);setConnTab('Resumen');}}/>:newConn&&!demoMode?<ConnectionForm onBack={()=>setNewConn(false)} onSaved={row=>{
   setConnections(old=>[row,...old.filter(item=>item.id!==row.id)]);
   setNewConn(false);setConnId(row.id);setConnTab('Resumen');refresh();
  }}/>:ca||demoAccount?<section className="panel">
   <button className="link" onClick={()=>setConnId('')}>← Volver a conexiones</button>
   <h3>{ca?.name??demoAccount?.name}</h3>
   <Tabs ariaLabel="Detalles de la conexión" activeTabId={connTab} onChange={({detail})=>setConnTab(detail.activeTabId)} tabs={[
    {id:'Resumen',label:'Resumen',content:<Fields data={{cuenta:ca?.account_id??demoAccount?.id,región:ca?.region??demoAccount?.region,identidad:ca?.identity_arn??null,estado:ca?connectionStates[ca.state]:'Ejemplo local',ultima_verificacion:date(ca?.verified_at)}}/>},
    {id:'Permisos',label:'Permisos',content:<Empty text={ca?'La conexión verifica identidad mediante STS. Consulta la evidencia de cada diagnóstico para conocer qué operaciones tuvieron acceso.':'Demostración local de la vista de permisos.'}/>},
    {id:'Diagnósticos',label:'Diagnósticos',content:<Paged rows={snapshots.filter(row=>row.accountId===(ca?.account_id??demoAccount?.id))} columns={[
     {header:'Diagnóstico',cell:row=>row.name},
     {header:'Región',cell:row=>row.regions.join(', ')},
     {header:'Fecha',cell:row=>date(row.startedAt)},
     {header:'Estado',cell:row=>row.status},
     {header:'Acciones',cell:row=><><button className="link" onClick={()=>openSnapshot(row,true)}>Revisar</button></>}
    ]} keyFor={row=>row.key} searchText={row=>row.name+' '+row.regions.join(' ')}/>}
   ]}/>
   <div className="actions">{ca?.state==='verified'&&<button onClick={()=>startFromConnection(ca.id)}>Nuevo diagnóstico</button>}{ca&&ca.state!=='verified'&&<button onClick={()=>setNewConn(true)}>Verificar una conexión</button>}{demoAccount&&<button onClick={()=>{changeAccount(demoAccount.id);nav('Nuevo diagnóstico');}}>Nuevo diagnóstico</button>}</div>
  </section>:<section className="panel">
   <Header variant="h2" actions={<Button variant="primary" iconName="add-plus" onClick={()=>setNewConn(true)}>Agregar conexión</Button>}>Cuentas registradas</Header>
   {apiError&&<Alert type="error" action={<Button onClick={refresh}>Reintentar conexión con la API</Button>}>{apiError}</Alert>}
   {loading&&<p role="status" className="muted">Cargando conexiones…</p>}
   {demoMode?<Paged rows={accounts} columns={[
     {header:'Conexión',cell:row=><><button className="link" onClick={()=>{setConnId(row.id);setConnTab('Resumen');}}>{row.name}</button><small className="cell-state">{row.id}</small></>},
     {header:'Identidad',cell:()=>'Demostración local'},
     {header:'Diagnósticos',cell:row=>snapshots.filter(s=>s.accountId===row.id).length},
     {header:'Acciones',cell:row=><><Button variant="icon" iconName="angle-right" onClick={()=>{setConnId(row.id);setConnTab('Resumen');}} ariaLabel="Abrir conexión"/></>}
    ]} keyFor={row=>row.id} searchText={row=>row.name+' '+row.id}/>:
    <Paged rows={connections} columns={[
     {header:'Conexión',cell:row=><><button className="link" onClick={()=>{setConnId(row.id);setConnTab('Resumen');}}>{row.name}</button><small className="cell-state">{row.account_id}</small></>},
     {header:'Identidad',cell:row=><><StatusIndicator type={row.state==='verified'?'success':'pending'}>{connectionStates[row.state]}</StatusIndicator></>},
     {header:'Región',cell:row=>row.region},
     {header:'Diagnósticos',cell:row=>history[row.account_id]?.filter(s=>s.region===row.region).length??'—'},
     {header:'Acciones',cell:row=><><Button variant="icon" iconName="angle-right" onClick={()=>{setConnId(row.id);setConnTab('Resumen');}} ariaLabel="Abrir conexión"/></>}
    ]} keyFor={row=>row.id} emptyText="Todavía no hay cuentas AWS registradas para diagnóstico." searchText={row=>row.name+' '+row.account_id+' '+row.region}/>}
  </section>
 )}
 {page==='Historial'&&(historyEntry?<section className="panel history-detail">
  <header className="history-detail-header">
   <button type="button" className="link" onClick={()=>setHistoryId('')}>← Volver al historial</button>
   <div className="history-detail-heading"><h2>{historyEntry.name}</h2><span className="status">{snapshotStatusLabel[historyEntry.status]??historyEntry.status}</span></div>
   <p>{date(historyEntry.startedAt)} · {snapshotRegionLabel(historyEntry)}</p>
   {hs&&<span className="muted">{hs.report.measurements.length} mediciones · {hs.report.resources.filter(r=>r.type==='knowledge_base').length} bases de conocimiento</span>}
  </header>
  <ExpandableSection headerText="Datos técnicos del diagnóstico">
   <Fields data={{diagnóstico:historyEntry.id,cuenta:snapshotAccountLabel(historyEntry),fuente:snapshotSources[historyEntry.source],procedencia:snapshotProvenanceLabel(historyEntry)}}/>
  </ExpandableSection>
  {hs?<>{hs.source==='api'&&<><ArchivedReview events={hs.reviewEvents}/><RecommendationGenerator key={historyEntry.key} snapshot={historyEntry} state={recommendationStates[historyEntry.key]} showHistoryDetails onOpen={openExecutionWorkspace} onRefresh={refreshRecommendations} onSelect={selectRecommendation}/></>}<div className="actions">{(()=>{const snapshot=recommendationSnapshot(hs,hs.source==='api'?recommendationStates[historyEntry.key]:undefined);return snapshot.ready?<Button iconName="download" onClick={()=>printDiagnostic(snapshot.report,snapshot.recommendations,snapshot.name,snapshot.source,'Evaluación completa',snapshot.aiStatus,snapshot.limitations,recommendationStates[historyEntry.key]?.result)}>Exportar PDF</Button>:<PdfReadState error={snapshot.readError} retry={refreshRecommendations}/>})()}<Button iconName="download" onClick={()=>exportE6(hs.report)}>Exportar JSON original</Button>{!demoMode&&<Button iconName="download" loading={exporting} onClick={()=>void exportSanitized(historyEntry,hs)}>Exportar JSON saneado</Button>}<Button variant="primary" onClick={()=>openSnapshot(historyEntry,true)}>Revisar diagnóstico</Button></div></>:renderSnapshotLoad(historyEntry)}
 </section>:<section className="panel">
  <Header variant="h2" counter={' ('+snapshots.length+')'} actions={<Button variant="primary" iconName="add-plus" onClick={()=>nav('Nuevo diagnóstico')}>Nuevo diagnóstico</Button>}>Diagnósticos registrados</Header>
  {(historyError||apiError)&&<Alert type="error" action={<Button onClick={refresh}>Reintentar historial</Button>}>{historyError||apiError}</Alert>}
  {loading&&<p role="status" className="muted">Cargando historial…</p>}
  <Paged rows={snapshots} columns={[
     {header:'Diagnóstico',cell:row=><><button className="link" onClick={()=>setHistoryId(row.key)}>{row.name}</button><small className="cell-state">{snapshotProvenanceLabel(row)}</small></>},
     {header:'Cuenta / región',cell:row=><>{snapshotAccountLabel(row)}<small className="cell-state">{snapshotRegionLabel(row)}</small></>},
     {header:'Fecha',cell:row=>date(row.startedAt)},
     {header:'Estado',cell:row=><><span className="status">{snapshotStatusLabel[row.status]??row.status}</span></>},
     {header:'Acciones',cell:row=><><Button variant="icon" iconName="angle-right" onClick={()=>setHistoryId(row.key)} ariaLabel="Abrir diagnóstico del historial"/></>}
    ]} keyFor={row=>row.key} searchText={row=>[row.name,snapshotAccountLabel(row),snapshotRegionLabel(row),row.status,row.id].join(' ')}/>
 </section>)}

 {demoMode&&localPreview&&page==='Laboratorio'&&<section className="panel demo-ai-panel"><h3>Laboratorio de recomendaciones</h3><p>Vista simulada sin llamadas externas ni credenciales.</p><div className="demo-ai-options"><label>Modelo<select value={demoModel} onChange={e=>setDemoModel(e.target.value)}><option>Claude Haiku 4.5</option><option>Claude Sonnet 5.5</option></select></label></div><button onClick={()=>{setAccount('demo-integral');changeScan('');nav('Recomendaciones')}}>Abrir escenario de recomendaciones</button></section>}

 </>}
 {!demoMode&&wizardOpened&&<div hidden={page!=='Nuevo diagnóstico'||Boolean(executionView)}><ConnectedWizard connections={connections} inferenceConnections={inferenceConnections} accountId={account} preferredConnection={wizardConnection} apiError={apiError} onConnections={()=>nav('Conexiones')} onResult={openRunSnapshot} onSaved={refresh} onExit={()=>nav('Resumen')}/></div>}
 </main>
  </div>}/>
  {drawer&&scan&&original&&(()=>{
   const drawerResourceId=drawer.kind==='unit'?(drawer.ref??metricResourceRef(drawer.measurement,drawer.unit,original)??''):drawer.kind==='resource'?drawer.id:'';
   const canOpenFullResource=Boolean(drawerResourceId&&drawerResourceId!==activeDiagnosticResourceId&&original.resources.some(r=>r.resource_id===drawerResourceId));
   return <Modal visible size="large" header="Ficha técnica" closeAriaLabel="Cerrar ficha" onDismiss={()=>setDrawers(d=>d.slice(0,-1))}
    footer={<Box float="right"><div className="actions"><Button onClick={()=>setDrawers(d=>d.slice(0,-1))}>{drawers.length>1?'Volver a ficha anterior':'Volver a la vista'}</Button>{canOpenFullResource&&<Button variant="primary" iconName="angle-right" iconAlign="right" onClick={()=>openResourceDiagnostic(drawerResourceId,false)}>Abrir ficha técnica completa</Button>}</div></Box>}>
    <div className="drawer-body">{drawer.kind==='unit'||drawer.kind==='resource'?<ResourceTechnicalSheet key={drawer.kind==='unit'?drawer.measurement.measurement_id+'-'+drawer.unit.unit_id+'-'+(drawer.ref??''):drawer.id} report={drawers.some(entry=>entry.kind==='recommendation')?original:report??original} resourceId={drawerResourceId} context={drawer.kind==='unit'?{measurement:drawer.measurement,unit:drawer.unit}:undefined} mode={drawer.kind==='resource'?drawer.mode:'metric'} recommendations={recs} aiStatus={scan.aiStatus}/>:drawer.kind==='coverage'?<><h2>{drawer.title}</h2><p className="muted">{drawer.measurements.length} mediciones · estados de disponibilidad de evidencia.</p>{drawer.measurements.length?drawer.measurements.map(m=>{const cat=CATALOG.find(c=>c[0]===m.measurement_id);return <div className="measurement-list-row" key={m.measurement_id}><span className="measurement-list-name"><small style={{color:cat?pillarColors[cat[1]]:undefined}}>{cat?PILLARS[cat[1]]:m.pillar}</small><b>{cat?.[2]??m.title}</b></span><State s={m.status}/></div>}):<Empty text="No hay mediciones en este estado."/>}</>:drawer.kind==='recommendation'?<RecommendationDetail rec={drawer.rec} report={original} limitations={recommendationResult?.limitations} openMetric={openMetric} openUnit={openUnit} openResource={openResource}/>: <><h2>{drawer.measurement.title}</h2><State s={drawer.measurement.status}/><h4>Unidades de medición</h4>{drawer.measurement.units.map(u=><button className="drawer-list" key={u.unit_id} onClick={()=>openUnit(drawer.measurement,u,metricResourceRef(drawer.measurement,u,original))}>{label(original,metricResourceRef(drawer.measurement,u,original))}<State s={u.status}/></button>)}<h4>Motivos y limitaciones</h4><p>{drawer.measurement.reason_codes?.join(' · ')||'Sin motivos adicionales registrados.'}</p><p>{drawer.measurement.limitations?.join(' · ')||'Sin limitaciones adicionales registradas.'}</p><h4>Evidencias de consulta</h4>{(()=>{const ev=original.evidence.filter(e=>drawer.measurement.evidence_refs?.includes(e.evidence_id));return ev.length?ev.map((e,i)=><details key={i}><summary>{e.service} · {e.operation} · {e.outcome}</summary><Fields data={e}/></details>):<Empty text="No hay evidencia individual disponible en esta fotografía."/>})()}<h4>Recomendaciones de la medición</h4><RecList items={recs.filter(r=>r.measurement_refs.includes(drawer.measurement.measurement_id))} aiStatus={scan.aiStatus} open={openRec}/></>}</div></Modal>;
  })()}</div>}
function AuthScreen({state}:{state:AuthSnapshot}){
 const busy=state.status==='initializing'||state.status==='authenticating';
 return <div className="app-root">
  <main className="main" style={{maxWidth:720,margin:'10vh auto',padding:'0 24px'}}>
   <Container header={<Header variant="h1">Data Lens</Header>}>
    {state.status==='initializing'?<p role="status" className="muted">Comprobando sesión…</p>:<>
     {state.status==='authenticating'&&<p role="status" className="muted">Redirigiendo al inicio de sesión de Cognito…</p>}
     {state.status==='expired'&&<Alert type="warning" header="Sesión vencida">{state.error??'Tu sesión expiró. Inicia sesión nuevamente para continuar.'}</Alert>}
     {state.status==='error'&&<Alert type="error" header="No se pudo iniciar la sesión">{state.error??'No se pudo completar el inicio de sesión.'}</Alert>}
     {!busy&&<><p>Este despliegue administrado requiere una sesión autenticada con Cognito Managed Login para consultar diagnósticos y ejecutar recomendaciones.</p>
      <Button variant="primary" onClick={()=>void startLogin()}>Iniciar sesión</Button></>}
    </>}
   </Container>
  </main>
 </div>;
}

function AuthGate(){
 const production=isProductionDeployment();
 const [state,setState]=useState<AuthSnapshot>(()=>authSnapshot());
 useEffect(()=>{
  if(!production)return;
  const update=()=>setState(authSnapshot());
  update();
  const unsubscribe=subscribeAuth(update);
  void initializeAuth().then(update);
  return unsubscribe;
 },[production]);
 if(!production)return <App/>;
 if(state.status==='authenticated')return <App auth={state} onLogout={logout}/>;
 return <AuthScreen state={state}/>;
}

createRoot(document.getElementById('root')!).render(<I18nProvider locale="es" messages={[messages]}><AuthGate/></I18nProvider>);

import {PriorityIcon} from './RecommendationPriority.tsx';
import {type Measurement,type Report,type Recommendation,type Unit,type Scan,fmt,STATES,label,RECOMMENDATION_TYPE_LABELS,EVIDENCE_CONFIDENCE_LABELS} from './model.ts';
import {metricView,metricResourceRef} from './metrics.ts';
import {Glyph} from './ui.tsx';

const priority={high:'Alta',medium:'Media',low:'Baja',undetermined:'Sin determinar'};
const statusMessage=(state:Scan['aiStatus'])=>state==='disabled'?'Aún no se han generado recomendaciones. Los resultados técnicos se mantienen disponibles.':state==='pending'?'La generación de recomendaciones está pendiente o en curso.':state==='error'?'No se pudieron generar recomendaciones. El diagnóstico técnico sigue disponible.':'No se generaron recomendaciones asociadas a esta medición. Esto no acredita cumplimiento.';
export function recommendationUnits(rec:Recommendation,report:Report){
 return report.measurements.filter(m=>rec.measurement_refs.includes(m.measurement_id)).flatMap(m=>{
  const view=metricView(m,report);
  return m.units.filter(u=>rec.unit_refs.includes(u.unit_id)).map(unit=>{
   const ref=metricResourceRef(m,unit,report);
   const row=view.rows.find(r=>r.unit.unit_id===unit.unit_id);
   const values=row?view.columns.map((name,i)=>({name,value:row.cells[i]})):[];
   return {measurement:m,unit,ref,resource:label(report,ref),values,note:view.note};
  });
 });
}

export function ObservedEvidence({rec,report,onOpenUnit,onOpenMetric,compact=false}:{rec:Recommendation;report:Report;onOpenUnit:(m:Measurement,u:Unit,ref?:string)=>void;onOpenMetric?:(m:Measurement)=>void;compact?:boolean}){
 const units=recommendationUnits(rec,report);
 const visible=compact?units.slice(0,2):units;
 return <div className="rec-observations">
  {!units.length&&<p className="muted">No hay unidades de medición enlazadas en esta fotografía. El hallazgo no puede comprobarse aquí de forma individual.</p>}
  {visible.map(({measurement:m,unit,ref,resource,values,note})=><div className="rec-observed-unit" key={m.measurement_id+':'+unit.unit_id}>
    <div className="rec-observed-heading"><div><b>{resource||'Unidad evaluada'}</b><small>{m.title} · {m.measurement_id}</small></div><span className={'status '+unit.status}><i/>{STATES[unit.status]}</span></div>
    {values.length>0?<dl className="rec-observed-values">{values.map((v,i)=><div key={i}><dt>{v.name}</dt><dd>{v.value===null||v.value===undefined?'No disponible':fmt(v.value)}</dd></div>)}</dl>:<p className="muted">Sin valores resumidos disponibles; consulta la ficha técnica.</p>}
    {!compact&&note&&<p className="rec-evidence-note">{note}</p>}
    <button type="button" className="link rec-evidence-link" onClick={()=>onOpenUnit(m,unit,ref)}>Ver ficha técnica <Glyph name="arrow" size={14}/></button>
   </div>)}
  {compact&&units.length>visible.length&&<small className="muted">+ {units.length-visible.length} unidades vinculadas en el detalle de la recomendación.</small>}
  {!compact&&onOpenMetric&&report.measurements.filter(m=>rec.measurement_refs.includes(m.measurement_id)&&!units.some(u=>u.measurement.measurement_id===m.measurement_id)).map(m=><button type="button" className="drawer-list" key={m.measurement_id} onClick={()=>onOpenMetric(m)}>{m.title} · {m.measurement_id}<Glyph name="arrow" size={15}/></button>)}
 </div>;
}

export function MetricRecommendations({items,aiStatus,report,onOpen,onOpenUnit}:{items:Recommendation[];aiStatus:Scan['aiStatus'];report:Report;onOpen:(r:Recommendation)=>void;onOpenUnit:(m:Measurement,u:Unit,ref?:string)=>void}){
 if(!items.length)return <div className="metric-rec-empty">{statusMessage(aiStatus)}</div>;
 const sorted=[...items].sort((a,b)=>['high','medium','low','undetermined'].indexOf(a.priority)-['high','medium','low','undetermined'].indexOf(b.priority));
 return <div className="contextual-rec-list">{sorted.map(rec=><article className="contextual-rec" key={rec.id}>
   <div className="contextual-rec-head"><span className={'priority '+rec.priority}><PriorityIcon priority={rec.priority}/> {priority[rec.priority]}</span><small>{[rec.type?RECOMMENDATION_TYPE_LABELS[rec.type]:null,rec.evidence_confidence?`Evidencia: ${EVIDENCE_CONFIDENCE_LABELS[rec.evidence_confidence]}`:null,rec.origin==='ai'?'Generada con IA':'Ejemplo ilustrativo'].filter(Boolean).join(' · ')}</small></div>
   <h3>{rec.action}</h3>
   <p className="contextual-rec-finding">{rec.finding}</p>
   <div className="rec-context-explanation">
    <div><h4>¿Por qué importa?</h4><p>{rec.reason}</p></div>
    {rec.expected_benefit&&<div><h4>Beneficio esperado</h4><p>{rec.expected_benefit}</p></div>}
   </div>
   <details className="rec-inline-evidence"><summary>Valores y recursos que respaldan esta acción <span>{rec.unit_refs.length} unidades vinculadas</span></summary><ObservedEvidence rec={rec} report={report} onOpenUnit={onOpenUnit} compact/></details>
   <div className="contextual-rec-foot"><small>{rec.resource_refs.length} recursos · {(rec.practices??[]).length} fuentes documentales</small><button type="button" className="link" onClick={()=>onOpen(rec)}>Ver recomendación completa <Glyph name="arrow" size={15}/></button></div>
  </article>)}</div>;
}

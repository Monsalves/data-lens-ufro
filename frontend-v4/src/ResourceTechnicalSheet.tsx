import Button from '@cloudscape-design/components/button';
import ExpandableSection from '@cloudscape-design/components/expandable-section';
import {MeasurementStatus} from './MeasurementStatus.tsx';
import React from 'react';
import {
 CATALOG,EVIDENCE_CONFIDENCE_LABELS,PILLARS,RECOMMENDATION_PRIORITY_LABELS,RECOMMENDATION_PRIORITY_ORDER,RECOMMENDATION_TYPE_LABELS,
 STATES,TYPES,fmt,label,type Measurement,type Unit,type Report,type Recommendation,type Scan,
} from './model.ts';
import {Glyph,pillarColors} from './ui.tsx';
import {PriorityIcon} from './RecommendationPriority.tsx';
import {ContextualTechnicalResult,unitDescribesResource,unitResult} from './TechnicalResults.tsx';
import {unitCoverageDetail} from './coverageDetail.ts';
import {partitionSheetResults,type SheetContext,type SheetMode} from './sheetContext.ts';

type Props={report:Report;resourceId:string;context?:{measurement:Measurement;unit:Unit};mode?:SheetMode;summaryOnly?:boolean;onOpenDiagnostic?:(resourceId:string)=>void;recommendations:Recommendation[];aiStatus:Scan['aiStatus']};
const resourceService:Record<string,string>={knowledge_base:'Amazon Bedrock',agent:'Amazon Bedrock',runtime:'Amazon Bedrock AgentCore',gateway:'Amazon Bedrock AgentCore',s3_bucket:'Amazon S3',vector_bucket:'Amazon S3 Vectors',aoss_collection:'Amazon OpenSearch Serverless',kms_key:'AWS KMS',iam_role:'AWS IAM',trail:'AWS CloudTrail',log_group:'Amazon CloudWatch Logs',backup_vault:'AWS Backup'};
const sheetPillarGlyphs=['tag','eye','quality','shield','privacy'];
const iconFor=(type?:string)=>type==='knowledge_base'?'database':type?.includes('bucket')?'folder':type==='iam_role'?'shield':type==='agent'||type==='runtime'?'bot':type==='vector_index'||type==='aoss_collection'?'layers':'file';
const knownText=(v:unknown)=>typeof v==='string'&&v.trim()?v:null;
const countValue=(v:unknown)=>typeof v==='number'&&Number.isInteger(v)&&v>=0?v:null;
function SummaryField({name,value}:{name:string;value:unknown}){return <div className="sheet-field"><span>{name}</span><b>{value===null||value===undefined||value===''?'No informado':fmt(value)}</b></div>}
function EvidenceDisclosure({title,data}:{title:string;data:unknown}){return <ExpandableSection headerText={title}><pre>{JSON.stringify(data,null,2)}</pre></ExpandableSection>}
function IndicatorEvidence({unit}:{unit:Unit}){
 const indicators=unit.indicators??[];
 if(!indicators.length)return null;
 return <details className="sheet-raw"><summary>Indicadores de la unidad</summary>
  <div className="sheet-table-scroll"><table className="sheet-data-table">
   <thead><tr><th>Indicador</th><th>Resultado</th><th>Estado</th><th>Motivos</th></tr></thead>
   <tbody>{indicators.map((indicator,i)=>{
    const reasons=indicator.reason_codes??[];
    const observed=indicator.value!==null&&indicator.value!==undefined;
    const unitLabel=({percent:'%',hours:'h',documents:'documentos'} as Record<string,string>)[indicator.unit]??indicator.unit;
    const value=observed?[fmt(indicator.value),unitLabel].filter(Boolean).join(' '):
     reasons.includes('ABSENT_CONFIRMED')?'Ausencia observada':indicator.status==='NOT_APPLICABLE'?'No aplica':'Dato desconocido';
    return <tr key={i}><td>{indicator.key}</td><td>{value}
     {typeof indicator.numerator==='number'&&typeof indicator.denominator==='number'&&<small> ({fmt(indicator.numerator)} / {fmt(indicator.denominator)})</small>}
    </td><td>{STATES[indicator.status as Unit['status']]}</td><td>{reasons.join(' · ')||'—'}</td></tr>;
   })}</tbody>
  </table></div>
  <EvidenceDisclosure title="Indicadores originales" data={indicators}/>
 </details>;
}
function CoverageDetail({unit}:{unit:Unit}){
 if(unit.status!=='PARTIALLY_MEASURED'&&unit.status!=='NOT_MEASURED')return null;
 const {obtained,pending,otherReasons,hasIndicators}=unitCoverageDetail(unit);
 return <section className="sheet-coverage-detail">
  <h4>{unit.status==='PARTIALLY_MEASURED'?'Cobertura parcial':'Cobertura no disponible'}</h4>
  {obtained.length>0&&<div className="sheet-coverage-group"><b className="sheet-coverage-heading">Información obtenida</b>{obtained.map(r=><div className="sheet-coverage-row" key={r.index}><Glyph name="check" size={14}/><span>{r.label}</span><b>{r.status==='PARTIALLY_MEASURED'?'Observado parcialmente · ':''}{r.result}</b></div>)}</div>}
  {pending.length>0&&<div className="sheet-coverage-group pending"><b className="sheet-coverage-heading">Información pendiente de verificar</b>{pending.map(r=><div className="sheet-coverage-row" key={r.index}><Glyph name="info" size={14}/><div><b>{r.label}</b><small>{r.reason||'Motivo no informado por el escáner'}</small></div><span>{STATES[r.status]}</span></div>)}</div>}
  {!pending.length&&<small className="sheet-coverage-missing">{hasIndicators?'El escáner no identifica qué indicador quedó pendiente.':'No se registraron indicadores desglosados para esta unidad.'}</small>}
  {otherReasons.length>0&&<div className="sheet-coverage-reasons"><b>Motivos registrados en la unidad</b>{otherReasons.map(r=><small key={r}>{r}</small>)}</div>}
 </section>;
}
function TagResult({unit}:{unit:Unit}){
 const f=unit.facts,applicable=unit.status!=='NOT_APPLICABLE',read=applicable&&unit.status!=='NOT_MEASURED'&&f.tags_read===true;
 const count=read?countValue(f.custom_tag_count):null;
 const keys=read&&Array.isArray(f.custom_tag_keys)?[...new Set(f.custom_tag_keys.filter((k:unknown):k is string=>typeof k==='string'&&k.length>0))]:[];
 const awsKeys=read&&Array.isArray(f.aws_generated_tag_keys)?[...new Set(f.aws_generated_tag_keys.filter((k:unknown):k is string=>typeof k==='string'&&k.length>0))]:null;
 return <div className="sheet-result-content">
  <div className="sheet-result-lead"><span className="sheet-result-number">{fmt(count)}</span><div><h3>Etiquetas personalizadas</h3><p>{!applicable?'No aplica a este recurso.':!read?'No se pudo verificar el etiquetado.':count===null?'Lectura registrada, cantidad no informada.':count===0?'No se observaron etiquetas personalizadas.':'Lectura de etiquetas registrada.'}</p></div></div>
  <div className="sheet-inline-fields"><SummaryField name="Lectura de etiquetas" value={!applicable?'No aplica':read?'Realizada':'No verificada'}/>{knownText(f.tag_support)&&<SummaryField name="Soporte de etiquetas" value={f.tag_support}/>}</div>
  {keys.length>0?<div className="sheet-tag-list"><h4>Claves observadas</h4><div className="sheet-tag-chips">{keys.map(k=><span key={k}>{k}</span>)}</div>{count!==null&&count>keys.length&&<small>{count-keys.length} claves adicionales sin nombre informado.</small>}</div>:read&&count!==0?<p className="sheet-muted">No se informaron nombres de claves.</p>:null}
  {awsKeys!==null&&awsKeys.length>0&&<div className="sheet-tag-list"><h4>Etiquetas generadas por AWS</h4><div className="sheet-tag-chips neutral">{awsKeys.map(k=><span key={k}>{k}</span>)}</div></div>}
  <small className="sheet-muted">Las etiquetas registradas no acreditan por sí solas la identidad del responsable. Se muestran las claves disponibles en el diagnóstico, no valores supuestos.</small>
 </div>
}
export function ResourceTechnicalSheet({report,resourceId,context:initialContext,mode:requestedMode,summaryOnly=false,onOpenDiagnostic,recommendations,aiStatus}:Props){
 const resource=report.resources.find(r=>r.resource_id===resourceId);
 const type=resource?.type??'',service=knownText(resource?.service)??resourceService[type]??null;
 const candidates=summaryOnly?[]:report.measurements.flatMap(measurement=>measurement.units.filter(unit=>unitDescribesResource(measurement,unit,resourceId,report)).map(unit=>({measurement,unit})));
 const mode:SheetMode=requestedMode??(initialContext?'metric':'all');
 const {all,primary,other}=partitionSheetResults(candidates,mode,initialContext);
 const roleEdges=report.relationships.filter(e=>['verified','configured','suggested'].includes(e.certainty)&&e.from_resource_id===resourceId&&e.to_resource_id&&report.resources.some(r=>r.resource_id===e.to_resource_id&&r.type==='iam_role'));
 const roleIds=Array.from(new Set(roleEdges.map(e=>e.to_resource_id!)));
 const roleMeasurement=summaryOnly?undefined:report.measurements.find(m=>m.measurement_id==='SEG-04');
 const roleResults=roleIds.map(id=>({id,suggested:roleEdges.filter(e=>e.to_resource_id===id).every(e=>e.certainty==='suggested'),resource:report.resources.find(r=>r.resource_id===id),units:roleMeasurement?.units.filter(u=>unitDescribesResource(roleMeasurement,u,id,report))??[]}));
 const relationships=summaryOnly?[]:report.relationships.filter(edge=>edge.from_resource_id===resourceId||edge.to_resource_id===resourceId);
 const roleEvidenceRefs=summaryOnly?[]:roleResults.flatMap(r=>[...(r.resource?.evidence_refs??[]),...r.units.flatMap(u=>u.evidence_refs??[])]);
 const cat=initialContext?CATALOG.find(c=>c[0]===initialContext.measurement.measurement_id):undefined;
 const color=cat?pillarColors[cat[1]]:'#64788e';
 const evidenceRefs=new Set([...roleEvidenceRefs,...relationships.flatMap(edge=>edge.evidence_refs??[]),...(resource?.evidence_refs??[]),...all.flatMap(x=>x.unit.evidence_refs??[])]);
 const evidence=summaryOnly?[]:report.evidence.filter(e=>typeof e.evidence_id==='string'&&evidenceRefs.has(e.evidence_id));
 const relevant=(r:Recommendation)=>primary.some(x=>r.measurement_refs.includes(x.measurement.measurement_id));
 const recs=summaryOnly?[]:recommendations.filter(r=>r.resource_refs.includes(resourceId)||r.resource_refs.length===0&&all.some(x=>r.measurement_refs.includes(x.measurement.measurement_id)&&r.unit_refs.includes(x.unit.unit_id)&&x.unit.scope_refs.length===1&&x.unit.scope_refs[0]===resourceId)).sort((a,b)=>Number(relevant(b))-Number(relevant(a))||RECOMMENDATION_PRIORITY_ORDER.indexOf(a.priority)-RECOMMENDATION_PRIORITY_ORDER.indexOf(b.priority));
 const renderResult=({measurement,unit}:SheetContext,expanded=false)=>{
   const cat=CATALOG.find(c=>c[0]===measurement.measurement_id),isTag=measurement.measurement_id==='RES-01-M01',available=unit.status!=='NOT_MEASURED'&&unit.status!=='NOT_APPLICABLE',result=isTag?null:unitResult(measurement,unit,report,resourceId);
   const lead=isTag?(available&&unit.facts.tags_read===true?countValue(unit.facts.custom_tag_count):null):result?.lead;
   const notes=[...new Set([...(unit.reason_codes??[]),...(unit.limitations??[])])];
   const accent=cat?pillarColors[cat[1]]:'#64788e';
   return <details className="sheet-individual-result sheet-metric-result" style={{'--measurement-accent':accent} as React.CSSProperties} key={measurement.measurement_id+'-'+unit.unit_id} open={expanded||undefined}>
    <summary><span className="sheet-metric-icon"><Glyph name={cat?sheetPillarGlyphs[cat[1]]:'file'} size={17}/></span><span className="sheet-individual-copy"><b>{cat?.[2]??measurement.title}</b><small>{isTag?(lead===null?'Etiquetado no verificable':fmt(lead)+' etiquetas personalizadas'):result?.label??'Resultado observado'}{!isTag&&lead!==undefined&&lead!==null?' · '+fmt(lead):''}</small></span><MeasurementStatus s={unit.status}/><Glyph name="chevron" size={14}/></summary>
    <CoverageDetail unit={unit}/>
    {isTag?<TagResult unit={unit}/>:<ContextualTechnicalResult measurement={measurement} unit={unit} report={report} resourceId={resourceId}/>}
    {notes.length>0&&<div className="sheet-unit-notes"><b>Observaciones y limitaciones de la unidad</b>{notes.map((n,j)=><p key={j}>{n}</p>)}</div>}
    <div className="sheet-unit-original"><EvidenceDisclosure title="Evidencia original de esta unidad" data={unit.facts}/><IndicatorEvidence unit={unit}/></div>
   </details>;
 };
 const renderPillars=(items:SheetContext[])=>PILLARS.map((pillar,i)=>{
  const group=items.filter(x=>CATALOG.find(c=>c[0]===x.measurement.measurement_id)?.[1]===i);
  return group.length?<div className="sheet-pillar-results" key={pillar} style={{'--sheet-accent':pillarColors[i]} as React.CSSProperties}><h4 className="sheet-pillar-heading"><Glyph name={sheetPillarGlyphs[i]} size={17}/><b>{pillar}</b><small>{new Set(group.map(x=>x.measurement.measurement_id)).size}</small></h4><div className="sheet-pillar-measurements">{group.map(x=>renderResult(x))}</div></div>:null;
 });
 const renderRoleResults=()=> <section className="sheet-section sheet-identity-access">
   <div className="sheet-section-heading"><h3><Glyph name="shield" size={17}/> Identidad y acceso</h3><small>{roleResults.length} {roleResults.length===1?'rol asociado':'roles asociados'}</small></div>
   {roleResults.map(role=><div key={role.id} className="sheet-role-card">
    <div className="sheet-role-heading"><span className="sheet-role-icon"><Glyph name="shield" size={21}/></span><div><small>{role.suggested?'Rol IAM sugerido por política':'Rol IAM asociado'}</small><b>{label(report,role.id)}</b>{role.resource?.arn&&<small className="sheet-role-arn">{role.resource.arn}</small>}</div></div>
    {!summaryOnly&&(role.units.length>0&&roleMeasurement?role.units.map(u=>{
     const known=u.status==='MEASURED'||u.status==='PARTIALLY_MEASURED';
     const result=known?unitResult(roleMeasurement,u,report,role.id):null;
     const wildcard=result?.fields.find(([k])=>k==='Declaraciones con comodines o exclusiones')?.[1];
     const notes=[...new Set([...(u.reason_codes??[]),...(u.limitations??[])])];
     return <div key={u.unit_id} className="sheet-role-result">
      <div className="sheet-role-status"><small>Evaluación del rol</small><MeasurementStatus s={u.status}/></div>
      <div className="sheet-field-grid"><SummaryField name="Políticas identificadas" value={result?.lead}/><SummaryField name="Declaraciones con comodines o exclusiones" value={wildcard}/><SummaryField name="Rol compartido" value={known?u.facts.shared_role:null}/></div>
      <details className="sheet-individual-result sheet-metric-result" style={{'--measurement-accent':pillarColors[3]} as React.CSSProperties}><summary><span className="sheet-metric-icon"><Glyph name="shield" size={17}/></span><span className="sheet-individual-copy"><b>Permisos y evidencia del rol</b><small>{notes.length?notes.length+' observaciones registradas':'Consultar configuración observada'}</small></span><Glyph name="chevron" size={14}/></summary>
       <CoverageDetail unit={u}/>
       <ContextualTechnicalResult measurement={roleMeasurement} unit={u} report={report} resourceId={role.id}/>
       {notes.length>0&&<div className="sheet-unit-notes"><b>Observaciones y limitaciones del rol</b>{notes.map((n,j)=><p key={j}>{n}</p>)}</div>}
       <div className="sheet-unit-original"><EvidenceDisclosure title="Evidencia original del rol" data={u.facts}/></div>
       <IndicatorEvidence unit={u}/>
      </details>
     </div>
    }):<p className="sheet-muted">Rol asociado identificado, sin evaluación individual de permisos disponible.</p>)}
    {!summaryOnly&&recommendations.filter(r=>r.resource_refs.includes(role.id)||(!r.resource_refs.length&&r.measurement_refs.includes('SEG-04')&&role.units.some(u=>u.scope_refs.length===1&&u.scope_refs[0]===role.id&&r.unit_refs.includes(u.unit_id)))).map(r=><div className="sheet-role-recommendation" key={r.id}><small className={'priority '+r.priority}>{['Recomendación del rol',RECOMMENDATION_PRIORITY_LABELS[r.priority],r.type?RECOMMENDATION_TYPE_LABELS[r.type]:null,r.evidence_confidence?`Evidencia: ${EVIDENCE_CONFIDENCE_LABELS[r.evidence_confidence]}`:null,r.origin==='ai'?'IA':'Ilustrativa'].filter(Boolean).join(' · ')}</small><b>{r.action}</b><small>{r.title??r.finding}</small><small>{r.rationale??r.reason}</small></div>)}
   </div>)}
   {!summaryOnly&&<small className="sheet-muted">Los resultados corresponden al rol asociado, no a una prueba de acceso efectivo del recurso.</small>}
  </section>;
 return <article className="technical-sheet" style={{'--sheet-accent':color} as React.CSSProperties}>
  <header className="sheet-identity">
   <span className={'sheet-resource-icon '+(type==='s3_bucket'?'s3-icon':'')}><Glyph name={iconFor(type)} size={28}/></span>
   <div><span className="sheet-overline">Ficha técnica del recurso</span><h2>{label(report,resourceId)}</h2><p>{[service,TYPES[type]??(type||'Tipo no informado')].filter(Boolean).join(' · ')}</p><small><Glyph name="globe" size={14}/> {resource?.region??'Región no informada'}</small></div>
  </header>
  <section className="sheet-general"><h3>Información general</h3><div className="sheet-field-grid">
   <SummaryField name="Servicio" value={service}/><SummaryField name="Tipo de recurso" value={TYPES[type]??(type||null)}/>
   <SummaryField name="Región" value={resource?.region}/><SummaryField name="Identificador" value={resourceId||null}/>

  </div>{resource?.arn&&<div className="sheet-arn"><SummaryField name="ARN" value={resource.arn}/></div>}</section>
  {summaryOnly&&roleResults.length>0&&renderRoleResults()}
  {summaryOnly&&onOpenDiagnostic&&<div className="sheet-diagnostic-action"><Button variant="primary" fullWidth iconName="angle-right" iconAlign="right" onClick={()=>onOpenDiagnostic(resourceId)}>Ver diagnóstico del recurso</Button></div>}
  {!summaryOnly&&<>
   <section className="sheet-section sheet-resource-results">
    <div className="sheet-section-heading"><h3>{mode==='metric'?'Medición seleccionada':mode==='sovereignty'?'Mediciones de soberanía digital':'Resultados por pilar'}</h3><small>{new Set(primary.map(x=>x.measurement.measurement_id)).size} mediciones</small></div>
    {primary.length?(mode==='all'?renderPillars(primary):primary.map((x,i)=>renderResult(x,mode==='sovereignty'||i===0))):<div className="sheet-empty">No hay resultados registrados para este contexto.</div>}
   </section>
   {(mode!=='all'&&(other.length>0||roleResults.length>0))&&<details className="sheet-other-results"><summary><b>Otras mediciones</b><small>{new Set(other.map(x=>x.measurement.measurement_id)).size} mediciones{roleResults.length?' · '+roleResults.length+' roles asociados':''}</small><Glyph name="chevron" size={15}/></summary><div className="sheet-other-content">{renderPillars(other)}{roleResults.length>0&&renderRoleResults()}</div></details>}
   {mode==='all'&&roleResults.length>0&&renderRoleResults()}
   <section className="sheet-section"><h3>Recomendaciones del recurso</h3>
    {recs.length?<div className="sheet-recs">{recs.map(r=><div key={r.id} className="sheet-rec sheet-rec-static"><span className="sheet-rec-body"><b>{r.action}</b><small>{r.title??r.finding}</small><small className="sheet-rec-reason">{r.rationale??r.reason}</small></span><span className="sheet-rec-side"><small className={'priority '+r.priority}><PriorityIcon priority={r.priority}/> {RECOMMENDATION_PRIORITY_LABELS[r.priority]}</small><small className="sheet-rec-meta">{[r.type?RECOMMENDATION_TYPE_LABELS[r.type]:null,r.evidence_confidence?`Evidencia: ${EVIDENCE_CONFIDENCE_LABELS[r.evidence_confidence]}`:null,r.origin==='ai'?'IA':'Ilustrativa'].filter(Boolean).join(' · ')}</small></span></div>)}</div>:<div className="sheet-empty">{aiStatus==='disabled'?'No se activó la generación de recomendaciones.':aiStatus==='pending'?'Generación de recomendaciones pendiente.':aiStatus==='error'?'No se completó la generación de recomendaciones.':'No hay recomendaciones específicas registradas para este recurso y contexto.'}</div>}
   </section>
   <details className="sheet-evidence"><summary><Glyph name="file" size={18}/><b>Evidencia técnica y limitaciones</b><Glyph name="chevron" size={15}/></summary><div className="sheet-evidence-body">
    {resource?.attributes&&<EvidenceDisclosure title="Atributos registrados del recurso" data={resource.attributes}/>}
    {relationships.length>0&&<><h4>Relaciones registradas</h4>{relationships.map(edge=><EvidenceDisclosure key={edge.relationship_id} title={[edge.relation_type,edge.certainty,edge.provenance].filter(Boolean).join(' · ')} data={{...edge,origen:label(report,edge.from_resource_id),destino:edge.to_resource_id?label(report,edge.to_resource_id):null}}/>)}</>}
    <h4>Consultas de evidencia</h4>{evidence.length?evidence.map((e,i)=><EvidenceDisclosure key={e.evidence_id??i} title={[e.service,e.operation,e.outcome].filter(Boolean).join(' · ')||String(e.evidence_id)} data={e}/>):<p>No hay evidencia individual incluida en esta fotografía.</p>}
    {report.limitations.length>0&&<><h4>Limitaciones del diagnóstico</h4>{report.limitations.map((l,i)=><p key={i}>{l}</p>)}</>}
   </div></details>
  </>}
 </article>
}

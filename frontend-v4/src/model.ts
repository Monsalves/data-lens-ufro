export type Status='MEASURED'|'PARTIALLY_MEASURED'|'NOT_MEASURED'|'NOT_APPLICABLE';
export type Facts=Record<string,any>;
export interface Unit {unit_id:string;scope_refs:string[];status:Status;facts:Facts;indicators?:Facts[];reason_codes?:string[];evidence_refs?:string[];limitations?:string[]}
export interface Measurement {measurement_id:string;pillar:string;title:string;status:Status;units:Unit[];summary:Facts;reason_codes?:string[];evidence_refs?:string[];limitations?:string[]}
export interface Resource {resource_id:string;type:string;name?:string|null;service?:string;region?:string|null;attributes?:Facts;evidence_refs?:string[];arn?:string|null;account_ref?:string|null}
export interface Relation {relationship_id:string;from_resource_id:string;to_resource_id:string|null;relation_type:string;certainty:string;provenance?:string;reason?:string|null;evidence_refs?:string[]}
export interface Report {schema_version:string;catalog_version:string;scan_id:string;started_at:string;finished_at?:string|null;scan_status:string;scope:{account_ref:string|null;regions:string[];selected_cases?:string[];[k:string]:any};resources:Resource[];relationships:Relation[];measurements:Measurement[];enrichments:Facts[];evidence:Facts[];summary:Facts;limitations:string[]}
export type RecommendationPriority = 'high'|'medium'|'low'|'undetermined';
export type RecommendationType = 'SUPPORTED_OPPORTUNITY'|'CONDITIONAL_IMPROVEMENT'|'EVIDENCE_CHECK';
export type EvidenceConfidence = 'HIGH'|'LIMITED'|'UNKNOWN';
export interface RecommendationAlternative {action:string;condition:string;tradeoff:string}
export interface RecommendationPractice {id:string;title:string;url:string}
export interface Recommendation {
 id:string;finding:string;action:string;reason:string;priority:RecommendationPriority;
 measurement_refs:string[];unit_refs:string[];resource_refs:string[];origin:'ai'|'illustrative';
 type?:RecommendationType|null;title?:string|null;rationale?:string|null;
 expected_benefit?:string|null;conditions?:string[];limitations?:string[];
 evidence_confidence?:EvidenceConfidence|null;pillar?:string|null;pillars?:string[];
 alternatives?:RecommendationAlternative[];prerequisites?:string[];tradeoffs?:string[];
 missing_context?:string[];validation_steps?:string[];finding_refs?:string[];knowledge_ids?:string[];
 evidence_refs?:string[];practices?:RecommendationPractice[];
}
export const RECOMMENDATION_PRIORITY_ORDER:RecommendationPriority[]=['high','medium','low','undetermined'];
export const RECOMMENDATION_PRIORITY_LABELS:Record<RecommendationPriority,string>={
 high:'Alta',medium:'Media',low:'Baja',undetermined:'Sin determinar',
};
export const RECOMMENDATION_TYPE_LABELS:Record<RecommendationType,string>={
 SUPPORTED_OPPORTUNITY:'Oportunidad sustentada',
 CONDITIONAL_IMPROVEMENT:'Mejora condicionada',
 EVIDENCE_CHECK:'Verificación de evidencia',
};
export const EVIDENCE_CONFIDENCE_LABELS:Record<EvidenceConfidence,string>={
 HIGH:'Alta',LIMITED:'Limitada',UNKNOWN:'Desconocida',
};
export interface Scan {report:Report;name:string;recommendations:Recommendation[];aiStatus:'disabled'|'pending'|'completed'|'error';source:'reconstructed'|'synthetic'|'imported'}
export interface Account {id:string;name:string;state:'verified'|'expired'|'unverified';region?:string;verifiedAt?:string;arn?:string}
export const PILLARS=['Responsabilidad','Visibilidad','Calidad','Seguridad','Cumplimiento y privacidad'];
export const CATALOG=[['RES-01-M01',0,'Etiquetado de recursos'],['VIS-02-M01',1,'Descripción de recursos'],['VIS-02-M02',1,'Metadatos de documentos'],['VIS-04-M01',1,'Configuración del procesamiento'],['VIS-05-M02',1,'Observabilidad de las Knowledge Bases'],['CAL-02',2,'Frescura de datos'],['CAL-04',2,'Cobertura e indexación'],['CAL-07',2,'Fiabilidad de ingestas'],['CAL-08',2,'Salud del índice vectorial'],['SEG-01-06',3,'Cifrado en reposo y claves'],['SEG-02',3,'Transporte seguro'],['SEG-03',3,'Exposición pública'],['SEG-04',3,'Identidades y permisos'],['SEG-07',3,'Auditoría de actividades'],['SEG-08',3,'Protección frente a malware'],['CUM-01',4,'Clasificación y sensibilidad'],['CUM-02',4,'Residencia y localización'],['CUM-06',4,'Retención y ciclo de vida']] as const;
export const STATES:Record<Status,string>={MEASURED:'Medida',PARTIALLY_MEASURED:'Parcial',NOT_MEASURED:'No medida',NOT_APPLICABLE:'No aplica'};
export const TYPES:Record<string,string>={agent:'Agente',runtime:'Runtime',harness:'Harness',agent_alias:'Alias del agente',agent_endpoint:'Endpoint del agente',gateway:'Gateway',gateway_target:'Destino del Gateway',lambda:'Función Lambda',knowledge_base:'Knowledge Base',data_source:'Origen',s3_bucket:'Bucket S3',vector_bucket:'Bucket vectorial',vector_index:'Índice vectorial',aoss_collection:'OpenSearch',kms_key:'Clave KMS',iam_role:'Rol IAM',trail:'Trail',log_group:'Grupo de logs',log_destination:'Destino de logs',backup_vault:'Bóveda de respaldo',recovery_point:'Punto de recuperación',inference_profile:'Perfil de inferencia'};
export const isNum=(v:unknown):v is number=>typeof v==='number'&&Number.isFinite(v);
export const num=(v:unknown)=>isNum(v)?v:null;
export const ratio=(n:unknown,d:unknown)=>isNum(n)&&isNum(d)&&d>0?100*n/d:null;
export const fmt=(v:any):string=>v===null||v===undefined?'—':typeof v==='boolean'?(v?'Sí':'No'):typeof v==='number'?new Intl.NumberFormat('es-CL',{maximumFractionDigits:2}).format(v):typeof v==='string'?v:Array.isArray(v)?(v.length?v.map(x=>typeof x==='object'?JSON.stringify(x):fmt(x)).join(', '):'Ninguno observado'):JSON.stringify(v);
export const pct=(v:any)=>isNum(v)?`${fmt(v)} %`:'No calculable';
export function counts(ms:Measurement[]){return {total:ms.length,measured:ms.filter(m=>m.status==='MEASURED').length,partial:ms.filter(m=>m.status==='PARTIALLY_MEASURED').length,missing:ms.filter(m=>m.status==='NOT_MEASURED').length,na:ms.filter(m=>m.status==='NOT_APPLICABLE').length}}
export function aggregate(units:Unit[]):Status {if(!units.length)return 'NOT_MEASURED';if(units.every(u=>u.status==='NOT_APPLICABLE'))return 'NOT_APPLICABLE';if(units.every(u=>u.status==='MEASURED'||u.status==='NOT_APPLICABLE'))return 'MEASURED';if(units.some(u=>u.status==='MEASURED'||u.status==='PARTIALLY_MEASURED'))return 'PARTIALLY_MEASURED';return 'NOT_MEASURED'}
export function getMeasure(report:Report,id:string){return report.measurements.find(m=>m.measurement_id===id)}
export function label(report:Report,id:string){const r=report.resources.find(r=>r.resource_id===id);return r?.name||id||'Sin referencia'}
export function scopeIds(report:Report,scope:string):Set<string> {
  const resources = new Map(report.resources.map(resource => [resource.resource_id, resource]));
  if (scope === 'all') return new Set(resources.keys());
  if (!resources.has(scope)) return new Set();

  const outgoing = new Map<string, Relation[]>();
  for (const edge of report.relationships) {
    const group = outgoing.get(edge.from_resource_id) ?? [];
    group.push(edge);
    outgoing.set(edge.from_resource_id, group);
  }

  const connected = new Set([scope]);
  for (const origin of connected) {
    for (const edge of outgoing.get(origin) ?? []) {
      if (edge.to_resource_id && resources.has(edge.to_resource_id) &&
          (edge.certainty === 'verified' || edge.certainty === 'configured')) {
        connected.add(edge.to_resource_id);
      }
    }
  }
  return connected;
}

function statusCounts(rows: {status: Status}[]) {
  const result = {measured:0, partially_measured:0, not_measured:0, not_applicable:0};
  for (const row of rows) result[row.status.toLowerCase() as keyof typeof result]++;
  return result;
}

export function scopeReport(report:Report,scope:string):Report {
  if (scope === 'all') return report;
  const ids = scopeIds(report, scope);
  const relationships = report.relationships.filter(edge => ids.has(edge.from_resource_id));
  const contextIds = new Set(relationships.map(edge => edge.to_resource_id));
  const measurements = report.measurements.flatMap(measurement => {
    const units = measurement.units.filter(unit => unit.scope_refs.some(ref => ids.has(ref)));
    if (!units.length) return [];
    if (units.length === measurement.units.length) return [measurement];
    return [{...measurement, units, status:aggregate(units),
      summary:{unit_count:units.length, units_status_counts:statusCounts(units)},
      reason_codes:[...new Set(units.flatMap(unit => unit.reason_codes ?? []))],
      evidence_refs:[...new Set(units.flatMap(unit => unit.evidence_refs ?? []))],
      limitations:[...new Set(units.flatMap(unit => unit.limitations ?? []))]}];
  });
  const enrichments = report.enrichments.filter(item =>
    Array.isArray(item.scope_refs) && item.scope_refs.length > 0 && item.scope_refs.every(ref => ids.has(ref)));
  return {...report,
    resources:report.resources.filter(resource => ids.has(resource.resource_id) || contextIds.has(resource.resource_id)),
    relationships, measurements, enrichments,
    summary:{measurements_total:measurements.length, status_counts:statusCounts(measurements),
      units_status_counts:statusCounts(measurements.flatMap(measurement => measurement.units))}};
}
export function sumKnown(units:Unit[],field:string){const v=units.map(u=>u.facts[field]);return v.length&&v.every(isNum)?v.reduce((a,b)=>a+b,0):null}
export function unique<T>(arr:T[],key:(x:T)=>string){return [...new Map(arr.map(x=>[key(x),x])).values()]}
const pillarCodes = ['responsibility','visibility','quality','security','compliance'];
const measurementPillars = new Map<string, string>(CATALOG.map(([id, pillar]) => [id, pillarCodes[pillar]]));
const isObject = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value);
const isText = (value: unknown): value is string => typeof value === 'string' && value.length > 0;
const nullableText = (value: unknown): boolean => value === null || typeof value === 'string';
const isTextList = (value: unknown): value is string[] => Array.isArray(value) && value.every(item => typeof item === 'string');
const isStatus = (value: unknown): value is Status => typeof value === 'string' && Object.hasOwn(STATES, value);
const isTimestamp = (value: unknown): boolean => isText(value) && Number.isFinite(Date.parse(value));
const isCount = (value: unknown): value is number => isNum(value) && Number.isInteger(value) && value >= 0;

function requireE6(valid: unknown, field: string): asserts valid {
  if (!valid) throw Error(`Campo incompatible con el contrato E6 (${field}).`);
}

export const isMultiformatReport = (report: Report) =>
  report.schema_version === '1.1' && (report.catalog_version === '2026-12-03' || report.catalog_version === '2026-12-04');

export const documentCountField = (facts: Facts, field: 'eligible' | 'matched' | 'unmatched') => {
  const key = field === 'eligible' ? 'eligible_document_count'
    : field === 'matched' ? 'matched_document_count' : 'unmatched_document_count';
  const historicalKey = field === 'eligible' ? 'eligible_pdf_count'
    : field === 'matched' ? 'matched_pdf_count' : 'unmatched_pdf_count';
  return Object.hasOwn(facts, key) ? facts[key] : facts[historicalKey];
};

export const hasMultiformatDocumentFacts = (facts: Facts) =>
  Object.hasOwn(facts, 'eligible_document_count');

function rowArray(value: unknown, field: string): Record<string, unknown>[] {
  requireE6(Array.isArray(value) && value.every(isObject), field);
  return value;
}

function idsFrom(rows: Record<string, unknown>[], key: string): Set<string> {
  const ids = new Set<string>();
  for (const row of rows) {
    const id = row[key];
    requireE6(isText(id) && !ids.has(id), key);
    ids.add(id);
  }
  return ids;
}

function checkRefs(value: unknown, ids: Set<string>, field: string): asserts value is string[] {
  requireE6(isTextList(value) && value.every(id => ids.has(id)), field);
}

function checkIndicator(indicator: Record<string, unknown>, evidence: Set<string>) {
  const {key, status, unit, value, numerator, denominator, coverage} = indicator;
  requireE6(isText(key) && isStatus(status) && nullableText(unit) && Object.hasOwn(indicator, 'value') &&
    (numerator === null || isCount(numerator)) && (denominator === null || isCount(denominator)) &&
    (coverage === null || isObject(coverage)) && isTimestamp(indicator.observed_at) && isTextList(indicator.reason_codes), 'indicador');
  if (unit === 'percent' && value !== null) {
    requireE6(isCount(numerator) && isCount(denominator) && denominator > 0 && numerator <= denominator &&
      value === 100 * numerator / denominator, 'porcentaje');
  }
  checkRefs(indicator.evidence_refs, evidence, 'evidencia del indicador');
}

export function validateReport(value:unknown):Report {
  requireE6(isObject(value) && (
    value.schema_version === '1.0' && value.catalog_version === '2026-11-28' ||
    value.schema_version === '1.1' && (value.catalog_version === '2026-12-03' || value.catalog_version === '2026-12-04')
  ), 'versión');
  requireE6(isText(value.scan_id) && isTimestamp(value.started_at) && isTimestamp(value.finished_at) &&
    (value.scan_status === 'completed' || value.scan_status === 'partial' || value.scan_status === 'failed') &&
    isObject(value.summary) && isTextList(value.limitations), 'metadatos del escaneo');
  const scope = value.scope;
  requireE6(isObject(scope) && (scope.account_ref === null || isText(scope.account_ref)) && isTextList(scope.regions), 'alcance');

  const resources = rowArray(value.resources, 'recursos');
  const relations = rowArray(value.relationships, 'relaciones');
  const measurements = rowArray(value.measurements, 'mediciones');
  const enrichments = rowArray(value.enrichments, 'enriquecimientos');
  const evidence = rowArray(value.evidence, 'evidencia');
  const resourceIds = idsFrom(resources, 'resource_id');
  const evidenceIds = idsFrom(evidence, 'evidence_id');
  const measurementIds = idsFrom(measurements, 'measurement_id');
  idsFrom(relations, 'relationship_id');
  idsFrom(enrichments, 'enrichment_id');
  checkRefs(scope.selected_cases, resourceIds, 'casos seleccionados');
  checkRefs(scope.selection, measurementIds, 'selección de mediciones');
  requireE6(measurementIds.size > 0 && new Set(scope.selection).size === measurementIds.size, 'selección de mediciones');

  for (const row of resources) {
    requireE6(isText(row.type) && isText(row.service) && nullableText(row.name) && nullableText(row.arn) &&
      nullableText(row.region) && nullableText(row.account_ref) && isObject(row.attributes), 'recurso');
    checkRefs(row.evidence_refs, evidenceIds, 'evidencia del recurso');
  }
  for (const row of relations) {
    requireE6(isText(row.from_resource_id) && resourceIds.has(row.from_resource_id) &&
      (row.to_resource_id === null || isText(row.to_resource_id) && resourceIds.has(row.to_resource_id)) &&
      isText(row.relation_type) && isText(row.provenance) && isText(row.certainty) && nullableText(row.reason), 'relación');
    checkRefs(row.evidence_refs, evidenceIds, 'evidencia de la relación');
  }
  for (const row of evidence) {
    requireE6(isText(row.service) && isText(row.operation) && isText(row.outcome), 'consulta de evidencia');
    checkRefs(row.scope_refs, resourceIds, 'alcance de la evidencia');
  }
  for (const row of enrichments) {
    requireE6(isStatus(row.status) && isObject(row.facts) && isText(row.availability) &&
      isTextList(row.reason_codes) && isTextList(row.limitations), 'enriquecimiento');
    checkRefs(row.scope_refs, resourceIds, 'alcance del enriquecimiento');
    checkRefs(row.evidence_refs, evidenceIds, 'evidencia del enriquecimiento');
  }
  for (const row of measurements) {
    requireE6(measurementPillars.get(String(row.measurement_id)) === row.pillar && isText(row.pillar) &&
      isText(row.title) && isStatus(row.status) && isObject(row.summary) &&
      isTextList(row.reason_codes) && isTextList(row.limitations), 'medición');
    checkRefs(row.evidence_refs, evidenceIds, 'evidencia de la medición');
    const units = rowArray(row.units, 'unidades');
    idsFrom(units, 'unit_id');
    for (const unit of units) {
      requireE6(isStatus(unit.status) && isObject(unit.facts) && isTextList(unit.reason_codes) && isTextList(unit.limitations), 'unidad');
      checkRefs(unit.scope_refs, resourceIds, 'alcance de la unidad');
      checkRefs(unit.evidence_refs, evidenceIds, 'evidencia de la unidad');
      for (const indicator of rowArray(unit.indicators, 'indicadores')) checkIndicator(indicator, evidenceIds);
    }
  }

  return value as unknown as Report;
}

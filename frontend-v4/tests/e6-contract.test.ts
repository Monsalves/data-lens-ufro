import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import {importE6} from '../src/services.ts';
import {counts, scopeIds, scopeReport, validateReport, type Status} from '../src/model.ts';

const observedAt = '2026-11-28T13:00:00.000Z';
const resource = (resource_id: string, type: string, region: string | null = 'us-east-1') => ({
  resource_id, type, service:'test', name:null, arn:null, account_ref:null, region,
  attributes:{}, evidence_refs:['api-0'],
});
const relation = (relationship_id: string, from_resource_id: string, to_resource_id: string | null,
  relation_type: string, certainty: string, reason: string | null = null) => ({
  relationship_id, from_resource_id, to_resource_id, relation_type, certainty, reason,
  provenance:'configuration', evidence_refs:['api-0'],
});
const indicator = (key: string, status: Status, value: unknown, reason_codes: string[], unit: string | null = null,
  numerator: number | null = null, denominator: number | null = null) => ({
  key, status, value, reason_codes, unit, numerator, denominator,
  observed_at:observedAt, coverage:null, evidence_refs:['api-0'],
});
const unit = (unit_id: string, scope: string, status: Status, reason_codes: string[], indicators: unknown[]) => ({
  unit_id, status, reason_codes, indicators, scope_refs:[scope], facts:{},
  evidence_refs:['api-0'], limitations:[],
});

function sample() {
  const measured = unit('unit-1', 'kb-1', 'MEASURED', ['ABSENT_CONFIRMED', 'ZERO_DENOMINATOR'], [
    indicator('eligible', 'MEASURED', 0, []),
    indicator('policy', 'MEASURED', null, ['ABSENT_CONFIRMED']),
    indicator('read_pct', 'NOT_APPLICABLE', null, ['ZERO_DENOMINATOR'], 'percent', 0, 0),
  ]);
  const unavailable = unit('unit-2', 'kb-2', 'NOT_MEASURED', ['ACCESS_DENIED'], [
    indicator('eligible', 'NOT_MEASURED', null, ['ACCESS_DENIED']),
  ]);
  const notApplicable = unit('unit-3', 'kb-2', 'NOT_APPLICABLE', ['OUT_OF_SCOPE'], [
    indicator('scope', 'NOT_APPLICABLE', null, ['OUT_OF_SCOPE']),
  ]);
  const contextOnly = unit('unit-4', 'vault', 'NOT_MEASURED', ['ASSOCIATION_UNRESOLVED'], [
    indicator('association', 'NOT_MEASURED', null, ['ASSOCIATION_UNRESOLVED']),
  ]);
  return {
    schema_version:'1.0', catalog_version:'2026-11-28', scan_id:'scan-fixture', scan_status:'partial',
    started_at:observedAt, finished_at:observedAt,
    scope:{account_ref:'000000000000', regions:['us-east-1'], selected_cases:['deployment','kb-2'],
      selection:['CAL-04','SEG-08']},
    resources:[resource('runtime','runtime'), resource('deployment','agent_endpoint'), resource('role','iam_role',null),
      resource('kb-1','knowledge_base'), resource('kb-2','knowledge_base'), resource('vault','backup_vault',null),
      resource('context-only','recovery_point',null)],
    relationships:[relation('edge-1','runtime','deployment','has_deployment','configured'),
      relation('edge-2','deployment','kb-1','references_knowledge_base','verified'),
      relation('edge-3','runtime','role','uses_role','configured'),
      relation('edge-4','kb-1',null,'has_data_source','unresolved','ACCESS_DENIED'),
      relation('edge-5','kb-1','vault','backup_destination','potential'),
      relation('edge-6','vault','context-only','has_recovery_point','configured')],
    measurements:[
      {measurement_id:'CAL-04', pillar:'quality', title:'Cobertura e indexación', status:'PARTIALLY_MEASURED',
        units:[measured, unavailable, contextOnly], summary:{unit_count:3},
        reason_codes:[...measured.reason_codes, ...unavailable.reason_codes, ...contextOnly.reason_codes], evidence_refs:['api-0'], limitations:[]},
      {measurement_id:'SEG-08', pillar:'security', title:'Protección contra malware en fuentes', status:'NOT_APPLICABLE',
        units:[notApplicable], summary:{unit_count:1}, reason_codes:['OUT_OF_SCOPE'], evidence_refs:['api-0'], limitations:[]},
    ],
    evidence:[{evidence_id:'api-0', service:'test', operation:'list', outcome:'success', scope_refs:['kb-1','kb-2']}],
    enrichments:[], summary:{}, limitations:[],
  };
}

test('preserva el JSON, el cero observado, la ausencia confirmada y el denominador cero', () => {
  const json = sample();
  const report = validateReport(json);
  assert.equal(report, json);
  const [zero, absent, na] = report.measurements[0].units[0].indicators!;
  assert.equal(zero.value, 0);
  assert.equal(absent.value, null);
  assert.equal(absent.status, 'MEASURED');
  assert.deepEqual(absent.reason_codes, ['ABSENT_CONFIRMED']);
  assert.deepEqual([na.value, na.numerator, na.denominator, na.status], [null, 0, 0, 'NOT_APPLICABLE']);
  const unknown = report.measurements[0].units[1].indicators![0];
  assert.deepEqual([unknown.value, unknown.status], [null,'NOT_MEASURED']);
  assert.equal(report.resources.find(resource => resource.resource_id === 'vault')?.region, null);
});

test('acepta un escaneo fallido sin referencia conocida de cuenta', () => {
  const json = sample();
  const failed = {...json, scan_status:'failed', scope:{...json.scope, account_ref:null, regions:[], selected_cases:[]},
    resources:[], relationships:[], evidence:[], measurements:json.measurements.map(measurement => ({...measurement,
      status:'NOT_MEASURED', units:[], reason_codes:['ASSESSMENT_SCOPE_MISMATCH'], evidence_refs:[]}))};
  assert.equal(validateReport(failed).scope.account_ref, null);
});

test('acepta solo los pares de versión E6 publicados', () => {
  for (const catalog_version of ['2026-12-03', '2026-12-04']) {
    const multiformat = {...sample(), schema_version:'1.1', catalog_version,
      scope:{...sample().scope, source_format:'MULTIFORMAT'}};
    assert.equal(validateReport(multiformat).catalog_version, catalog_version);
    assert.throws(() => validateReport({...multiformat, schema_version:'1.0'}), /versión/);
  }
  assert.throws(() => validateReport({...sample(), schema_version:'1.1', catalog_version:'2026-11-28'}), /versión/);
});

test('rechaza E6 histórico, estados inválidos, duplicados y referencias rotas', () => {
  assert.throws(() => validateReport({schema_version:'1.0', stage:'E6', assessment:{}}), /versión/);
  const json = sample();
  assert.throws(() => validateReport({...json, resources:[...json.resources, json.resources[0]]}), /resource_id/);
  const badState = structuredClone(json);
  badState.measurements[0].units[0].status = 'toString' as Status;
  assert.throws(() => validateReport(badState), /unidad/);
  const badRef = structuredClone(json);
  badRef.relationships[1].to_resource_id = 'nonexistent';
  assert.throws(() => validateReport(badRef), /relación/);
  const badEvidence = structuredClone(json);
  badEvidence.measurements[0].units[0].evidence_refs = ['nonexistent'];
  assert.throws(() => validateReport(badEvidence), /evidencia de la unidad/);
  const badPercent = structuredClone(json);
  badPercent.measurements[0].units[0].indicators[2] = indicator('bad_pct','MEASURED',20,[],'percent',1,2);
  assert.throws(() => validateReport(badPercent), /porcentaje/);
});

test('filtra por unidades observables y conserva la dirección y la certeza de las relaciones', () => {
  const report = validateReport(sample());
  const scoped = scopeReport(report,'runtime');
  assert.equal(scopeReport(report,'all'), report);
  assert.deepEqual([...scopeIds(report,'runtime')], ['runtime','deployment','role','kb-1']);
  assert.ok(scoped.resources.some(resource => resource.resource_id === 'vault'));
  assert.ok(!scoped.resources.some(resource => resource.resource_id === 'context-only'));
  assert.deepEqual(counts(scoped.measurements), {total:1, measured:1, partial:0, missing:0, na:0});
  assert.deepEqual(scoped.measurements[0].reason_codes, ['ABSENT_CONFIRMED','ZERO_DENOMINATOR']);
  const unresolved = scoped.relationships.find(edge => edge.relationship_id === 'edge-4');
  assert.deepEqual([unresolved?.to_resource_id, unresolved?.certainty, unresolved?.reason], [null,'unresolved','ACCESS_DENIED']);
  assert.equal(scoped.relationships.find(edge => edge.relationship_id === 'edge-5')?.certainty, 'potential');
  assert.equal(scopeReport(report,'kb-2').measurements[1].status,'NOT_APPLICABLE');
  assert.equal(report.measurements[0].status,'PARTIALLY_MEASURED');
});

for (const [mode, path] of [
  ['real', process.env.DATA_LENS_E6_REAL_REPORT],
  ['simulado', process.env.DATA_LENS_E6_SIMULATED_REPORT],
] as const) {
  test(`valida el reporte E6 ${mode} completo`, {skip:!path}, () => {
    const json: unknown = JSON.parse(readFileSync(path!, 'utf8'));
    const report = validateReport(json);
    const expected = counts(report.measurements);
    assert.equal(report, json);
    assert.equal(expected.total, 18);
    assert.equal(report.enrichments.length, 2);
    assert.deepEqual(report.summary.status_counts, {measured:expected.measured, partially_measured:expected.partial,
      not_measured:expected.missing, not_applicable:expected.na});
  });
}


test('importa un diagnóstico saneado con referencias y estados de E6 1.0 y 1.1', () => {
  for (const [schema_version,catalog_version] of [['1.0','2026-11-28'], ['1.1','2026-12-03'], ['1.1','2026-12-04']]) {
    const report = {...sample(), schema_version, catalog_version, scan_id:'diagnostico-ficticio',
      scope:{...sample().scope, account_ref:'900000000001'}};
    const snapshot = importE6(JSON.stringify(report));
    assert.equal(snapshot.source, 'imported');
    assert.equal(snapshot.aiStatus, 'disabled');
    assert.deepEqual(snapshot.report, report);
  }
});

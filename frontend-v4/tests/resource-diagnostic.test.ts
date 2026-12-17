import assert from 'node:assert/strict';
import fs from 'node:fs';
import {test} from 'node:test';
import {metricView, taggingComposition, descriptionComposition} from '../src/metrics.ts';
import type {Recommendation, Report} from '../src/model.ts';
import {
  associatedRoleIds,
  clearResourceDiagnosticState,
  closeMetricDetailState,
  filterDiagnosticCatalog,
  filterRecommendationsByResource,
  filterReportByResource,
  openMetricDetailState,
  openResourceDiagnosticState,
  returnToMapState,
} from '../src/resourceDiagnostic.ts';

const v2Report: Report = JSON.parse(
  fs.readFileSync(new URL('../../tests/scenarios/v2_int_01/e6-report.json', import.meta.url), 'utf8'),
);

test('filterReportByResource restricts measurements to the selected resource and recalculates aggregates', () => {
  const kb = v2Report.resources.find(r => r.type === 'knowledge_base')!;
  const roles = associatedRoleIds(v2Report, kb.resource_id);
  assert.equal(roles.length, 1);

  const scoped = filterReportByResource(v2Report, kb.resource_id);
  assert.ok(scoped.measurements.length > 0);
  assert.ok(scoped.measurements.length < v2Report.measurements.length);
  assert.equal(scoped.summary.measurements_total, scoped.measurements.length);

  // RES-01-M01 aggregates must be recomputed for this single resource instead of using global summary
  const tagging = scoped.measurements.find(m => m.measurement_id === 'RES-01-M01')!;
  assert.equal(tagging.units.length, 1);
  assert.deepEqual(tagging.summary, {});
  const tagChart = taggingComposition(metricView(tagging, scoped));
  assert.equal(tagChart.considered, 1);

  // VIS-02-M01 aggregates must only count this resource
  const descriptions = scoped.measurements.find(m => m.measurement_id === 'VIS-02-M01')!;
  assert.equal(descriptions.units.length, 1);
  assert.equal(descriptionComposition(descriptions).eligible, 1);

  // Associated IAM role SEG-04 is included for the KB, and excludes other roles
  const seg04 = scoped.measurements.find(m => m.measurement_id === 'SEG-04')!;
  assert.equal(seg04.units.length, 1);
  assert.equal(seg04.units[0].facts.role_ref, roles[0]);

  // Measurements exclusive to data_source (e.g., CAL-04, SEG-08) must not appear for the KB
  assert.equal(scoped.measurements.some(m => m.measurement_id === 'CAL-04'), false);
  assert.equal(scoped.measurements.some(m => m.measurement_id === 'SEG-08'), false);
});

test('filterReportByResource isolates a bucket without roles and projects multi-resource units cleanly', () => {
  const bucket = v2Report.resources.find(r => r.type === 's3_bucket')!;
  assert.deepEqual(associatedRoleIds(v2Report, bucket.resource_id), []);

  const scoped = filterReportByResource(v2Report, bucket.resource_id);
  assert.equal(scoped.measurements.some(m => m.measurement_id === 'SEG-04'), false);
  assert.equal(scoped.measurements.some(m => m.measurement_id === 'VIS-05-M02'), false);

  const cum02 = scoped.measurements.find(m => m.measurement_id === 'CUM-02');
  if (cum02) {
    for (const unit of cum02.units) {
      assert.ok(unit.facts.locations.every((loc: any) => loc.resource_ref === bucket.resource_id));
    }
  }
});

test('filterRecommendationsByResource keeps only recommendations tied to the resource or its associated role', () => {
  const kbs = v2Report.resources.filter(r => r.type === 'knowledge_base');
  const kb1 = kbs[0];
  const kb2 = kbs[1];
  const role1 = associatedRoleIds(v2Report, kb1.resource_id)[0];
  const kb1TagUnit = v2Report.measurements
    .find(m => m.measurement_id === 'RES-01-M01')!
    .units.find(u => u.facts.resource_ref === kb1.resource_id)!;

  const recs: Recommendation[] = [
    {
      id: 'rec-kb1',
      finding: 'KB1 sin etiquetas',
      action: 'Etiquetar KB1',
      reason: 'Gobernanza',
      priority: 'high',
      measurement_refs: ['RES-01-M01'],
      unit_refs: [kb1TagUnit.unit_id],
      resource_refs: [kb1.resource_id],
      origin: 'ai',
    },
    {
      id: 'rec-role1',
      finding: 'Rol con comodines',
      action: 'Acotar política del rol',
      reason: 'Menor privilegio',
      priority: 'high',
      measurement_refs: ['SEG-04'],
      unit_refs: [],
      resource_refs: [role1],
      origin: 'ai',
    },
    {
      id: 'rec-kb1-unit-only',
      finding: 'Hallazgo por unidad exclusiva',
      action: 'Completar metadatos',
      reason: 'Trazabilidad',
      priority: 'medium',
      measurement_refs: ['RES-01-M01'],
      unit_refs: [kb1TagUnit.unit_id],
      resource_refs: [],
      origin: 'ai',
    },
    {
      id: 'rec-kb2',
      finding: 'Otro recurso',
      action: 'Acción para KB2',
      reason: 'No aplica a KB1',
      priority: 'low',
      measurement_refs: ['RES-01-M01'],
      unit_refs: [],
      resource_refs: [kb2.resource_id],
      origin: 'ai',
    },
  ];

  const filtered = filterRecommendationsByResource(v2Report, recs, kb1.resource_id);
  assert.deepEqual(
    filtered.map(r => r.id),
    ['rec-kb1', 'rec-role1', 'rec-kb1-unit-only'],
  );
});

test('filterDiagnosticCatalog preserves pillar tabs and search while showing only resource measurements', () => {
  const bucket = v2Report.resources.find(r => r.type === 's3_bucket')!;
  const scoped = filterReportByResource(v2Report, bucket.resource_id);

  const allScoped = filterDiagnosticCatalog(scoped, 'all', '', true);
  assert.equal(allScoped.length, scoped.measurements.length);

  // Quality pillar (index 2) has no measurements for an s3_bucket
  const qualityScoped = filterDiagnosticCatalog(scoped, 2, '', true);
  assert.equal(qualityScoped.length, 0);

  // Search works within resource-scoped measurements
  const searchScoped = filterDiagnosticCatalog(scoped, 'all', 'cifrado', true);
  assert.ok(searchScoped.every(([id]) => scoped.measurements.some(m => m.measurement_id === id)));
});

test('navigation preserves resource filter into metric detail and restores map selection on return', () => {
  const resourceId = 'r-8dfd63469a6f3d12b714ec77';

  const opened = openResourceDiagnosticState(resourceId);
  assert.equal(opened.page, 'Diagnóstico');
  assert.equal(opened.diagnosticResourceId, resourceId);
  assert.equal(opened.explorerSelectedId, resourceId);
  assert.equal(opened.pillar, 'all');
  assert.equal(opened.explorerExpanded, false);

  // Opening a measurement detail preserves the resource filter
  const inDetail = openMetricDetailState(opened, 0, 'RES-01-M01');
  assert.equal(inDetail.diagnosticResourceId, resourceId);
  assert.equal(inDetail.focusedMetric, 'RES-01-M01');
  assert.equal(inDetail.pillar, 0);

  // Returning from detail to list preserves the resource filter
  const backToList = closeMetricDetailState(inDetail);
  assert.equal(backToList.diagnosticResourceId, resourceId);
  assert.equal(backToList.focusedMetric, '');

  // Returning to the map restores the previous selection and clears the diagnosis filter
  const backToMap = returnToMapState(inDetail);
  assert.equal(backToMap.page, 'Explorador');
  assert.equal(backToMap.tab, 'graph');
  assert.equal(backToMap.explorerSelectedId, resourceId);
  assert.equal(backToMap.diagnosticResourceId, '');
  assert.equal(backToMap.focusedMetric, '');

  // Clearing the resource filter keeps the user in Diagnóstico
  const cleared = clearResourceDiagnosticState(backToList);
  assert.equal(cleared.page, 'Diagnóstico');
  assert.equal(cleared.diagnosticResourceId, '');
});

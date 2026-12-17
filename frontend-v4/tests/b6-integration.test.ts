import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import {isMultiformatReport, scopeReport, validateReport} from '../src/model.ts';
import {metricView} from '../src/metrics.ts';
import {remainingSummary, remainingTable} from '../src/RemainingMetricViews.ts';
import {
  ApiError,
  agentReviewLabels,
  dataLens,
  discoveryProvenanceLabels,
  importE6,
  recommendationErrorMessage,
} from '../src/services.ts';

const observedAt = '2026-12-04T12:00:00.000Z';

function historicalReport(version: ['1.0', '2026-11-28'] | ['1.1', '2026-12-03']) {
  const [schema_version, catalog_version] = version;
  return {
    schema_version,
    catalog_version,
    scan_id: `scan-hist-${catalog_version}`,
    started_at: observedAt,
    finished_at: observedAt,
    scan_status: 'partial',
    scope: {
      account_ref: '111122223333',
      regions: ['us-east-1'],
      selected_cases: ['kb-1'],
      selection: ['VIS-02-M01', 'VIS-02-M02', 'SEG-01-06'],
    },
    resources: [
      {resource_id: 'kb-1', type: 'knowledge_base', service: 'bedrock-agent', name: 'kb-demo', arn: null, region: 'us-east-1', account_ref: '111122223333', attributes: {}, evidence_refs: ['ev-0']},
      {resource_id: 'src-1', type: 'data_source', service: 'bedrock-agent', name: 'src-demo', arn: null, region: 'us-east-1', account_ref: '111122223333', attributes: {}, evidence_refs: ['ev-0']},
      {resource_id: 'bkt-1', type: 's3_bucket', service: 's3', name: 'bkt-demo', arn: null, region: 'us-east-1', account_ref: '111122223333', attributes: {}, evidence_refs: ['ev-0']},
    ],
    relationships: [
      {relationship_id: 'rel-1', from_resource_id: 'kb-1', to_resource_id: 'src-1', relation_type: 'has_data_source', provenance: 'configuration', certainty: 'verified', reason: null, evidence_refs: ['ev-0']},
      {relationship_id: 'rel-2', from_resource_id: 'src-1', to_resource_id: 'bkt-1', relation_type: 'reads_from_bucket', provenance: 'configuration', certainty: 'verified', reason: null, evidence_refs: ['ev-0']},
    ],
    measurements: [
      {
        measurement_id: 'VIS-02-M01',
        pillar: 'visibility',
        title: 'Metadatos adicionales',
        status: 'MEASURED',
        summary: {},
        reason_codes: [],
        evidence_refs: ['ev-0'],
        limitations: [],
        units: [
          {
            unit_id: 'vis-desc',
            scope_refs: ['kb-1'],
            status: 'MEASURED',
            facts: {resource_ref: 'kb-1', field_support: ['description'], additional_present_count: 1},
            indicators: [],
            reason_codes: [],
            evidence_refs: ['ev-0'],
            limitations: [],
          },
          {
            unit_id: 'vis-sample',
            scope_refs: ['src-1'],
            status: 'MEASURED',
            facts: {source_ref: 'src-1', document_metadata: true, sample_size: 2, queried_count: 2, documents_with_custom_metadata: 1},
            indicators: [],
            reason_codes: [],
            evidence_refs: ['ev-0'],
            limitations: [],
          },
        ],
      },
      {
        measurement_id: 'VIS-02-M02',
        pillar: 'visibility',
        title: 'Cobertura de archivos de metadatos RAG',
        status: 'MEASURED',
        summary: {},
        reason_codes: [],
        evidence_refs: ['ev-0'],
        limitations: [],
        units: [
          {
            unit_id: 'sidecar-1',
            scope_refs: ['src-1'],
            status: 'MEASURED',
            facts: catalog_version === '2026-11-28'
              ? {source_ref: 'src-1', eligible_pdf_count: 4, matched_pdf_count: 3, unmatched_pdf_count: 1, listing_complete: true, filter_resolution: 'resolved'}
              : {source_ref: 'src-1', eligible_document_count: 5, matched_document_count: 4, unmatched_document_count: 1, eligibility_complete: true, listing_complete: true},
            indicators: [{
              key: 'sidecar_coverage_pct',
              status: 'MEASURED',
              unit: 'percent',
              value: catalog_version === '2026-11-28' ? 75 : 80,
              numerator: catalog_version === '2026-11-28' ? 3 : 4,
              denominator: catalog_version === '2026-11-28' ? 4 : 5,
              coverage: null,
              observed_at: observedAt,
              reason_codes: [],
              evidence_refs: ['ev-0'],
            }],
            reason_codes: [],
            evidence_refs: ['ev-0'],
            limitations: [],
          },
        ],
      },
      {
        measurement_id: 'SEG-01-06',
        pillar: 'security',
        title: 'Cifrado en reposo y control criptográfico',
        status: 'MEASURED',
        summary: {},
        reason_codes: [],
        evidence_refs: ['ev-0'],
        limitations: [],
        units: [
          {
            unit_id: 'enc-storage',
            scope_refs: ['bkt-1'],
            status: 'MEASURED',
            facts: {resource_ref: 'bkt-1', encryption_scope: 'storage', key_management: 'customer_managed', algorithm: 'aws:kms'},
            indicators: [],
            reason_codes: [],
            evidence_refs: ['ev-0'],
            limitations: [],
          },
          {
            unit_id: 'enc-sample',
            scope_refs: ['src-1'],
            status: 'MEASURED',
            facts: {source_ref: 'src-1', encryption_scope: 'pdf_sample', object_sample: {sample_size: 2, queried_count: 2, algorithms_counts: {AES256: 2}}},
            indicators: [],
            reason_codes: [],
            evidence_refs: ['ev-0'],
            limitations: [],
          },
        ],
      },
    ],
    enrichments: [
      {enrichment_id: 'OBS-SECURITY-HUB-FINDINGS', status: 'NOT_MEASURED', availability: 'unavailable', scope_refs: ['kb-1'], facts: {}, reason_codes: ['ACCESS_DENIED'], evidence_refs: ['ev-0'], limitations: []},
      {enrichment_id: 'OBS-KB-RETRIEVE-IDENTITIES', status: 'MEASURED', availability: 'available', scope_refs: ['kb-1'], facts: {count: 1}, reason_codes: [], evidence_refs: ['ev-0'], limitations: []},
    ],
    evidence: [{evidence_id: 'ev-0', service: 's3', operation: 'list_objects_v2', outcome: 'success', scope_refs: ['kb-1', 'src-1', 'bkt-1']}],
    summary: {},
    limitations: [],
  };
}

test('T13: conserva compatibilidad con diagnósticos históricos v1.0 y v1.1 con muestras y enriquecimientos antiguos', () => {
  for (const version of [['1.0', '2026-11-28'], ['1.1', '2026-12-03']] as const) {
    const raw = historicalReport(version);
    const imported = importE6(JSON.stringify(raw));
    const report = imported.report;
    assert.equal(report.enrichments.length, 2);
    assert.deepEqual(report.enrichments.map(e => e.enrichment_id), ['OBS-SECURITY-HUB-FINDINGS', 'OBS-KB-RETRIEVE-IDENTITIES']);

    const visDesc = metricView(report.measurements[0], report);
    assert.equal(visDesc.rows.length, 2);
    assert.equal(visDesc.rows[1].cells[1], 'Muestra de objetos');

    const sidecars = metricView(report.measurements[1], report);
    assert.equal(sidecars.stats[0].label, version[1] === '2026-11-28' ? 'PDF elegibles' : 'Documentos elegibles');

    const cryptoSummary = remainingSummary(report.measurements[2], report);
    assert.equal(cryptoSummary.denominator, 1);
    const cryptoTable = remainingTable(report.measurements[2], report);
    assert.equal(cryptoTable.rows.length, 2);
    assert.deepEqual(cryptoTable.rows[1].categories, ['Fuera de distribución']);

    const scoped = scopeReport(report, 'kb-1');
    assert.equal(scoped.enrichments.length, 2);
  }
});

test('T13: acepta catálogo vigente 1.1 / 2026-12-04 sin muestras ni enriquecimientos retirados', () => {
  const base = historicalReport(['1.1', '2026-12-03']);
  const current = {
    ...base,
    catalog_version: '2026-12-04',
    scan_id: 'scan-2026-12-04',
    enrichments: [],
    measurements: base.measurements.map(m => ({
      ...m,
      units: m.units.filter(u => !Object.hasOwn(u.facts, 'document_metadata') && u.facts.encryption_scope !== 'pdf_sample'),
    })),
  };
  const validated = validateReport(current);
  assert.equal(validated.catalog_version, '2026-12-04');
  assert.equal(isMultiformatReport(validated), true);
  assert.equal(metricView(validated.measurements[1], validated).stats[0].label, 'Documentos elegibles');
});

test('T14: flujo conectado dataLens con contratos de descubrimiento, revisión, topología, ejecución y recomendaciones', async () => {
  const calls: {method: string; url: string; body?: unknown}[] = [];
  const base = historicalReport(['1.1', '2026-12-03']);
  const report = {
    ...base,
    catalog_version: '2026-12-04',
    scan_id: 'scan-connected-1',
    scope: {...base.scope, selection: ['VIS-02-M02']},
    enrichments: [],
    measurements: [base.measurements[1]],
  };

  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? 'GET';
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined;
    calls.push({method, url, body});

    const json = (payload: unknown, status = 200) =>
      new Response(JSON.stringify(payload), {status, headers: {'content-type': 'application/json'}});

    if (url === '/api/v1/connections' && method === 'POST') {
      return json({id: 'conn-1', account_id: '111122223333', name: 'qa', region: 'us-east-1', identity_arn: 'arn:aws:iam::111122223333:role/DataLensReadOnlyRole', verified_at: observedAt, state: 'verified'}, 201);
    }
    if (url === '/api/v1/connections/conn-1/discoveries' && method === 'POST') {
      return json({
        id: 'disc-1',
        revision: 1,
        status: 'complete',
        region: 'us-east-1',
        knowledge_bases: [{id: 'kb-1', name: 'KB Uno'}, {id: 'kb-2', name: 'KB Independiente'}],
        agents: [
          {id: 'ag-1', family: 'Classic', agent_id: 'A1', agent_name: 'Agente Nativo', alias_name: 'prod', version: '1', review_status: 'PENDING_REVIEW'},
          {id: 'ag-2', family: 'Runtime', agent_id: 'R1', agent_name: 'Runtime IAM', endpoint: 'DEFAULT', version: '2', review_status: 'PENDING_REVIEW'},
          {id: 'ag-3', family: 'Harness', agent_id: 'H1', agent_name: 'Harness Sin Resolver', endpoint: 'DEFAULT', version: '1', review_status: 'UNRESOLVED'},
        ],
        links: [
          {id: 'lnk-1', agent_scope_id: 'ag-1', knowledge_base_id: 'kb-1', discovery_status: 'VERIFIED_CONFIG', user_confirmation: {status: 'PENDING'}, eligibility_for_scan: false, evidence_indices: [0]},
          {id: 'lnk-2', agent_scope_id: 'ag-2', knowledge_base_id: 'kb-1', discovery_status: 'SUGGESTED', user_confirmation: {status: 'PENDING'}, eligibility_for_scan: false, evidence_indices: [0]},
        ],
        independent_knowledge_base_ids: ['kb-2'],
        review_events: [],
        coverage: {inventory: {knowledge_bases: {status: 'complete'}}},
        limitations: [],
        evidence: [{service: 'bedrock-agent', operation: 'list_agent_knowledge_bases', ok: true}],
      }, 201);
    }
    if (url === '/api/v1/connections/conn-1/discoveries/disc-1/review' && method === 'POST') {
      return json({
        id: 'disc-1',
        revision: 2,
        status: 'complete',
        region: 'us-east-1',
        knowledge_bases: [{id: 'kb-1', name: 'KB Uno'}, {id: 'kb-2', name: 'KB Independiente'}],
        agents: [
          {id: 'ag-1', family: 'Classic', agent_id: 'A1', agent_name: 'Agente Nativo', alias_name: 'prod', version: '1', review_status: 'HAS_CONFIRMED_LINK'},
          {id: 'ag-2', family: 'Runtime', agent_id: 'R1', agent_name: 'Runtime IAM', endpoint: 'DEFAULT', version: '2', review_status: 'PENDING_REVIEW'},
          {id: 'ag-3', family: 'Harness', agent_id: 'H1', agent_name: 'Harness Manual', endpoint: 'DEFAULT', version: '1', review_status: 'HAS_CONFIRMED_LINK'},
        ],
        links: [
          {id: 'lnk-1', agent_scope_id: 'ag-1', knowledge_base_id: 'kb-1', discovery_status: 'VERIFIED_CONFIG', user_confirmation: {status: 'CONFIRMED', reason: 'Confirmado'}, eligibility_for_scan: true},
          {id: 'lnk-3', agent_scope_id: 'ag-3', knowledge_base_id: 'kb-2', discovery_status: 'MANUAL', user_confirmation: {status: 'CONFIRMED', reason: 'Manual'}, eligibility_for_scan: true},
        ],
        independent_knowledge_base_ids: [],
        review_events: [],
        coverage: {inventory: {knowledge_bases: {status: 'complete'}}},
        limitations: [],
      });
    }
    if (url === '/api/v1/connections/conn-1/discoveries/disc-1/topologies' && method === 'POST') {
      return json({
        id: 'top-1',
        status: 'complete',
        knowledge_base_ids: ['kb-2'],
        link_ids: ['lnk-1'],
        limitations: [],
        items: [
          {knowledge_base_id: 'kb-1', name: 'KB Uno', resolution_status: 'complete'},
          {knowledge_base_id: 'kb-2', name: 'KB Independiente', resolution_status: 'complete'},
        ],
      }, 201);
    }
    if (url === '/api/v1/connections/conn-1/runs' && method === 'POST') {
      return json({id: 'run-1', state: 'queued', stage: 'queued'}, 202);
    }
    if (url === '/api/v1/connections/conn-1/runs/run-1' && method === 'GET') {
      return json({id: 'run-1', state: 'completed', stage: 'completed', scan_id: 'scan-connected-1'});
    }
    if (url === '/api/v1/accounts/111122223333/scans/scan-connected-1' && method === 'GET') {
      return json({name: 'Evaluación conectada', report, review_events: [], recommendations: []});
    }
    if (url === '/api/v1/accounts/111122223333/scans/scan-connected-1/recommendations' && method === 'GET') {
      return json({enabled: false, status: 'not_generated', model_id: null, generated_at: null, usage: null, items: []});
    }
    if (url === '/api/v1/accounts/111122223333/scans/scan-connected-1/recommendation-runs' && method === 'POST') {
      return json({error: {code: 'InferenceAccountConflict', message: 'La cuenta AWS de inferencia debe ser distinta de la cuenta evaluada.'}}, 409);
    }
    throw new Error(`Unexpected request: ${method} ${url}`);
  }) as typeof fetch;

  try {
    const connection = await dataLens.verifyConnection({profile: 'qa', region: 'us-east-1'});
    const discovery = await dataLens.discover(connection.id);
    assert.equal(discovery.links[0].discovery_status, 'VERIFIED_CONFIG');
    assert.equal(discovery.links[1].discovery_status, 'SUGGESTED');
    assert.deepEqual(discovery.independent_knowledge_base_ids, ['kb-2']);

    const reviewed = await dataLens.review(connection.id, discovery.id, discovery.revision, [
      {action: 'confirm', reason: 'Confirmado', link_id: 'lnk-1'},
      {action: 'manual', reason: 'Manual', agent_scope_id: 'ag-3', knowledge_base_id: 'kb-2'},
    ]);
    assert.equal(reviewed.revision, 2);

    const topology = await dataLens.resolve(connection.id, reviewed.id, {
      revision: reviewed.revision,
      knowledge_base_ids: ['kb-2'],
      link_ids: ['lnk-1'],
    });
    const run = await dataLens.startRun(connection.id, {topology_id: topology.id, name: 'Evaluación conectada', opt_in: true});
    const finished = await dataLens.getRun(connection.id, run.id);
    assert.equal(finished.scan_id, 'scan-connected-1');

    const loaded = await dataLens.getScan(connection.account_id, finished.scan_id!);
    assert.equal(loaded.report.catalog_version, '2026-12-04');
    assert.equal(loaded.aiStatus, 'disabled');

    const recState = await dataLens.getRecommendations(connection.account_id, finished.scan_id!);
    assert.equal(recState.enabled, false);
    await assert.rejects(
      () => dataLens.generateRecommendations(connection.account_id, finished.scan_id!, {
        confirm: true, guidance_enabled: false, inference_connection_id: connection.id, model_id: 'fixture-model',
        execution_settings: {mode:'default'},
      }),
      (err: unknown) => err instanceof ApiError && err.code === 'InferenceAccountConflict',
    );
    assert.equal(calls.find(c => c.url.endsWith('/runs'))?.body && (calls.find(c => c.url.endsWith('/runs'))!.body as {opt_in: boolean}).opt_in, true);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('etiquetas de procedencia, errores controlados de inferencia y límites opt_in en el asistente conectado', () => {
  assert.equal(discoveryProvenanceLabels.VERIFIED_CONFIG, 'Asociación nativa observada');
  assert.equal(discoveryProvenanceLabels.SUGGESTED, 'Sugerido por IAM');
  assert.equal(discoveryProvenanceLabels.MANUAL, 'Vínculo manual');
  assert.equal(agentReviewLabels.UNRESOLVED, 'Sin resolver');
  assert.equal(agentReviewLabels.NO_ENABLED_NATIVE_ASSOCIATION_OBSERVED, 'Sin asociación nativa habilitada observada');

  assert.match(recommendationErrorMessage(new ApiError('RecommendationsDisabled', '')), /deshabilitada/i);
  assert.match(recommendationErrorMessage(new ApiError('InferenceIdentityUnavailable', '')), /identidad AWS/i);
  assert.match(recommendationErrorMessage(new ApiError('InferenceAccountConflict', '')), /distinta de la cuenta evaluada/i);

  const wizardSource = readFileSync(new URL('../src/ConnectedWizard.tsx', import.meta.url), 'utf8');
  assert.doesNotMatch(wizardSource, /hallazgos de Security Hub|inventario IAM de la cuenta|Incluye metadatos de objetos S3/i);
  assert.match(wizardSource, /KB directa sin agente \(C07\)/);
  assert.doesNotMatch(wizardSource, /muestreos? de objetos S3|acceso a contenido documental/i);
  assert.match(wizardSource, /opt_in:true/);
});

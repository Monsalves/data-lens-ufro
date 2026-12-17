import test from 'node:test';
import assert from 'node:assert/strict';
import {scans} from '../src/fixtures.ts';
import {buildSovereigntySummary, regionalRelationships} from '../src/sovereigntyModel.ts';
import {type Report} from '../src/model.ts';

test('buildSovereigntySummary computes regions, countries and unknown resources from CUM-02', () => {
  const mixed = scans.find(s => s.report.scan_id === 'demo-location-mixed')!;
  const allIds = new Set(mixed.report.resources.map(r => r.resource_id));
  const summary = buildSovereigntySummary(mixed.report, allIds);

  assert.ok(summary.regions.length >= 2, `Expected multiple regions, got ${summary.regions.length}`);
  assert.ok(summary.countries.length >= 1);
  assert.ok(summary.regions.every(r => r.resourceCount > 0 && r.typeBreakdown.length > 0));
});

test('buildSovereigntySummary aggregates cross-region flows and tracks unknown resources', () => {
  const base = scans[0].report;
  const synthetic: Report = {
    ...base,
    resources: [
      {resource_id: 'kb-1', type: 'knowledge_base', name: 'KB', region: 'us-east-1'},
      {resource_id: 'b-1', type: 's3_bucket', name: 'Bucket US', region: 'us-east-1'},
      {resource_id: 'b-2', type: 's3_bucket', name: 'Replica EU', region: 'eu-west-1'},
      {resource_id: 'orphan-1', type: 'log_group', name: 'Sin región', region: null},
    ],
    relationships: [
      {relationship_id: 'r1', from_resource_id: 'kb-1', to_resource_id: 'b-1', relation_type: 'reads_from_bucket', certainty: 'verified'},
    ],
    measurements: [
      {
        measurement_id: 'CUM-02',
        pillar: 'compliance',
        title: 'Residencia y localización',
        status: 'MEASURED',
        summary: {},
        units: [
          {
            unit_id: 'u1',
            scope_refs: ['kb-1', 'b-1', 'b-2'],
            status: 'MEASURED',
            facts: {
              locations: [
                {resource_ref: 'kb-1', role: 'kb', region: 'us-east-1', country: 'US', certainty: 'verified'},
                {resource_ref: 'b-1', role: 'source', region: 'us-east-1', country: 'US', certainty: 'verified'},
                {resource_ref: 'b-2', role: 'replica', region: 'eu-west-1', country: 'IE', certainty: 'configured'},
              ],
              geo_edges: [
                {from_ref: 'b-1', to_ref: 'b-2', relation_type: 'replicates_to', certainty: 'configured'},
              ],
            },
          },
        ],
      },
    ],
  };

  const allIds = new Set(synthetic.resources.map(r => r.resource_id));
  const summary = buildSovereigntySummary(synthetic, allIds);

  assert.equal(summary.regions.length, 2);
  assert.equal(summary.flowCounts.total, 1);
  assert.equal(summary.flowCounts.configured, 1);
  assert.equal(summary.arcs[0].from, 'us-east-1');
  assert.equal(summary.arcs[0].to, 'eu-west-1');
  assert.deepEqual(summary.regionById['us-east-1'].outgoingRegions, ['eu-west-1']);
  assert.deepEqual(summary.regionById['eu-west-1'].incomingRegions, ['us-east-1']);
  assert.deepEqual(summary.unknownResources.map(r => r.resource_id), ['orphan-1']);

  const usEdges = regionalRelationships(new Set(['kb-1', 'b-1']), synthetic.relationships);
  assert.equal(usEdges.length, 1);
});

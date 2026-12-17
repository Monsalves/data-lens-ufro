import test from 'node:test';
import assert from 'node:assert/strict';
import {scans} from '../src/fixtures.ts';
import {type Relation, type Resource} from '../src/model.ts';
import {
  computeAssetMapLayout,
  computeEdgeCurve,
  computeRelatedChain,
  fitGraphToViewport,
  resourceBand,
} from '../src/assetMapLayout.ts';

test('band classification separates agents, KBs, sources, vectors and operations', () => {
  assert.equal(resourceBand('agent'), 'agents');
  assert.equal(resourceBand('runtime'), 'agents');
  assert.equal(resourceBand('gateway'), 'agents');
  assert.equal(resourceBand('knowledge_base'), 'knowledge');
  assert.equal(resourceBand('data_source'), 'sources');
  assert.equal(resourceBand('s3_bucket'), 'sources');
  assert.equal(resourceBand('vector_bucket'), 'vectors');
  assert.equal(resourceBand('vector_index'), 'vectors');
  assert.equal(resourceBand('aoss_collection'), 'vectors');
  assert.equal(resourceBand('kms_key'), 'operations');
  assert.equal(resourceBand('log_group'), 'operations');
});

test('small scenario lays out every visible resource without clustering or overlaps', () => {
  const report = scans[0].report;
  const resources = report.resources.filter(r => r.type !== 'iam_role');
  const ids = new Set(resources.map(r => r.resource_id));
  const edges = report.relationships.filter(e => e.to_resource_id && ids.has(e.from_resource_id) && ids.has(e.to_resource_id));

  const layout = computeAssetMapLayout(resources, edges);
  assert.equal(layout.clusterIds.length, 0);
  assert.equal(layout.items.length, resources.length);
  assert.deepEqual(
    layout.bands.map(b => b.id),
    ['knowledge', 'sources', 'vectors'],
  );

  // Verify no pair of cards overlaps
  for (let i = 0; i < layout.items.length; i++) {
    for (let j = i + 1; j < layout.items.length; j++) {
      const a = layout.items[i];
      const b = layout.items[j];
      const overlap =
        a.x < b.x + b.width &&
        a.x + a.width > b.x &&
        a.y < b.y + b.height &&
        a.y + a.height > b.y;
      assert.equal(overlap, false, `Overlap detected between ${a.id} and ${b.id}`);
    }
  }
});

test('demo-scale scenario groups homogeneous leaf buckets and expands them into a multi-column grid', () => {
  const scale = scans.find(s => s.report.scan_id === 'demo-scale-01')!;
  const resources = scale.report.resources.filter(r => r.type !== 'iam_role');
  const ids = new Set(resources.map(r => r.resource_id));
  const edges = scale.report.relationships.filter(e => e.to_resource_id && ids.has(e.from_resource_id) && ids.has(e.to_resource_id));

  const collapsed = computeAssetMapLayout(resources, edges, {groupLargeSets: true});
  assert.equal(collapsed.clusterIds.length, 1);
  const cluster = collapsed.items.find(it => it.kind === 'cluster');
  assert.ok(cluster && cluster.kind === 'cluster');
  assert.equal(cluster.resources.length, 44);
  // s3-1 has KMS + Backup links so it must remain an individual card
  assert.ok(collapsed.itemById['s3-1'] && collapsed.itemById['s3-1'].kind === 'resource');

  // Selecting a resource inside the cluster automatically expands it
  const expanded = computeAssetMapLayout(resources, edges, {groupLargeSets: true, selectedId: 'asset-12'});
  assert.equal(expanded.items.some(it => it.kind === 'cluster'), false);
  assert.equal(expanded.items.length, resources.length);
  // Expanded height stays compact thanks to multi-column grid (well below 44 * 96 = 4224)
  assert.ok(expanded.bounds.height < 1800, `Expected compact multi-column height, got ${expanded.bounds.height}`);
});

test('high-scale stress scenario (25 agents, 6 shared KBs, 60 buckets, mixed vectors) stays clean and non-overlapping', () => {
  const resources: Resource[] = [];
  const edges: Relation[] = [];
  let relId = 1;
  const link = (from: string, to: string, type: string) =>
    edges.push({relationship_id: `r-${relId++}`, from_resource_id: from, to_resource_id: to, relation_type: type, certainty: 'verified'});

  for (let i = 1; i <= 25; i++) {
    resources.push({resource_id: `ag-${i}`, type: 'agent', name: `Agente ${i}`, region: 'us-east-1'});
  }
  for (let i = 1; i <= 6; i++) {
    resources.push({resource_id: `kb-${i}`, type: 'knowledge_base', name: `KB ${i}`, region: 'us-east-1'});
    resources.push({resource_id: `ds-${i}`, type: 'data_source', name: `Origen ${i}`, region: 'us-east-1'});
    link(`kb-${i}`, `ds-${i}`, 'has_data_source');
  }
  // 15 agents share kb-1 only (should cluster), 10 agents connect to multiple KBs
  for (let i = 1; i <= 15; i++) link(`ag-${i}`, 'kb-1', 'uses_kb');
  for (let i = 16; i <= 25; i++) {
    link(`ag-${i}`, `kb-${(i % 6) + 1}`, 'uses_kb');
    link(`ag-${i}`, `kb-${((i + 1) % 6) + 1}`, 'uses_kb');
  }
  for (let i = 1; i <= 60; i++) {
    resources.push({resource_id: `b-${i}`, type: 's3_bucket', name: `Bucket ${i}`, region: 'us-east-1'});
    link(`ds-${((i - 1) % 6) + 1}`, `b-${i}`, 'reads_from_bucket');
  }
  resources.push({resource_id: 'vec-1', type: 'vector_bucket', name: 'S3 Vectors', region: 'us-east-1'});
  resources.push({resource_id: 'aoss-1', type: 'aoss_collection', name: 'OpenSearch', region: 'us-east-1'});
  link('kb-1', 'vec-1', 'uses_vector_storage');
  link('kb-2', 'aoss-1', 'uses_vector_storage');

  const layout = computeAssetMapLayout(resources, edges, {groupLargeSets: true});
  assert.ok(layout.clusterIds.length >= 2);
  assert.equal(layout.bands.length, 4);

  for (let i = 0; i < layout.items.length; i++) {
    for (let j = i + 1; j < layout.items.length; j++) {
      const a = layout.items[i];
      const b = layout.items[j];
      const overlap =
        a.x < b.x + b.width &&
        a.x + a.width > b.x &&
        a.y < b.y + b.height &&
        a.y + a.height > b.y;
      assert.equal(overlap, false);
    }
  }

  const fit = fitGraphToViewport(layout.bounds, {w: 1280, h: 720}, {top: 74, right: 24, bottom: 84, left: 28});
  assert.ok(fit.zoom >= 0.22 && fit.zoom <= 1.12);
  assert.ok(Number.isFinite(fit.pan.x) && Number.isFinite(fit.pan.y));
});

test('computeRelatedChain traces full upstream and downstream lineage', () => {
  const scale = scans.find(s => s.report.scan_id === 'demo-scale-01')!;
  const resources = scale.report.resources.filter(r => r.type !== 'iam_role');
  const ids = new Set(resources.map(r => r.resource_id));
  const edges = scale.report.relationships.filter(e => e.to_resource_id && ids.has(e.from_resource_id) && ids.has(e.to_resource_id));

  // Selecting s3-1 should trace upstream to source-1, kb-1, agent-1, agent-2 and downstream to key-1, vault-1
  const chain = computeRelatedChain('s3-1', edges);
  assert.ok(chain.chainNodes.has('s3-1'));
  assert.ok(chain.chainNodes.has('source-1'));
  assert.ok(chain.chainNodes.has('kb-1'));
  assert.ok(chain.chainNodes.has('agent-1'));
  assert.ok(chain.chainNodes.has('agent-2'));
  assert.ok(chain.chainNodes.has('key-1'));
  assert.ok(chain.chainNodes.has('vault-1'));
  // Unrelated branch kb-2 / source-2 / s3-2 should NOT be in s3-1's chain
  assert.equal(chain.chainNodes.has('kb-2'), false);
  assert.equal(chain.chainNodes.has('s3-2'), false);

  const curve = computeEdgeCurve({x: 0, y: 0, width: 220, height: 76}, {x: 320, y: 100, width: 220, height: 76}, 1);
  assert.ok(curve.d.startsWith('M '));
  assert.ok(Number.isFinite(curve.midX) && Number.isFinite(curve.midY));
});

test('applyLayoutOffsets moves blocks freely and adapts band and viewport bounds', async () => {
  const {applyLayoutOffsets} = await import('../src/assetMapLayout.ts');
  const report = scans[0].report;
  const resources = report.resources.filter(r => r.type !== 'iam_role');
  const ids = new Set(resources.map(r => r.resource_id));
  const edges = report.relationships.filter(e => e.to_resource_id && ids.has(e.from_resource_id) && ids.has(e.to_resource_id));

  const base = computeAssetMapLayout(resources, edges);
  const moved = applyLayoutOffsets(base, {'kb-1': {dx: -120, dy: 80}});
  assert.equal(moved.itemById['kb-1'].x, base.itemById['kb-1'].x - 120);
  assert.equal(moved.itemById['kb-1'].y, base.itemById['kb-1'].y + 80);
  assert.ok(moved.bounds.minX < 0);

  const fit = fitGraphToViewport(moved.bounds, {w: 1280, h: 720}, {top: 74, right: 24, bottom: 84, left: 28});
  assert.ok(Number.isFinite(fit.pan.x) && Number.isFinite(fit.pan.y));
});


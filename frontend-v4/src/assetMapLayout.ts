import {TYPES, type Relation, type Resource} from './model.ts';

export const NODE_WIDTH = 220;
export const NODE_HEIGHT = 76;
export const CLUSTER_THRESHOLD = 6;

export type BandId = 'agents' | 'knowledge' | 'sources' | 'vectors' | 'operations';

export interface BandMeta {
  id: BandId;
  title: string;
  shortTitle: string;
  accent: string;
  tint: string;
  border: string;
  order: number;
}

export const BAND_META: Record<BandId, BandMeta> = {
  agents: {
    id: 'agents',
    title: 'Agentes y acceso',
    shortTitle: 'Agentes',
    accent: '#6e49b8',
    tint: '#f6f3fc',
    border: '#dcd2f2',
    order: 0,
  },
  knowledge: {
    id: 'knowledge',
    title: 'Bases de conocimiento',
    shortTitle: 'Knowledge Bases',
    accent: '#1d5bbf',
    tint: '#f1f6fd',
    border: '#cadbf4',
    order: 1,
  },
  sources: {
    id: 'sources',
    title: 'Orígenes y datos',
    shortTitle: 'Orígenes y S3',
    accent: '#2c7a4b',
    tint: '#f1f9f4',
    border: '#c7e3d1',
    order: 2,
  },
  vectors: {
    id: 'vectors',
    title: 'Almacenamiento vectorial',
    shortTitle: 'Vectores',
    accent: '#0d8280',
    tint: '#eff9f9',
    border: '#c1e4e3',
    order: 3,
  },
  operations: {
    id: 'operations',
    title: 'Seguridad y operación',
    shortTitle: 'Operación',
    accent: '#4d6785',
    tint: '#f3f6fa',
    border: '#cfdbe8',
    order: 4,
  },
};

export function resourceBand(type: string): BandId {
  if (['agent', 'runtime', 'agent_alias', 'agent_endpoint', 'gateway', 'gateway_target', 'harness', 'inference_profile'].includes(type)) {
    return 'agents';
  }
  if (type === 'knowledge_base') return 'knowledge';
  if (['data_source', 's3_bucket'].includes(type)) return 'sources';
  if (['vector_bucket', 'vector_index', 'aoss_collection', 'aoss_index'].includes(type)) return 'vectors';
  return 'operations';
}

export function resourceSubColumn(type: string): number {
  if (['agent_alias', 'agent_endpoint', 'gateway', 'gateway_target', 'harness', 'inference_profile'].includes(type)) return 1;
  if (type === 's3_bucket') return 1;
  if (['vector_index', 'aoss_index'].includes(type)) return 1;
  return 0;
}

export interface LayoutNodeItem {
  kind: 'resource';
  id: string;
  resource: Resource;
  band: BandId;
  subCol: number;
  x: number;
  y: number;
  width: number;
  height: number;
  inDegree: number;
  outDegree: number;
}

export interface LayoutClusterItem {
  kind: 'cluster';
  id: string;
  type: string;
  band: BandId;
  subCol: number;
  resources: Resource[];
  x: number;
  y: number;
  width: number;
  height: number;
  label: string;
  subtitle: string;
  parentIds: string[];
  childIds: string[];
}

export type LayoutItem = LayoutNodeItem | LayoutClusterItem;

export interface LayoutEdge {
  id: string;
  fromId: string;
  toId: string;
  relationType: string;
  certainty: string;
  provenance?: string;
  reason?: string | null;
  sourceEdges: Relation[];
  fromBandOrder: number;
  toBandOrder: number;
  isClusterEdge: boolean;
}

export interface LayoutBandBox {
  id: BandId;
  meta: BandMeta;
  x: number;
  y: number;
  width: number;
  height: number;
  resourceCount: number;
}

export interface AssetMapLayout {
  items: LayoutItem[];
  itemById: Record<string, LayoutItem>;
  resourceToItemId: Record<string, string>;
  edges: LayoutEdge[];
  bands: LayoutBandBox[];
  bounds: {minX: number; minY: number; maxX: number; maxY: number; width: number; height: number};
  clusterIds: string[];
}

export interface LayoutOptions {
  groupLargeSets?: boolean;
  expandedClusters?: Set<string>;
  selectedId?: string;
  matchingIds?: Set<string>;
  autoExpandMatching?: boolean;
}

const RELATION_LABELS: Record<string, string> = {
  uses_kb: 'usa KB',
  uses_knowledge_base: 'usa KB',
  has_data_source: 'origen de datos',
  reads_from_bucket: 'lee bucket',
  uses_vector_storage: 'almacén vectorial',
  contains_index: 'contiene índice',
  encrypted_by: 'cifrado con',
  delivers_logs_to: 'entrega logs',
  backup_destination: 'respaldo en',
  uses_role: 'usa rol',
  has_alias: 'alias',
  routes_to: 'enruta a',
  invokes: 'invoca',
  replicates_to: 'replica a',
  monitored_by: 'monitoreado por',
  audited_by: 'auditado por',
};

export function humanRelationLabel(relationType: string): string {
  return RELATION_LABELS[relationType] ?? relationType.replace(/_/g, ' ');
}

export function computeRelatedChain(
  selectedId: string,
  edges: Relation[],
): {directNodes: Set<string>; chainNodes: Set<string>; directEdges: Set<string>; chainEdges: Set<string>} {
  const directNodes = new Set<string>();
  const chainNodes = new Set<string>();
  const directEdges = new Set<string>();
  const chainEdges = new Set<string>();
  if (!selectedId) return {directNodes, chainNodes, directEdges, chainEdges};

  const outgoing = new Map<string, Relation[]>();
  const incoming = new Map<string, Relation[]>();
  for (const edge of edges) {
    if (!edge.to_resource_id) continue;
    const out = outgoing.get(edge.from_resource_id) ?? [];
    out.push(edge);
    outgoing.set(edge.from_resource_id, out);
    const inc = incoming.get(edge.to_resource_id) ?? [];
    inc.push(edge);
    incoming.set(edge.to_resource_id, inc);
  }

  chainNodes.add(selectedId);

  // Direct neighbors
  for (const edge of outgoing.get(selectedId) ?? []) {
    if (edge.to_resource_id) {
      directNodes.add(edge.to_resource_id);
      directEdges.add(edge.relationship_id);
    }
  }
  for (const edge of incoming.get(selectedId) ?? []) {
    directNodes.add(edge.from_resource_id);
    directEdges.add(edge.relationship_id);
  }

  // Downstream BFS
  const downQueue = [selectedId];
  const downVisited = new Set<string>([selectedId]);
  while (downQueue.length) {
    const current = downQueue.shift()!;
    for (const edge of outgoing.get(current) ?? []) {
      if (!edge.to_resource_id) continue;
      chainEdges.add(edge.relationship_id);
      if (!downVisited.has(edge.to_resource_id)) {
        downVisited.add(edge.to_resource_id);
        chainNodes.add(edge.to_resource_id);
        downQueue.push(edge.to_resource_id);
      }
    }
  }

  // Upstream BFS
  const upQueue = [selectedId];
  const upVisited = new Set<string>([selectedId]);
  while (upQueue.length) {
    const current = upQueue.shift()!;
    for (const edge of incoming.get(current) ?? []) {
      chainEdges.add(edge.relationship_id);
      if (!upVisited.has(edge.from_resource_id)) {
        upVisited.add(edge.from_resource_id);
        chainNodes.add(edge.from_resource_id);
        upQueue.push(edge.from_resource_id);
      }
    }
  }

  return {directNodes, chainNodes, directEdges, chainEdges};
}

export function computeAssetMapLayout(
  resources: Resource[],
  relationships: Relation[],
  options: LayoutOptions = {},
): AssetMapLayout {
  const {
    groupLargeSets = true,
    expandedClusters = new Set<string>(),
    selectedId = '',
    matchingIds,
    autoExpandMatching = false,
  } = options;

  const resourceIds = new Set(resources.map(r => r.resource_id));
  const validEdges = relationships.filter(
    e => e.to_resource_id && resourceIds.has(e.from_resource_id) && resourceIds.has(e.to_resource_id),
  );

  // Build adjacency maps
  const incomingMap = new Map<string, Relation[]>();
  const outgoingMap = new Map<string, Relation[]>();
  for (const r of resources) {
    incomingMap.set(r.resource_id, []);
    outgoingMap.set(r.resource_id, []);
  }
  for (const e of validEdges) {
    outgoingMap.get(e.from_resource_id)!.push(e);
    incomingMap.get(e.to_resource_id!)!.push(e);
  }

  // Detect identically-wired homogeneous groups for optional clustering
  const signatureGroups = new Map<string, Resource[]>();
  for (const r of resources) {
    const inc = (incomingMap.get(r.resource_id) ?? []).map(e => `${e.from_resource_id}:${e.relation_type}`).sort();
    const out = (outgoingMap.get(r.resource_id) ?? []).map(e => `${e.to_resource_id}:${e.relation_type}`).sort();
    // Only cluster pure leaves (either no outgoing or no incoming) so structural hubs remain explicit
    const isLeaf = (out.length === 0 && inc.length >= 1) || (inc.length === 0 && out.length >= 1) || (inc.length === 0 && out.length === 0);
    if (!isLeaf) continue;
    const sig = `${r.type}|in:${inc.join(',')}|out:${out.join(',')}`;
    const list = signatureGroups.get(sig) ?? [];
    list.push(r);
    signatureGroups.set(sig, list);
  }

  const clusterIds: string[] = [];
  const clusteredResourceIds = new Set<string>();
  const rawItems: Array<
    | {kind: 'resource'; id: string; resource: Resource; band: BandId; subCol: number; inDegree: number; outDegree: number}
    | {kind: 'cluster'; id: string; type: string; band: BandId; subCol: number; resources: Resource[]; label: string; subtitle: string; parentIds: string[]; childIds: string[]}
  > = [];

  for (const [sig, group] of signatureGroups.entries()) {
    if (group.length <= CLUSTER_THRESHOLD) continue;
    const sorted = [...group].sort((a, b) => (a.name ?? a.resource_id).localeCompare(b.name ?? b.resource_id, 'es', {numeric: true}));
    const clusterId = `cluster:${sorted[0].type}:${sorted[0].resource_id}`;
    clusterIds.push(clusterId);

    const containsSelected = Boolean(selectedId && sorted.some(r => r.resource_id === selectedId));
    const containsNarrowMatch = Boolean(
      autoExpandMatching &&
      matchingIds &&
      matchingIds.size > 0 &&
      matchingIds.size <= 12 &&
      sorted.some(r => matchingIds.has(r.resource_id)),
    );
    const shouldCollapse = groupLargeSets && !expandedClusters.has(clusterId) && !containsSelected && !containsNarrowMatch;

    if (shouldCollapse) {
      for (const r of sorted) clusteredResourceIds.add(r.resource_id);
      const sample = sorted[0];
      const firstName = sample.name?.trim() || sample.resource_id;
      const lastName = sorted[sorted.length - 1].name?.trim() || sorted[sorted.length - 1].resource_id;
      const typeLabel = TYPES[sample.type] ?? sample.type;
      const parentIds = [...new Set((incomingMap.get(sample.resource_id) ?? []).map(e => e.from_resource_id))];
      const childIds = [...new Set((outgoingMap.get(sample.resource_id) ?? []).map(e => e.to_resource_id!).filter(Boolean))];
      rawItems.push({
        kind: 'cluster',
        id: clusterId,
        type: sample.type,
        band: resourceBand(sample.type),
        subCol: resourceSubColumn(sample.type),
        resources: sorted,
        label: `${sorted.length} × ${typeLabel}`,
        subtitle: firstName === lastName ? firstName : `${firstName} … ${lastName}`,
        parentIds,
        childIds,
      });
    }
    void sig;
  }

  for (const r of resources) {
    if (clusteredResourceIds.has(r.resource_id)) continue;
    rawItems.push({
      kind: 'resource',
      id: r.resource_id,
      resource: r,
      band: resourceBand(r.type),
      subCol: resourceSubColumn(r.type),
      inDegree: (incomingMap.get(r.resource_id) ?? []).length,
      outDegree: (outgoingMap.get(r.resource_id) ?? []).length,
    });
  }

  // Map every original resource_id to its visual item id (itself or its cluster)
  const resourceToItemId: Record<string, string> = {};
  for (const item of rawItems) {
    if (item.kind === 'resource') {
      resourceToItemId[item.resource.resource_id] = item.id;
    } else {
      for (const r of item.resources) resourceToItemId[r.resource_id] = item.id;
    }
  }

  // Aggregate edges between visual items
  const edgeBuckets = new Map<string, LayoutEdge>();
  for (const e of validEdges) {
    const fromId = resourceToItemId[e.from_resource_id];
    const toId = resourceToItemId[e.to_resource_id!];
    if (!fromId || !toId || fromId === toId) continue;
    const isClusterEdge = fromId.startsWith('cluster:') || toId.startsWith('cluster:');
    const key = isClusterEdge ? `${fromId}->${toId}:${e.relation_type}` : e.relationship_id;
    const existing = edgeBuckets.get(key);
    if (existing) {
      existing.sourceEdges.push(e);
    } else {
      const fromItem = rawItems.find(it => it.id === fromId)!;
      const toItem = rawItems.find(it => it.id === toId)!;
      edgeBuckets.set(key, {
        id: key,
        fromId,
        toId,
        relationType: e.relation_type,
        certainty: e.certainty,
        provenance: e.provenance,
        reason: e.reason,
        sourceEdges: [e],
        fromBandOrder: BAND_META[fromItem.band].order,
        toBandOrder: BAND_META[toItem.band].order,
        isClusterEdge,
      });
    }
  }
  const layoutEdges = [...edgeBuckets.values()];

  // Group rawItems by band -> subCol
  const bandOrder: BandId[] = ['agents', 'knowledge', 'sources', 'vectors', 'operations'];
  const presentBands = bandOrder.filter(b => rawItems.some(it => it.band === b));

  // Build item neighbor lookup for barycenter ordering
  const neighborsOf = new Map<string, string[]>();
  for (const it of rawItems) neighborsOf.set(it.id, []);
  for (const e of layoutEdges) {
    neighborsOf.get(e.fromId)?.push(e.toId);
    neighborsOf.get(e.toId)?.push(e.fromId);
  }

  const BAND_PAD_X = 24;
  const BAND_HEADER_H = 44;
  const BAND_PAD_BOTTOM = 24;
  const BAND_GAP_X = 52;
  const SUBCOL_GAP_X = 48;
  const GRID_COL_GAP_X = 22;
  const ROW_GAP_Y = 20;
  const START_X = 36;
  const START_Y = 32;

  // Determine layout geometry for each band
  interface PositionedSubCol {
    subCol: number;
    items: typeof rawItems;
    gridCols: number;
    width: number;
    height: number;
  }

  const tempY = new Map<string, number>();
  const bandSubCols = new Map<BandId, PositionedSubCol[]>();

  for (const band of presentBands) {
    const inBand = rawItems.filter(it => it.band === band);
    const subColNums = [...new Set(inBand.map(it => it.subCol))].sort((a, b) => a - b);
    const cols: PositionedSubCol[] = [];

    for (const sc of subColNums) {
      const scItems = inBand.filter(it => it.subCol === sc);
      // Barycenter sort using already positioned neighbors (from earlier bands/subcols)
      scItems.sort((a, b) => {
        const score = (id: string) => {
          const ys = (neighborsOf.get(id) ?? []).map(n => tempY.get(n)).filter((v): v is number => v !== undefined);
          return ys.length ? ys.reduce((s, v) => s + v, 0) / ys.length : Number.POSITIVE_INFINITY;
        };
        const sa = score(a.id);
        const sb = score(b.id);
        if (sa !== sb) return sa - sb;
        // Secondary: connectivity descending (hubs near top/middle)
        const degA = (neighborsOf.get(a.id) ?? []).length;
        const degB = (neighborsOf.get(b.id) ?? []).length;
        if (degA !== degB) return degB - degA;
        const nameA = a.kind === 'resource' ? (a.resource.name ?? a.resource.resource_id) : a.label;
        const nameB = b.kind === 'resource' ? (b.resource.name ?? b.resource.resource_id) : b.label;
        return nameA.localeCompare(nameB, 'es', {numeric: true});
      });

      // Multi-column sub-grid when a sub-column has many items (high scale)
      const count = scItems.length;
      const gridCols = count > 24 ? 4 : count > 12 ? 3 : count > 6 ? 2 : 1;
      const rows = Math.ceil(count / gridCols);
      const width = gridCols * NODE_WIDTH + (gridCols - 1) * GRID_COL_GAP_X;
      const height = rows * NODE_HEIGHT + Math.max(0, rows - 1) * ROW_GAP_Y;

      scItems.forEach((item, idx) => {
        const row = Math.floor(idx / gridCols);
        tempY.set(item.id, row * (NODE_HEIGHT + ROW_GAP_Y) + NODE_HEIGHT / 2);
      });

      cols.push({subCol: sc, items: scItems, gridCols, width, height});
    }
    bandSubCols.set(band, cols);
  }

  // Compute max content height across all bands so bands align vertically and center neatly
  let maxContentHeight = NODE_HEIGHT;
  for (const cols of bandSubCols.values()) {
    for (const c of cols) {
      if (c.height > maxContentHeight) maxContentHeight = c.height;
    }
  }
  const totalBandHeight = BAND_HEADER_H + maxContentHeight + BAND_PAD_BOTTOM;

  const positionedItems: LayoutItem[] = [];
  const itemById: Record<string, LayoutItem> = {};
  const bands: LayoutBandBox[] = [];

  let cursorX = START_X;
  for (const band of presentBands) {
    const cols = bandSubCols.get(band) ?? [];
    const innerWidth =
      cols.reduce((sum, c) => sum + c.width, 0) + Math.max(0, cols.length - 1) * SUBCOL_GAP_X;
    const bandWidth = Math.max(NODE_WIDTH + BAND_PAD_X * 2, innerWidth + BAND_PAD_X * 2);

    let bandResourceCount = 0;
    let subCursorX = cursorX + (bandWidth - innerWidth) / 2;

    for (const c of cols) {
      const startY = START_Y + BAND_HEADER_H + Math.max(0, (maxContentHeight - c.height) / 2);
      c.items.forEach((item, idx) => {
        const colIdx = idx % c.gridCols;
        const rowIdx = Math.floor(idx / c.gridCols);
        const x = subCursorX + colIdx * (NODE_WIDTH + GRID_COL_GAP_X);
        const y = startY + rowIdx * (NODE_HEIGHT + ROW_GAP_Y);
        const positioned: LayoutItem =
          item.kind === 'resource'
            ? {...item, x, y, width: NODE_WIDTH, height: NODE_HEIGHT}
            : {...item, x, y, width: NODE_WIDTH, height: NODE_HEIGHT};
        bandResourceCount += item.kind === 'resource' ? 1 : item.resources.length;
        positionedItems.push(positioned);
        itemById[positioned.id] = positioned;
      });
      subCursorX += c.width + SUBCOL_GAP_X;
    }

    bands.push({
      id: band,
      meta: BAND_META[band],
      x: cursorX,
      y: START_Y,
      width: bandWidth,
      height: totalBandHeight,
      resourceCount: bandResourceCount,
    });

    cursorX += bandWidth + BAND_GAP_X;
  }

  const maxX = bands.length ? bands[bands.length - 1].x + bands[bands.length - 1].width + START_X : 640;
  const maxY = bands.length ? START_Y + totalBandHeight + 36 : 420;

  return {
    items: positionedItems,
    itemById,
    resourceToItemId,
    edges: layoutEdges,
    bands,
    bounds: {
      minX: 0,
      minY: 0,
      maxX,
      maxY,
      width: maxX,
      height: maxY,
    },
    clusterIds,
  };
}

export function fitGraphToViewport(
  bounds: {minX?: number; minY?: number; width: number; height: number},
  viewport: {w: number; h: number},
  padding: {top: number; right: number; bottom: number; left: number},
): {zoom: number; pan: {x: number; y: number}} {
  const availW = Math.max(200, viewport.w - padding.left - padding.right);
  const availH = Math.max(160, viewport.h - padding.top - padding.bottom);
  const rawZoom = Math.min(availW / Math.max(1, bounds.width), availH / Math.max(1, bounds.height));
  const zoom = Math.max(0.22, Math.min(1.12, Math.round(rawZoom * 100) / 100));
  const ox = bounds.minX ?? 0;
  const oy = bounds.minY ?? 0;
  const panX = padding.left + (availW - bounds.width * zoom) / 2 - ox * zoom;
  const panY = padding.top + (availH - bounds.height * zoom) / 2 - oy * zoom;
  return {zoom, pan: {x: panX, y: panY}};
}

export function computeEdgeCurve(
  from: {x: number; y: number; width: number; height: number},
  to: {x: number; y: number; width: number; height: number},
  bandSpan: number,
): {d: string; midX: number; midY: number} {
  const fcx = from.x + from.width / 2;
  const fcy = from.y + from.height / 2;
  const tcx = to.x + to.width / 2;
  const tcy = to.y + to.height / 2;

  // Same column (vertical relationship)
  if (Math.abs(fcx - tcx) < 20) {
    const down = tcy >= fcy;
    const sx = from.x + from.width;
    const sy = fcy;
    const ex = to.x + to.width;
    const ey = tcy;
    const loopX = Math.max(sx, ex) + 34;
    const d = `M ${sx} ${sy} C ${loopX} ${sy}, ${loopX} ${ey}, ${ex} ${ey}`;
    return {d, midX: loopX - 6, midY: (sy + ey) / 2 + (down ? 0 : 0)};
  }

  const forward = tcx > fcx;
  const sx = forward ? from.x + from.width : from.x;
  const sy = fcy;
  const ex = forward ? to.x : to.x + to.width;
  const ey = tcy;
  const dx = Math.abs(ex - sx);
  const cOffset = Math.max(42, Math.min(180, dx * 0.44));

  // If the edge spans across an intermediate band, bow cleanly around intermediate cards
  let bowY = 0;
  if (Math.abs(bandSpan) > 1) {
    const clearance = Math.abs(bandSpan) > 2 ? 128 : 96;
    bowY = sy <= ey ? clearance : -clearance;
  }

  const c1x = forward ? sx + cOffset : sx - cOffset;
  const c1y = sy + bowY;
  const c2x = forward ? ex - cOffset : ex + cOffset;
  const c2y = ey + bowY;

  const d = `M ${sx} ${sy} C ${c1x} ${c1y}, ${c2x} ${c2y}, ${ex} ${ey}`;
  // Cubic Bézier midpoint at t = 0.5
  const midX = 0.125 * sx + 0.375 * c1x + 0.375 * c2x + 0.125 * ex;
  const midY = 0.125 * sy + 0.375 * c1y + 0.375 * c2y + 0.125 * ey;
  return {d, midX, midY};
}

export function applyLayoutOffsets(
  layout: AssetMapLayout,
  offsets: Record<string, {dx: number; dy: number}>,
): AssetMapLayout {
  const hasOffsets = Object.keys(offsets).length > 0;
  if (!hasOffsets) return layout;

  const items: LayoutItem[] = layout.items.map(item => {
    const off = offsets[item.id];
    if (!off || (off.dx === 0 && off.dy === 0)) return item;
    return {...item, x: item.x + off.dx, y: item.y + off.dy};
  });

  const itemById: Record<string, LayoutItem> = {};
  for (const item of items) itemById[item.id] = item;

  const BAND_PAD_X = 24;
  const BAND_HEADER_H = 44;
  const BAND_PAD_BOTTOM = 24;

  const bands: LayoutBandBox[] = layout.bands.map(band => {
    const bandItems = items.filter(it => it.band === band.id);
    if (!bandItems.length) return band;
    let minX = Number.POSITIVE_INFINITY;
    let minY = Number.POSITIVE_INFINITY;
    let maxX = Number.NEGATIVE_INFINITY;
    let maxY = Number.NEGATIVE_INFINITY;
    for (const it of bandItems) {
      if (it.x < minX) minX = it.x;
      if (it.y < minY) minY = it.y;
      if (it.x + it.width > maxX) maxX = it.x + it.width;
      if (it.y + it.height > maxY) maxY = it.y + it.height;
    }
    const x = minX - BAND_PAD_X;
    const y = minY - BAND_HEADER_H;
    const width = Math.max(NODE_WIDTH + BAND_PAD_X * 2, maxX - minX + BAND_PAD_X * 2);
    const height = Math.max(NODE_HEIGHT + BAND_HEADER_H + BAND_PAD_BOTTOM, maxY - minY + BAND_HEADER_H + BAND_PAD_BOTTOM);
    return {...band, x, y, width, height};
  });

  let minX = 0;
  let minY = 0;
  let maxX = layout.bounds.maxX;
  let maxY = layout.bounds.maxY;
  for (const b of bands) {
    if (b.x - 36 < minX) minX = b.x - 36;
    if (b.y - 32 < minY) minY = b.y - 32;
    if (b.x + b.width + 36 > maxX) maxX = b.x + b.width + 36;
    if (b.y + b.height + 36 > maxY) maxY = b.y + b.height + 36;
  }

  return {
    ...layout,
    items,
    itemById,
    bands,
    bounds: {
      minX,
      minY,
      maxX,
      maxY,
      width: Math.max(1, maxX - minX),
      height: Math.max(1, maxY - minY),
    },
  };
}


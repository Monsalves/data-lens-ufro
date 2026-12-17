import {getMeasure, type Relation, type Report, type Resource, TYPES, unique} from './model.ts';
import {locationCountry} from './RemainingMetricViews.ts';

export const REGION_COORDS: Record<string, [number, number]> = {
  'us-east-1': [-77.5, 38.8],
  'us-east-2': [-82.9, 40.0],
  'us-west-1': [-121.5, 37.3],
  'us-west-2': [-122.7, 45.5],
  'ca-central-1': [-73.6, 45.5],
  'mx-central-1': [-100.4, 20.6],
  'sa-east-1': [-46.6, -23.5],
  'eu-west-1': [-6.3, 53.3],
  'eu-west-2': [-0.1, 51.5],
  'eu-west-3': [2.3, 48.9],
  'eu-central-1': [8.7, 50.1],
  'eu-north-1': [18.1, 59.3],
  'eu-south-1': [9.2, 45.5],
  'af-south-1': [18.4, -33.9],
  'me-south-1': [50.6, 26.1],
  'ap-south-1': [72.9, 19.1],
  'ap-southeast-1': [103.8, 1.3],
  'ap-southeast-2': [151.2, -33.9],
  'ap-northeast-1': [139.7, 35.7],
  'ap-northeast-2': [127.0, 37.6],
  'ap-east-1': [114.2, 22.3],
};

export interface LocationFact {
  resource_ref: string;
  role?: string;
  region?: string | null;
  country?: string | null;
  certainty?: string;
  location_basis?: string;
}

export interface GeoEdgeFact {
  from_ref: string;
  to_ref: string;
  relation_type?: string;
  certainty: string;
}

export interface RegionSummary {
  region: string;
  country: string;
  coords?: [number, number];
  resourceIds: string[];
  resourceCount: number;
  typeBreakdown: Array<{type: string; label: string; count: number}>;
  certainties: string[];
  dominantCertainty: 'verified' | 'configured' | 'potential' | 'unresolved';
  roles: string[];
  incomingRegions: string[];
  outgoingRegions: string[];
}

export interface GeoFlowArc {
  id: string;
  from: string;
  to: string;
  relationType: string;
  certainty: string;
  count: number;
}

export interface SovereigntySummary {
  allLocations: LocationFact[];
  matchingLocations: LocationFact[];
  regions: RegionSummary[];
  regionById: Record<string, RegionSummary>;
  countries: string[];
  arcs: GeoFlowArc[];
  unknownResources: Resource[];
  flowCounts: {total: number; verified: number; configured: number; potential: number};
  crossRegionByResource: Record<string, Array<{targetRegion: string; relationType: string; certainty: string}>>;
}

const CERTAINTY_RANK: Record<string, number> = {
  verified: 3,
  configured: 2,
  potential: 1,
  unresolved: 0,
};

export const CERTAINTY_LABEL: Record<string, string> = {
  verified: 'Verificada',
  configured: 'Configurada',
  potential: 'Potencial',
  unresolved: 'Sin resolver',
};

export function buildSovereigntySummary(
  report: Report,
  matchingIds: Set<string>,
): SovereigntySummary {
  const resourceById = new Map(report.resources.map(r => [r.resource_id, r]));
  const cum02 = getMeasure(report, 'CUM-02');

  const allLocations = unique(
    (cum02?.units ?? [])
      .flatMap(u => (Array.isArray(u.facts.locations) ? (u.facts.locations as LocationFact[]) : []))
      .filter(l => l && typeof l.resource_ref === 'string' && resourceById.has(l.resource_ref)),
    l => `${l.resource_ref}|${l.role ?? ''}|${l.region ?? ''}`,
  );

  const matchingLocations = allLocations.filter(l => matchingIds.has(l.resource_ref));

  const geoEdges = unique(
    (cum02?.units ?? [])
      .flatMap(u => (Array.isArray(u.facts.geo_edges) ? (u.facts.geo_edges as GeoEdgeFact[]) : []))
      .filter(e => e && typeof e.from_ref === 'string' && typeof e.to_ref === 'string' && typeof e.certainty === 'string'),
    e => JSON.stringify([e.from_ref, e.to_ref, e.relation_type, e.certainty]),
  );

  const mappedRegions = (ref: string) => [
    ...new Set(
      matchingLocations
        .filter(l => l.resource_ref === ref && typeof l.region === 'string' && l.region.length > 0)
        .map(l => l.region as string),
    ),
  ];

  // Aggregate cross-region arcs and per-resource links
  const arcBuckets = new Map<string, GeoFlowArc>();
  const crossRegionByResource: Record<string, Array<{targetRegion: string; relationType: string; certainty: string}>> = {};

  for (const edge of geoEdges) {
    const fromRegs = mappedRegions(edge.from_ref);
    const toRegs = mappedRegions(edge.to_ref);
    if (edge.certainty !== 'potential' && (fromRegs.length !== 1 || toRegs.length !== 1)) continue;
    for (const a of fromRegs) {
      if (!REGION_COORDS[a]) continue;
      for (const b of toRegs) {
        if (a === b || !REGION_COORDS[b]) continue;
        const relType = edge.relation_type ?? 'flow';
        const key = `${a}->${b}|${relType}|${edge.certainty}`;
        const existing = arcBuckets.get(key);
        if (existing) {
          existing.count += 1;
        } else {
          arcBuckets.set(key, {id: key, from: a, to: b, relationType: relType, certainty: edge.certainty, count: 1});
        }
        const list = crossRegionByResource[edge.from_ref] ?? [];
        if (!list.some(x => x.targetRegion === b && x.relationType === relType)) {
          list.push({targetRegion: b, relationType: relType, certainty: edge.certainty});
        }
        crossRegionByResource[edge.from_ref] = list;
      }
    }
  }

  const arcs = [...arcBuckets.values()];
  const flowCounts = {
    total: arcs.length,
    verified: arcs.filter(a => a.certainty === 'verified').length,
    configured: arcs.filter(a => a.certainty === 'configured').length,
    potential: arcs.filter(a => a.certainty === 'potential').length,
  };

  // Distinct regions present in matching locations
  const regionNames = [
    ...new Set(
      matchingLocations
        .map(l => l.region)
        .filter((r): r is string => typeof r === 'string' && r.length > 0),
    ),
  ].sort((a, b) => a.localeCompare(b));

  const regions: RegionSummary[] = regionNames.map(region => {
    const rows = matchingLocations.filter(l => l.region === region);
    const resourceIds = [...new Set(rows.map(l => l.resource_ref))];
    const country = unique(
      rows
        .filter(l => typeof l.country === 'string' && l.country.length > 0)
        .map(l => locationCountry(l.country) ?? String(l.country)),
      x => x,
    ).join(' · ');

    const typeMap = new Map<string, number>();
    for (const id of resourceIds) {
      const r = resourceById.get(id);
      if (!r) continue;
      typeMap.set(r.type, (typeMap.get(r.type) ?? 0) + 1);
    }
    const typeBreakdown = [...typeMap.entries()]
      .map(([type, count]) => ({type, label: TYPES[type] ?? type, count}))
      .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));

    const certainties = unique(
      rows.map(l => l.certainty).filter((c): c is string => typeof c === 'string' && c.length > 0),
      x => x,
    );
    const dominantCertainty = (certainties
      .slice()
      .sort((a, b) => (CERTAINTY_RANK[b] ?? 0) - (CERTAINTY_RANK[a] ?? 0))[0] ?? 'unresolved') as RegionSummary['dominantCertainty'];

    const roles = unique(
      rows.map(l => l.role).filter((r): r is string => typeof r === 'string' && r.length > 0),
      x => x,
    );

    const incomingRegions = [...new Set(arcs.filter(a => a.to === region).map(a => a.from))];
    const outgoingRegions = [...new Set(arcs.filter(a => a.from === region).map(a => a.to))];

    return {
      region,
      country,
      coords: REGION_COORDS[region],
      resourceIds,
      resourceCount: resourceIds.length,
      typeBreakdown,
      certainties,
      dominantCertainty,
      roles,
      incomingRegions,
      outgoingRegions,
    };
  });

  const regionById: Record<string, RegionSummary> = {};
  for (const rs of regions) regionById[rs.region] = rs;

  const countries = unique(
    regions.flatMap(r => (r.country ? r.country.split(' · ') : [])),
    x => x,
  );

  const locatedIds = new Set(
    allLocations
      .filter(l => typeof l.region === 'string' && l.region.length > 0)
      .map(l => l.resource_ref),
  );
  const unknownResources = report.resources.filter(
    r => matchingIds.has(r.resource_id) && !locatedIds.has(r.resource_id),
  );

  return {
    allLocations,
    matchingLocations,
    regions,
    regionById,
    countries,
    arcs,
    unknownResources,
    flowCounts,
    crossRegionByResource,
  };
}

export function regionalRelationships(regionResourceIds: Set<string>, relationships: Relation[]): Relation[] {
  return relationships.filter(
    e =>
      e.to_resource_id &&
      regionResourceIds.has(e.from_resource_id) &&
      regionResourceIds.has(e.to_resource_id) &&
      ['verified', 'configured'].includes(e.certainty),
  );
}

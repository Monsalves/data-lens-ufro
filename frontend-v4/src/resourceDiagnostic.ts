import {
  CATALOG,
  type Measurement,
  type Recommendation,
  type Report,
  type Status,
  type Unit,
} from './model.ts';
import {filteredMeasurement, unitDescribesResource} from './metrics.ts';

const ROLE_CERTAINTIES = new Set(['verified', 'configured', 'suggested']);

export function associatedRoleIds(report: Report, resourceId: string): string[] {
  if (!resourceId) return [];
  const roleResourceIds = new Set(
    report.resources.filter(r => r.type === 'iam_role').map(r => r.resource_id),
  );
  return Array.from(
    new Set(
      report.relationships
        .filter(
          e =>
            ROLE_CERTAINTIES.has(e.certainty) &&
            e.from_resource_id === resourceId &&
            Boolean(e.to_resource_id) &&
            roleResourceIds.has(e.to_resource_id!),
        )
        .map(e => e.to_resource_id!),
    ),
  );
}

function statusCounts(rows: {status: Status}[]) {
  const result = {measured: 0, partially_measured: 0, not_measured: 0, not_applicable: 0};
  for (const row of rows) {
    result[row.status.toLowerCase() as keyof typeof result]++;
  }
  return result;
}

function projectUnitForResource(measurement: Measurement, unit: Unit, resourceId: string): Unit {
  if (
    measurement.measurement_id === 'CUM-02' &&
    Array.isArray(unit.facts.locations) &&
    unit.facts.locations.some((loc: any) => loc?.resource_ref !== resourceId)
  ) {
    return {
      ...unit,
      facts: {
        ...unit.facts,
        locations: unit.facts.locations.filter((loc: any) => loc?.resource_ref === resourceId),
      },
    };
  }
  if (
    measurement.measurement_id === 'SEG-07' &&
    Array.isArray(unit.facts.event_coverage) &&
    unit.facts.event_coverage.some((entry: any) => entry?.resource_ref !== resourceId)
  ) {
    return {
      ...unit,
      facts: {
        ...unit.facts,
        event_coverage: unit.facts.event_coverage.filter(
          (entry: any) => entry?.resource_ref === resourceId,
        ),
      },
    };
  }
  return unit;
}

function matchingUnitTargets(
  report: Report,
  measurement: Measurement,
  resourceId: string,
  roleIds: string[],
): Array<{unit: Unit; targetId: string}> {
  const matches: Array<{unit: Unit; targetId: string}> = [];
  for (const unit of measurement.units) {
    if (unitDescribesResource(measurement, unit, resourceId, report)) {
      matches.push({unit, targetId: resourceId});
      continue;
    }
    if (measurement.measurement_id === 'SEG-04') {
      const matchedRole = roleIds.find(roleId =>
        unitDescribesResource(measurement, unit, roleId, report),
      );
      if (matchedRole) matches.push({unit, targetId: matchedRole});
    }
  }
  return matches;
}

/** View-only projection of a report restricted to a single selected resource (and its associated IAM role for SEG-04). */
export function filterReportByResource(report: Report, resourceId: string): Report {
  if (!resourceId || !report.resources.some(r => r.resource_id === resourceId)) {
    return report;
  }
  const roleIds = associatedRoleIds(report, resourceId);
  const measurements: Measurement[] = [];

  for (const measurement of report.measurements) {
    const matches = matchingUnitTargets(report, measurement, resourceId, roleIds);
    if (!matches.length) continue;

    const unitIds = new Set(matches.map(item => item.unit.unit_id));
    const base = filteredMeasurement(measurement, unitIds);
    const projectedUnits = base.units.map(unit => {
      const targetId = matches.find(item => item.unit.unit_id === unit.unit_id)?.targetId ?? resourceId;
      return projectUnitForResource(measurement, unit, targetId);
    });
    const projectedChanged = projectedUnits.some((u, idx) => u !== base.units[idx]);

    measurements.push({
      ...base,
      units: projectedUnits,
      // Reset measurement summary whenever units were filtered or projected so metricView recomputes aggregates.
      summary: projectedChanged || base !== measurement ? {} : base.summary,
      limitations: [...new Set(projectedUnits.flatMap(u => u.limitations ?? []))],
    });
  }

  return {
    ...report,
    measurements,
    summary: {
      measurements_total: measurements.length,
      status_counts: statusCounts(measurements),
      units_status_counts: statusCounts(measurements.flatMap(m => m.units)),
    },
  };
}

export function filterRecommendationsByResource(
  report: Report,
  recommendations: Recommendation[],
  resourceId: string,
): Recommendation[] {
  if (!resourceId) return recommendations;
  const roleIds = associatedRoleIds(report, resourceId);
  const targetIds = new Set([resourceId, ...roleIds]);
  const unitMatches = report.measurements.flatMap(measurement =>
    matchingUnitTargets(report, measurement, resourceId, roleIds).map(({unit, targetId}) => ({
      measurement,
      unit,
      targetId,
    })),
  );

  return recommendations.filter(
    rec =>
      rec.resource_refs.some(id => targetIds.has(id)) ||
      (rec.resource_refs.length === 0 &&
        unitMatches.some(
          ({measurement, unit, targetId}) =>
            rec.measurement_refs.includes(measurement.measurement_id) &&
            rec.unit_refs.includes(unit.unit_id) &&
            unit.scope_refs.length === 1 &&
            unit.scope_refs[0] === targetId,
        )),
  );
}

export function filterDiagnosticCatalog(
  report: Report,
  pillar: 'all' | number,
  query: string,
  resourceScoped: boolean,
) {
  const availableIds = resourceScoped
    ? new Set(report.measurements.map(m => m.measurement_id))
    : null;
  const normalizedQuery = query.toLowerCase();
  return CATALOG.filter(
    ([id, p, title]) =>
      (!availableIds || availableIds.has(id)) &&
      (pillar === 'all' || p === pillar) &&
      (normalizedQuery === '' ||
        (title ?? '').toLowerCase().includes(normalizedQuery) ||
        id.toLowerCase().includes(normalizedQuery)),
  );
}

export interface ResourceDiagnosticNavState {
  page: 'Diagnóstico' | 'Explorador';
  tab: 'graph' | 'geo';
  diagnosticResourceId: string;
  explorerSelectedId: string;
  pillar: 'all' | number;
  pillarQuery: string;
  focusedMetric: string;
  explorerExpanded: boolean;
}

export function openResourceDiagnosticState(resourceId: string): ResourceDiagnosticNavState {
  return {
    page: 'Diagnóstico',
    tab: 'graph',
    diagnosticResourceId: resourceId,
    explorerSelectedId: resourceId,
    pillar: 'all',
    pillarQuery: '',
    focusedMetric: '',
    explorerExpanded: false,
  };
}

export function openMetricDetailState(
  state: ResourceDiagnosticNavState,
  pillarIndex: number,
  measurementId: string,
): ResourceDiagnosticNavState {
  return {
    ...state,
    pillar: pillarIndex,
    focusedMetric: measurementId,
  };
}

export function closeMetricDetailState(
  state: ResourceDiagnosticNavState,
): ResourceDiagnosticNavState {
  return {
    ...state,
    focusedMetric: '',
  };
}

export function returnToMapState(
  state: ResourceDiagnosticNavState,
): ResourceDiagnosticNavState {
  return {
    ...state,
    page: 'Explorador',
    tab: 'graph',
    explorerSelectedId: state.diagnosticResourceId || state.explorerSelectedId,
    diagnosticResourceId: '',
    focusedMetric: '',
  };
}

export function clearResourceDiagnosticState(
  state: ResourceDiagnosticNavState,
): ResourceDiagnosticNavState {
  return {
    ...state,
    diagnosticResourceId: '',
  };
}

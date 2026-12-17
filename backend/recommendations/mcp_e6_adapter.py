"""E6 case adapter for the case-agnostic recommendation engine."""

from backend.assessment.e6_catalog import CATALOG
from backend.recommendations.evidence_adapter import adapt_e6_report
from backend.recommendations.execution import ON_DEMAND_ORIENTATIONS, resolve_orientation
from backend.recommendations.measurement_guides import GUIDANCE, GUIDANCE_VERSION
from backend.recommendations.mcp_context import prepare_context, string_values
from backend.recommendations.mcp_engine import run_mcp_recommendations as run_engine
from backend.recommendations.mcp_input import RecommendationInput, recommendation_input_from_adapted


def prepare_e6_input(report, *, guidance_enabled=None, origin="unverified", orientation=None) -> RecommendationInput:
    """Adapt an E6 report and select catalog entries present in its diagnosis."""
    resolved = resolve_orientation(orientation, guidance_enabled)
    adapted = adapt_e6_report(report)
    present_ids = {
        finding.measurement_id
        for finding in adapted.reference_map.finding_by_ref.values()
    }
    present_ids.update(
        measurement["measurement_id"]
        for measurement in report.get("measurements", [])
        if isinstance(measurement, dict)
        and isinstance(measurement.get("measurement_id"), str)
        and measurement["measurement_id"] in CATALOG
    )
    present_ids.update(
        fact["measurement_id"]
        for fact in adapted.payload.get("facts", [])
        if isinstance(fact, dict) and isinstance(fact.get("measurement_id"), str)
    )
    measurement_ids = [measurement_id for measurement_id in CATALOG if measurement_id in present_ids]
    definitions = {measurement_id: CATALOG[measurement_id][1] for measurement_id in measurement_ids}
    guidance = {
        measurement_id: GUIDANCE[measurement_id]
        for measurement_id in measurement_ids
        if resolved == "guides" and measurement_id in GUIDANCE
    }
    case = recommendation_input_from_adapted(
        adapted,
        measurement_definitions=definitions,
        guidance=guidance,
        original_report=report,
        guidance_version=GUIDANCE_VERSION,
    )
    # Resolve original links locally even when nested in a field removed by sanitation.
    links = {eid: ref for ref, eid in adapted.reference_map.evidence_by_ref.items()}
    retained = {links[value] for section in ("resources", "relationships", "measurements")
                for value in string_values(report[section]) if value in links}
    for row in report["evidence"]:
        if row.get("scope_refs") or (row.get("error_message") and row.get("outcome") == "success"):
            retained.add(links[row["evidence_id"]])
    return prepare_context(case, measurement_results=adapted.measurement_results,
                           resource_links=adapted.resource_links, origin=origin, retained_refs=retained,
                           preserve_full_diagnostic=resolved in ON_DEMAND_ORIENTATIONS)


def run_mcp_recommendations(report, config, *, provenance, guidance_enabled=None, orientation=None, **kwargs):
    """Prepare a sanitized E6 contract and pass it to the generic engine."""
    orientation = resolve_orientation(orientation, guidance_enabled)
    guidance_enabled = orientation == "guides"

    def prepare():
        source = getattr(provenance, "provenance_source", None)
        if source in {"live_connection", "stored_scan"} and provenance.verified:
            origin = "aws_live"
        elif source in {"synthetic_scenario", "verified_test_config", "historical_import", "sanitized_import", "operator_declared"}:
            origin = source
        else:
            origin = "unverified"
        return prepare_e6_input(report, origin=origin, orientation=orientation)

    return run_engine(
        prepare,
        config,
        provenance=provenance,
        guidance_enabled=guidance_enabled,
        guidance_version=GUIDANCE_VERSION,
        orientation=orientation,
        **kwargs,
    )

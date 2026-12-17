"""Deterministic organizational preparation of a sanitized diagnostic."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from backend.assessment.e6_catalog import CATALOG

_FAMILY_ORDER = (
    "responsibility_metadata",
    "ingestion_freshness_indexing",
    "observability_audit",
    "security_access",
    "privacy_residency_protection",
)
_PILLAR_FAMILY = {
    "responsibility": "responsibility_metadata",
    "visibility": "observability_audit",
    "quality": "ingestion_freshness_indexing",
    "security": "security_access",
    "compliance": "privacy_residency_protection",
}


def _families_for_fact(fact: dict[str, Any]) -> list[str]:
    """Map catalog pillars to broad organizational families, never recommendations."""
    measurement = fact.get("measurement_id")
    catalog = CATALOG.get(measurement) if isinstance(measurement, str) else None
    related_families = []
    for catalog_id, (pillar, _label, measurement_ids) in CATALOG.items():
        if catalog_id == measurement or measurement in measurement_ids:
            candidate = _PILLAR_FAMILY.get(pillar)
            if candidate and candidate not in related_families:
                related_families.append(candidate)
    if catalog and _PILLAR_FAMILY.get(catalog[0]) not in related_families:
        related_families.append(_PILLAR_FAMILY.get(catalog[0], "responsibility_metadata"))
    if not related_families:
        return ["responsibility_metadata"]
    return [name for name in _FAMILY_ORDER if name in related_families]


def _semantic_state(fact: dict[str, Any]) -> str:
    """Describe snapshot semantics without turning missing data into absence."""
    status = str(fact.get("status", "UNKNOWN")).upper()
    codes = {str(code).upper() for code in fact.get("reason_codes", []) if isinstance(code, str)}
    indicators = fact.get("values", {}).get("indicators", []) if isinstance(fact.get("values"), dict) else []
    for indicator in indicators if isinstance(indicators, list) else []:
        if isinstance(indicator, dict):
            codes.update(str(code).upper() for code in indicator.get("reason_codes", []) if isinstance(code, str))
    if "ABSENT_CONFIRMED" in codes:
        return "absence_observed"
    if status in {"UNKNOWN", "NOT_MEASURED", "NOT_OBSERVED", "UNAVAILABLE", "ERROR"}:
        return "unknown_or_unobserved"
    if not fact.get("evidence_refs"):
        return "no_linked_evidence"
    return "observed_or_measured"


def prepare_evidence(diagnostic: dict[str, Any]) -> dict[str, Any]:
    """Group every finding and relationship and initialize per-finding coverage."""
    facts = diagnostic.get("facts", [])
    relationships = diagnostic.get("architecture", [])
    if isinstance(relationships, dict):
        relationships = relationships.get("relationships", [])
    facts = [row for row in facts if isinstance(row, dict)] if isinstance(facts, list) else []
    relationships = ([row for row in relationships if isinstance(row, dict)]
                     if isinstance(relationships, list) else [])
    resource_rows = diagnostic.get("resources", [])
    resources = ({row.get("resource_ref"): row for row in resource_rows
                  if isinstance(row, dict) and isinstance(row.get("resource_ref"), str)}
                 if isinstance(resource_rows, list) else {})
    groups = {name: {"family": name, "finding_refs": [], "relationship_refs": [], "resource_refs": []}
              for name in _FAMILY_ORDER}
    coverage: dict[str, dict[str, Any]] = {}
    observations = []
    relation_by_finding: dict[str, list[str]] = {
        row["finding_ref"]: [] for row in facts if isinstance(row.get("finding_ref"), str)
    }

    for rel in relationships:
        related_resources = {rel.get("from_ref"), rel.get("to_ref")} - {None}
        rel_ref = rel.get("relationship_ref")
        matched = [fact for fact in facts
                   if related_resources.intersection(fact.get("scope_refs", []))]
        fams = {fam for fact in matched for fam in _families_for_fact(fact)}
        if not fams:
            fams = {"responsibility_metadata"}
        for fam in _FAMILY_ORDER:
            if fam not in fams:
                continue
            if rel_ref and rel_ref not in groups[fam]["relationship_refs"]:
                groups[fam]["relationship_refs"].append(rel_ref)
            for ref in sorted(related_resources):
                if ref in resources and ref not in groups[fam]["resource_refs"]:
                    groups[fam]["resource_refs"].append(ref)
        for fact in matched:
            ref = fact.get("finding_ref")
            if isinstance(ref, str) and rel_ref and rel_ref not in relation_by_finding.setdefault(ref, []):
                relation_by_finding[ref].append(rel_ref)

    for fact in facts:
        ref = fact.get("finding_ref")
        if not isinstance(ref, str):
            continue
        fams = _families_for_fact(fact)
        for fam in fams:
            groups[fam]["finding_refs"].append(ref)
            for resource_ref in fact.get("scope_refs", []):
                if resource_ref in resources and resource_ref not in groups[fam]["resource_refs"]:
                    groups[fam]["resource_refs"].append(resource_ref)
        original = deepcopy(fact)
        observations.append(original)
        coverage[ref] = {
            "status": "pending",
            "diagnostic_status": deepcopy(fact.get("status", "UNKNOWN")),
            "semantic_state": _semantic_state(fact),
            "family_refs": fams,
            "relationship_refs": list(relation_by_finding.get(ref, [])),
            "evidence_refs": deepcopy(fact.get("evidence_refs", [])),
        }

    for rel in relationships:
        rel_ref = rel.get("relationship_ref")
        if rel_ref and not any(rel_ref in group["relationship_refs"] for group in groups.values()):
            groups["responsibility_metadata"]["relationship_refs"].append(rel_ref)

    return {
        "families": [groups[name] for name in _FAMILY_ORDER],
        "coverage": coverage,
        "observations": observations,
        "relationships": deepcopy(relationships),
        "evidence": deepcopy(diagnostic.get("evidence", [])),
        "resources": deepcopy(diagnostic.get("resources", [])),
        "scope": deepcopy(diagnostic.get("scope")),
        "omitted_operations": deepcopy(diagnostic.get("omitted_operations", [])),
    }

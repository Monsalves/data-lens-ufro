"""Compact an already sanitized diagnostic message, independently of inference and retrieval."""
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json

from backend.recommendations.evidence_adapter import assert_no_sensitive_leaks

CONTEXT_VERSION = "context-1.0"
CRITERIA = [
    "Detalle para referencias directas, indirectas y consultas con activos asociados.",
    "Agrupación de cobertura y excepciones por atributos técnicos, con referencias opacas.",
    "Exclusión de consultas exitosas sin vínculo, alcance, error ni información de cobertura.",
    "Se omiten listas auxiliares vacías y agregados reproducibles desde las unidades.",
    "Los indicadores y sus valores técnicos conservan nulos, ceros y falsos.",
]


def payload_text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _sizes(payload):
    sizes = {key: len(payload_text(value).encode()) for key, value in payload.items()}
    total = len(payload_text(payload).encode())
    sizes["_json"] = total - sum(sizes.values())
    return total, sizes


def string_values(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from string_values(child)
    elif isinstance(value, list):
        for child in value:
            yield from string_values(child)


def _measurement_results(results, facts):
    by_measurement = defaultdict(list)
    for fact in facts:
        by_measurement[fact["measurement_id"]].append(fact)
    for result in results:
        units = by_measurement[result["measurement_id"]]
        if not units:
            continue
        for field in ("limitations", "reason_codes", "evidence_refs"):
            repeated = {v for unit in units for v in unit.get(field, [])}
            if field in result and set(result[field]) == repeated:
                del result[field]
        summary = result.get("summary", {})
        if summary.get("unit_count") == len(units):
            del summary["unit_count"]
        counts = summary.get("units_status_counts")
        if isinstance(counts, dict) and Counter(counts) == Counter(u["status"].lower() for u in units):
            del summary["units_status_counts"]
        if not summary:
            result.pop("summary", None)
    return results


def prepare_context(case, *, measurement_results, resource_links, origin, retained_refs=(),
                   preserve_full_diagnostic=False):
    """The input is a private copy of the adapter projection, never the stored report."""
    payload = case.payload
    payload["diagnostic_origin"] = origin
    before, before_parts = _sizes(payload)
    full_measurement_results = deepcopy(measurement_results) if preserve_full_diagnostic else None
    payload["measurement_results"] = _measurement_results(measurement_results, payload["facts"])
    for resource in payload["resources"]:
        refs = resource_links.get(resource["resource_ref"])
        if refs:
            resource["evidence_refs"] = refs
    full_diagnostic = None
    if preserve_full_diagnostic:
        full_diagnostic = deepcopy(payload)
        full_diagnostic["measurement_results"] = full_measurement_results
    if not payload.get("business_context"):
        payload.pop("business_context", None)
    for fact in payload["facts"]:
        for key in ("limitations", "reason_codes"):
            if fact.get(key) == []:
                del fact[key]

    evidence = payload.pop("evidence")
    by_ref = {row["evidence_ref"]: row for row in evidence}
    required = set(by_ref).intersection(string_values(payload))
    required.update(retained_refs)
    required.update(ref for refs in case.reference_map.finding_evidence_refs.values() for ref in refs)
    # Every query is visited once, including links inside otherwise unreferenced coverage.
    for row in evidence:
        if row.get("scope_refs"):
            required.add(row["evidence_ref"])
        for key, value in row.items():
            if key != "evidence_ref":
                required.update(ref for ref in string_values(value) if ref in by_ref)

    detail, groups = [], {}
    excluded = 0
    for row in evidence:
        ref = row["evidence_ref"]
        if ref in required:
            detail.append(row)
            continue
        technical = {k: v for k, v in row.items() if k not in ("evidence_ref", "queried_at", "scope_refs")}
        if (row.get("outcome") == "success" and row.get("service") not in (None, "unknown")
                and row.get("operation") not in (None, "unknown")
                and technical.keys() <= {"service", "operation", "outcome", "region"}):
            excluded += 1
            continue
        key = json.dumps(technical, sort_keys=True, allow_nan=False)
        group = groups.setdefault(key, {**technical, "source_evidence_refs": []})
        group["source_evidence_refs"].append(ref)

    payload["evidence"] = detail
    if groups:
        payload["query_coverage"] = list(groups.values())
    assert_no_sensitive_leaks(payload, case.original_report)
    after, after_parts = _sizes(payload)
    stats = {
        "version": CONTEXT_VERSION, "criteria": CRITERIA, "origin": origin,
        "original": len(evidence), "sent": len(detail), "excluded": excluded,
        "compacted": len(evidence) - len(detail) - excluded, "coverage_groups": len(groups),
        "before_bytes": before, "after_bytes": after,
        "before_components": before_parts, "after_components": after_parts,
        "sha256": sha256(payload_text(payload).encode()).hexdigest(),
    }
    return replace(case, context_preparation=stats, full_diagnostic=full_diagnostic)

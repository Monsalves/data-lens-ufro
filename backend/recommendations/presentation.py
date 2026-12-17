"""Local display of validated recommendation prose."""

import re

from backend.assessment.e6_catalog import ALIASES, CATALOG
from backend.assessment.e6_sanitize import sanitization_reverse_map
from backend.recommendations.evidence_adapter import adapt_e6_report, resource_references


_URL_PATTERN = r"https?://[^\s<>\"']+"
_TEXT_FIELDS = ("title", "action", "finding", "reason", "rationale", "expected_benefit")
_TEXT_LISTS = ("prerequisites", "tradeoffs", "missing_context", "validation_steps", "conditions", "limitations")

# Human-readable measurement titles aligned with the Data Lens UI.
MEASUREMENT_TITLES = {
    "RES-01-M01": "Etiquetado de recursos",
    "VIS-02-M01": "Descripción de recursos",
    "VIS-02-M02": "Metadatos de documentos",
    "VIS-04-M01": "Configuración del procesamiento",
    "VIS-05-M02": "Observabilidad de las Knowledge Bases",
    "CAL-02": "Frescura de datos",
    "CAL-04": "Cobertura e indexación",
    "CAL-07": "Fiabilidad de ingestas",
    "CAL-08": "Salud del índice vectorial",
    "SEG-01-06": "Cifrado en reposo y claves",
    "SEG-02": "Transporte seguro",
    "SEG-03": "Exposición pública",
    "SEG-04": "Identidades y permisos",
    "SEG-07": "Auditoría de actividades",
    "SEG-08": "Protección frente a malware",
    "CUM-01": "Clasificación y sensibilidad",
    "CUM-02": "Residencia y localización",
    "CUM-06": "Retención y ciclo de vida",
}


def measurement_title(measurement_id):
    canonical = ALIASES.get(measurement_id, measurement_id)
    if canonical in MEASUREMENT_TITLES:
        return MEASUREMENT_TITLES[canonical]
    entry = CATALOG.get(canonical)
    return entry[1] if entry else measurement_id


def resource_names(resources):
    names = {row["resource_id"]: row.get("name") or row["resource_id"] for row in resources}
    return {ref: names[resource_id] for ref, resource_id in resource_references(resources).items()}


def recommendation_display_map(report):
    """Build a complete local reverse map from internal codes to consultant-readable labels."""
    if not isinstance(report, dict):
        return {}
    resources = report.get("resources") or []
    res_name_by_id = {
        row["resource_id"]: row.get("name") or row["resource_id"]
        for row in resources
        if isinstance(row, dict) and isinstance(row.get("resource_id"), str)
    }

    display = {}

    # 1. Measurement codes and catalog aliases -> readable titles.
    for mid in CATALOG:
        display[mid] = measurement_title(mid)
    for alias, target in ALIASES.items():
        display[alias] = measurement_title(target)

    # 2. Sanitizer aliases (politica-0001, sentencia-0001, etiqueta-0001, segmento-0001, arn-0001, ...).
    try:
        for alias, original in sanitization_reverse_map(report).items():
            display[alias] = res_name_by_id.get(original, original)
    except Exception:
        pass

    # 3. Resource refs (R-001, ...).
    display.update(resource_names(resources))

    # 4. Adapter opaque refs (C-001, REL-001, E-001, U-001, F-001, PB-001, acct-ext-01).
    try:
        adapted = adapt_e6_report(report)
        ref_map = adapted.reference_map
    except Exception:
        ref_map = None

    if ref_map is not None:
        ev_by_id = {
            row["evidence_id"]: f"{row.get('service')}:{row.get('operation')}"
            for row in (report.get("evidence") or [])
            if isinstance(row, dict) and isinstance(row.get("evidence_id"), str)
            and row.get("service") and row.get("operation")
        }
        rel_by_id = {}
        for row in (report.get("relationships") or []):
            if not isinstance(row, dict) or not isinstance(row.get("relationship_id"), str):
                continue
            src = res_name_by_id.get(row.get("from_resource_id"), row.get("from_resource_id") or "")
            dst_id = row.get("to_resource_id")
            dst = res_name_by_id.get(dst_id, dst_id) if dst_id else ""
            if src and dst:
                rel_by_id[row["relationship_id"]] = f"{src} → {dst}"
            elif src:
                rel_by_id[row["relationship_id"]] = src

        unit_label_by_id = {}
        for measurement in (report.get("measurements") or []):
            if not isinstance(measurement, dict):
                continue
            m_label = measurement_title(measurement.get("measurement_id") or "")
            for unit in (measurement.get("units") or []):
                if not isinstance(unit, dict) or not isinstance(unit.get("unit_id"), str):
                    continue
                scope = [res_name_by_id.get(rid, rid) for rid in (unit.get("scope_refs") or []) if isinstance(rid, str)]
                unit_label_by_id[unit["unit_id"]] = f"{m_label} ({', '.join(scope)})" if scope else m_label

        for cref, cid in ref_map.case_by_ref.items():
            display[cref] = res_name_by_id.get(cid, cid)
        for rel_ref, rel_id in ref_map.relationship_by_ref.items():
            if rel_id in rel_by_id:
                display[rel_ref] = rel_by_id[rel_id]
        for ev_ref, ev_id in ref_map.evidence_by_ref.items():
            if ev_id in ev_by_id:
                display[ev_ref] = ev_by_id[ev_id]
        for unit_ref, unit_id in ref_map.unit_by_ref.items():
            if unit_id in unit_label_by_id:
                display[unit_ref] = unit_label_by_id[unit_id]
        for fref, meta in ref_map.finding_by_ref.items():
            m_label = measurement_title(meta.measurement_id)
            scope = [res_name_by_id.get(rid, rid) for rid in meta.original_scope_refs]
            display[fref] = f"{m_label} ({', '.join(scope)})" if scope else m_label
        for pb_ref, orig_pb in ref_map.policy_by_ref.items():
            display[pb_ref] = orig_pb
        for ext_ref, orig_acct in ref_map.external_account_by_ref.items():
            display[ext_ref] = orig_acct

    return display


def _compile_token_pattern(names):
    tokens = sorted((key for key in names if isinstance(key, str) and key), key=len, reverse=True)
    if not tokens:
        return None
    escaped = "|".join(re.escape(token) for token in tokens)
    return re.compile(f"{_URL_PATTERN}|(?<![\\w-])(?:{escaped})(?![\\w-])")


def present_recommendations(result, names):
    """Return a display copy, preserving links, indicators and documentary quotes."""
    if not names:
        return result
    pattern = _compile_token_pattern(names)
    if pattern is None:
        return result

    def replace(text):
        if not isinstance(text, str):
            return text
        return pattern.sub(lambda match: names.get(match[0], match[0]), text)

    def prose(row, fields):
        if not isinstance(row, dict):
            return row
        return {**row, **{key: replace(row[key]) for key in fields if key in row}}

    def text_lists(row, fields):
        return {**row, **{key: [replace(text) for text in row[key]]
                          for key in fields if isinstance(row.get(key), list)}}

    items = []
    for original in result.items:
        item = original.model_dump()
        item = text_lists(prose(item, _TEXT_FIELDS), _TEXT_LISTS)
        item["alternatives"] = [prose(row, ("action", "condition", "tradeoff")) for row in item["alternatives"]]
        if item["claims"] is not None:
            item["claims"] = [prose(row, ("text",)) for row in item["claims"]]
        if item["grounding"] is not None:
            grounding = text_lists(item["grounding"], ("interpretations", "conditions", "limitations"))
            if isinstance(grounding.get("technical_claims"), list):
                grounding["technical_claims"] = [prose(row, ("statement",)) for row in grounding["technical_claims"]]
            item["grounding"] = grounding
        items.append(type(original).model_validate(item))

    return result.model_copy(update={"items": items,
                                     "limitations": [replace(text) for text in result.limitations],
                                     "no_recommendations_reason": replace(result.no_recommendations_reason)})

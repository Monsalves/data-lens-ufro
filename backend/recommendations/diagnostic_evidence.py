"""Bounded, local access to the sanitized diagnostic for on-demand reasoning."""

from __future__ import annotations

from copy import deepcopy
import json
import re
from typing import Any

from strands import tool

from backend.recommendations.mcp_context import payload_text


EVIDENCE_TOOL_NAME = "inspect_diagnostic_evidence"
PAGE_BYTES = 5 * 1024
_RESULT_BUDGET_BYTES = PAGE_BYTES - 256
MAX_OFFSET = 2**31 - 1
_REF = re.compile(r"(?:CASE-[A-F0-9]{8,}|(?:F|E|R|REL)-[0-9]{3,})\Z")
_FIXED_ERROR = "Solicitud inválida o evidencia no disponible."


def compact_diagnostic(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep a compact orientation message while leaving detail available by local lookup."""
    result: dict[str, Any] = {}
    for key in (
        "case_ref", "source_contract", "corpus_version", "diagnostic_origin", "scope",
        "limitations", "omitted_operations", "measurement_definitions", "coverage", "query_coverage",
    ):
        if key in payload:
            result[key] = deepcopy(payload[key])

    resources = payload.get("resources")
    if isinstance(resources, list):
        result["resources"] = deepcopy(resources)

    architecture = payload.get("architecture")
    if architecture is not None:
        result["architecture"] = deepcopy(architecture)
    if payload.get("business_context"):
        result["business_context"] = deepcopy(payload["business_context"])

    compact_facts = []
    limitation_ids: dict[str, str] = {}
    limitation_catalog: list[dict[str, str]] = []
    for fact in payload.get("facts", []):
        if not isinstance(fact, dict):
            continue
        row = {key: deepcopy(fact[key]) for key in (
            "finding_ref", "measurement_id", "unit_ref", "scope_refs", "status",
            "reason_codes", "omission_reason", "coverage", "evidence_refs",
        ) if key in fact}
        limitations = fact.get("limitations")
        if isinstance(limitations, list) and limitations:
            refs = []
            for limitation in limitations:
                token = payload_text(limitation)
                limitation_ref = limitation_ids.get(token)
                if limitation_ref is None:
                    limitation_ref = f"L-{len(limitation_catalog) + 1:03d}"
                    limitation_ids[token] = limitation_ref
                    limitation_catalog.append({"limitation_ref": limitation_ref, "text": deepcopy(limitation)})
                refs.append(limitation_ref)
            row["limitation_refs"] = refs
        values = fact.get("values")
        if isinstance(values, dict):
            indicators = values.get("indicators")
            if isinstance(indicators, list):
                compact_indicators = []
                for indicator in indicators:
                    if not isinstance(indicator, dict):
                        continue
                    item = {key: deepcopy(indicator[key]) for key in (
                        "key", "status", "value", "numerator", "denominator", "coverage", "unit",
                    ) if key in indicator}
                    for key in ("numerator", "denominator"):
                        if key in item and item[key] is None:
                            item.pop(key)
                    reasons = indicator.get("reason_codes")
                    if reasons:
                        item["reason_codes"] = deepcopy(reasons)
                    refs = indicator.get("evidence_refs")
                    if refs and refs != fact.get("evidence_refs"):
                        item["evidence_refs"] = deepcopy(refs)
                    compact_indicators.append(item)
                row["indicators"] = compact_indicators
        compact_facts.append(row)
    if "facts" in payload:
        result["facts"] = compact_facts
    if limitation_catalog:
        result["limitation_catalog"] = limitation_catalog

    evidence = payload.get("evidence")
    if isinstance(evidence, list):
        result["evidence"] = [
            {key: deepcopy(row[key]) for key in (
                "evidence_ref", "service", "operation", "region", "outcome", "status",
                "error_code", "omission_reason", "scope_refs",
            ) if key in row}
            for row in evidence if isinstance(row, dict)
        ]
    # Keep summary-level status, omissions, limitations, and reference links. Detailed
    # measurement values remain reachable through their opaque references locally.
    measurement_results = payload.get("measurement_results")
    if isinstance(measurement_results, list):
        result["measurement_results"] = [
            {key: deepcopy(row[key]) for key in (
                "measurement_id", "status", "omission_reason", "limitations", "reason_codes",
                "evidence_refs", "summary",
            ) if key in row}
            for row in measurement_results if isinstance(row, dict)
        ]
    if "inventory" in payload:
        result["inventory"] = deepcopy(payload["inventory"])
    return result


class DiagnosticEvidence:
    """Expose only reference-based selections from an already-sanitized snapshot."""

    def __init__(self, diagnostic: dict[str, Any]):
        if not isinstance(diagnostic, dict):
            raise TypeError("diagnostic must be a dictionary")
        self.diagnostic = deepcopy(diagnostic)

        @tool(name=EVIDENCE_TOOL_NAME, description=(
            "Consulta localmente detalles del diagnóstico saneado usando case_ref o una referencia "
            "F-, E-, R- o REL-. Selecciona campos con path y pagina valores grandes con offset."
        ))
        def inspect_diagnostic_evidence(
            ref: str | None = None,
            path: list[str | int] | None = None,
            offset: int = 0,
        ) -> dict[str, Any]:
            """Read a bounded page from the sanitized local diagnostic."""
            safe = self.safe_arguments({
                "ref": ref,
                "path": path,
                "offset": offset,
            })
            if safe is None:
                return self._error_result()
            try:
                value = self.resolve(safe["ref"], safe["path"])
                direct = {"ref": safe["ref"], "path": safe["path"], "value": value}
                result = {"status": "success", "content": [{"json": direct}]}
                if len(json.dumps(result, allow_nan=False)) <= _RESULT_BUDGET_BYTES:
                    if safe["offset"] != 0:
                        return self._error_result()
                    page = direct
                else:
                    serialized = payload_text(value)
                    start = safe["offset"]
                    if start >= len(serialized):
                        return self._error_result()
                    low, high, best = start + 1, min(len(serialized), start + PAGE_BYTES), start
                    while low <= high:
                        candidate_end = (low + high) // 2
                        candidate = {
                            "ref": safe["ref"], "path": safe["path"], "serialized": serialized[start:candidate_end],
                            "offset": start, "next_offset": candidate_end if candidate_end < len(serialized) else None,
                            "total_chars": len(serialized),
                        }
                        wrapped = {"status": "success", "content": [{"json": candidate}]}
                        if len(json.dumps(wrapped, allow_nan=False)) > _RESULT_BUDGET_BYTES:
                            high = candidate_end - 1
                        else:
                            best = candidate_end
                            low = candidate_end + 1
                    if best == start:
                        return self._error_result()
                    page = {
                        "ref": safe["ref"], "path": safe["path"], "serialized": serialized[start:best],
                        "offset": start, "next_offset": best if best < len(serialized) else None,
                        "total_chars": len(serialized),
                    }
                return {"status": "success", "content": [{"json": page}]}
            except (KeyError, ValueError, TypeError, RecursionError):
                return self._error_result()

        self.tool = inspect_diagnostic_evidence

    @staticmethod
    def _error_result() -> dict[str, Any]:
        return {"status": "error", "content": [{"json": {"error": _FIXED_ERROR}}]}

    def safe_arguments(self, args: Any) -> dict[str, Any] | None:
        """Normalize valid selectors; discard malformed model arguments before history."""
        if not isinstance(args, dict) or set(args) - {"ref", "path", "offset"}:
            return None
        ref = args.get("ref")
        if not isinstance(ref, str) or not _REF.fullmatch(ref):
            return None
        path = args.get("path", [])
        if (not isinstance(path, list) or len(path) > 32
                or any(type(part) not in (str, int) for part in path)):
            return None
        offset = args.get("offset", 0)
        if type(offset) is not int or not 0 <= offset <= MAX_OFFSET:
            return None
        try:
            self.resolve(ref, path)
        except (KeyError, ValueError, TypeError, IndexError):
            return None
        return {"ref": ref, "path": list(path), "offset": offset}

    def resolve(self, ref: str, path: list[str | int]) -> Any:
        """Resolve a case or opaque reference and traverse a strict key/index path."""
        if not isinstance(ref, str) or not _REF.fullmatch(ref):
            raise ValueError("invalid diagnostic reference")
        if not isinstance(path, list) or len(path) > 32:
            raise ValueError("invalid diagnostic path")
        if ref == self.diagnostic.get("case_ref"):
            value: Any = self.diagnostic
        else:
            aliases = (
                ("F-", "facts", "finding_ref"), ("E-", "evidence", "evidence_ref"),
                ("R-", "resources", "resource_ref"), ("REL-", "architecture", "relationship_ref"),
            )
            for prefix, section, field in aliases:
                if ref.startswith(prefix):
                    rows = self.diagnostic.get(section)
                    if section == "architecture" and not isinstance(rows, list):
                        rows = rows.get("relationships") if isinstance(rows, dict) else None
                    if isinstance(rows, list):
                        value = next((row for row in rows if isinstance(row, dict) and row.get(field) == ref), None)
                        if value is not None:
                            break
                    raise KeyError(ref)
            else:
                raise KeyError(ref)

        for part in path:
            if isinstance(value, dict) and type(part) is str and part in value:
                value = value[part]
            elif isinstance(value, list) and type(part) is int and 0 <= part < len(value):
                value = value[part]
            else:
                raise KeyError(part)
        return value

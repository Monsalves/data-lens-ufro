"""Evidence model shared by the E6 collectors and static report."""

from collections import Counter, defaultdict
from datetime import timedelta
from hashlib import sha256
import math
import re
from uuid import uuid4

from .aws_reader import OPT_IN, utc_now
from .e6_catalog import CATALOG, CURRENT_VERSION, PILLARS
from .observations import KINDS
from .origin_rules import _parse_time

MEASURED, PARTIAL, UNKNOWN, NA = "MEASURED", "PARTIALLY_MEASURED", "NOT_MEASURED", "NOT_APPLICABLE"
STATES = (MEASURED, PARTIAL, UNKNOWN, NA)
PAGE_LIMIT = 100
SAMPLE_LIMIT = 10

_SECRET_FIELD = re.compile(r"(?:accesskeyid|secretaccesskey|sessiontoken|securitytoken|accesstoken|refreshtoken|authorization|password|clientsecret|apikey|credential)", re.I)
_SECRET_TEXT = re.compile(
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|(?i:\b(?:Bearer\s+|(?:aws[_ -]?)?"
    r"(?:secret[_ -]?access[_ -]?key|session[_ -]?token|password|client[_ -]?secret|api[_ -]?key)\s*[:=]\s*)[^\s,;]+)"
)


def safe(value):
    """Normalize only projected facts. Field names and values can contain untrusted text."""
    if isinstance(value, dict):
        return {safe(str(key)): "[omitido]" if _SECRET_FIELD.search(re.sub(r"[^a-z]", "", str(key).lower()))
                else safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [safe(item) for item in value]
    if isinstance(value, str):
        return _SECRET_TEXT.sub("[omitido]", value)
    if hasattr(value, "isoformat"):
        parsed = _parse_time(value)
        return parsed.isoformat() if parsed else value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def opaque(*parts):
    return sha256("\0".join(str(part) for part in parts).encode()).hexdigest()[:24]


def unique(items):
    return list(dict.fromkeys(items))


def aggregate(states):
    applicable = set(states) - {NA}
    if not applicable:
        return NA if states else UNKNOWN
    if applicable == {MEASURED}:
        return MEASURED
    return PARTIAL if applicable & {MEASURED, PARTIAL} else UNKNOWN


def reason(event):
    code = str((event or {}).get("code", "")).lower()
    if not code:
        return "NOT_ATTEMPTED"
    if code == "diagnosticresourceoutofscope":
        return "OUT_OF_SCOPE"
    if "pagination" in code:
        return "PAGINATION_INCOMPLETE"
    if "denied" in code or "unauthorized" in code or "forbidden" in code or code == "invalidaccessexception":
        return "ACCESS_DENIED"
    if "unsupported" in code or code in {"unknownserviceerror", "attributeerror", "unknownoperationexception"}:
        return "UNSUPPORTED_CAPABILITY"
    if "notfound" in code or code.startswith("nosuch"):
        return "RESOURCE_NOT_FOUND"
    return "API_ERROR"


class Probe:
    """Collect facts and indicators with the evidence from this unit's reads."""

    def __init__(self, scan, scopes, *initial_refs):
        self.scan, self.scopes = scan, list(dict.fromkeys(ref for ref in scopes if ref))
        self.reader = scan.reader
        self.mark = self.reader.mark()
        self.initial = list(initial_refs)
        self.indicators = []

    def api(self, service, operation, *, absent=(), key=None, region=None, **params):
        if not self.reader.opt_in and operation in OPT_IN.get(service, ()):
            self.scan.record_omitted_operation(service, operation, region=region, reason="OPT_IN_DISABLED")
            return None, "NOT_AUTHORIZED"
        mark = self.reader.mark()
        if key:
            result = self.reader.pages(service, operation, key, region=region,
                                       allow_partial=True, page_limit=PAGE_LIMIT, **params)
        else:
            result = self.reader.call(service, operation, region=region, **params)
        errors = self.reader.errors(mark)
        if key:
            for ref in self.reader.refs(mark):
                self.scan.pagination[ref] = self.scan.pagination.get(ref, True) and not errors
        if errors and errors[-1].get("code") in absent:
            return None, "ABSENT_CONFIRMED"
        if errors and key and result is not None:
            return result, "PAGINATION_INCOMPLETE"
        return result, reason(errors[-1]) if errors else None

    def add(self, key, value, *, issue=None, status=None, unit=None, n=None, d=None, coverage=None, mark=None):
        status = status or (MEASURED if value is not None or issue == "ABSENT_CONFIRMED" else UNKNOWN)
        self.indicators.append({
            "key": key, "status": status, "value": value, "unit": unit, "numerator": n, "denominator": d,
            "reason_codes": [issue or "FIELD_NOT_EXPOSED"] if issue or status == UNKNOWN else [],
            "evidence_refs": self.reader.refs(self.mark if mark is None else mark), "observed_at": utc_now(),
            "coverage": coverage,
        })
        return value

    def ratio(self, key, n, d, *, issue=None, coverage=None):
        problem = issue or ("ZERO_DENOMINATOR" if d == 0 else "INSUFFICIENT_EVIDENCE" if n is None or d is None else None)
        return self.add(key, 100 * n / d if not problem else None, issue=problem,
                        status=NA if problem == "ZERO_DENOMINATOR" else None,
                        unit="percent", n=n, d=d, coverage=coverage)

    def unit(self, mid, facts, *, identity=None, limitations=()):
        resources = self.scan.resources
        scope_refs = [ref for r in self.scopes for ref in resources[r]["evidence_refs"]]
        refs = unique(self.initial + scope_refs + self.reader.refs(self.mark))
        for indicator in self.indicators:
            indicator["evidence_refs"] = unique(self.initial + scope_refs + indicator["evidence_refs"])
        row = {"unit_id": "u-" + opaque(mid, identity or self.scopes), "scope_refs": self.scopes,
               "status": aggregate([i["status"] for i in self.indicators]), "facts": facts,
               "reason_codes": unique(r for i in self.indicators for r in i["reason_codes"]),
               "indicators": self.indicators, "evidence_refs": refs, "limitations": list(limitations)}
        self.scan.add_unit(mid, row)
        return row


def counts(rows):
    counter = Counter(row["status"] for row in rows)
    return {state.lower(): counter[state] for state in STATES}


def coverage(rows):
    by_status = counts(rows)
    total = len(rows) - by_status["not_applicable"]
    return {"measurements_total": len(rows), "status_counts": by_status, "applicable_or_unknown": total,
            "fully_measured_pct": 100 * by_status["measured"] / total if total else None}


class Scan:
    def __init__(self, snapshot, selected, days, reader):
        self.reader = reader
        self.selected = selected
        start = reader.started_at
        self.start = start
        self.window = {"from": (start - timedelta(days=days)).isoformat(), "to": start.isoformat()}
        self.region = snapshot.get("region")
        self.account = (snapshot.get("identity") or {}).get("account_id")
        self.report_id = snapshot.get("scan_id")
        self.scan_id = "SCAN-" + uuid4().hex
        self.resources, self.relationships, self.units = {}, {}, defaultdict(dict)
        self.cases = set()
        self.extra_evidence = {}
        self.pagination = {}
        self.enrichments = []
        self.omitted_operations = {}
        self.cache = {}

    def record_omitted_operation(self, service, operation, region=None, reason="OPT_IN_DISABLED"):
        resolved_region = region or getattr(self.reader, "region", None) or self.region
        key = (service, operation, resolved_region)
        if key not in self.omitted_operations:
            self.omitted_operations[key] = {
                "service": service,
                "operation": operation,
                "region": resolved_region,
                "reason": reason,
                "executed": False,
            }

    def resource(self, kind, service, identity, *, arn=None, name=None, region=None, account=None, refs=(), **attributes):
        if identity is None:
            return None
        rid = "r-" + opaque(self.account, kind, identity)
        if rid not in self.resources:
            self.resources[rid] = {"resource_id": rid, "type": kind, "service": service, "arn": arn,
                                   "name": name, "account_ref": account, "region": region,
                                   "attributes": attributes, "evidence_refs": list(refs)}
        else:
            self.resources[rid]["evidence_refs"] = unique(self.resources[rid]["evidence_refs"] + list(refs))
        return rid

    def edge(self, start, end, relation, refs=(), *, provenance="configuration", certainty="configured", reason=None):
        if not start:
            return
        rid = "rel-" + opaque(start, end, relation, provenance, certainty)
        self.relationships[rid] = {"relationship_id": rid, "from_resource_id": start, "to_resource_id": end,
                                   "relation_type": relation, "provenance": provenance, "certainty": certainty,
                                   "evidence_refs": list(refs), "reason": reason}

    def add_unit(self, mid, unit):
        if mid not in self.selected:
            return
        previous = self.units[mid].setdefault(unit["unit_id"], unit)
        if previous is not unit:
            for key in ("scope_refs", "evidence_refs"):
                previous[key] = unique(previous[key] + unit[key])

    def evidence(self, event, evidence_id=None):
        code = event.get("code") or event.get("error_code")
        if event.get("ok") is True:
            outcome = "success"
        elif reason({"code": code}) == "ACCESS_DENIED":
            outcome = "access_denied"
        elif reason({"code": code}) == "RESOURCE_NOT_FOUND":
            outcome = "not_found"
        elif reason({"code": code}) == "UNSUPPORTED_CAPABILITY":
            outcome = "unsupported"
        else:
            outcome = "error"
        return {"evidence_id": evidence_id or event["id"], "service": event.get("service", "unknown"),
                "operation": event.get("operation", "unknown"), "region": event.get("region"),
                "scope_refs": [], "queried_at": event.get("timestamp_utc"),
                "outcome": outcome, "request_id": event.get("request_id"), "error_code": code,
                "error_message": {
                    "access_denied": "AWS denegó el acceso a la operación.",
                    "not_found": "AWS indicó que el recurso o la configuración no se encontró.",
                    "unsupported": "La operación no está disponible en esta ruta.",
                    "error": "La consulta no pudo completarse."
                }.get(outcome),
                "pagination_complete": self.pagination.get(event.get("id")),
                "sample_size": event.get("sample_size") if event.get("operation") == "list_vectors" else None,
                "request_summary": event.get("parameters") or {}}

    def result(self, failure=None):
        measurements = []
        all_units = []
        relationships = list(self.relationships.values())
        for mid, (pillar, title, original) in CATALOG.items():
            if mid not in self.selected:
                continue
            units = list(self.units[mid].values())
            if mid in {"CAL-08", "SEG-04"}:
                for unit in units:
                    facts = unit["facts"]
                    ref = facts.get("index_ref") or facts.get("storage_ref") if mid == "CAL-08" else facts.get("role_ref")
                    if ref:
                        inputs = {rel["from_resource_id"] for rel in relationships if rel["to_resource_id"] == ref and
                                  rel["relation_type"] in {"uses_index", "uses_vector_storage", "uses_role"}}
                        facts["shared_resource" if mid == "CAL-08" else "shared_role"] = len(inputs) > 1
            if mid == "VIS-05-M02":
                for unit in units:
                    linked = unit["facts"].get("linked_ingestion_window_ref")
                    if linked:
                        linked["unit_ids"] = [r["unit_id"] for r in self.units["CAL-07"].values()
                                              if r["scope_refs"][0] in unit["scope_refs"]]
            all_units.extend(units)
            summary = {"unit_count": len(units), "units_status_counts": counts(units)}
            if mid == "RES-01-M01":
                eligible = [u["facts"] for u in units if u["facts"].get("tag_support") is True]
                queried = [f for f in eligible if f.get("tags_read")]
                tagged = sum(f["custom_tag_count"] > 0 for f in queried)
                summary.update(eligible_resources=len(eligible), queried_resources=len(queried),
                               tagged_resources=tagged, untagged_resources=len(queried) - tagged,
                               ownership_hint_resources=sum(bool(f["ownership_candidates"]) for f in queried),
                               tagging_pct=100 * tagged / len(queried) if queried else None,
                               query_coverage_pct=100 * len(queried) / len(eligible) if eligible else None)
                summary["coverage_reason_codes"] = (["ZERO_DENOMINATOR"] if not queried else [])
                summary["tagging_denominator"] = len(queried)
                summary["query_coverage_denominator"] = len(eligible)
            if mid == "VIS-02-M01":
                resource_facts = [u["facts"] for u in units if u["facts"].get("field_support")]
                queried = sum(f.get("additional_present_count") is not None for f in resource_facts)
                populated = sum(bool(f.get("additional_present_count")) for f in resource_facts)
                summary.update(eligible_descriptive_resources=len(resource_facts), queried_descriptive_resources=queried,
                               resources_with_additional_fields=populated, resources_with_only_basic_fields=queried-populated,
                               descriptive_fields_pct=100 * populated / queried if queried else None,
                               descriptive_pct_numerator=populated, descriptive_pct_denominator=queried)
            if mid == "CUM-02":
                locations = [loc for u in units for loc in (u["facts"].get("locations") or [])]
                roles = sorted({loc["role"] for loc in locations})
                summary["locations_by_role"] = {
                    role: {"regions": sorted({loc["region"] for loc in locations if loc["role"] == role and loc["region"]}),
                           "countries": sorted({loc["country"] for loc in locations if loc["role"] == role and loc["country"]}),
                           "unresolved_count": len({loc["resource_ref"] for loc in locations
                                                    if loc["role"] == role and not loc["region"]})}
                    for role in roles
                }
            measurements.append({"measurement_id": mid, "pillar": pillar, "title": title, "original_ids": list(original),
                                 "status": aggregate([u["status"] for u in units]),
                                 "reason_codes": unique(r for u in units for r in u["reason_codes"]) if units else
                                 [failure or "UNKNOWN_APPLICABILITY"],
                                 "units": units, "summary": summary,
                                 "evidence_refs": unique(r for u in units for r in u["evidence_refs"]),
                                 "limitations": unique(l for u in units for l in u["limitations"]),
                                 "practice_refs": unique(p for oid in original for p in KINDS.get(oid, ([], []))[0])})
        evidence = {**self.extra_evidence, **{e["id"]: self.evidence(e) for e in self.reader.evidence}}
        for item in [*self.resources.values(), *self.relationships.values(), *all_units, *self.enrichments]:
            scope = item.get("scope_refs") or [item.get(k) for k in ("resource_id", "from_resource_id", "to_resource_id")]
            for ref in item["evidence_refs"]:
                event = evidence[ref]
                event["scope_refs"] = unique(event["scope_refs"] + [r for r in scope if r])
        summary = coverage(measurements)
        summary.update(by_pillar=[{"pillar": pillar, **coverage([m for m in measurements if m["pillar"] == pillar])}
                                  for pillar in PILLARS], units_status_counts=counts(all_units),
                       enrichments_status_counts=counts(self.enrichments))
        incomplete = any(m["status"] in {UNKNOWN, PARTIAL} for m in measurements)
        return safe({
            "schema_version": CURRENT_VERSION[0], "catalog_version": CURRENT_VERSION[1], "scan_id": self.scan_id,
            "started_at": self.start, "finished_at": utc_now(),
            "scan_status": "failed" if failure else "partial" if incomplete else "completed",
            "scope": {"account_ref": self.account, "regions": sorted({r["region"] for r in self.resources.values() if r["region"]}
                                                                  | ({self.region} if self.region else set())),
                      "selected_cases": sorted(self.cases), "discovery_report_id": self.report_id,
                      "source_format": "MULTIFORMAT", "history_window": self.window, "selection": list(self.selected)},
            "resources": list(self.resources.values()), "relationships": list(self.relationships.values()),
            "measurements": measurements, "enrichments": self.enrichments, "evidence": list(evidence.values()),
            "summary": summary,
            "limitations": ["Población de KB y fuentes delimitada por E5. Las consultas describen el estado observable.",
                            f"Hasta {PAGE_LIMIT} páginas por listado. Las muestras no se extrapolan.",
                            "Las claves de documentos se representan por referencias opacas. Los valores de tags y metadatos personalizados se omiten.",
                            *([f"Escaneo detenido: {failure}."] if failure else [])],
            **({"omitted_operations": list(self.omitted_operations.values())} if self.omitted_operations else {}),
        })

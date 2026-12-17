"""Deterministic E6 evidence adapter and leak scanner for Data Lens recommendations (R3).

Projects an immutable E6 snapshot into the sanitized payload expected by
``data_lens_prompt_v1.0.json`` (``input_contract``) while maintaining an
internal ``ReferenceMap`` for backend resolution and enforcing strict
non-leakage invariants.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from html import unescape
from ipaddress import IPv6Address
from hashlib import sha256
import json
import re
from typing import Any
from unicodedata import normalize
from urllib.parse import unquote

from backend.assessment.e6_catalog import CATALOG
from backend.assessment.e6_export_schema import PUBLIC_TOKENS
from backend.assessment.e6_public_aws import SDK_SERVICES, aws_operations, aws_regions
from backend.assessment.e6_sanitize import (
    ALL_OFFICIAL_AWS_METRICS,
    AWS_METRIC_NAMESPACES,
    AWS_OFFICIAL_METRICS_BY_NAMESPACE,
    NORMALIZED_FAILURE_REASON_CATEGORIES,
    PRIVATE_SPELLING,
    _format_json_path,
    _normalize_json_path,
    classify_audit_category,
    sanitize_report,
)

EVIDENCE_ADAPTER_VERSION = "1.3"
_SANITIZED_METRIC_ALIAS_RE = re.compile(r"^metrica-\d{4,}$")
_PUBLIC_ACCESS_BLOCK_FLAGS: frozenset[str] = frozenset({
    "BlockPublicAcls",
    "IgnorePublicAcls",
    "BlockPublicPolicy",
    "RestrictPublicBuckets",
})


RETIRED_ENRICHMENT_IDS: frozenset[str] = frozenset({
    "OBS-SECURITY-HUB-FINDINGS",
    "OBS-KB-RETRIEVE-IDENTITIES",
})

CONFIG_OMISSION_REASON_CODES: frozenset[str] = frozenset({
    "NOT_AUTHORIZED",
    "OPT_IN_DISABLED",
    "SKIPPED_BY_CONFIG",
    "OPT_IN_NOT_ENABLED",
    "OPT_IN_REQUIRED",
    "NOT_REQUESTED",
    "CONFIG_OMITTED",
    "NOT_CONFIGURED_FOR_SCAN",
})

_ACCESS_OR_ABSENCE_REASON_CODES: frozenset[str] = frozenset({
    "ACCESS_DENIED",
    "ACCESS_DENIED_EXCEPTION",
    "UNAUTHORIZED",
    "PERMISSION_DENIED",
    "FORBIDDEN",
    "ABSENT_CONFIRMED",
})

_AWS_ACCESS_DENIED_ERROR_CODES: frozenset[str] = frozenset({
    "ACCESSDENIED",
    "ACCESSDENIEDEXCEPTION",
    "UNAUTHORIZEDOPERATION",
    "UNAUTHORIZEDEXCEPTION",
    "FORBIDDEN",
    "FORBIDDENEXCEPTION",
    "INVALIDACCESSEXCEPTION",
})

_SAFE_OPERATION_NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,128}$")


KB_MODALITIES: frozenset[str] = frozenset({
    "VECTOR",
    "KENDRA",
    "SQL",
    "MANAGED",
    "UNKNOWN",
})

VECTOR_STORE_TYPES: frozenset[str] = frozenset({
    "AOSS",
    "S3_VECTORS",
    "MANAGED",
    "PINECONE",
    "REDIS",
    "RDS",
    "UNKNOWN",
})

_VECTOR_STORE_NORMALIZATION: dict[str, str] = {
    "AOSS": "AOSS",
    "OPENSEARCH_SERVERLESS": "AOSS",
    "S3_VECTORS": "S3_VECTORS",
    "MANAGED": "MANAGED",
    "PINECONE": "PINECONE",
    "REDIS": "REDIS",
    "REDIS_ENTERPRISE_CLOUD": "REDIS",
    "RDS": "RDS",
}

_ALLOWED_RESOURCE_ATTRIBUTES: frozenset[str] = frozenset({
    "freshly_verified",
    "connector_type",
    "kb_modality",
    "vector_store_type",
    "source_type",
    "storage_type",
})

_FORBIDDEN_VALUE_KEYS: frozenset[str] = frozenset({
    "name",
    "display_name",
    "description",
    "arn",
    "account",
    "account_id",
    "account_ref",
    "owner_account_ref",
    "external_account_refs",
    "evaluated_account_id",
    "native_id",
    "prefix",
    "prefixes",
    "prefix_filter",
    "prefix_filters",
    "source_prefixes",
    "object_prefixes",
    "objectPrefixes",
    "tags",
    "custom_tag_keys",
    "aws_generated_tag_keys",
    "custom_metadata_keys",
    "custom_metadata_values",
    "tags_read_values",
    "value_preview",
    "params",
    "raw",
    "request_summary",
    "error_message",
    "status_reason",
    "failure_reasons",
    "last_delivery_error",
    "last_cloudwatch_delivery_error",
    "scope_condition_values",
    "document_ref",
    "document_key",
    "source_key",
    "pdf_key",
    "pdf",
    "sidecar_key",
    "metadata_key",
    "metadata_json",
    "sid",
    "key_id",
    "KMSMasterKeyID",
    "bucket_name",
    "s3_uri",
    "uri",
    "credentials",
    "secret",
    "password",
    "authorization",
    "access_key",
    "api_key",
    "token",
})

_ACCESS_KEY_ID = r"(?:AKIA|ASIA)[A-Z0-9]{16}"
_BEARER_TOKEN = r"(?i:bearer)\s+[A-Za-z0-9._~+/=-]{8,}"
_SECRET_VALUE = (
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|(?i:bearer)\s+(?=[A-Za-z0-9._~+/=-]*[0-9_~+/=-]|[A-Za-z0-9._~+/=-]{16})[A-Za-z0-9._~+/=-]{8,}"
    r"|://[^\s/@:]+:[^\s/@]+@"
    r"""|(?i:authorization)["']?\s*[:=]\s*["']?(?i:basic)\s+[A-Za-z0-9+/=]{8,}"""
)
_SECRET_PATTERN = re.compile("|".join((r"(?:AIDA|AROA)[A-Z0-9]{16}", _ACCESS_KEY_ID, _SECRET_VALUE, _BEARER_TOKEN)))
_ACCOUNT_12_PATTERN = re.compile(r"(?<![0-9])[0-9]{12}(?![0-9])")
_ARN_PATTERN = re.compile(r"arn:aws[a-z0-9-]*:[a-z0-9-]+:[a-z0-9-]*:[0-9*]*:[^\s\"',}\]]+", re.IGNORECASE)
_S3_URI_PATTERN = re.compile(r"s3://[^\s\"',}\]]+", re.IGNORECASE)
_PUBLIC_FOUNDATION_MODEL_ARN = re.compile(
    r"^arn:aws:bedrock:[a-z0-9-]+::foundation-model/[A-Za-z0-9._:-]+$"
)
_OPAQUE_SCOPE_REF_PATTERN = re.compile(r"^(?:R|C)-\d{3,}$")
_INTERNAL_OPAQUE_REF_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])(?:(?:R|F|E|U|REL|C|PB)-\d+|acct-ext-\d+)(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)
_PRIVATE_IP_PATTERN = re.compile(
    r"(?<![0-9.])(?:"
    r"10\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)"
    r"|172\.(?:1[6-9]|2\d|3[01])\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)"
    r"|192\.168\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)"
    r"|127\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)"
    r"|169\.254\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)"
    r")(?![0-9.])"
)
_EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
_LOCAL_PATH_PATTERN = re.compile(
    r"(?:(?<![A-Za-z0-9_])/(?:home|etc|var|tmp|Users|root)/|(?<![A-Za-z0-9_])[A-Za-z]:\\)",
    re.IGNORECASE,
)
_URL_SCHEME_PATTERN = re.compile(r"https?://", re.IGNORECASE)
_GROUPED_ACCOUNT_PATTERN = re.compile(r"(?<![0-9])(?:[0-9]{4}[ -]){2}[0-9]{4}(?![0-9])")
_PRIVATE_NETWORK_PATTERN = re.compile(
    r"(?<![\w:])(?:fc[0-9a-f]{2}|fd[0-9a-f]{2}|fe[89ab][0-9a-f]):[0-9a-f:]+"
    r"|(?<![\w:])::1(?![\w:])|\b[\w.-]+\.(?:internal|localhost|localdomain|local)\b",
    re.IGNORECASE,
)
_CREDENTIAL_ASSIGNMENT = re.compile(
    r"\b(?:api[ _-]?key|password|(?:aws[ _-]?)?secret[ _-]?access[ _-]?key|"
    r"(?:aws[ _-]?)?session[ _-]?token|client[ _-]?secret|authorization|x-amz-(?:signature|security-token))"
    r"[\"'\x60]?\s*[:=]\s*[\"'\x60]?[A-Za-z0-9._~+/=-]{6,}",
    re.IGNORECASE,
)
_GENERIC_AWS_QUERY_TERMS: frozenset[str] = frozenset(
    {s.lower() for s in SDK_SERVICES}
    | {t.lower() for t in PUBLIC_TOKENS if isinstance(t, str)}
    | {
        "aws", "amazon", "bedrock", "s3", "kms", "iam", "opensearch", "aoss",
        "cloudtrail", "cloudwatch", "guardduty", "macie", "backup", "kendra",
        "rds", "lambda", "vpc", "tls", "ssl", "rag", "llm", "vector", "vectors",
        "knowledge", "base", "bucket", "index", "policy", "role", "logs",
        "metrics", "encryption", "ingestion", "metadata", "chunking", "parsing",
        "data", "keys", "user", "test", "access", "storage", "security", "docs",
        "default", "region", "account", "audit",
    }
)


class SensitiveLeakError(ValueError):
    """Raised when deterministic leak scanning detects protected data in a payload."""

    def __init__(self, message, *, rule="protected_pattern"):
        super().__init__(message)
        self.rule = rule


def _spelling_rule(match):
    if "@" in match[0]:
        return "email"
    return "ipv4" if match[0][0].isdigit() else "credential_pattern"


@dataclass(frozen=True)
class FindingMetadata:
    """Backend-only metadata linking an opaque finding_ref to its original E6 unit."""

    finding_ref: str
    measurement_id: str
    unit_id: str
    original_scope_refs: tuple[str, ...]
    original_evidence_refs: tuple[str, ...]
    pillar: str
    status: str


@dataclass
class ReferenceMap:
    """Backend-only mapping between opaque prompt references and original E6 IDs.

    Must never be serialized into the LLM prompt.
    """

    resource_by_ref: dict[str, str] = field(default_factory=dict)
    finding_by_ref: dict[str, FindingMetadata] = field(default_factory=dict)
    evidence_by_ref: dict[str, str] = field(default_factory=dict)
    finding_evidence_refs: dict[str, set[str]] = field(default_factory=dict)
    case_by_ref: dict[str, str] = field(default_factory=dict)
    relationship_by_ref: dict[str, str] = field(default_factory=dict)
    unit_by_ref: dict[str, str] = field(default_factory=dict)
    external_account_by_ref: dict[str, str] = field(default_factory=dict)
    policy_by_ref: dict[str, str] = field(default_factory=dict)


@dataclass
class AdaptedCase:
    """Adapted E6 snapshot ready for structured retrieval and prompt assembly."""

    payload: dict[str, Any]
    reference_map: ReferenceMap
    catalog_version: str | None = None
    scan_status: str | None = None
    source_format: str | None = None
    kb_profiles: dict[str, dict[str, str]] = field(default_factory=dict)
    adapter_audit: dict[str, Any] | None = None
    measurement_results: list[dict[str, Any]] = field(default_factory=list)
    resource_links: dict[str, list[str]] = field(default_factory=dict)


def _normalize_kb_modality(value: Any) -> str:
    if not isinstance(value, str):
        return "UNKNOWN"
    upper = value.strip().upper()
    return upper if upper in KB_MODALITIES else "UNKNOWN"


def _normalize_vector_store(value: Any) -> str:
    if not isinstance(value, str):
        return "UNKNOWN"
    upper = value.strip().upper()
    return _VECTOR_STORE_NORMALIZATION.get(upper, "UNKNOWN")


def _extract_kb_profiles(
    sanitized: Mapping[str, Any],
    res_alias_to_ref: Mapping[str, str],
) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    """Detect KB modality and vector store type strictly from E6 evidence."""
    resources_by_ref: dict[str, Mapping[str, Any]] = {}
    kb_refs: list[str] = []
    store_type_by_res_ref: dict[str, str] = {}

    for res in sanitized["resources"]:
        ref = res_alias_to_ref[res["resource_id"]]
        resources_by_ref[ref] = res
        rtype = res.get("type")
        service = res.get("service")
        if rtype == "knowledge_base":
            kb_refs.append(ref)
        elif rtype == "aoss_collection" or service == "opensearchserverless":
            store_type_by_res_ref[ref] = "AOSS"
        elif rtype == "vector_bucket" or service == "s3vectors":
            store_type_by_res_ref[ref] = "S3_VECTORS"

    kb_profiles: dict[str, dict[str, str]] = {
        kb_ref: {"kb_modality": "UNKNOWN", "vector_store_type": "UNKNOWN"}
        for kb_ref in kb_refs
    }

    # Signal 1: typed facts from VIS-04-M01 and CAL-08 (and any unit carrying kb_type/storage_type)
    for measurement in sanitized["measurements"]:
        for unit in measurement["units"]:
            facts = unit.get("facts")
            if not isinstance(facts, Mapping):
                continue

            unit_scope_refs = [
                res_alias_to_ref[rid]
                for rid in (unit.get("scope_refs") or [])
                if rid in res_alias_to_ref
            ]
            kb_ref_raw = facts.get("kb_ref")
            target_kbs: list[str] = []
            if isinstance(kb_ref_raw, str) and kb_ref_raw in res_alias_to_ref:
                mapped = res_alias_to_ref[kb_ref_raw]
                if mapped in kb_profiles:
                    target_kbs.append(mapped)
            if not target_kbs:
                target_kbs = [r for r in unit_scope_refs if r in kb_profiles]

            kb_modality = _normalize_kb_modality(facts.get("kb_type"))
            storage_type = _normalize_vector_store(facts.get("storage_type"))
            storage_ref_raw = facts.get("storage_ref")
            storage_ref = (
                res_alias_to_ref.get(storage_ref_raw)
                if isinstance(storage_ref_raw, str)
                else None
            )

            if storage_ref and storage_type != "UNKNOWN":
                store_type_by_res_ref[storage_ref] = storage_type

            for kb_ref in target_kbs:
                if kb_modality != "UNKNOWN":
                    kb_profiles[kb_ref]["kb_modality"] = kb_modality
                if storage_type != "UNKNOWN":
                    kb_profiles[kb_ref]["vector_store_type"] = storage_type
                    if storage_type == "MANAGED" and kb_profiles[kb_ref]["kb_modality"] == "UNKNOWN":
                        kb_profiles[kb_ref]["kb_modality"] = "MANAGED"
                    elif (
                        storage_type in {"AOSS", "S3_VECTORS", "PINECONE", "REDIS", "RDS"}
                        and kb_profiles[kb_ref]["kb_modality"] == "UNKNOWN"
                    ):
                        kb_profiles[kb_ref]["kb_modality"] = "VECTOR"

    # Signal 2: relationships linking a KB to its vector storage or index
    for rel in sanitized["relationships"]:
        from_ref = res_alias_to_ref.get(rel.get("from_resource_id", ""))
        to_ref = res_alias_to_ref.get(rel.get("to_resource_id", ""))
        rel_type = rel.get("relation_type")
        if from_ref in kb_profiles and to_ref and rel_type in {"uses_vector_storage", "uses_index"}:
            inferred_store = store_type_by_res_ref.get(to_ref, "UNKNOWN")
            if inferred_store != "UNKNOWN" and kb_profiles[from_ref]["vector_store_type"] == "UNKNOWN":
                kb_profiles[from_ref]["vector_store_type"] = inferred_store
            if (
                inferred_store in {"AOSS", "S3_VECTORS", "PINECONE", "REDIS", "RDS"}
                and kb_profiles[from_ref]["kb_modality"] == "UNKNOWN"
            ):
                kb_profiles[from_ref]["kb_modality"] = "VECTOR"

    # If a KB is explicitly MANAGED and vector_store_type is still UNKNOWN, reflect MANAGED
    for kb_ref, profile in kb_profiles.items():
        if profile["kb_modality"] == "MANAGED" and profile["vector_store_type"] == "UNKNOWN":
            profile["vector_store_type"] = "MANAGED"

    return kb_profiles, store_type_by_res_ref


def _sanitize_string_value(value: str, alias_to_opaque: Mapping[str, str]) -> str | None:
    if value in alias_to_opaque:
        return alias_to_opaque[value]
    if _SECRET_PATTERN.search(value) or PRIVATE_SPELLING.search(value):
        return None
    if _S3_URI_PATTERN.search(value):
        return None
    if _ARN_PATTERN.search(value):
        if _PUBLIC_FOUNDATION_MODEL_ARN.fullmatch(value):
            return value
        return None
    if _ACCOUNT_12_PATTERN.search(value):
        return None
    return value


def _record_adapter_event(
    audit_events: list[dict[str, Any]] | None,
    *,
    path: tuple[str, ...],
    field: str | None,
    transformation_type: str,
    sensitivity_class: str,
    rule: str,
    reason: str,
    measurement_id: str | None = None,
    original_value: Any = None,
    result_value: Any = None,
) -> None:
    if audit_events is None:
        return
    data_classification = {
        "A": "technical_public_or_synthetic",
        "B": "identifying_private",
        "C": "sensitive",
    }.get(sensitivity_class, "unknown_unclassified")
    entry: dict[str, Any] = {
        "stage": "evidence_adapter",
        "path": _format_json_path(path),
        "normalized_path": _normalize_json_path(path),
        "measurement_id": measurement_id,
        "field": field if field is not None else (str(path[-1]) if path else None),
        "transformation_type": transformation_type,
        "sensitivity_class": sensitivity_class,
        "reason": reason,
        "rule": rule,
        "data_classification": data_classification,
        "original_value": original_value if sensitivity_class == "A" else None,
        "result_value": result_value,
    }
    entry["audit_category"] = classify_audit_category(entry)
    if sensitivity_class != "A":
        entry["original_value_omitted_reason"] = (
            "sensitive_or_private_data_never_exported"
            if sensitivity_class == "C"
            else "identifying_private_data_omitted"
        )
    audit_events.append(entry)


def _is_allowed_metric_name(value: Any, parent_obj: Mapping[str, Any]) -> bool:
    if not isinstance(value, str) or not value:
        return False
    if (
        _SECRET_PATTERN.search(value)
        or PRIVATE_SPELLING.search(value)
        or _S3_URI_PATTERN.search(value)
        or _ARN_PATTERN.search(value)
        or _ACCOUNT_12_PATTERN.search(value)
    ):
        return False
    if _SANITIZED_METRIC_ALIAS_RE.fullmatch(value):
        return True
    ns = parent_obj.get("namespace")
    if isinstance(ns, str) and ns in AWS_METRIC_NAMESPACES:
        return value in AWS_OFFICIAL_METRICS_BY_NAMESPACE.get(ns, ALL_OFFICIAL_AWS_METRICS)
    return value in ALL_OFFICIAL_AWS_METRICS


def _clean_values(
    obj: Any,
    alias_to_opaque: Mapping[str, str],
    *,
    path: tuple[str, ...] = (),
    measurement_id: str | None = None,
    audit_events: list[dict[str, Any]] | None = None,
    external_account_map: dict[str, str] | None = None,
    boundary_ref_map: dict[str, str] | None = None,
) -> Any:
    """Recursively sanitize nested fact/indicator values while preserving nulls, booleans and numbers."""
    if obj is None or isinstance(obj, bool) or isinstance(obj, (int, float)):
        return obj
    if isinstance(obj, str):
        if obj in alias_to_opaque:
            mapped = alias_to_opaque[obj]
            _record_adapter_event(
                audit_events,
                path=path,
                field=path[-1] if path else None,
                transformation_type="technical_value_transformed",
                sensitivity_class="B",
                rule="OPAQUE_REFERENCE_MAP",
                reason="Referencia sanitizada proyectada a identificador opaco del prompt.",
                measurement_id=measurement_id,
                result_value=mapped,
            )
            return mapped
        cleaned_str = _sanitize_string_value(obj, alias_to_opaque)
        if cleaned_str is None:
            _record_adapter_event(
                audit_events,
                path=path,
                field=path[-1] if path else None,
                transformation_type="adapter_omitted",
                sensitivity_class="C",
                rule="ADAPTER_STRING_REDACTED",
                reason="Cadena con patrón sensible/privado omitida en el adaptador de evidencias.",
                measurement_id=measurement_id,
                result_value=None,
            )
        return cleaned_str
    if isinstance(obj, list):
        cleaned_list: list[Any] = []
        for idx, item in enumerate(obj):
            if item is None:
                cleaned_list.append(None)
                continue
            cleaned_item = _clean_values(
                item,
                alias_to_opaque,
                path=path + (str(idx),),
                measurement_id=measurement_id,
                audit_events=audit_events,
                external_account_map=external_account_map,
                boundary_ref_map=boundary_ref_map,
            )
            if cleaned_item is not None:
                cleaned_list.append(cleaned_item)
        return cleaned_list
    if isinstance(obj, Mapping):
        cleaned_dict: dict[str, Any] = {}
        in_metrics_item = len(path) >= 2 and path[-2] == "metrics"
        in_jobs_item = len(path) >= 2 and path[-2] == "jobs"
        in_public_access_block = bool(path) and path[-1] == "public_access_block"
        for key, val in obj.items():
            if not isinstance(key, str):
                continue
            child_path = path + (key,)
            # Contextual exception 1 (H03): allow official AWS metric name or sanitized metrica-XXXX exclusively under metrics[]
            if key == "name" and in_metrics_item:
                if _is_allowed_metric_name(val, obj):
                    cleaned_dict[key] = val
                    continue
                _record_adapter_event(
                    audit_events,
                    path=child_path,
                    field=key,
                    transformation_type="adapter_omitted",
                    sensitivity_class="B",
                    rule="FORBIDDEN_VALUE_KEY",
                    reason="Valor de 'name' en metrics[] no es métrica oficial AWS ni alias sanitizado.",
                    measurement_id=measurement_id,
                    result_value=None,
                )
                continue
            # Contextual exception 2 (H15): allow public Bedrock foundation model ARNs on model_arn / model_refs[].arn
            if (
                key in {"model_arn", "embedding_model_arn", "parsing_model_arn"}
                or (key == "arn" and "model_refs" in path)
            ) and isinstance(val, str) and _PUBLIC_FOUNDATION_MODEL_ARN.fullmatch(val):
                cleaned_dict[key] = val
                continue
            # Contextual exception 3 (R1.4 / H06): preserve SEG-03 public_access_block.account boolean flags only
            if key == "account" and in_public_access_block:
                if val is None:
                    cleaned_dict[key] = None
                    continue
                if isinstance(val, Mapping):
                    cleaned_pab: dict[str, Any] = {}
                    for pab_key, pab_val in val.items():
                        if pab_key in _PUBLIC_ACCESS_BLOCK_FLAGS and (pab_val is None or isinstance(pab_val, bool)):
                            cleaned_pab[pab_key] = pab_val
                    cleaned_dict[key] = cleaned_pab
                    continue
            # Contextual exception 4 (R1.4 / H06): project SEG-03 external_account_refs to opaque refs without 12-digit IDs
            if key == "external_account_refs":
                if val is None:
                    cleaned_dict[key] = None
                    continue
                if isinstance(val, list):
                    projected_accounts: list[str] = []
                    for idx, acct_alias in enumerate(val):
                        if not isinstance(acct_alias, str) or not acct_alias:
                            continue
                        if _SECRET_PATTERN.search(acct_alias) or PRIVATE_SPELLING.search(acct_alias):
                            continue
                        if external_account_map is not None:
                            if acct_alias not in external_account_map:
                                external_account_map[acct_alias] = f"acct-ext-{len(external_account_map) + 1:02d}"
                            opaque_acct = external_account_map[acct_alias]
                        else:
                            opaque_acct = f"acct-ext-{idx + 1:02d}"
                        projected_accounts.append(opaque_acct)
                        _record_adapter_event(
                            audit_events,
                            path=child_path + (str(idx),),
                            field=key,
                            transformation_type="technical_value_transformed",
                            sensitivity_class="B",
                            rule="OPAQUE_EXTERNAL_ACCOUNT_MAP",
                            reason="Referencia a cuenta externa proyectada a identificador opaco sin dígitos de cuenta.",
                            measurement_id=measurement_id,
                            result_value=opaque_acct,
                        )
                    cleaned_dict[key] = projected_accounts
                    continue
            # Contextual exception 5 (R1.4 / H06): project SEG-04 permissions_boundary_ref to opaque ref without ARN
            if key == "permissions_boundary_ref":
                if val is None:
                    cleaned_dict[key] = None
                    continue
                if isinstance(val, str) and val and not (_SECRET_PATTERN.search(val) or PRIVATE_SPELLING.search(val)):
                    if boundary_ref_map is not None:
                        if val not in boundary_ref_map:
                            boundary_ref_map[val] = f"PB-{len(boundary_ref_map) + 1:03d}"
                        opaque_boundary = boundary_ref_map[val]
                    else:
                        opaque_boundary = "PB-001"
                    _record_adapter_event(
                        audit_events,
                        path=child_path,
                        field=key,
                        transformation_type="technical_value_transformed",
                        sensitivity_class="B",
                        rule="OPAQUE_BOUNDARY_REF_MAP",
                        reason="Referencia de permissions boundary proyectada a identificador opaco sin ARN.",
                        measurement_id=measurement_id,
                        result_value=opaque_boundary,
                    )
                    cleaned_dict[key] = opaque_boundary
                    continue
            # Contextual exception 6 (R1.4 / H06): preserve strictly normalized failure categories under CAL-07 jobs[]
            if key == "failure_reasons" and in_jobs_item:
                if val is None:
                    cleaned_dict[key] = None
                    continue
                if isinstance(val, list):
                    cleaned_dict[key] = [
                        item for item in val
                        if isinstance(item, str) and item in NORMALIZED_FAILURE_REASON_CATEGORIES
                    ]
                    continue
            if key in _FORBIDDEN_VALUE_KEYS or key.endswith("_arn"):
                _record_adapter_event(
                    audit_events,
                    path=child_path,
                    field=key,
                    transformation_type="adapter_omitted",
                    sensitivity_class="C" if key in {"tags", "error_message", "request_summary", "value_preview", "description", "custom_metadata_values", "scope_condition_values"} else "B",
                    rule="ARN_KEY_STRIPPED" if key.endswith("_arn") else "FORBIDDEN_VALUE_KEY",
                    reason=f"Campo '{key}' omitido durante proyección de evidencia para el prompt.",
                    measurement_id=measurement_id,
                    result_value=None,
                )
                continue
            if val is None:
                cleaned_dict[key] = None
            else:
                cleaned_val = _clean_values(
                    val,
                    alias_to_opaque,
                    path=child_path,
                    measurement_id=measurement_id,
                    audit_events=audit_events,
                    external_account_map=external_account_map,
                    boundary_ref_map=boundary_ref_map,
                )
                cleaned_dict[key] = cleaned_val
        return cleaned_dict
    return None


def _has_non_empty_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, (dict, list, tuple, set, str)) and len(value) == 0:
        return False
    return True


def _has_access_denied_evidence(
    unit_or_fact: Mapping[str, Any],
    evidence_by_id: Mapping[str, Mapping[str, Any]] | None,
) -> bool:
    if not evidence_by_id:
        return False
    refs: list[str] = []
    for ref in unit_or_fact.get("evidence_refs") or ():
        if isinstance(ref, str) and ref:
            refs.append(ref)
    raw_indicators = unit_or_fact.get("indicators")
    if raw_indicators is None and isinstance(unit_or_fact.get("values"), Mapping):
        raw_indicators = unit_or_fact["values"].get("indicators")
    for ind in raw_indicators or ():
        if isinstance(ind, Mapping):
            for ref in ind.get("evidence_refs") or ():
                if isinstance(ref, str) and ref:
                    refs.append(ref)
    for ref in refs:
        ev = evidence_by_id.get(ref)
        if not isinstance(ev, Mapping):
            continue
        if str(ev.get("outcome") or "").strip().lower() == "access_denied":
            return True
        err_code = str(ev.get("error_code") or "").strip().upper()
        if err_code in _AWS_ACCESS_DENIED_ERROR_CODES:
            return True
    return False


def is_skipped_by_config(
    unit_or_fact: Mapping[str, Any],
    *,
    evidence_by_id: Mapping[str, Mapping[str, Any]] | None = None,
) -> bool:
    """Return True when a NOT_MEASURED unit/fact was omitted solely by scan configuration (opt-in)."""
    if not isinstance(unit_or_fact, Mapping):
        return False
    if str(unit_or_fact.get("status") or "").strip().upper() != "NOT_MEASURED":
        return False

    codes: set[str] = set()
    for rc in unit_or_fact.get("reason_codes") or ():
        if isinstance(rc, str) and rc.strip():
            codes.add(rc.strip().upper())

    raw_indicators = unit_or_fact.get("indicators")
    if raw_indicators is None and isinstance(unit_or_fact.get("values"), Mapping):
        raw_indicators = unit_or_fact["values"].get("indicators")
    for ind in raw_indicators or ():
        if isinstance(ind, Mapping):
            for rc in ind.get("reason_codes") or ():
                if isinstance(rc, str) and rc.strip():
                    codes.add(rc.strip().upper())

    if not codes:
        return False
    if codes & _ACCESS_OR_ABSENCE_REASON_CODES:
        return False
    if _has_access_denied_evidence(unit_or_fact, evidence_by_id):
        return False
    return bool(codes & CONFIG_OMISSION_REASON_CODES)


def _project_omitted_operations(raw_omitted: Any) -> list[dict[str, Any]]:
    """Sanitize and deduplicate opt-in omitted operations without private fields."""
    if not isinstance(raw_omitted, list):
        return []
    allowed_services = SDK_SERVICES | {"bedrock-agentcore-control", "unknown"}
    projected: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for entry in raw_omitted:
        if not isinstance(entry, Mapping):
            continue
        raw_service = entry.get("service")
        if not isinstance(raw_service, str) or raw_service.strip() not in allowed_services:
            continue
        service = raw_service.strip()
        raw_op = entry.get("operation")
        if not isinstance(raw_op, str) or not raw_op.strip():
            continue
        op_clean = raw_op.strip()
        if op_clean in aws_operations(service) or _SAFE_OPERATION_NAME_RE.fullmatch(op_clean):
            operation = op_clean
        else:
            continue
        raw_reason = str(entry.get("reason") or "OPT_IN_DISABLED").strip().upper()
        reason = raw_reason if raw_reason in CONFIG_OMISSION_REASON_CODES else "OPT_IN_DISABLED"
        key = (service, operation, reason)
        if key in seen:
            continue
        seen.add(key)
        projected.append({
            "service": service,
            "operation": operation,
            "reason": reason,
            "executed": False,
        })
    return projected


def _project_unit_values(
    unit: Mapping[str, Any],
    alias_to_opaque: Mapping[str, str],
    *,
    base_path: tuple[str, ...] = (),
    measurement_id: str | None = None,
    audit_events: list[dict[str, Any]] | None = None,
    external_account_map: dict[str, str] | None = None,
    boundary_ref_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Project unit facts and indicators preserving nulls, numerators and denominators."""
    projected_facts = _clean_values(
        unit.get("facts") or {},
        alias_to_opaque,
        path=base_path + ("facts",),
        measurement_id=measurement_id,
        audit_events=audit_events,
        external_account_map=external_account_map,
        boundary_ref_map=boundary_ref_map,
    )
    projected_indicators: list[dict[str, Any]] = []
    for ind_idx, ind in enumerate(unit.get("indicators") or []):
        if not isinstance(ind, Mapping):
            continue
        ind_path = base_path + ("indicators", str(ind_idx))
        ind_ev_refs = [
            alias_to_opaque[ref]
            for ref in (ind.get("evidence_refs") or [])
            if ref in alias_to_opaque
        ]
        projected_ind: dict[str, Any] = {
            "key": ind.get("key"),
            "status": ind.get("status"),
            "value": _clean_values(
                ind.get("value"),
                alias_to_opaque,
                path=ind_path + ("value",),
                measurement_id=measurement_id,
                audit_events=audit_events,
                external_account_map=external_account_map,
                boundary_ref_map=boundary_ref_map,
            ),
            "numerator": ind.get("numerator"),
            "denominator": ind.get("denominator"),
            "reason_codes": list(ind.get("reason_codes") or []),
            "evidence_refs": ind_ev_refs,
        }
        if ind.get("unit") is not None:
            projected_ind["unit"] = ind.get("unit")
        cleaned_coverage = _clean_values(
            ind.get("coverage"),
            alias_to_opaque,
            path=ind_path + ("coverage",),
            measurement_id=measurement_id,
            audit_events=audit_events,
            external_account_map=external_account_map,
            boundary_ref_map=boundary_ref_map,
        )
        if _has_non_empty_value(cleaned_coverage):
            projected_ind["coverage"] = cleaned_coverage
        if ind.get("observed_at") is not None:
            projected_ind["observed_at"] = ind.get("observed_at")
        projected_indicators.append(projected_ind)

    return {
        "facts": projected_facts if isinstance(projected_facts, dict) else {},
        "indicators": projected_indicators,
    }



def _validate_business_context(
    business_context: list[dict[str, Any]] | None,
    orig_res_to_ref: Mapping[str, str],
    valid_scope_refs: frozenset[str],
) -> list[dict[str, Any]]:
    if not business_context:
        return []
    if not isinstance(business_context, list):
        raise ValueError("business_context debe ser una lista de objetos o None.")

    validated: list[dict[str, Any]] = []
    for idx, item in enumerate(business_context):
        if not isinstance(item, Mapping):
            raise ValueError(f"business_context[{idx}] debe ser un diccionario.")
        key = item.get("key")
        provenance = item.get("provenance")
        value = item.get("value")
        raw_scope_refs = item.get("scope_refs", [])

        if not isinstance(key, str) or not key.strip():
            raise ValueError(f"business_context[{idx}].key debe ser texto no vacío.")
        if not isinstance(provenance, str) or not provenance.strip():
            raise ValueError(f"business_context[{idx}].provenance debe ser texto no vacío.")
        if not isinstance(raw_scope_refs, list):
            raise ValueError(f"business_context[{idx}].scope_refs debe ser una lista.")

        resolved_refs: list[str] = []
        for ref in raw_scope_refs:
            if not isinstance(ref, str):
                raise ValueError(f"business_context[{idx}].scope_refs contiene una referencia inválida.")
            if ref in orig_res_to_ref:
                resolved = orig_res_to_ref[ref]
            elif ref in valid_scope_refs and _OPAQUE_SCOPE_REF_PATTERN.fullmatch(ref):
                resolved = ref
            else:
                raise ValueError(
                    f"business_context[{idx}].scope_refs referencia un recurso fuera del alcance."
                )
            if resolved not in resolved_refs:
                resolved_refs.append(resolved)

        # Reject sensitive patterns explicitly in business context values
        serialized_entry = json.dumps({"key": key, "value": value, "provenance": provenance}, ensure_ascii=False)
        if (
            _SECRET_PATTERN.search(serialized_entry)
            or PRIVATE_SPELLING.search(serialized_entry)
            or _ARN_PATTERN.search(serialized_entry)
            or _S3_URI_PATTERN.search(serialized_entry)
            or _ACCOUNT_12_PATTERN.search(serialized_entry)
        ):
            raise SensitiveLeakError(
                f"business_context[{idx}] contiene patrones sensibles no permitidos."
            )

        validated.append({
            "key": key.strip(),
            "value": value,
            "provenance": provenance.strip(),
            "scope_refs": resolved_refs,
        })
    return validated


def _iter_string_values(node: Any):
    if isinstance(node, str):
        yield node
    elif isinstance(node, list):
        for item in node:
            yield from _iter_string_values(item)
    elif isinstance(node, Mapping):
        for val in node.values():
            yield from _iter_string_values(val)


def _collect_sensitive_literals(
    original_report: Mapping[str, Any],
) -> tuple[set[str], set[str], set[str]]:
    """Extract original accounts, strict sensitive substrings, and private resource names."""
    accounts: set[str] = set()
    strict_substrings: set[str] = set()
    private_names: set[str] = set()
    public_regions = set(aws_regions())

    def scan_accounts(node: Any) -> None:
        if isinstance(node, str):
            for match in _ACCOUNT_12_PATTERN.finditer(node):
                accounts.add(match.group())
        elif isinstance(node, list):
            for child in node:
                scan_accounts(child)
        elif isinstance(node, Mapping):
            for child in node.values():
                scan_accounts(child)

    scan_accounts(original_report)

    scan_id = original_report.get("scan_id")
    if isinstance(scan_id, str) and len(scan_id) >= 6:
        strict_substrings.add(scan_id)

    for res in original_report.get("resources") or []:
        if not isinstance(res, Mapping):
            continue
        for field_name in ("resource_id", "arn"):
            val = res.get(field_name)
            if (
                isinstance(val, str)
                and len(val) >= 5
                and val not in PUBLIC_TOKENS
                and val not in public_regions
            ):
                strict_substrings.add(val)
                if field_name == "arn" and val.startswith("arn:aws:s3:::"):
                    bucket = val.removeprefix("arn:aws:s3:::").split("/", 1)[0]
                    if len(bucket) >= 5 and bucket not in PUBLIC_TOKENS:
                        strict_substrings.add(bucket)
        name_val = res.get("name")
        if (
            isinstance(name_val, str)
            and len(name_val) >= 4
            and name_val not in PUBLIC_TOKENS
            and name_val not in public_regions
        ):
            private_names.add(name_val)

        attrs = res.get("attributes")
        if isinstance(attrs, Mapping):
            native_id = attrs.get("native_id")
            if isinstance(native_id, str) and len(native_id) >= 5 and native_id not in PUBLIC_TOKENS:
                strict_substrings.add(native_id)

    for rel in original_report.get("relationships") or []:
        if isinstance(rel, Mapping):
            rid = rel.get("relationship_id")
            if isinstance(rid, str) and len(rid) >= 5:
                strict_substrings.add(rid)

    for ev in original_report.get("evidence") or []:
        if isinstance(ev, Mapping):
            eid = ev.get("evidence_id")
            if isinstance(eid, str) and len(eid) >= 5:
                strict_substrings.add(eid)

    for meas in original_report.get("measurements") or []:
        if isinstance(meas, Mapping):
            for unit in meas.get("units") or []:
                if isinstance(unit, Mapping):
                    uid = unit.get("unit_id")
                    if isinstance(uid, str) and len(uid) >= 5:
                        strict_substrings.add(uid)

    def scan_private_fields(node: Any) -> None:
        if isinstance(node, Mapping):
            for key, val in node.items():
                if key in {
                    "prefix", "prefixes", "prefix_filter", "prefix_filters",
                    "source_prefixes", "object_prefixes", "objectPrefixes",
                    "document_key", "source_key", "pdf_key", "sidecar_key", "metadata_key",
                    "error_message", "status_reason", "description", "value_preview",
                }:
                    if isinstance(val, str) and len(val) >= 5 and val not in PUBLIC_TOKENS:
                        strict_substrings.add(val)
                    elif isinstance(val, list):
                        for entry in val:
                            if isinstance(entry, str) and len(entry) >= 5 and entry not in PUBLIC_TOKENS:
                                strict_substrings.add(entry)
                else:
                    scan_private_fields(val)
        elif isinstance(node, list):
            for item in node:
                scan_private_fields(item)

    scan_private_fields(original_report)
    return accounts, strict_substrings, private_names


def assert_no_sensitive_leaks(
    payload: Mapping[str, Any],
    original_report: Mapping[str, Any],
) -> None:
    """Verify the diagnostic projection before it can reach the model."""
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False)

    if match := PRIVATE_SPELLING.search(serialized):
        raise SensitiveLeakError("Se bloqueó un dato protegido en el diagnóstico.", rule=_spelling_rule(match))
    if _SECRET_PATTERN.search(serialized):
        raise SensitiveLeakError("Se bloqueó una credencial.", rule="credential_pattern")
    if _S3_URI_PATTERN.search(serialized):
        raise SensitiveLeakError("Se bloqueó una URI S3.", rule="s3_uri")
    if any(not _PUBLIC_FOUNDATION_MODEL_ARN.fullmatch(m[0]) for m in _ARN_PATTERN.finditer(serialized)):
        raise SensitiveLeakError("Se bloqueó un ARN en el diagnóstico.", rule="arn")
    assert_no_report_literals(payload, original_report, serialized)


def assert_no_report_literals(payload, original_report, serialized):
    """Check original values before any public document example can be masked."""
    original_accounts, strict_substrings, private_names = _collect_sensitive_literals(original_report)

    for acct_match in _ACCOUNT_12_PATTERN.finditer(serialized):
        candidate = acct_match.group()
        if candidate in original_accounts or candidate.startswith("900000000"):
            raise SensitiveLeakError(
                "El escáner de fugas detectó un identificador de cuenta de 12 dígitos en el payload.", rule="account_id",
            )

    for literal in strict_substrings:
        if literal in serialized:
            raise SensitiveLeakError(
                "El escáner de fugas detectó un identificador o valor privado original del reporte E6.", rule="report_literal",
            )

    if private_names:
        payload_strings = set(_iter_string_values(payload))
        for name in private_names:
            if name in payload_strings:
                raise SensitiveLeakError(
                    "El escáner de fugas detectó un nombre original de recurso en el payload.", rule="resource_name",
                )


def decode_privacy_entities(value: str) -> str:
    try:
        return unescape(value)
    except ValueError:
        # A giant decimal entity can exceed Python's integer conversion limit.
        bounded = re.sub(r"&#([0-9]{8,});?", lambda m: "&#" + (m[1].lstrip("0")[:8] or "0") + ";", value)
        return unescape(bounded)


def _privacy_normalize(value: str) -> str:
    for _ in range(2):
        value = decode_privacy_entities(unquote(value))
    return normalize("NFKC", value).casefold()


_IPV4_PATTERN = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)")
_REPORT_IDENTIFIERS = (
    _IPV4_PATTERN, _PRIVATE_NETWORK_PATTERN, _EMAIL_PATTERN,
    re.compile(r"(?:akia|asia|aida|aroa)[a-z0-9]{16}"),
)


_IPV6_CANDIDATE = re.compile(r"(?<![\w:])(?=[a-f0-9:]*:[a-f0-9:]*:)[a-f0-9:]+(?![\w:])")


def _ipv6_addresses(value):
    for match in _IPV6_CANDIDATE.finditer(value):
        try:
            yield IPv6Address(match[0])
        except ValueError:
            continue


def private_report_check(original_report: Mapping[str, Any]):
    """Prepare a per-diagnostic check without treating arbitrary public examples as leaks."""
    accounts, literals, names = _collect_sensitive_literals(original_report)
    normalized_names = {_privacy_normalize(name.strip()) for name in names}
    names_in_prose = normalized_names - _GENERIC_AWS_QUERY_TERMS
    plain_names = {name for name in names_in_prose if len(name) <= 6 or name.isalpha()}
    words = [re.compile(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])") for name in plain_names]
    strict = {_privacy_normalize(v.strip()) for v in literals if len(v.strip()) >= 4}
    strict.update(names_in_prose - plain_names)
    originals = [_privacy_normalize(value) for value in _iter_string_values(original_report)]
    account_patterns = (_ACCOUNT_12_PATTERN, _GROUPED_ACCOUNT_PATTERN)
    accounts.update(m[0].replace(" ", "").replace("-", "") for value in originals
                    for pattern in account_patterns for m in pattern.finditer(value))
    strict.update(m[0].rstrip(".;)]") for value in originals for pattern in (_ARN_PATTERN, _S3_URI_PATTERN)
                  for m in pattern.finditer(value))
    ipv6 = {address for value in originals for address in _ipv6_addresses(value)}
    identifiers = [
        (pattern, found) for pattern in _REPORT_IDENTIFIERS
        if (found := {m[0] for value in originals for m in pattern.finditer(value)})
    ]

    def check(value):
        value = _privacy_normalize(value)
        if any(m[0].replace(" ", "").replace("-", "") in accounts
               for pattern in account_patterns for m in pattern.finditer(value)):
            raise SensitiveLeakError("Coincidencia con el diagnóstico.", rule="account_id")
        if (value.strip() in normalized_names or any(literal in value for literal in strict)
                or any(word.search(value) for word in words)
                or any(m[0] in found for pattern, found in identifiers for m in pattern.finditer(value))
                or (ipv6 and ipv6.intersection(_ipv6_addresses(value)))):
            raise SensitiveLeakError("Coincidencia con el diagnóstico.", rule="normalized_mention")

    return check


def assert_safe_mcp_query(arguments: Mapping[str, Any], original_report: Mapping[str, Any], *, check_private=None) -> None:
    """Validate free-form terms and optional public filters before transmission."""
    check_private = check_private or private_report_check(original_report)
    patterns = (
        (_IPV4_PATTERN, "ipv4"), (_SECRET_PATTERN, "credential_pattern"),
        (_CREDENTIAL_ASSIGNMENT, "credential_assignment"), (_ARN_PATTERN, "arn"),
        (_S3_URI_PATTERN, "s3_uri"), (_ACCOUNT_12_PATTERN, "account_id"),
        (_GROUPED_ACCOUNT_PATTERN, "grouped_account"), (_INTERNAL_OPAQUE_REF_PATTERN, "internal_reference"),
        (_PRIVATE_NETWORK_PATTERN, "private_network"),
        (_EMAIL_PATTERN, "email"), (_URL_SCHEME_PATTERN, "url_scheme"), (_LOCAL_PATH_PATTERN, "local_path"),
    )
    for value in _iter_string_values(arguments):
        normalized = normalize("NFKC", decode_privacy_entities(unquote(value)))
        if any(_ipv6_addresses(normalized.casefold())):
            raise SensitiveLeakError("Se bloqueó una dirección IP en la consulta.", rule="ipv6")
        for pattern, rule in patterns:
            if pattern.search(normalized):
                raise SensitiveLeakError("Se bloqueó un dato protegido en los parámetros documentales.",
                                         rule=rule)
        check_private(value)


def resource_references(resources):
    """Build the E6 resource map in the snapshot's original order."""
    return {f"R-{index:03d}": resource["resource_id"] for index, resource in enumerate(resources, 1)}


def adapt_e6_report(
    report: dict[str, Any],
    business_context: list[dict[str, Any]] | None = None,
    corpus_version: str = "0.6",
) -> AdaptedCase:
    """Sanitize and project an E6 report into the prompt input_contract payload."""
    try:
        sanitized = sanitize_report(report)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("El reporte no cumple el contrato E6 requerido.") from exc

    ref_map = ReferenceMap(resource_by_ref=resource_references(report["resources"]))
    res_alias_to_ref: dict[str, str] = {}
    orig_res_to_ref: dict[str, str] = {}
    rel_alias_to_ref: dict[str, str] = {}
    ev_alias_to_ref: dict[str, str] = {}
    unit_alias_to_ref: dict[str, str] = {}
    alias_to_opaque: dict[str, str] = {}

    # 1. Build stable 1-to-1 opaque reference mappings preserving E6 order
    for (ref, orig_id), san_res in zip(ref_map.resource_by_ref.items(), sanitized["resources"], strict=True):
        san_id = san_res["resource_id"]
        res_alias_to_ref[san_id] = ref
        orig_res_to_ref[orig_id] = ref
        alias_to_opaque[san_id] = ref

    for idx, (san_rel, orig_rel) in enumerate(
        zip(sanitized["relationships"], report["relationships"], strict=True), start=1
    ):
        ref = f"REL-{idx:03d}"
        san_id = san_rel["relationship_id"]
        orig_id = orig_rel["relationship_id"]
        rel_alias_to_ref[san_id] = ref
        alias_to_opaque[san_id] = ref
        ref_map.relationship_by_ref[ref] = orig_id

    for idx, (san_ev, orig_ev) in enumerate(
        zip(sanitized["evidence"], report["evidence"], strict=True), start=1
    ):
        ref = f"E-{idx:03d}"
        san_id = san_ev["evidence_id"]
        orig_id = orig_ev["evidence_id"]
        ev_alias_to_ref[san_id] = ref
        alias_to_opaque[san_id] = ref
        ref_map.evidence_by_ref[ref] = orig_id

    unit_counter = 0
    for san_m, orig_m in zip(sanitized["measurements"], report["measurements"], strict=True):
        for san_u, orig_u in zip(san_m["units"], orig_m["units"], strict=True):
            unit_counter += 1
            unit_ref = f"U-{unit_counter:03d}"
            san_uid = san_u["unit_id"]
            orig_uid = orig_u["unit_id"]
            unit_alias_to_ref[san_uid] = unit_ref
            alias_to_opaque[san_uid] = unit_ref
            ref_map.unit_by_ref[unit_ref] = orig_uid

    # 2. Scope (resource_refs + case_refs)
    case_refs: list[str] = []
    san_selected_cases = sanitized["scope"].get("selected_cases") or []
    orig_selected_cases = report["scope"].get("selected_cases") or []
    for idx, (san_cid, orig_cid) in enumerate(
        zip(san_selected_cases, orig_selected_cases, strict=True), start=1
    ):
        cref = f"C-{idx:03d}"
        case_refs.append(cref)
        ref_map.case_by_ref[cref] = orig_cid

    resource_refs = [f"R-{idx:03d}" for idx in range(1, len(sanitized["resources"]) + 1)]
    valid_scope_refs = frozenset(resource_refs) | frozenset(case_refs)

    # 3. Detect KB modality and vector store type from E6 evidence
    adapter_audit_events: list[dict[str, Any]] = []
    kb_profiles, store_type_by_res_ref = _extract_kb_profiles(sanitized, res_alias_to_ref)
    valid_regions = aws_regions()

    # 4. Project resources with allow-listed technical attributes only
    projected_resources: list[dict[str, Any]] = []
    for res_idx, san_res in enumerate(sanitized["resources"]):
        ref = res_alias_to_ref[san_res["resource_id"]]
        raw_attrs = san_res.get("attributes") or {}
        clean_attrs: dict[str, Any] = {}
        for attr_key, attr_val in raw_attrs.items():
            if attr_key in _ALLOWED_RESOURCE_ATTRIBUTES:
                cleaned = _clean_values(
                    attr_val,
                    alias_to_opaque,
                    path=("resources", str(res_idx), "attributes", attr_key),
                    audit_events=adapter_audit_events,
                )
                if cleaned is not None:
                    clean_attrs[attr_key] = cleaned
            else:
                _record_adapter_event(
                    adapter_audit_events,
                    path=("resources", str(res_idx), "attributes", attr_key),
                    field=attr_key,
                    transformation_type="adapter_omitted",
                    sensitivity_class="B",
                    rule="RESOURCE_ATTRIBUTE_NOT_ALLOWLISTED",
                    reason=f"Atributo de recurso '{attr_key}' omitido fuera de _ALLOWED_RESOURCE_ATTRIBUTES.",
                    result_value=None,
                )

        if ref in kb_profiles:
            clean_attrs["kb_modality"] = kb_profiles[ref]["kb_modality"]
            clean_attrs["vector_store_type"] = kb_profiles[ref]["vector_store_type"]
        elif ref in store_type_by_res_ref:
            clean_attrs["vector_store_type"] = store_type_by_res_ref[ref]

        projected_res: dict[str, Any] = {
            "resource_ref": ref,
            "type": san_res.get("type"),
            "service": san_res.get("service"),
            "attributes": clean_attrs,
        }
        if san_res.get("region") is not None:
            projected_res["region"] = san_res.get("region")
        projected_resources.append(projected_res)

    # 5. Project architecture relationships preserving certainty and technical reason
    projected_architecture: list[dict[str, Any]] = []
    for san_rel in sanitized["relationships"]:
        rel_ref = rel_alias_to_ref[san_rel["relationship_id"]]
        from_ref = res_alias_to_ref.get(san_rel.get("from_resource_id", ""))
        to_ref = res_alias_to_ref.get(san_rel.get("to_resource_id", ""))
        rel_ev_refs = [
            ev_alias_to_ref[eid]
            for eid in (san_rel.get("evidence_refs") or [])
            if eid in ev_alias_to_ref
        ]
        projected_rel: dict[str, Any] = {
            "relationship_ref": rel_ref,
            "from_ref": from_ref,
            "to_ref": to_ref,
            "relation_type": san_rel.get("relation_type"),
            "provenance": san_rel.get("provenance"),
            "certainty": san_rel.get("certainty"),
            "evidence_refs": rel_ev_refs,
        }
        rel_reason = san_rel.get("reason")
        if isinstance(rel_reason, str) and rel_reason in PUBLIC_TOKENS:
            projected_rel["reason"] = rel_reason
        projected_architecture.append(projected_rel)

    # 6. Project facts (1 stable finding_ref per measurement unit)
    orig_evidence_by_id: dict[str, Mapping[str, Any]] = {
        ev["evidence_id"]: ev
        for ev in (report.get("evidence") or [])
        if isinstance(ev, Mapping) and isinstance(ev.get("evidence_id"), str)
    }
    san_evidence_by_id: dict[str, Mapping[str, Any]] = {
        ev["evidence_id"]: ev
        for ev in (sanitized.get("evidence") or [])
        if isinstance(ev, Mapping) and isinstance(ev.get("evidence_id"), str)
    }
    measurement_results = []
    projected_facts: list[dict[str, Any]] = []
    skipped_by_config_mids: list[str] = []
    external_account_map: dict[str, str] = {}
    boundary_ref_map: dict[str, str] = {}
    finding_counter = 0
    for m_idx, (san_m, orig_m) in enumerate(zip(sanitized["measurements"], report["measurements"], strict=True)):
        measurement_id = san_m["measurement_id"]
        if measurement_id in RETIRED_ENRICHMENT_IDS:
            continue
        result = {"measurement_id": measurement_id, "status": san_m.get("status")}
        for key in ("limitations", "reason_codes"):
            if san_m.get(key):
                result[key] = san_m[key]
        if san_m.get("summary"):
            result["summary"] = _clean_values(san_m["summary"], alias_to_opaque,
                path=("measurements", str(m_idx), "summary"), measurement_id=measurement_id,
                audit_events=adapter_audit_events)
        refs = [ev_alias_to_ref[eid] for eid in san_m.get("evidence_refs") or [] if eid in ev_alias_to_ref]
        if refs:
            result["evidence_refs"] = refs
        measurement_results.append(result)
        pillar = CATALOG[measurement_id][0] if measurement_id in CATALOG else "unknown"
        for u_idx, (san_u, orig_u) in enumerate(zip(san_m["units"], orig_m["units"], strict=True)):
            finding_counter += 1
            finding_ref = f"F-{finding_counter:03d}"
            unit_ref = unit_alias_to_ref[san_u["unit_id"]]
            unit_base_path = ("measurements", str(m_idx), "units", str(u_idx))

            san_facts_raw = san_u.get("facts") if isinstance(san_u.get("facts"), Mapping) else {}
            orig_facts_raw = orig_u.get("facts") if isinstance(orig_u.get("facts"), Mapping) else {}
            san_ext_accts = san_facts_raw.get("external_account_refs")
            orig_ext_accts = orig_facts_raw.get("external_account_refs")
            if isinstance(san_ext_accts, list) and isinstance(orig_ext_accts, list):
                for san_acct, orig_acct in zip(san_ext_accts, orig_ext_accts, strict=False):
                    if isinstance(san_acct, str) and san_acct and isinstance(orig_acct, str) and orig_acct:
                        if san_acct not in external_account_map:
                            opaque_acct = f"acct-ext-{len(external_account_map) + 1:02d}"
                            external_account_map[san_acct] = opaque_acct
                            ref_map.external_account_by_ref[opaque_acct] = orig_acct
            san_pb = san_facts_raw.get("permissions_boundary_ref")
            orig_pb = orig_facts_raw.get("permissions_boundary_ref")
            if isinstance(san_pb, str) and san_pb and isinstance(orig_pb, str) and orig_pb:
                if san_pb not in boundary_ref_map:
                    opaque_pb = f"PB-{len(boundary_ref_map) + 1:03d}"
                    boundary_ref_map[san_pb] = opaque_pb
                    ref_map.policy_by_ref[opaque_pb] = orig_pb

            scope_refs = [
                res_alias_to_ref[rid]
                for rid in (san_u.get("scope_refs") or [])
                if rid in res_alias_to_ref
            ]

            ev_refs_ordered: list[str] = []
            for eid in san_u.get("evidence_refs") or []:
                mapped = ev_alias_to_ref.get(eid)
                if mapped and mapped not in ev_refs_ordered:
                    ev_refs_ordered.append(mapped)
            for ind in san_u.get("indicators") or []:
                for eid in ind.get("evidence_refs") or []:
                    mapped = ev_alias_to_ref.get(eid)
                    if mapped and mapped not in ev_refs_ordered:
                        ev_refs_ordered.append(mapped)

            orig_ev_ordered: list[str] = []
            for eid in orig_u.get("evidence_refs") or []:
                if isinstance(eid, str) and eid not in orig_ev_ordered:
                    orig_ev_ordered.append(eid)
            for ind in orig_u.get("indicators") or []:
                for eid in ind.get("evidence_refs") or []:
                    if isinstance(eid, str) and eid not in orig_ev_ordered:
                        orig_ev_ordered.append(eid)

            ref_map.finding_by_ref[finding_ref] = FindingMetadata(
                finding_ref=finding_ref,
                measurement_id=measurement_id,
                unit_id=orig_u["unit_id"],
                original_scope_refs=tuple(orig_u.get("scope_refs") or []),
                original_evidence_refs=tuple(orig_ev_ordered),
                pillar=pillar,
                status=orig_u["status"],
            )
            ref_map.finding_evidence_refs[finding_ref] = set(ev_refs_ordered)

            unit_limitations = list(san_u.get("limitations") or [])
            skipped_config = (
                not _has_access_denied_evidence(orig_u, orig_evidence_by_id)
                and (
                    is_skipped_by_config(orig_u, evidence_by_id=orig_evidence_by_id)
                    or is_skipped_by_config(san_u, evidence_by_id=san_evidence_by_id)
                )
            )
            projected_reason_codes = list(san_u.get("reason_codes") or [])
            if skipped_config:
                orig_config_codes = [
                    rc.strip().upper()
                    for rc in (orig_u.get("reason_codes") or ())
                    if isinstance(rc, str) and rc.strip().upper() in CONFIG_OMISSION_REASON_CODES
                ]
                if orig_config_codes:
                    projected_reason_codes = [
                        rc for rc in projected_reason_codes if rc != "UNRECOGNIZED_CODE"
                    ]
                    for code in orig_config_codes:
                        if code not in projected_reason_codes:
                            projected_reason_codes.append(code)
                skip_note = (
                    "Medición omitida por configuración del diagnóstico "
                    "(no representa error de acceso ni control ausente confirmado)."
                )
                if skip_note not in unit_limitations:
                    unit_limitations.append(skip_note)
                if measurement_id not in skipped_by_config_mids:
                    skipped_by_config_mids.append(measurement_id)

            projected_fact: dict[str, Any] = {
                "finding_ref": finding_ref,
                "measurement_id": measurement_id,
                "unit_ref": unit_ref,
                "scope_refs": scope_refs,
                "status": san_u["status"],
                "reason_codes": projected_reason_codes,
                "values": _project_unit_values(
                    san_u,
                    alias_to_opaque,
                    base_path=unit_base_path,
                    measurement_id=measurement_id,
                    audit_events=adapter_audit_events,
                    external_account_map=external_account_map,
                    boundary_ref_map=boundary_ref_map,
                ),
                "evidence_refs": ev_refs_ordered,
                "limitations": unit_limitations,
            }
            if skipped_config:
                projected_fact["omission_reason"] = "skipped_by_config"
                _record_adapter_event(
                    adapter_audit_events,
                    path=unit_base_path + ("omission_reason",),
                    field="omission_reason",
                    transformation_type="technical_value_transformed",
                    sensitivity_class="A",
                    rule="SKIPPED_BY_CONFIG_ANNOTATED",
                    reason="Unidad marcada como omitida por configuración del escaneo (opt-in).",
                    measurement_id=measurement_id,
                    original_value=san_u.get("status"),
                    result_value="skipped_by_config",
                )
            cleaned_unit_coverage = _clean_values(
                san_u.get("coverage"),
                alias_to_opaque,
                path=unit_base_path + ("coverage",),
                measurement_id=measurement_id,
                audit_events=adapter_audit_events,
            )
            if _has_non_empty_value(cleaned_unit_coverage):
                projected_fact["coverage"] = cleaned_unit_coverage
            if san_u.get("observed_at") is not None:
                projected_fact["observed_at"] = san_u.get("observed_at")
            projected_facts.append(projected_fact)

    # 7. Project evidence (strictly without params, raw, error_message, S3 prefixes or credentials)
    projected_evidence: list[dict[str, Any]] = []
    for ev_idx, san_ev in enumerate(sanitized["evidence"]):
        ev_ref = ev_alias_to_ref[san_ev["evidence_id"]]
        ev_scope_refs = [
            res_alias_to_ref[rid]
            for rid in (san_ev.get("scope_refs") or [])
            if rid in res_alias_to_ref
        ]
        projected_ev: dict[str, Any] = {
            "evidence_ref": ev_ref,
            "service": san_ev.get("service"),
            "operation": san_ev.get("operation"),
            "scope_refs": ev_scope_refs,
            "outcome": san_ev.get("outcome"),
        }
        ev_region = san_ev.get("region")
        if isinstance(ev_region, str) and ev_region in valid_regions:
            projected_ev["region"] = ev_region
        if san_ev.get("queried_at") is not None:
            projected_ev["queried_at"] = san_ev.get("queried_at")
        if san_ev.get("error_code") is not None:
            projected_ev["error_code"] = san_ev.get("error_code")
        if san_ev.get("pagination_complete") is not None:
            projected_ev["pagination_complete"] = san_ev.get("pagination_complete")
        if san_ev.get("sample_size") is not None:
            projected_ev["sample_size"] = san_ev.get("sample_size")
        cleaned_ev_coverage = _clean_values(
            san_ev.get("coverage"),
            alias_to_opaque,
            path=("evidence", str(ev_idx), "coverage"),
            audit_events=adapter_audit_events,
        )
        if _has_non_empty_value(cleaned_ev_coverage):
            projected_ev["coverage"] = cleaned_ev_coverage
        projected_evidence.append(projected_ev)

    # 8. Handle retired historical enrichments, opt-in omitted operations, and config-omitted queries
    raw_omitted_ops = (
        sanitized.get("omitted_operations")
        if sanitized.get("omitted_operations") is not None
        else report.get("omitted_operations")
    )
    projected_omitted_ops = _project_omitted_operations(raw_omitted_ops)
    limitations: list[str] = list(sanitized.get("limitations") or [])
    if skipped_by_config_mids:
        omitted_list = ", ".join(skipped_by_config_mids)
        omitted_note = (
            f"Consultas omitidas por configuración del diagnóstico ({omitted_list}): "
            f"no corresponden a errores de permisos (AccessDenied) ni a controles ausentes confirmados."
        )
        if omitted_note not in limitations:
            limitations.append(omitted_note)
    if projected_omitted_ops:
        ops_desc = ", ".join(f"{op['service']}:{op['operation']}" for op in projected_omitted_ops)
        ops_note = (
            f"Operaciones AWS omitidas por configuración opt-in ({ops_desc}): "
            f"no se ejecutaron llamadas AWS ni corresponden a errores de permisos (AccessDenied)."
        )
        if ops_note not in limitations:
            limitations.append(ops_note)
    present_retired: list[str] = []
    for enr in report.get("enrichments") or []:
        if not isinstance(enr, Mapping):
            continue
        eid = enr.get("enrichment_id")
        if eid in RETIRED_ENRICHMENT_IDS and eid not in present_retired:
            present_retired.append(eid)
    for retired_id in present_retired:
        note = (
            f"Enriquecimiento histórico retirado ({retired_id}) presente en el snapshot E6 "
            f"y excluido del flujo activo de recomendaciones."
        )
        if note not in limitations:
            limitations.append(note)

    # 9. Validate optional authorized business_context
    validated_context = _validate_business_context(
        business_context, orig_res_to_ref, valid_scope_refs
    )

    # 10. Derive opaque stable case_ref from sanitized content only
    case_hash = sha256(sanitized["scan_id"].encode("utf-8")).hexdigest()[:12].upper()
    case_ref = f"CASE-{case_hash}"

    payload: dict[str, Any] = {
        "case_ref": case_ref,
        "source_contract": f"E6 v{report['schema_version']}",
        "corpus_version": corpus_version,
        "scope": {
            "resource_refs": resource_refs,
            "case_refs": case_refs,
        },
        "resources": projected_resources,
        "architecture": projected_architecture,
        "facts": projected_facts,
        "evidence": projected_evidence,
        "business_context": validated_context,
        "limitations": limitations,
    }
    if projected_omitted_ops:
        payload["omitted_operations"] = projected_omitted_ops

    assert_no_sensitive_leaks(payload, report)

    adapter_audit: dict[str, Any] = {
        "stage": "evidence_adapter",
        "evidence_adapter_version": EVIDENCE_ADAPTER_VERSION,
        "total_transformations": len(adapter_audit_events),
        "transformations": adapter_audit_events,
    }

    return AdaptedCase(
        payload=payload,
        reference_map=ref_map,
        catalog_version=report.get("catalog_version"),
        scan_status=report.get("scan_status"),
        source_format=sanitized["scope"].get("source_format"),
        kb_profiles=kb_profiles,
        adapter_audit=adapter_audit,
        measurement_results=measurement_results,
        resource_links={
            res_alias_to_ref[row["resource_id"]]: [
                ev_alias_to_ref[eid] for eid in row.get("evidence_refs") or [] if eid in ev_alias_to_ref
            ] for row in sanitized["resources"]
        },
    )

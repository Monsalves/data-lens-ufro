"""F3.2 automated survival tests for E6 v1.1 evidence across sanitize_report and adapt_e6_report.

Constructs realistic E6 v1.1 payloads faithfully mirroring the 4 real collectors
(e6_quality.py, e6_visibility.py, e6_security.py, e6_compliance.py) across all 18
measurements and edge cases, verifying exact field survival, controlled transformations,
opaque aliases, and divergences from historical v2 fixtures.

Migración R1.4 / R2.8: actualizado desde las pérdidas documentadas de F3.2 (v2.2/v1.1)
al contrato vigente post-R1.4 (e6_sanitize v2.3 / evidence_adapter v1.2) que preserva
SensitiveData:S3Object/Personal, ['MOTIVO_LIBRE_OMITIDO'], from/to ISO,
external_account_refs opacos (acct-ext-01), public_access_block.account,
permissions_boundary_ref opaco (PB-001) y certainty='suggested' / provenance='iam_policy'.
"""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from unittest import TestCase

from backend.assessment.e6_catalog import CATALOG
from backend.assessment.e6_sanitize import SANITIZER_VERSION, sanitize_report, sanitize_report_with_audit
from backend.recommendations.evidence_adapter import EVIDENCE_ADAPTER_VERSION, adapt_e6_report


REPO_ROOT = Path(__file__).resolve().parent.parent
V2_SCENARIOS_PATH = REPO_ROOT / "tests" / "scenarios" / "v2_controlled_scenarios.json"
WINDOW = {"from": "2026-03-02T10:00:00+00:00", "to": "2026-04-01T10:00:00+00:00"}


def _make_unit(
    unit_id: str,
    scope_refs: list[str],
    status: str,
    facts: dict,
    indicators: list[dict] | None = None,
    limitations: list[str] | None = None,
    reason_codes: list[str] | None = None,
    evidence_refs: list[str] | None = None,
) -> dict:
    return {
        "unit_id": unit_id,
        "scope_refs": scope_refs,
        "status": status,
        "reason_codes": reason_codes or [],
        "evidence_refs": evidence_refs if evidence_refs is not None else ["ev-1"],
        "facts": facts,
        "indicators": indicators or [],
        "limitations": limitations or [],
    }


def _make_indicator(
    key: str,
    value,
    status: str = "MEASURED",
    *,
    unit: str | None = None,
    numerator: int | None = None,
    denominator: int | None = None,
    reason_codes: list[str] | None = None,
    coverage: dict | None = None,
    evidence_refs: list[str] | None = None,
) -> dict:
    ind = {
        "key": key,
        "status": status,
        "value": value,
        "unit": unit,
        "numerator": numerator,
        "denominator": denominator,
        "reason_codes": reason_codes or [],
        "evidence_refs": evidence_refs if evidence_refs is not None else ["ev-1"],
    }
    if coverage is not None:
        ind["coverage"] = coverage
    return ind


def _make_report(
    measurements: list[dict],
    *,
    resources: list[dict] | None = None,
    relationships: list[dict] | None = None,
    evidence: list[dict] | None = None,
) -> dict:
    res_list = resources if resources is not None else _default_resources()
    rel_list = relationships if relationships is not None else _default_relationships()
    ev_list = evidence if evidence is not None else _default_evidence()
    measured_m = 0
    partial_m = 0
    not_measured_m = 0
    na_m = 0
    for m in measurements:
        mid = m["measurement_id"]
        m["title"] = CATALOG[mid][1]
        units = m["units"]
        m_count = sum(u["status"] == "MEASURED" for u in units)
        p_count = sum(u["status"] == "PARTIAL" for u in units)
        nm_count = sum(u["status"] == "NOT_MEASURED" for u in units)
        na_count = sum(u["status"] == "NOT_APPLICABLE" for u in units)
        m["summary"] = {"units": len(units), "measured": m_count}
        if m_count == len(units) and units:
            measured_m += 1
        elif na_count == len(units) and units:
            na_m += 1
        elif nm_count == len(units) and units:
            not_measured_m += 1
        else:
            partial_m += 1
    applicable = len(measurements) - na_m
    return {
        "schema_version": "1.1",
        "catalog_version": "2026-12-04",
        "scan_id": "e6-f32-survival-0001",
        "started_at": "2026-04-01T10:00:00+00:00",
        "finished_at": "2026-04-01T10:05:00+00:00",
        "scan_status": "completed",
        "scope": {
            "account_ref": "123456789012",
            "region": "us-east-1",
            "selection": [m["measurement_id"] for m in measurements],
            "selected_cases": ["res-kb-1"],
            "source_format": "e5_v1",
        },
        "resources": res_list,
        "relationships": rel_list,
        "measurements": measurements,
        "enrichments": [],
        "evidence": ev_list,
        "summary": {
            "measurements_total": len(measurements),
            "status_counts": {
                "measured": measured_m,
                "partially_measured": partial_m,
                "not_measured": not_measured_m,
                "not_applicable": na_m,
            },
            "applicable_or_unknown": applicable,
            "fully_measured_pct": round(100.0 * measured_m / applicable, 2) if applicable else 100.0,
        },
        "limitations": [],
    }


def _default_resources() -> list[dict]:
    return [
        {"resource_id": "res-kb-1", "type": "knowledge_base", "service": "bedrock-agent", "arn": "arn:aws:bedrock:us-east-1:123456789012:knowledge-base/KB12345678", "name": "kb-prod", "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {"freshly_verified": True}},
        {"resource_id": "res-ds-1", "type": "data_source", "service": "bedrock-agent", "arn": None, "name": "ds-s3-prod", "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {"connector_type": "S3", "native_id": "DS12345678"}},
        {"resource_id": "res-s3-1", "type": "s3_bucket", "service": "s3", "arn": "arn:aws:s3:::acme-prod-docs", "name": "acme-prod-docs", "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-aoss-1", "type": "aoss_collection", "service": "opensearchserverless", "arn": "arn:aws:aoss:us-east-1:123456789012:collection/abc123def456", "name": "kb-col", "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-idx-1", "type": "vector_index", "service": "opensearchserverless", "arn": None, "name": "kb-index", "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-vb-1", "type": "vector_bucket", "service": "s3vectors", "arn": "arn:aws:s3vectors:us-east-1:123456789012:bucket/kb-vectors", "name": "kb-vectors", "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-vidx-1", "type": "vector_index", "service": "s3vectors", "arn": "arn:aws:s3vectors:us-east-1:123456789012:bucket/kb-vectors/index/vidx-1", "name": "vidx-1", "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-kms-1", "type": "kms_key", "service": "kms", "arn": "arn:aws:kms:us-east-1:123456789012:key/11112222-3333-4444-5555-666677778888", "name": None, "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-role-1", "type": "iam_role", "service": "iam", "arn": "arn:aws:iam::123456789012:role/BedrockKBRole", "name": "BedrockKBRole", "region": None, "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-role-2", "type": "iam_role", "service": "iam", "arn": "arn:aws:iam::123456789012:role/SuggestedAgentRole", "name": "SuggestedAgentRole", "region": None, "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-trail-1", "type": "trail", "service": "cloudtrail", "arn": "arn:aws:cloudtrail:us-east-1:123456789012:trail/org-trail", "name": "org-trail", "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-lg-1", "type": "log_group", "service": "logs", "arn": "arn:aws:logs:us-east-1:123456789012:log-group:/aws/bedrock/kb-prod", "name": None, "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-s3-rep", "type": "s3_bucket", "service": "s3", "arn": "arn:aws:s3:::acme-dr-docs", "name": "acme-dr-docs", "region": "us-west-2", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-vault-1", "type": "backup_vault", "service": "backup", "arn": "arn:aws:backup:us-east-1:123456789012:backup-vault:Default", "name": None, "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-rp-1", "type": "recovery_point", "service": "backup", "arn": "arn:aws:backup:us-east-1:123456789012:recovery-point:rp-123456", "name": None, "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-prof-1", "type": "inference_profile", "service": "bedrock", "arn": "arn:aws:bedrock:us-east-1:123456789012:inference-profile/us.anthropic.claude-3-5-sonnet", "name": None, "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
        {"resource_id": "res-lambda-1", "type": "lambda", "service": "lambda", "arn": "arn:aws:lambda:us-east-1:123456789012:function:chunk-fn", "name": None, "region": "us-east-1", "account_ref": "123456789012", "evidence_refs": ["ev-1"], "attributes": {}},
    ]


def _default_relationships() -> list[dict]:
    return [
        {"relationship_id": "rel-1", "from_resource_id": "res-kb-1", "to_resource_id": "res-ds-1", "relation_type": "has_data_source", "provenance": "configuration", "certainty": "verified", "evidence_refs": ["ev-1"]},
        {"relationship_id": "rel-2", "from_resource_id": "res-kb-1", "to_resource_id": "res-role-1", "relation_type": "uses_role", "provenance": "configuration", "certainty": "configured", "evidence_refs": ["ev-1"]},
        {"relationship_id": "rel-3", "from_resource_id": "res-kb-1", "to_resource_id": "res-role-2", "relation_type": "uses_role", "provenance": "iam_policy", "certainty": "suggested", "evidence_refs": ["ev-1"]},
    ]


def _default_evidence() -> list[dict]:
    return [
        {"evidence_id": "ev-1", "service": "bedrock-agent", "operation": "GetKnowledgeBase", "region": "us-east-1", "queried_at": "2026-04-01T10:00:01+00:00", "outcome": "success", "error_code": None, "error_message": None, "request_summary": {}, "scope_refs": ["res-kb-1"]},
        {"evidence_id": "ev-macie-denied", "service": "macie2", "operation": "GetMacieSession", "region": "us-east-1", "queried_at": "2026-04-01T10:00:05+00:00", "outcome": "access_denied", "error_code": "AccessDeniedException", "error_message": None, "request_summary": {}, "scope_refs": ["res-s3-1"]},
    ]


def _cal02_measurement() -> dict:
    return {
        "measurement_id": "CAL-02",
        "units": [
            _make_unit(
                "u-cal02",
                ["res-kb-1", "res-ds-1", "res-s3-1"],
                "MEASURED",
                {
                    "source_ref": "res-ds-1",
                    "window": WINDOW,
                    "objects_discovered_count": 10,
                    "eligible_document_count": 8,
                    "unknown_eligibility_count": 0,
                    "unsupported_format_count": 1,
                    "auxiliary_object_count": 1,
                    "excluded_object_count": 0,
                    "eligibility_complete": True,
                    "documents": [],
                    "listing_complete": True,
                    "filters_resolved": True,
                    "latest_complete_job": {
                        "job_id": "job-123",
                        "started_at": "2026-03-30T10:00:00+00:00",
                        "finished_at": "2026-03-30T10:05:00+00:00",
                        "finished_at_basis": "updatedAt",
                    },
                    "latest_source_change_at": "2026-03-31T10:00:00+00:00",
                    "hours_since_complete": 47.9,
                    "modified_after_finish_count": 2,
                    "modified_during_job_count": 0,
                    "oldest_candidate_change_at": "2026-03-31T08:00:00+00:00",
                    "newest_candidate_change_at": "2026-03-31T10:00:00+00:00",
                    "candidate_sample": [{"document_ref": "doc-aaaa1111", "last_modified": "2026-03-31T10:00:00+00:00"}],
                    "history_complete": True,
                    "completed_job_intervals_hours": [24.0, 48.0],
                    "active_job_count": 0,
                    "complete_job_count": 3,
                },
                indicators=[
                    _make_indicator("hours_since_complete", 47.9, unit="hours"),
                    _make_indicator("eligible_document_count", 8, coverage={"eligibility_complete": True}),
                    _make_indicator("modified_after_finish_pct", 25.0, unit="percent", numerator=2, denominator=8),
                ],
            )
        ],
    }


def _cal04_measurement() -> dict:
    return {
        "measurement_id": "CAL-04",
        "units": [
            _make_unit(
                "u-cal04",
                ["res-kb-1", "res-ds-1", "res-s3-1"],
                "MEASURED",
                {
                    "objects_discovered_count": 10,
                    "eligible_document_count": 8,
                    "unknown_eligibility_count": 0,
                    "unsupported_format_count": 1,
                    "auxiliary_object_count": 1,
                    "excluded_object_count": 0,
                    "eligibility_complete": True,
                    "documents": [],
                    "status_verified_count": 7,
                    "status_unknown_count": 1,
                    "indexed_count": 6,
                    "bedrock_status_counts": {"INDEXED": 6, "FAILED": 1},
                    "bedrock_indexed_count_observed": 6,
                    "status_counts": {"INDEXED": 6, "FAILED": 1, "UNKNOWN": 1},
                    "source_listing_complete": True,
                    "bedrock_listing_complete": True,
                    "filters_resolved": True,
                    "identifier_fallback_sample_size": None,
                    "identifier_fallback_reason": None,
                    "document_status_sample": [
                        {"document_ref": "doc-aaaa1111", "status": "INDEXED", "status_reason": None, "updated_at": "2026-03-30T10:05:00+00:00"}
                    ],
                    "unmatched_bedrock_count": 0,
                },
                indicators=[
                    _make_indicator("status_verified_count", 7, coverage={"bedrock_listing_complete": True, "fallback_sample_size": None}),
                    _make_indicator("verified_pct", 87.5, unit="percent", numerator=7, denominator=8),
                    _make_indicator("indexed_pct_of_verified", 100.0 * 6 / 7, unit="percent", numerator=6, denominator=7),
                    _make_indicator("indexed_minimum_pct_of_eligible", 75.0, unit="percent", numerator=6, denominator=8, coverage={"lower_bound": True, "bedrock_listing_complete": True}),
                ],
            )
        ],
    }


def _cal07_measurement() -> dict:
    return {
        "measurement_id": "CAL-07",
        "units": [
            _make_unit(
                "u-cal07",
                ["res-kb-1", "res-ds-1"],
                "MEASURED",
                {
                    "window": WINDOW,
                    "history_complete": True,
                    "jobs": [
                        {
                            "job_id": "job-123",
                            "status": "COMPLETE",
                            "started_at": "2026-03-30T10:00:00+00:00",
                            "finished_at": "2026-03-30T10:05:00+00:00",
                            "duration_seconds": 300.0,
                            "statistics": {"numberOfDocumentsScanned": 8, "numberOfDocumentsFailed": 1},
                            "failure_reasons": ["MOTIVO_LIBRE_OMITIDO"],
                        },
                        {
                            "job_id": "job-124",
                            "status": "FAILED",
                            "started_at": "2026-03-31T10:00:00+00:00",
                            "finished_at": "2026-03-31T10:01:00+00:00",
                            "duration_seconds": 60.0,
                            "statistics": {"numberOfDocumentsScanned": 8, "numberOfDocumentsFailed": 8},
                            "failure_reasons": ["ThrottlingException"],
                        },
                    ],
                    "status_counts": {"COMPLETE": 1, "FAILED": 1},
                    "complete_with_doc_errors": 1,
                    "complete_without_doc_errors": 0,
                    "complete_stats_unknown": 0,
                    "comparable_jobs_count": 2,
                    "scanned_sum": 16,
                    "failed_sum": 9,
                    "recurring_reasons": [
                        {"reason": "MOTIVO_LIBRE_OMITIDO", "count": 1},
                        {"reason": "ThrottlingException", "count": 1},
                    ],
                    "active_count": 0,
                    "stopped_count": 0,
                },
                indicators=[
                    _make_indicator("jobs_in_window", 2),
                    _make_indicator("complete_execution_pct", 50.0, unit="percent", numerator=1, denominator=2),
                    _make_indicator("document_errors_pct_in_comparable_executions", 56.25, unit="percent", numerator=9, denominator=16, coverage={"comparable_jobs_count": 2}),
                ],
            )
        ],
    }


def _cal08_measurement() -> dict:
    return {
        "measurement_id": "CAL-08",
        "units": [
            # AOSS variant
            _make_unit(
                "u-cal08-aoss",
                ["res-kb-1", "res-aoss-1", "res-idx-1"],
                "MEASURED",
                {
                    "storage_type": "AOSS",
                    "storage_ref": "res-aoss-1",
                    "index_ref": "res-idx-1",
                    "shared_resource": None,
                    "reported_state": "ACTIVE",
                    "configuration": {"dimension": 1024, "data_type": "float", "distance_metric": "cosine"},
                    "expected_dimensions": 1024,
                    "observed_dimensions": 1024,
                    "expected_data_type": "FLOAT32",
                    "observed_data_type": "float",
                    "compatibility": "match",
                    "presence": "unknown",
                    "count": {
                        "value": 120,
                        "meaning": "AOSS SearchableDocuments (Sum de 60 segundos)",
                        "granularity": "index",
                        "observed_at": "2026-04-01T09:59:00+00:00",
                    },
                    "metrics": [
                        {
                            "namespace": "AWS/AOSS",
                            "name": "SearchableDocuments",
                            "dimensions": [
                                {"Name": "CollectionId", "Value": "abc123def456"},
                                {"Name": "IndexName", "Value": "kb-index"},
                            ],
                            "statistic": "Sum",
                            "unit": "Count",
                            "period_seconds": 60,
                            "from": "2026-04-01T07:00:00+00:00",
                            "to": "2026-04-01T10:00:00+00:00",
                            "datapoints": [{"timestamp": "2026-04-01T09:59:00+00:00", "value": 120.0}],
                            "granularity": "index",
                            "coverage": "observed",
                        }
                    ],
                    "direct_visibility": True,
                },
                indicators=[
                    _make_indicator("index_configuration_observed", True),
                    _make_indicator("compatibility", "match"),
                    _make_indicator("collection_reported_state", "ACTIVE"),
                    _make_indicator("historical_metric_series", 1),
                    _make_indicator("searchable_documents_observed", 120, unit="documents"),
                ],
            ),
            # MANAGED variant
            _make_unit(
                "u-cal08-managed",
                ["res-kb-1"],
                "MEASURED",
                {
                    "storage_type": "MANAGED",
                    "storage_ref": "res-kb-1",
                    "index_ref": None,
                    "shared_resource": None,
                    "reported_state": "ACTIVE",
                    "configuration": None,
                    "expected_dimensions": None,
                    "observed_dimensions": None,
                    "expected_data_type": None,
                    "observed_data_type": None,
                    "compatibility": "not_applicable",
                    "presence": "not_exposed",
                    "count": None,
                    "metrics": [
                        {
                            "namespace": "AWS/Bedrock/KnowledgeBases",
                            "name": "Invocations",
                            "dimensions": [
                                {"Name": "KnowledgeBaseId", "Value": "knowledge-base/KB12345678"},
                                {"Name": "Operation", "Value": "Retrieve"},
                            ],
                            "statistic": "Sum",
                            "unit": "Count",
                            "period_seconds": 86400,
                            "from": "2026-03-02T10:00:00+00:00",
                            "to": "2026-04-01T10:00:00+00:00",
                            "datapoints": [{"timestamp": "2026-03-31T10:00:00+00:00", "value": 20.0}],
                            "granularity": "knowledge_base",
                            "coverage": "observed",
                        }
                    ],
                    "direct_visibility": False,
                },
            ),
            # S3_VECTORS variant
            _make_unit(
                "u-cal08-s3v",
                ["res-kb-1", "res-vb-1", "res-vidx-1"],
                "MEASURED",
                {
                    "storage_type": "S3_VECTORS",
                    "storage_ref": "res-vb-1",
                    "index_ref": "res-vidx-1",
                    "shared_resource": None,
                    "reported_state": None,
                    "configuration": {"dimension": 1024, "data_type": "float32", "distance_metric": "cosine"},
                    "expected_dimensions": 1024,
                    "observed_dimensions": 1024,
                    "expected_data_type": "FLOAT32",
                    "observed_data_type": "float32",
                    "compatibility": "match",
                    "presence": "nonempty",
                    "count": None,
                    "metrics": None,
                    "direct_visibility": True,
                },
            ),
        ],
    }


def _res01_measurement() -> dict:
    return {
        "measurement_id": "RES-01-M01",
        "units": [
            _make_unit(
                "u-res01",
                ["res-s3-1"],
                "MEASURED",
                {
                    "resource_ref": "res-s3-1",
                    "tags": None,
                    "aws_generated_tag_keys": ["aws:cloudformation:stack-name"],
                    "custom_tag_keys": ["Owner", "Env"],
                    "custom_tag_count": 2,
                    "ownership_candidates": [
                        {"key": "Owner", "value": None, "match_reason": "nombre de clave indicativo"}
                    ],
                    "tag_support": True,
                    "tags_read": True,
                },
                indicators=[_make_indicator("custom_tag_count", 2)],
            )
        ],
    }


def _vis02_m01_measurement() -> dict:
    return {
        "measurement_id": "VIS-02-M01",
        "units": [
            _make_unit(
                "u-vis02m01",
                ["res-kb-1"],
                "MEASURED",
                {
                    "resource_ref": "res-kb-1",
                    "field_support": ["description"],
                    "basic_fields": ["name", "type", "status"],
                    "optional_fields": [
                        {"key": "description", "present": True, "value_preview": None, "origin": "unknown"}
                    ],
                    "additional_present_count": 1,
                    "sample": None,
                },
                indicators=[_make_indicator("additional_present_count", 1)],
            )
        ],
    }


def _vis02_m02_measurement() -> dict:
    return {
        "measurement_id": "VIS-02-M02",
        "units": [
            _make_unit(
                "u-vis02m02",
                ["res-kb-1", "res-ds-1", "res-s3-1"],
                "MEASURED",
                {
                    "source_ref": "res-ds-1",
                    "objects_discovered_count": 10,
                    "eligible_document_count": 8,
                    "unknown_eligibility_count": 0,
                    "unsupported_format_count": 1,
                    "auxiliary_object_count": 1,
                    "excluded_object_count": 0,
                    "eligibility_complete": True,
                    "documents": [],
                    "matched_document_count": 6,
                    "unmatched_document_count": 2,
                    "metadata_files_prefix_observed": False,
                    "orphan_sidecar_count": 1,
                    "listing_complete": True,
                    "filter_resolution": "resolved",
                    "pairs_sample": [
                        {"document_ref": "doc-aaaa1111", "present": True, "sidecar_ref": "doc-bbbb2222"}
                    ],
                    "possible_orphans_sample": ["doc-cccc3333"],
                },
                indicators=[
                    _make_indicator("matched_document_count", 6),
                    _make_indicator("sidecar_coverage_pct", 75.0, unit="percent", numerator=6, denominator=8),
                ],
            )
        ],
    }


def _vis04_measurement() -> dict:
    return {
        "measurement_id": "VIS-04-M01",
        "units": [
            _make_unit(
                "u-vis04",
                ["res-kb-1", "res-ds-1", "res-s3-1"],
                "MEASURED",
                {
                    "kb_ref": "res-kb-1",
                    "source_ref": "res-ds-1",
                    "kb_type": "VECTOR",
                    "source_type": "S3",
                    "eligible_document_count": 8,
                    "unknown_eligibility_count": 0,
                    "unsupported_format_count": 1,
                    "auxiliary_object_count": 1,
                    "excluded_object_count": 0,
                    "objects_discovered_count": 10,
                    "eligibility_complete": True,
                    "documents": [],
                    "formats": ["PDF", "TXT"],
                    "observations": [
                        {
                            "parameter": "parsing",
                            "applicability": "applicable",
                            "origin": "explicit",
                            "status": "MEASURED",
                            "required_fields": ["strategy", "model_arn"],
                            "observed_fields": ["strategy", "model_arn"],
                            "missing_fields": [],
                            "reason_code": None,
                        }
                    ],
                    "parsing": {
                        "strategy": "BEDROCK_FOUNDATION_MODEL",
                        "model_arn": "arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-3-sonnet-20240229-v1:0",
                        "parameters": {"bedrockFoundationModelConfiguration": {"parsing_modality": "MULTIMODAL"}},
                        "origin": "explicit",
                    },
                    "chunking": {
                        "strategy": "FIXED_SIZE",
                        "parameters": {"fixedSizeChunkingConfiguration": {"maxTokens": 300, "overlapPercentage": 20}},
                        "origin": "explicit",
                    },
                    "embeddings": {
                        "configuration_ref": "res-kb-1",
                        "shared_by_kb": True,
                        "model_arn": "arn:aws:bedrock:us-east-1::foundation-model/amazon.titan-embed-text-v2:0",
                        "dimensions": 1024,
                        "data_type": "FLOAT32",
                        "model_type": None,
                        "origin": "explicit",
                    },
                    "transformations": [
                        {"type": "LAMBDA", "stage": "POST_CHUNKING", "resource_ref": "res-lambda-1", "configuration": None}
                    ],
                    "model_refs": [
                        {
                            "role": "embedding",
                            "arn": "arn:aws:bedrock:us-east-1::foundation-model/amazon.titan-embed-text-v2:0",
                            "region": "us-east-1",
                            "inference_profile_ref": None,
                        }
                    ],
                    "managed_configuration": False,
                },
                indicators=[
                    _make_indicator("processing_configuration_observed", True),
                    _make_indicator("formats_observed", ["PDF", "TXT"]),
                ],
            )
        ],
    }


def _vis05_measurement() -> dict:
    return {
        "measurement_id": "VIS-05-M02",
        "units": [
            _make_unit(
                "u-vis05",
                ["res-kb-1"],
                "MEASURED",
                {
                    "logging_destinations": [
                        {
                            "delivery_ref": "arn:aws:logs:us-east-1:123456789012:delivery:del-1",
                            "resource_ref": "res-lg-1",
                            "destination_arn": "arn:aws:logs:us-east-1:123456789012:log-group:/aws/bedrock/kb-prod",
                            "type": "CWL",
                            "association_evidence": "kb-delivery-source",
                            "configuration_status": "configured",
                            "region": "us-east-1",
                            "log_group_observed": True,
                            "retention_days": 90,
                        }
                    ],
                    "alarms": [
                        {
                            "alarm_ref": "arn:aws:cloudwatch:us-east-1:123456789012:alarm:kb-errors",
                            "namespace": "AWS/Bedrock/KnowledgeBases",
                            "metric_name": "ServerErrors",
                            "dimensions": [{"Name": "KnowledgeBaseId", "Value": "knowledge-base/KB12345678"}],
                            "state": "OK",
                            "comparison_operator": "GreaterThanThreshold",
                            "threshold": 1.0,
                            "period_seconds": 300,
                            "evaluation_periods": 1,
                            "actions_enabled": True,
                            "action_refs": ["arn:aws:sns:us-east-1:123456789012:ops-alerts"],
                        }
                    ],
                    "linked_ingestion_window_ref": {"measurement_id": "CAL-07", "window": WINDOW},
                    "association_complete": True,
                },
                indicators=[
                    _make_indicator("logging_destination_count", 1),
                    _make_indicator("log_group_observed", True),
                    _make_indicator("associated_alarm_count", 1),
                ],
            )
        ],
    }


def _seg01_measurement() -> dict:
    return {
        "measurement_id": "SEG-01-06",
        "units": [
            _make_unit(
                "u-seg01-storage",
                ["res-s3-1"],
                "MEASURED",
                {
                    "resource_ref": "res-s3-1",
                    "encryption_scope": "storage",
                    "algorithm": "aws:kms",
                    "encryption_configured": True,
                    "key_ref": "res-kms-1",
                    "key_management": "customer_managed",
                    "key_details": None,
                    "object_sample": None,
                    "configured_rules": [
                        {
                            "SSEAlgorithm": "aws:kms",
                            "KMSMasterKeyID": "arn:aws:kms:us-east-1:123456789012:key/11112222-3333-4444-5555-666677778888",
                        }
                    ],
                },
                indicators=[_make_indicator("encryption_configuration_observed", True)],
            ),
            _make_unit(
                "u-seg01-managed",
                ["res-kb-1"],
                "MEASURED",
                {
                    "resource_ref": "res-kb-1",
                    "encryption_scope": "managed_storage",
                    "algorithm": "AWS_OWNED",
                    "encryption_configured": True,
                    "key_ref": None,
                    "key_management": "service_owned",
                    "key_details": None,
                    "object_sample": None,
                    "configured_rules": [{"SSEAlgorithm": "AWS_OWNED", "KMSMasterKeyID": None}],
                },
            ),
            _make_unit(
                "u-seg01-transient",
                ["res-ds-1"],
                "MEASURED",
                {
                    "resource_ref": "res-ds-1",
                    "encryption_scope": "ingestion_transient",
                    "algorithm": "SSE-KMS",
                    "encryption_configured": True,
                    "key_ref": "res-kms-1",
                    "key_management": "customer_managed",
                    "key_details": None,
                    "object_sample": None,
                    "configured_rules": [
                        {
                            "SSEAlgorithm": "SSE-KMS",
                            "KMSMasterKeyID": "arn:aws:kms:us-east-1:123456789012:key/11112222-3333-4444-5555-666677778888",
                        }
                    ],
                },
            ),
            _make_unit(
                "u-seg01-key",
                ["res-kms-1"],
                "MEASURED",
                {
                    "resource_ref": "res-kms-1",
                    "encryption_scope": "key",
                    "algorithm": None,
                    "encryption_configured": None,
                    "key_ref": "res-kms-1",
                    "key_management": "customer_managed",
                    "key_details": {
                        "state": "Enabled",
                        "enabled": True,
                        "origin": "AWS_KMS",
                        "key_spec": "SYMMETRIC_DEFAULT",
                        "key_usage": "ENCRYPT_DECRYPT",
                        "region": "us-east-1",
                        "multi_region": False,
                        "rotation_supported": True,
                        "rotation_enabled": True,
                        "rotation_period_days": 365,
                        "next_rotation_at": "2027-01-01T00:00:00+00:00",
                        "policy_summary": [
                            {
                                "statement_ref": "statement-1",
                                "effect": "Allow",
                                "actions": ["kms:*"],
                                "not_actions": None,
                                "resource_patterns": "*",
                                "not_resources": None,
                                "principals": {"AWS": "arn:aws:iam::123456789012:root"},
                                "not_principals": None,
                                "conditions": {},
                                "scope_condition_values": {},
                                "applies_to_scope": None,
                                "permissions_categories": ["wildcard"],
                            }
                        ],
                        "grants_summary": [
                            {
                                "grant_ref": "grant-123",
                                "operations": ["Decrypt", "GenerateDataKey"],
                                "grantee": "arn:aws:iam::123456789012:role/BedrockKBRole",
                                "has_constraints": True,
                            }
                        ],
                    },
                    "object_sample": None,
                },
                indicators=[
                    _make_indicator("key_state", "Enabled"),
                    _make_indicator("rotation_enabled", True),
                    _make_indicator("key_policy_statement_count", 1),
                    _make_indicator("grant_count", 1),
                ],
            ),
        ],
    }


def _seg02_measurement() -> dict:
    return {
        "measurement_id": "SEG-02",
        "units": [
            _make_unit(
                "u-seg02",
                ["res-s3-1"],
                "MEASURED",
                {
                    "policy_present": True,
                    "secure_transport_deny_statements": [
                        {
                            "statement_ref": "statement-1",
                            "actions": ["s3:*"],
                            "resource_refs": ["arn:aws:s3:::acme-prod-docs/*"],
                            "principals_summary": "*",
                            "condition_summary": [{"operator": "Bool", "key": "aws:SecureTransport", "value": "false"}],
                            "coverage_scope": "ver condiciones y recursos de la sentencia",
                            "exceptions": [],
                        }
                    ],
                    "bucket_scope_covered": True,
                    "object_scope_covered": True,
                    "tls_version_restrictions": [
                        {"statement_ref": "statement-2", "operator": "NumericLessThan", "value": "1.2"}
                    ],
                    "interpretation": "explicit_deny_identified",
                    "native_transport_context": None,
                },
                indicators=[_make_indicator("explicit_transport_deny_observed", True)],
            )
        ],
    }


def _seg03_measurement() -> dict:
    return {
        "measurement_id": "SEG-03",
        "units": [
            _make_unit(
                "u-seg03-s3",
                ["res-s3-1"],
                "MEASURED",
                {
                    "resource_ref": "res-s3-1",
                    "policy_present": True,
                    "policy_statements": [
                        {
                            "statement_ref": "statement-1",
                            "effect": "Allow",
                            "actions": ["s3:GetObject", "s3:PutObject"],
                            "not_actions": None,
                            "resource_patterns": ["arn:aws:s3:::acme-prod-docs/*"],
                            "not_resources": None,
                            "principals": {"AWS": "arn:aws:iam::210987654321:role/PartnerRole"},
                            "not_principals": None,
                            "conditions": {"StringEquals": ["aws:PrincipalAccount"]},
                            "scope_condition_values": {"StringEquals": {"aws:PrincipalAccount": "210987654321"}},
                            "applies_to_scope": True,
                            "permissions_categories": ["read", "write"],
                        }
                    ],
                    "principals_summary": ["arn:aws:iam::210987654321:role/PartnerRole"],
                    "external_account_refs": ["210987654321"],
                    "scope_resolution": "bucket_policy_with_source_prefix_hints",
                    "owner_account_ref": "123456789012",
                    "public_access_block": {
                        "bucket": {"BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True},
                        "account": {"BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True},
                        "combined": {"BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True},
                    },
                    "policy_is_public": False,
                    "acl_grants": [
                        {"type": "Group", "group_uri": "http://acs.amazonaws.com/groups/s3/LogDelivery", "permission": "WRITE"}
                    ],
                    "object_ownership": "BucketOwnerEnforced",
                    "source_owner_declared": True,
                    "write_delete_grants": [
                        {
                            "statement_ref": "statement-1",
                            "effect": "Allow",
                            "actions": ["s3:PutObject"],
                            "not_actions": None,
                            "resource_patterns": ["arn:aws:s3:::acme-prod-docs/*"],
                            "not_resources": None,
                            "principals": {"AWS": "arn:aws:iam::210987654321:role/PartnerRole"},
                            "not_principals": None,
                            "conditions": {},
                            "scope_condition_values": {},
                            "applies_to_scope": True,
                            "permissions_categories": ["write"],
                        }
                    ],
                },
            ),
            _make_unit(
                "u-seg03-aoss",
                ["res-aoss-1"],
                "MEASURED",
                {
                    "resource_ref": "res-aoss-1",
                    "policy_present": None,
                    "policy_statements": None,
                    "principals_summary": None,
                    "external_account_refs": None,
                    "scope_resolution": "aoss_collection",
                    "owner_account_ref": "123456789012",
                    "network_rules": [
                        {"resource_type": "collection_or_index", "patterns": ["collection/kb-col"], "public_access": False, "source_vpce": ["vpce-0123456789abcdef0"], "source_services": None}
                    ],
                    "data_access_rules": [
                        {"principals": ["arn:aws:iam::123456789012:role/BedrockKBRole"], "permissions": ["aoss:ReadDocument", "aoss:WriteDocument"], "resource_patterns": ["index/kb-col/*"]}
                    ],
                    "matched_network_exposure": "restricted_rules_observed",
                    "other_writers": [],
                },
            ),
        ],
    }


def _seg04_measurement() -> dict:
    return {
        "measurement_id": "SEG-04",
        "units": [
            _make_unit(
                "u-seg04",
                ["res-role-1"],
                "MEASURED",
                {
                    "role_ref": "res-role-1",
                    "linked_functions": ["knowledge_base"],
                    "shared_role": None,
                    "policies": [
                        {
                            "policy_ref": "arn:aws:iam::123456789012:policy/KBReadPolicy",
                            "type": "managed",
                            "version": "v1",
                            "statements": [
                                {
                                    "statement_ref": "statement-1",
                                    "effect": "Allow",
                                    "actions": ["s3:GetObject", "s3:*"],
                                    "not_actions": None,
                                    "resource_patterns": ["arn:aws:s3:::acme-prod-docs/*", "*"],
                                    "not_resources": None,
                                    "principals": None,
                                    "not_principals": None,
                                    "conditions": {},
                                    "scope_condition_values": {},
                                    "applies_to_scope": None,
                                    "permissions_categories": ["read", "wildcard"],
                                }
                            ],
                        },
                        {
                            "policy_ref": "InlineKBAccess",
                            "type": "inline",
                            "version": None,
                            "statements": [],
                        },
                    ],
                    "trust_statements": [
                        {
                            "statement_ref": "statement-1",
                            "effect": "Allow",
                            "actions": ["sts:AssumeRole"],
                            "not_actions": None,
                            "resource_patterns": None,
                            "not_resources": None,
                            "principals": {"Service": "bedrock.amazonaws.com"},
                            "not_principals": None,
                            "conditions": {"StringEquals": ["aws:SourceAccount"]},
                            "scope_condition_values": {"StringEquals": {"aws:SourceAccount": "123456789012"}},
                            "applies_to_scope": None,
                            "permissions_categories": [],
                        }
                    ],
                    "trust_condition_keys": ["aws:SourceAccount"],
                    "permissions_boundary_ref": "arn:aws:iam::123456789012:policy/OrgBoundary",
                    "boundary_statements": [
                        {
                            "statement_ref": "statement-1",
                            "effect": "Allow",
                            "actions": ["s3:GetObject"],
                            "not_actions": None,
                            "resource_patterns": "*",
                            "not_resources": None,
                            "principals": None,
                            "not_principals": None,
                            "conditions": {},
                            "scope_condition_values": {},
                            "applies_to_scope": None,
                            "permissions_categories": ["read"],
                        }
                    ],
                    "wildcard_statements": [
                        {
                            "policy_ref": "arn:aws:iam::123456789012:policy/KBReadPolicy",
                            "statement_ref": "statement-1",
                            "action_wildcard": True,
                            "resource_wildcard": True,
                            "not_action": False,
                            "not_resource": False,
                            "has_conditions": False,
                        }
                    ],
                    "declared_actions": ["s3:*", "s3:GetObject"],
                    "declared_resource_patterns": ["*", "arn:aws:s3:::acme-prod-docs/*"],
                    "outside_discovered_scope_candidates": None,
                },
            )
        ],
    }


def _seg07_measurement() -> dict:
    return {
        "measurement_id": "SEG-07",
        "units": [
            _make_unit(
                "u-seg07",
                ["res-s3-1"],
                "MEASURED",
                {
                    "trails": [
                        {
                            "trail_ref": "res-trail-1",
                            "home_region": "us-east-1",
                            "is_multi_region": True,
                            "is_organization_trail": False,
                            "is_logging": True,
                            "integrity_validation_enabled": True,
                            "destination_refs": ["res-lg-1"],
                            "last_delivery_at": "2026-04-01T09:55:00+00:00",
                            "last_delivery_error": False,
                            "last_cloudwatch_delivery_at": "2026-04-01T09:55:00+00:00",
                            "last_cloudwatch_delivery_error": False,
                            "selectors": [
                                {
                                    "type": "EventSelectors",
                                    "selectors": [
                                        {
                                            "ReadWriteType": "All",
                                            "IncludeManagementEvents": True,
                                            "DataResources": [
                                                {"Type": "AWS::S3::Object", "Values": ["arn:aws:s3:::acme-prod-docs/"]}
                                            ],
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                    "event_coverage": [
                        {
                            "resource_ref": "res-s3-1",
                            "event_category": "Data",
                            "operation_class": "read",
                            "configured": True,
                            "active_trail_refs": ["res-trail-1"],
                            "selector_match_reason": "selector_covers_entire_class",
                            "granularity": "source_prefixes",
                        }
                    ],
                    "coverage_scope": "CloudTrail trails observables en la región",
                },
            )
        ],
    }


def _seg08_measurement(coverage_reason: str | None = "ACCESS_DENIED") -> dict:
    return {
        "measurement_id": "SEG-08",
        "units": [
            _make_unit(
                "u-seg08",
                ["res-kb-1", "res-ds-1", "res-s3-1"],
                "MEASURED",
                {
                    "service_availability": "available",
                    "plans": [
                        {
                            "plan_ref": "arn:aws:guardduty:us-east-1:123456789012:malware-protection-plan/mp-123",
                            "status": "ACTIVE",
                            "status_reasons": [],
                            "bucket_ref": "res-s3-1",
                            "prefix_filters": ["docs/"],
                            "tagging_status": "ENABLED",
                        }
                    ],
                    "relevant_plan_count": 1,
                    "prefix_coverage": "full",
                    "coverage_reason": coverage_reason,
                    "source_prefixes": ["docs/"],
                },
            )
        ],
    }


def _cum01_measurement() -> dict:
    return {
        "measurement_id": "CUM-01",
        "units": [
            _make_unit(
                "u-cum01-tags",
                ["res-s3-1"],
                "MEASURED",
                {
                    "classification_tags": [
                        {"resource_ref": "res-s3-1", "key": "DataClassification", "value": None, "match_reason": "nombre de clave indicativo"}
                    ],
                    "macie": None,
                },
                indicators=[_make_indicator("classification_tags_observed", 1)],
            ),
            _make_unit(
                "u-cum01-macie-avail",
                ["res-kb-1", "res-ds-1", "res-s3-1"],
                "MEASURED",
                {
                    "classification_tags": None,
                    "macie": {
                        "availability": "available",
                        "query_complete": True,
                        "findings": [
                            {
                                "document_ref": "doc-aaaa1111",
                                "category": "CLASSIFICATION",
                                "type": "SensitiveData:S3Object/Personal",
                                "occurrence_count": 3,
                                "severity": "High",
                                "detections": [{"type": "PERSONAL_INFORMATION", "occurrence_count": 3}],
                            }
                        ],
                        "finding_count": 1,
                        "unique_documents": 1,
                        "counts_by_type": {"SensitiveData:S3Object/Personal": 1},
                        "occurrences_by_data_type": {"PERSONAL_INFORMATION": 3},
                        "coverage": {
                            "metric_name": "totalItemsClassified",
                            "scope": "bucket",
                            "observed_value": 8,
                            "denominator": None,
                            "observed_at": "2026-04-01T09:00:00+00:00",
                            "method": "Macie GetResourceProfile. Estadística del bucket completo.",
                        },
                    },
                },
                indicators=[
                    _make_indicator("macie_available", True),
                    _make_indicator("macie_bucket_items_classified", 8),
                    _make_indicator("macie_findings_observed", 1),
                ],
            ),
            _make_unit(
                "u-cum01-macie-denied",
                ["res-kb-1", "res-ds-1", "res-s3-1"],
                "NOT_MEASURED",
                {
                    "classification_tags": None,
                    "macie": {
                        "availability": "unknown",
                        "query_complete": None,
                        "findings": None,
                        "finding_count": None,
                        "unique_documents": None,
                        "counts_by_type": None,
                        "occurrences_by_data_type": None,
                        "coverage": None,
                    },
                },
                indicators=[
                    _make_indicator("macie_available", None, status="NOT_MEASURED", reason_codes=["ACCESS_DENIED"], evidence_refs=["ev-macie-denied"]),
                    _make_indicator("macie_findings_observed", None, status="NOT_MEASURED", reason_codes=["ACCESS_DENIED"], evidence_refs=["ev-macie-denied"]),
                ],
                reason_codes=["ACCESS_DENIED"],
                evidence_refs=["ev-macie-denied"],
            ),
        ],
    }


def _cum02_measurement() -> dict:
    return {
        "measurement_id": "CUM-02",
        "units": [
            _make_unit(
                "u-cum02-rel",
                ["res-kb-1", "res-ds-1", "res-s3-1"],
                "MEASURED",
                {
                    "locations": [
                        {
                            "resource_ref": "res-s3-rep",
                            "role": "replica",
                            "region": "us-west-2",
                            "country": "US",
                            "jurisdiction_label": None,
                            "location_basis": "GetBucketReplication y GetBucketLocation",
                            "certainty": "configured",
                        }
                    ],
                    "replication_rules": [
                        {
                            "source_ref": "res-s3-1",
                            "destination_ref": "res-s3-rep",
                            "destination_region": "us-west-2",
                            "enabled": True,
                            "prefix_filter": "docs/",
                            "scope_applicability": "overlap",
                            "replication_configured": True,
                        }
                    ],
                    "backup_destinations": [
                        {
                            "resource_ref": "res-vault-1",
                            "source_ref": "res-s3-1",
                            "kind": "vault",
                            "region": "us-east-1",
                            "copy_configured": None,
                            "observed_recovery_point": True,
                        }
                    ],
                    "log_destinations": None,
                    "processing_profiles": None,
                    "geo_edges": [
                        {"from_ref": "res-s3-1", "to_ref": "res-s3-rep", "relation_type": "replicates_to", "certainty": "configured", "evidence_refs": ["ev-1"]}
                    ],
                },
            ),
            _make_unit(
                "u-cum02-proc",
                ["res-kb-1"],
                "MEASURED",
                {
                    "locations": [
                        {
                            "resource_ref": "res-prof-1",
                            "role": "processing",
                            "region": "us-west-2",
                            "country": "US",
                            "jurisdiction_label": None,
                            "location_basis": "GetInferenceProfile",
                            "certainty": "potential",
                        }
                    ],
                    "replication_rules": None,
                    "backup_destinations": None,
                    "log_destinations": [{"source_ref": "res-kb-1", "destination_ref": "res-lg-1", "region": "us-east-1"}],
                    "processing_profiles": [
                        {
                            "profile_ref": "res-prof-1",
                            "operation": "parsing",
                            "profile_type": "SYSTEM_DEFINED",
                            "possible_regions": ["us-east-1", "us-west-2"],
                            "region_resolution": "potential",
                        }
                    ],
                    "geo_edges": [
                        {"from_ref": "res-kb-1", "to_ref": "res-prof-1", "relation_type": "uses_processing_profile", "certainty": "potential", "evidence_refs": ["ev-1"]}
                    ],
                },
            ),
        ],
    }


def _cum06_measurement() -> dict:
    return {
        "measurement_id": "CUM-06",
        "units": [
            _make_unit(
                "u-cum06-s3",
                ["res-kb-1", "res-ds-1", "res-s3-1"],
                "MEASURED",
                {
                    "s3_lifecycle": {
                        "rules": [
                            {
                                "rule_ref": "expire-old",
                                "enabled": True,
                                "filters": {"Prefix": "docs/"},
                                "transitions": [{"Days": 30, "StorageClass": "GLACIER"}],
                                "expiration": {"Days": 365},
                                "noncurrent_transitions": None,
                                "noncurrent_expiration": {"NoncurrentDays": 90},
                                "expired_delete_marker": False,
                            }
                        ],
                        "versioning_status": "Enabled",
                        "object_lock": {
                            "enabled": True,
                            "default_mode": "GOVERNANCE",
                            "default_retention_days": 90,
                            "default_retention_years": None,
                        },
                    },
                    "kb_deletion_policy": "DELETE",
                    "replication_delete_marker_status": [{"rule_ref": "rep-1", "status": "Enabled"}],
                    "backup_retention": [
                        {
                            "recovery_point_ref": "res-rp-1",
                            "plan_ref": "arn:aws:backup:us-east-1:123456789012:backup-plan:plan-1",
                            "delete_after_days": 35,
                            "move_to_cold_after_days": None,
                            "calculated_delete_at": "2026-05-06T10:00:00+00:00",
                            "basis": "observed_recovery_point",
                            "plan_rule_lifecycle": {"DeleteAfterDays": 35},
                            "plan_copy_actions": [],
                        }
                    ],
                    "logs_retention": None,
                    "links_to_freshness": ["CAL-02"],
                },
            ),
            _make_unit(
                "u-cum06-logs",
                ["res-kb-1"],
                "MEASURED",
                {
                    "s3_lifecycle": None,
                    "kb_deletion_policy": None,
                    "replication_delete_marker_status": None,
                    "backup_retention": None,
                    "logs_retention": [{"destination_ref": "res-lg-1", "retention_days": 90, "retention_mode": "configured"}],
                    "links_to_freshness": [],
                },
            ),
        ],
    }


def _build_full_18_measurement_report() -> dict:
    return _make_report(
        [
            _cal02_measurement(),
            _cal04_measurement(),
            _cal07_measurement(),
            _cal08_measurement(),
            _cum01_measurement(),
            _cum02_measurement(),
            _cum06_measurement(),
            _res01_measurement(),
            _seg01_measurement(),
            _seg02_measurement(),
            _seg03_measurement(),
            _seg04_measurement(),
            _seg07_measurement(),
            _seg08_measurement(),
            _vis02_m01_measurement(),
            _vis02_m02_measurement(),
            _vis04_measurement(),
            _vis05_measurement(),
        ]
    )


def _facts_by_measurement(payload: dict, mid: str) -> list[dict]:
    return [f["values"]["facts"] for f in payload["facts"] if f["measurement_id"] == mid]


def _get_nested(mapping: dict, dotted_path: str) -> tuple[bool, object]:
    cur: object = mapping
    for part in dotted_path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


class TestF32QualityEvidenceSurvival(TestCase):
    def test_cal02_freshness_survival(self) -> None:
        report = _make_report([_cal02_measurement()])
        san = sanitize_report(report)
        adapted = adapt_e6_report(report)

        san_facts = san["measurements"][0]["units"][0]["facts"]
        adp_facts = _facts_by_measurement(adapted.payload, "CAL-02")[0]
        for key in (
            "active_job_count",
            "completed_job_intervals_hours",
            "filters_resolved",
            "history_complete",
            "hours_since_complete",
            "latest_complete_job",
            "listing_complete",
            "modified_after_finish_count",
        ):
            self.assertIn(key, san_facts)
            self.assertIn(key, adp_facts)
        self.assertEqual(adp_facts["modified_after_finish_count"], 2)
        self.assertEqual(adp_facts["hours_since_complete"], 47.9)
        self.assertEqual(adp_facts["completed_job_intervals_hours"], [24.0, 48.0])
        self.assertEqual(adp_facts["latest_complete_job"]["finished_at_basis"], "updatedAt")
        # document_ref inside candidate_sample is stripped by adapter
        self.assertNotIn("document_ref", adp_facts["candidate_sample"][0])

    def test_cal04_indexing_survival(self) -> None:
        report = _make_report([_cal04_measurement()])
        san = sanitize_report(report)
        adapted = adapt_e6_report(report)

        san_facts = san["measurements"][0]["units"][0]["facts"]
        adp_facts = _facts_by_measurement(adapted.payload, "CAL-04")[0]
        for key in (
            "bedrock_listing_complete",
            "eligible_document_count",
            "filters_resolved",
            "indexed_count",
            "source_listing_complete",
            "status_counts",
            "status_unknown_count",
            "status_verified_count",
            "unmatched_bedrock_count",
        ):
            self.assertEqual(san_facts[key], adp_facts[key])
        self.assertEqual(adp_facts["status_counts"], {"INDEXED": 6, "FAILED": 1, "UNKNOWN": 1})

    def test_cal07_reliability_survival_and_failure_reasons_loss(self) -> None:
        report = _make_report([_cal07_measurement()])
        san = sanitize_report(report)
        adapted = adapt_e6_report(report)

        san_facts = san["measurements"][0]["units"][0]["facts"]
        adp_facts = _facts_by_measurement(adapted.payload, "CAL-07")[0]
        self.assertEqual(adp_facts["status_counts"], {"COMPLETE": 1, "FAILED": 1})
        self.assertEqual(adp_facts["complete_with_doc_errors"], 1)
        self.assertEqual(adp_facts["complete_without_doc_errors"], 0)
        self.assertEqual(adp_facts["complete_stats_unknown"], 0)
        self.assertEqual(adp_facts["comparable_jobs_count"], 2)
        self.assertTrue(adp_facts["history_complete"])
        self.assertEqual(
            adp_facts["recurring_reasons"],
            [{"reason": "MOTIVO_LIBRE_OMITIDO", "count": 1}, {"reason": "ThrottlingException", "count": 1}],
        )
        # Migración R1.4: jobs[].failure_reasons reemplaza texto libre con marcador opaco ['MOTIVO_LIBRE_OMITIDO'] en sanitizador y adaptador
        self.assertEqual(san_facts["jobs"][0]["failure_reasons"], ["MOTIVO_LIBRE_OMITIDO"])
        self.assertEqual(adp_facts["jobs"][0]["failure_reasons"], ["MOTIVO_LIBRE_OMITIDO"])
        # But job status and statistics survive intact
        self.assertEqual(adp_facts["jobs"][0]["statistics"], {"numberOfDocumentsScanned": 8, "numberOfDocumentsFailed": 1})
        # Real collector does NOT emit failed_count (unlike historical V2-07)
        self.assertNotIn("failed_count", adp_facts)

    def test_cal08_vector_health_aoss_managed_s3vectors_and_metrics_window_loss(self) -> None:
        report = _make_report([_cal08_measurement()])
        san, audit = sanitize_report_with_audit(report, allow_original_values=True)
        adapted = adapt_e6_report(report)
        facts_list = _facts_by_measurement(adapted.payload, "CAL-08")
        aoss, managed, s3v = facts_list[0], facts_list[1], facts_list[2]

        # AOSS survival
        self.assertEqual(aoss["storage_type"], "AOSS")
        self.assertEqual(aoss["compatibility"], "match")
        self.assertEqual(aoss["configuration"], {"dimension": 1024, "data_type": "float", "distance_metric": "cosine"})
        self.assertEqual(aoss["count"]["value"], 120)
        self.assertEqual(aoss["metrics"][0]["namespace"], "AWS/AOSS")
        self.assertEqual(aoss["metrics"][0]["name"], "SearchableDocuments")
        self.assertIsInstance(aoss["metrics"][0]["datapoints"], list)
        self.assertEqual(aoss["metrics"][0]["datapoints"][0]["value"], 120.0)
        # Migración R1.4: metrics[].from y metrics[].to ISO sobreviven sin pérdida técnica
        self.assertEqual(san["measurements"][0]["units"][0]["facts"]["metrics"][0]["from"], "2026-04-01T07:00:00+00:00")
        self.assertEqual(san["measurements"][0]["units"][0]["facts"]["metrics"][0]["to"], "2026-04-01T10:00:00+00:00")
        self.assertEqual(aoss["metrics"][0]["from"], "2026-04-01T07:00:00+00:00")
        self.assertEqual(aoss["metrics"][0]["to"], "2026-04-01T10:00:00+00:00")
        lost_fields = {(item["measurement_id"], item["field"]) for item in audit["summary"]["potential_technical_losses"]}
        self.assertNotIn(("CAL-08", "from"), lost_fields)
        self.assertNotIn(("CAL-08", "to"), lost_fields)

        # MANAGED survival
        self.assertEqual(managed["storage_type"], "MANAGED")
        self.assertEqual(managed["compatibility"], "not_applicable")
        self.assertEqual(managed["presence"], "not_exposed")
        self.assertEqual(managed["metrics"][0]["namespace"], "AWS/Bedrock/KnowledgeBases")
        self.assertEqual(managed["metrics"][0]["name"], "Invocations")
        self.assertEqual(managed["metrics"][0]["dimensions"][1], {"Name": "Operation", "Value": "Retrieve"})

        # S3_VECTORS survival
        self.assertEqual(s3v["storage_type"], "S3_VECTORS")
        self.assertEqual(s3v["presence"], "nonempty")
        self.assertIsNone(s3v["metrics"])


class TestF32VisibilityEvidenceSurvival(TestCase):
    def test_res01_m01_responsibility_survival(self) -> None:
        report = _make_report([_res01_measurement()])
        adapted = adapt_e6_report(report)
        adp_facts = _facts_by_measurement(adapted.payload, "RES-01-M01")[0]

        self.assertEqual(adp_facts["custom_tag_count"], 2)
        self.assertTrue(adp_facts["tag_support"])
        self.assertTrue(adp_facts["tags_read"])
        self.assertEqual(len(adp_facts["ownership_candidates"]), 1)
        self.assertEqual(adp_facts["ownership_candidates"][0]["match_reason"], "nombre de clave indicativo")
        self.assertNotEqual(adp_facts["ownership_candidates"][0]["key"], "Owner")
        self.assertNotIn("custom_tag_keys", adp_facts)

    def test_vis02_m01_metadata_survival(self) -> None:
        report = _make_report([_vis02_m01_measurement()])
        adapted = adapt_e6_report(report)
        adp_facts = _facts_by_measurement(adapted.payload, "VIS-02-M01")[0]

        self.assertEqual(adp_facts["additional_present_count"], 1)
        self.assertEqual(adp_facts["field_support"], ["description"])
        self.assertEqual(adp_facts["optional_fields"], [{"key": "description", "origin": "unknown", "present": True}])

    def test_vis02_m02_sidecars_survival(self) -> None:
        report = _make_report([_vis02_m02_measurement()])
        adapted = adapt_e6_report(report)
        adp_facts = _facts_by_measurement(adapted.payload, "VIS-02-M02")[0]

        self.assertEqual(adp_facts["filter_resolution"], "resolved")
        self.assertTrue(adp_facts["listing_complete"])
        self.assertEqual(adp_facts["matched_document_count"], 6)
        self.assertFalse(adp_facts["metadata_files_prefix_observed"])
        self.assertEqual(adp_facts["orphan_sidecar_count"], 1)
        self.assertEqual(adp_facts["unmatched_document_count"], 2)

    def test_vis04_m01_processing_survival_and_private_model_arn(self) -> None:
        report = _make_report([_vis04_measurement()])
        adapted = adapt_e6_report(report)
        adp_facts = _facts_by_measurement(adapted.payload, "VIS-04-M01")[0]

        self.assertEqual(adp_facts["kb_type"], "VECTOR")
        self.assertEqual(adp_facts["source_type"], "S3")
        self.assertEqual(adp_facts["formats"], ["PDF", "TXT"])
        self.assertEqual(adp_facts["chunking"]["strategy"], "FIXED_SIZE")
        self.assertEqual(adp_facts["chunking"]["parameters"]["fixedSizeChunkingConfiguration"]["maxTokens"], 300)
        self.assertIn("foundation-model/", adp_facts["embeddings"]["model_arn"])
        self.assertIn("foundation-model/", adp_facts["parsing"]["model_arn"])
        self.assertEqual(adp_facts["transformations"][0]["type"], "LAMBDA")
        self.assertEqual(adp_facts["observations"][0]["parameter"], "parsing")

        # Edge case: private inference profile ARN in parsing.model_arn is stripped by adapter (ARN_KEY_STRIPPED)
        priv = deepcopy(report)
        priv["measurements"][0]["units"][0]["facts"]["parsing"]["model_arn"] = (
            "arn:aws:bedrock:us-east-1:123456789012:inference-profile/us.anthropic.claude-3-5-sonnet"
        )
        priv_adapted = adapt_e6_report(priv)
        priv_facts = _facts_by_measurement(priv_adapted.payload, "VIS-04-M01")[0]
        self.assertNotIn("model_arn", priv_facts["parsing"])

    def test_vis05_m02_observability_survival_and_arn_redactions(self) -> None:
        report = _make_report([_cal07_measurement(), _vis05_measurement()])
        adapted = adapt_e6_report(report)
        vis_fact_obj = next(f for f in adapted.payload["facts"] if f["measurement_id"] == "VIS-05-M02")
        adp_facts = vis_fact_obj["values"]["facts"]
        indicators = {i["key"]: i["value"] for i in vis_fact_obj["values"]["indicators"]}

        self.assertTrue(adp_facts["association_complete"])
        self.assertEqual(indicators["logging_destination_count"], 1)
        self.assertEqual(indicators["associated_alarm_count"], 1)
        # Counts live in indicators, not in facts (unlike V2-07)
        self.assertNotIn("associated_alarm_count", adp_facts)
        self.assertNotIn("associated_delivery_count", adp_facts)
        # Logging destination core fields survive, while destination_arn & delivery_ref are stripped/redacted
        dest = adp_facts["logging_destinations"][0]
        self.assertEqual(dest["type"], "CWL")
        self.assertEqual(dest["configuration_status"], "configured")
        self.assertEqual(dest["retention_days"], 90)
        self.assertNotIn("destination_arn", dest)
        self.assertIsNone(dest["delivery_ref"])
        # Alarm core fields survive, while alarm_ref and action_refs (projected ARNs) are redacted
        alarm = adp_facts["alarms"][0]
        self.assertEqual(alarm["namespace"], "AWS/Bedrock/KnowledgeBases")
        self.assertEqual(alarm["metric_name"], "ServerErrors")
        self.assertEqual(alarm["state"], "OK")
        self.assertTrue(alarm["actions_enabled"])
        self.assertIsNone(alarm["alarm_ref"])
        self.assertEqual(alarm["action_refs"], [])


class TestF32SecurityEvidenceSurvival(TestCase):
    def test_seg01_06_encryption_layers_and_kms_key_details_survival(self) -> None:
        report = _make_report([_seg01_measurement()])
        adapted = adapt_e6_report(report)
        units = _facts_by_measurement(adapted.payload, "SEG-01-06")
        by_scope = {u["encryption_scope"]: u for u in units}

        self.assertEqual(set(by_scope.keys()), {"storage", "managed_storage", "ingestion_transient", "key"})
        self.assertEqual(by_scope["storage"]["algorithm"], "aws:kms")
        self.assertEqual(by_scope["storage"]["key_management"], "customer_managed")
        self.assertTrue(by_scope["storage"]["key_ref"].startswith("R-"))
        self.assertNotIn("KMSMasterKeyID", by_scope["storage"]["configured_rules"][0])
        self.assertEqual(by_scope["managed_storage"]["key_management"], "service_owned")
        self.assertEqual(by_scope["ingestion_transient"]["algorithm"], "SSE-KMS")

        kd = by_scope["key"]["key_details"]
        self.assertEqual(kd["state"], "Enabled")
        self.assertTrue(kd["rotation_enabled"])
        self.assertEqual(kd["rotation_period_days"], 365)
        self.assertEqual(kd["grants_summary"][0]["operations"], ["Decrypt", "GenerateDataKey"])
        # Documented redactions: grantee & principals.AWS projected ARNs become None in adapter
        self.assertIsNone(kd["grants_summary"][0]["grantee"])
        self.assertIsNone(kd["policy_summary"][0]["principals"]["AWS"])

    def test_seg02_transit_survival_and_resource_refs_redaction(self) -> None:
        report = _make_report([_seg02_measurement()])
        adapted = adapt_e6_report(report)
        adp_facts = _facts_by_measurement(adapted.payload, "SEG-02")[0]

        self.assertTrue(adp_facts["policy_present"])
        self.assertTrue(adp_facts["bucket_scope_covered"])
        self.assertTrue(adp_facts["object_scope_covered"])
        self.assertEqual(adp_facts["interpretation"], "explicit_deny_identified")
        self.assertEqual(adp_facts["tls_version_restrictions"][0]["value"], "1.2")
        stmt = adp_facts["secure_transport_deny_statements"][0]
        self.assertEqual(stmt["condition_summary"][0]["key"], "aws:SecureTransport")
        # Documented redaction: projected S3 ARN inside resource_refs is dropped by adapter
        self.assertEqual(stmt["resource_refs"], [])

    def test_seg03_exposure_s3_and_backing_and_omitted_fields(self) -> None:
        report = _make_report([_seg03_measurement()])
        san = sanitize_report(report)
        adapted = adapt_e6_report(report)

        san_s3 = san["measurements"][0]["units"][0]["facts"]
        adp_s3, adp_aoss = _facts_by_measurement(adapted.payload, "SEG-03")

        # Migración R1.4: external_account_refs y public_access_block.account sobreviven con alias opacos
        self.assertEqual(len(san_s3["external_account_refs"]), 1)
        self.assertEqual(adp_s3["external_account_refs"], ["acct-ext-01"])

        self.assertIn("account", san_s3["public_access_block"])
        self.assertIn("account", adp_s3["public_access_block"])
        self.assertIn("bucket", adp_s3["public_access_block"])
        self.assertIn("combined", adp_s3["public_access_block"])

        # Other S3 exposure fields survive
        self.assertFalse(adp_s3["policy_is_public"])
        self.assertEqual(adp_s3["object_ownership"], "BucketOwnerEnforced")
        self.assertEqual(adp_s3["acl_grants"][0]["group_uri"], "http://acs.amazonaws.com/groups/s3/LogDelivery")
        self.assertEqual(adp_s3["policy_statements"][0]["actions"], ["s3:GetObject", "s3:PutObject"])
        self.assertEqual(adp_s3["write_delete_grants"][0]["permissions_categories"], ["write"])
        # AOSS backing exposure fields survive (S3-only fields absent on AOSS)
        self.assertEqual(adp_aoss["matched_network_exposure"], "restricted_rules_observed")
        self.assertEqual(adp_aoss["data_access_rules"][0]["permissions"], ["aoss:ReadDocument", "aoss:WriteDocument"])
        self.assertNotIn("public_access_block", adp_aoss)

    def test_seg04_identity_survival_arn_redactions_and_suggested_certainty_loss(self) -> None:
        report = _make_report([_seg04_measurement()])
        san, audit = sanitize_report_with_audit(report, allow_original_values=True)
        adapted = adapt_e6_report(report)

        san_facts = san["measurements"][0]["units"][0]["facts"]
        adp_facts = _facts_by_measurement(adapted.payload, "SEG-04")[0]

        self.assertTrue(adp_facts["role_ref"].startswith("R-"))
        self.assertEqual(adp_facts["linked_functions"], ["knowledge_base"])
        self.assertEqual(adp_facts["declared_actions"], ["s3:*", "s3:GetObject"])
        self.assertEqual(adp_facts["trust_statements"][0]["principals"], {"Service": "bedrock.amazonaws.com"})
        self.assertEqual(adp_facts["boundary_statements"][0]["actions"], ["s3:GetObject"])
        self.assertTrue(adp_facts["wildcard_statements"][0]["action_wildcard"])

        # Migración R1.4: permissions_boundary_ref sobrevive como alias opaco PB-001; ARNs de políticas administradas y recursos se redactan
        self.assertIsNotNone(san_facts["permissions_boundary_ref"])
        self.assertEqual(adp_facts["permissions_boundary_ref"], "PB-001")
        self.assertIsNone(adp_facts["policies"][0]["policy_ref"])  # managed policy ARN redacted
        self.assertIsNotNone(adp_facts["policies"][1]["policy_ref"])  # inline policy alias survives
        self.assertEqual(adp_facts["declared_resource_patterns"], ["*"])  # '*' survives, ARN pattern dropped

        # Migración R1.4: certainty='suggested' y provenance='iam_policy' se preservan sin degradarse a 'unknown'
        rel_suggested = next(r for r in adapted.payload["architecture"] if r["relationship_ref"] == "REL-003")
        self.assertEqual(rel_suggested["certainty"], "suggested")
        self.assertEqual(rel_suggested["provenance"], "iam_policy")
        lost_tokens = {(item["field"], item["original_value"]) for item in audit["summary"]["potential_technical_losses"]}
        self.assertNotIn(("certainty", "suggested"), lost_tokens)
        self.assertNotIn(("provenance", "iam_policy"), lost_tokens)

    def test_seg07_audit_survival_and_delivery_error_bool_omission(self) -> None:
        report = _make_report([_seg07_measurement()])
        san = sanitize_report(report)
        adapted = adapt_e6_report(report)

        san_trail = san["measurements"][0]["units"][0]["facts"]["trails"][0]
        adp_facts = _facts_by_measurement(adapted.payload, "SEG-07")[0]
        adp_trail = adp_facts["trails"][0]

        self.assertEqual(adp_facts["coverage_scope"], "CloudTrail trails observables en la región")
        self.assertTrue(adp_facts["event_coverage"][0]["configured"])
        self.assertTrue(adp_trail["is_logging"])
        self.assertTrue(adp_trail["is_multi_region"])
        self.assertTrue(adp_trail["integrity_validation_enabled"])
        # Documented adapter omission: boolean delivery error flags survive sanitizer but are dropped by adapter
        self.assertIs(san_trail["last_delivery_error"], False)
        self.assertNotIn("last_delivery_error", adp_trail)
        self.assertNotIn("last_cloudwatch_delivery_error", adp_trail)

    def test_seg08_malware_survival_and_coverage_reason(self) -> None:
        report = _make_report([_seg08_measurement(coverage_reason="ACCESS_DENIED")])
        adapted = adapt_e6_report(report)
        adp_facts = _facts_by_measurement(adapted.payload, "SEG-08")[0]

        self.assertEqual(adp_facts["service_availability"], "available")
        self.assertEqual(adp_facts["relevant_plan_count"], 1)
        self.assertEqual(adp_facts["prefix_coverage"], "full")
        self.assertEqual(adp_facts["coverage_reason"], "ACCESS_DENIED")
        self.assertEqual(adp_facts["plans"][0]["status"], "ACTIVE")
        self.assertEqual(adp_facts["plans"][0]["tagging_status"], "ENABLED")
        # plan_ref (ARN) redacted and prefix_filters omitted
        self.assertIsNone(adp_facts["plans"][0]["plan_ref"])
        self.assertNotIn("prefix_filters", adp_facts["plans"][0])


class TestF32ComplianceEvidenceSurvival(TestCase):
    def test_cum01_classification_and_macie_available_disabled_access_denied(self) -> None:
        report = _make_report([_cum01_measurement()])
        san, audit = sanitize_report_with_audit(report, allow_original_values=True)
        adapted = adapt_e6_report(report)
        tags_u, macie_avail_u, macie_denied_u = _facts_by_measurement(adapted.payload, "CUM-01")

        # Classification tags survive with pseudonymized key and preserved match_reason
        self.assertEqual(tags_u["classification_tags"][0]["match_reason"], "nombre de clave indicativo")
        self.assertNotEqual(tags_u["classification_tags"][0]["key"], "DataClassification")

        # Migración R1.4: tokens controlados Macie finding/detection type sobreviven al sanitizador v2.3
        self.assertEqual(macie_avail_u["macie"]["availability"], "available")
        self.assertTrue(macie_avail_u["macie"]["query_complete"])
        self.assertEqual(macie_avail_u["macie"]["finding_count"], 1)
        self.assertEqual(macie_avail_u["macie"]["coverage"]["observed_value"], 8)
        self.assertEqual(macie_avail_u["macie"]["findings"][0]["type"], "SensitiveData:S3Object/Personal")
        self.assertEqual(macie_avail_u["macie"]["findings"][0]["detections"][0]["type"], "PERSONAL_INFORMATION")
        self.assertEqual(macie_avail_u["macie"]["findings"][0]["severity"], "High")
        lost_macie = [item for item in audit["summary"]["potential_technical_losses"] if item["measurement_id"] == "CUM-01"]
        self.assertEqual(len(lost_macie), 0)

        # Macie AccessDenied -> availability='unknown' (NEVER 'disabled'), NOT_MEASURED, not skipped_by_config
        self.assertEqual(macie_denied_u["macie"]["availability"], "unknown")
        self.assertIsNone(macie_denied_u["macie"]["finding_count"])
        denied_fact = [f for f in adapted.payload["facts"] if f["measurement_id"] == "CUM-01"][2]
        self.assertEqual(denied_fact["status"], "NOT_MEASURED")
        self.assertNotIn("omission_reason", denied_fact)

    def test_cum02_locations_replication_backup_logs_and_processing_profiles(self) -> None:
        report = _make_report([_cum02_measurement()])
        adapted = adapt_e6_report(report)
        rel_u, proc_u = _facts_by_measurement(adapted.payload, "CUM-02")

        self.assertEqual(rel_u["locations"][0]["region"], "us-west-2")
        self.assertEqual(rel_u["locations"][0]["certainty"], "configured")
        self.assertEqual(rel_u["replication_rules"][0]["destination_region"], "us-west-2")
        self.assertNotIn("prefix_filter", rel_u["replication_rules"][0])
        self.assertTrue(rel_u["backup_destinations"][0]["observed_recovery_point"])
        self.assertEqual(rel_u["geo_edges"][0]["relation_type"], "replicates_to")

        self.assertEqual(proc_u["log_destinations"][0]["region"], "us-east-1")
        self.assertEqual(proc_u["processing_profiles"][0]["possible_regions"], ["us-east-1", "us-west-2"])
        self.assertEqual(proc_u["processing_profiles"][0]["region_resolution"], "potential")

    def test_cum06_retention_s3_lifecycle_nested_object_lock_backup_and_logs(self) -> None:
        report = _make_report([_cal02_measurement(), _cum06_measurement()])
        adapted = adapt_e6_report(report)
        s3_u, logs_u = _facts_by_measurement(adapted.payload, "CUM-06")

        # Real collector nests object_lock under s3_lifecycle, NOT at facts root
        self.assertNotIn("object_lock", s3_u)
        self.assertIn("object_lock", s3_u["s3_lifecycle"])
        self.assertTrue(s3_u["s3_lifecycle"]["object_lock"]["enabled"])
        self.assertEqual(s3_u["s3_lifecycle"]["object_lock"]["default_mode"], "GOVERNANCE")
        self.assertEqual(s3_u["s3_lifecycle"]["versioning_status"], "Enabled")
        self.assertEqual(s3_u["kb_deletion_policy"], "DELETE")
        self.assertEqual(s3_u["replication_delete_marker_status"][0]["status"], "Enabled")
        self.assertEqual(s3_u["backup_retention"][0]["delete_after_days"], 35)
        self.assertIsNone(s3_u["backup_retention"][0]["plan_ref"])  # backup plan ARN redacted
        self.assertEqual(logs_u["logs_retention"][0]["retention_days"], 90)
        self.assertEqual(logs_u["logs_retention"][0]["retention_mode"], "configured")


class TestF32CorpusCoverageAndV2FixtureContrast(TestCase):
    def test_historical_v2_fixtures_diverge_from_real_collectors(self) -> None:
        scenarios = {
            s["scenario_id"]: s["e6_report"]
            for s in json.loads(V2_SCENARIOS_PATH.read_text(encoding="utf-8"))["scenarios"]
        }
        # V2-08 uses scalar datapoints=20.0 instead of real list[dict]
        v208_cal08 = next(m for m in scenarios["V2-08-ARCHITECTURE-INCOMPATIBILITY"]["measurements"] if m["measurement_id"] == "CAL-08")
        self.assertIsInstance(v208_cal08["units"][0]["facts"]["metrics"][0]["datapoints"], float)

        # V2-09 uses composite encryption_scope='source_and_managed_storage' and key_management='AWS'
        v209_seg01 = next(m for m in scenarios["V2-09-AWS-MANAGED-ENCRYPTION"]["measurements"] if m["measurement_id"] == "SEG-01-06")
        self.assertEqual(v209_seg01["units"][0]["facts"]["encryption_scope"], "source_and_managed_storage")
        self.assertEqual(v209_seg01["units"][0]["facts"]["key_management"], "AWS")

        # V2-07 places failed_count in CAL-07 facts and associated_alarm_count in VIS-05-M02 facts
        v207_cal07 = next(m for m in scenarios["V2-07-INGESTION-FAILURES-NO-ALARMS"]["measurements"] if m["measurement_id"] == "CAL-07")
        self.assertIn("failed_count", v207_cal07["units"][0]["facts"])
        v207_vis05 = next(m for m in scenarios["V2-07-INGESTION-FAILURES-NO-ALARMS"]["measurements"] if m["measurement_id"] == "VIS-05-M02")
        self.assertIn("associated_alarm_count", v207_vis05["units"][0]["facts"])
        self.assertNotIn("association_complete", v207_vis05["units"][0]["facts"])

        # V2-13 uses macie.status='NOT_MEASURED' instead of real macie.availability='unknown'
        v213_cum01 = next(m for m in scenarios["V2-13-MACIE-ACCESS-DENIED"]["measurements"] if m["measurement_id"] == "CUM-01")
        self.assertNotIn("availability", v213_cum01["units"][0]["facts"]["macie"])

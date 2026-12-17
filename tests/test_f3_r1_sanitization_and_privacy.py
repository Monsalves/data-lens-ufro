"""F3-R1 (R1.4) targeted tests for sanitization v2.3, evidence adapter v1.2,
semantic preservation (H06/H07), R1.4 audit categories, and strict privacy invariants.
"""

from __future__ import annotations

import json
import re
from unittest import TestCase

from backend.assessment.e6_catalog import CATALOG
from backend.assessment.e6_sanitize import (
    AUDIT_BY_TYPE_KEYS,
    AUDIT_R14_CATEGORIES,
    NORMALIZED_FAILURE_REASON_CATEGORIES,
    SANITIZER_VERSION,
    build_audit_envelope,
    sanitize_report,
    sanitize_report_with_audit,
)
from backend.recommendations.evidence_adapter import (
    EVIDENCE_ADAPTER_VERSION,
    adapt_e6_report,
)


ACCOUNT_12_RE = re.compile(r"(?<![0-9])[0-9]{12}(?![0-9])")


def _make_unit(
    unit_id: str,
    scope_refs: list[str],
    facts: dict,
    *,
    status: str = "MEASURED",
    indicators: list[dict] | None = None,
    evidence_refs: list[str] | None = None,
    limitations: list[str] | None = None,
) -> dict:
    return {
        "unit_id": unit_id,
        "scope_refs": scope_refs,
        "status": status,
        "reason_codes": [],
        "evidence_refs": evidence_refs if evidence_refs is not None else ["ev-1"],
        "facts": facts,
        "indicators": indicators or [],
        "limitations": limitations or [],
    }


def _make_report(
    measurements: list[dict],
    *,
    resources: list[dict] | None = None,
    relationships: list[dict] | None = None,
    evidence: list[dict] | None = None,
) -> dict:
    res_list = resources if resources is not None else [
        {
            "resource_id": "res-kb-1",
            "type": "knowledge_base",
            "service": "bedrock-agent",
            "arn": "arn:aws:bedrock:us-east-1:123456789012:knowledge-base/KBSECRET01",
            "name": "kb-cliente-confidencial",
            "region": "us-east-1",
            "account_ref": "123456789012",
            "evidence_refs": ["ev-1"],
            "attributes": {"freshly_verified": True},
        },
        {
            "resource_id": "res-s3-1",
            "type": "s3_bucket",
            "service": "s3",
            "arn": "arn:aws:s3:::bucket-cliente-acme-prod",
            "name": "bucket-cliente-acme-prod",
            "region": "us-east-1",
            "account_ref": "123456789012",
            "evidence_refs": ["ev-1"],
            "attributes": {},
        },
        {
            "resource_id": "res-role-1",
            "type": "iam_role",
            "service": "iam",
            "arn": "arn:aws:iam::123456789012:role/RoleClienteSugerido",
            "name": "RoleClienteSugerido",
            "region": None,
            "account_ref": "123456789012",
            "evidence_refs": ["ev-1"],
            "attributes": {},
        },
        {
            "resource_id": "res-role-2",
            "type": "iam_role",
            "service": "iam",
            "arn": "arn:aws:iam::123456789012:role/RoleSinBoundary",
            "name": "RoleSinBoundary",
            "region": None,
            "account_ref": "123456789012",
            "evidence_refs": ["ev-1"],
            "attributes": {},
        },
    ]
    rel_list = relationships if relationships is not None else [
        {
            "relationship_id": "rel-1",
            "from_resource_id": "res-kb-1",
            "to_resource_id": "res-role-1",
            "relation_type": "uses_role",
            "provenance": "iam_policy",
            "certainty": "suggested",
            "evidence_refs": ["ev-1"],
        },
        {
            "relationship_id": "rel-2",
            "from_resource_id": "res-kb-1",
            "to_resource_id": "res-role-2",
            "relation_type": "uses_role",
            "provenance": "configuration",
            "certainty": "configured",
            "evidence_refs": ["ev-1"],
        },
    ]
    ev_list = evidence if evidence is not None else [
        {
            "evidence_id": "ev-1",
            "service": "bedrock-agent",
            "operation": "GetKnowledgeBase",
            "region": "us-east-1",
            "queried_at": "2026-04-01T10:00:01+00:00",
            "outcome": "success",
            "error_code": None,
            "error_message": None,
            "request_summary": {},
            "scope_refs": ["res-kb-1"],
        }
    ]
    for m in measurements:
        mid = m["measurement_id"]
        m["title"] = CATALOG[mid][1]
        m["summary"] = {
            "units": len(m["units"]),
            "measured": sum(u["status"] == "MEASURED" for u in m["units"]),
        }
    return {
        "schema_version": "1.1",
        "catalog_version": "2026-12-04",
        "scan_id": "e6-r14-test-0001",
        "started_at": "2026-04-01T10:00:00+00:00",
        "finished_at": "2026-04-01T10:05:00+00:00",
        "scan_status": "completed",
        "scope": {
            "account_ref": "123456789012",
            "region": "us-east-1",
            "selection": [m["measurement_id"] for m in measurements],
            "selected_cases": ["res-kb-1"],
            "source_format": "MULTIFORMAT",
        },
        "resources": res_list,
        "relationships": rel_list,
        "measurements": measurements,
        "enrichments": [],
        "evidence": ev_list,
        "summary": {
            "measurements_total": len(measurements),
            "status_counts": {
                "measured": len(measurements),
                "partially_measured": 0,
                "not_measured": 0,
                "not_applicable": 0,
            },
            "applicable_or_unknown": len(measurements),
            "fully_measured_pct": 100.0,
        },
        "limitations": [],
    }


def _fact_by_mid(payload: dict, mid: str) -> dict:
    return next(f["values"]["facts"] for f in payload["facts"] if f["measurement_id"] == mid)


class F3R1SanitizationAndPrivacyTests(TestCase):
    """Verify all R1.4 (H06/H07) fixes and non-leakage privacy guarantees."""

    def test_versions_and_r14_audit_categories(self) -> None:
        self.assertEqual(SANITIZER_VERSION, "2.3")
        self.assertEqual(EVIDENCE_ADAPTER_VERSION, "1.3")

        report = _make_report([
            {
                "measurement_id": "CAL-07",
                "units": [
                    _make_unit(
                        "u-cal07",
                        ["res-kb-1"],
                        {
                            "jobs": [
                                {
                                    "job_id": "job-1",
                                    "status": "FAILED",
                                    "started_at": "2026-04-01T09:00:00+00:00",
                                    "finished_at": "2026-04-01T09:05:00+00:00",
                                    "failure_reasons": [
                                        "ThrottlingException",
                                        "AccessDeniedException: arn:aws:iam::123456789012:role/ClienteX s3://priv/doc.pdf",
                                    ],
                                }
                            ]
                        },
                    )
                ],
            }
        ])
        san, audit = sanitize_report_with_audit(report, allow_original_values=True)
        adapted = adapt_e6_report(report)
        merged = build_audit_envelope(
            audit["transformations"] + adapted.adapter_audit["transformations"],
            sanitizer_version=SANITIZER_VERSION,
            allow_original_values=True,
            preserved_count=audit["summary"]["by_type"]["preserved"],
        )

        # Backward compatibility with F1 by_type keys
        self.assertEqual(
            set(merged["summary"]["by_type"].keys()),
            set(AUDIT_BY_TYPE_KEYS) | {"potential_technical_loss"},
        )
        # R1.4 by_category breakdown
        by_cat = merged["summary"]["by_category"]
        self.assertEqual(set(by_cat.keys()), set(AUDIT_R14_CATEGORIES))
        self.assertGreater(by_cat["preserved"], 0)
        self.assertGreater(by_cat["semantic_normalization"], 0)
        self.assertGreater(by_cat["pseudonymized_identifier"], 0)
        self.assertEqual(by_cat["confirmed_loss"], 0)
        for ev in merged["transformations"]:
            self.assertIn(ev["audit_category"], AUDIT_R14_CATEGORIES)
        self.assertEqual(san["sanitization"]["version"], "2.3")
        self.assertEqual(adapted.adapter_audit["evidence_adapter_version"], "1.3")

    def test_h06_1_preserve_suggested_certainty_and_iam_policy_provenance(self) -> None:
        report = _make_report([
            {
                "measurement_id": "SEG-04",
                "units": [
                    _make_unit("u-seg04", ["res-role-1"], {"role_ref": "res-role-1"})
                ],
            }
        ])
        san, audit = sanitize_report_with_audit(report, allow_original_values=True)
        self.assertEqual(san["relationships"][0]["certainty"], "suggested")
        self.assertEqual(san["relationships"][0]["provenance"], "iam_policy")
        self.assertEqual(san["relationships"][1]["certainty"], "configured")
        self.assertEqual(audit["summary"]["potential_technical_losses_count"], 0)

        adapted = adapt_e6_report(report)
        self.assertEqual(adapted.payload["architecture"][0]["certainty"], "suggested")
        self.assertEqual(adapted.payload["architecture"][0]["provenance"], "iam_policy")
        self.assertEqual(adapted.payload["architecture"][1]["certainty"], "configured")

    def test_h06_2_preserve_cal08_metrics_from_to_and_reject_non_timestamps(self) -> None:
        report = _make_report([
            {
                "measurement_id": "CAL-08",
                "units": [
                    _make_unit(
                        "u-cal08",
                        ["res-kb-1"],
                        {
                            "metrics": [
                                {
                                    "namespace": "AWS/Bedrock/KnowledgeBases",
                                    "name": "Invocations",
                                    "from": "2026-03-02T10:00:00+00:00",
                                    "to": "2026-04-01T10:00:00+00:00",
                                    "datapoints": [
                                        {"timestamp": "2026-04-01T09:00:00+00:00", "value": 12.0}
                                    ],
                                },
                                {
                                    "namespace": "AWS/Bedrock/KnowledgeBases",
                                    "name": "ClientErrors",
                                    "from": "texto-privado-cliente-invalido",
                                    "to": "s3://bucket-secreto/ruta.pdf",
                                    "datapoints": [],
                                },
                            ]
                        },
                    )
                ],
            }
        ])
        san = sanitize_report(report)
        m0 = san["measurements"][0]["units"][0]["facts"]["metrics"][0]
        m1 = san["measurements"][0]["units"][0]["facts"]["metrics"][1]
        self.assertEqual(m0["from"], "2026-03-02T10:00:00+00:00")
        self.assertEqual(m0["to"], "2026-04-01T10:00:00+00:00")
        self.assertIsNone(m1["from"])
        self.assertIsNone(m1["to"])

        adapted = adapt_e6_report(report)
        facts = _fact_by_mid(adapted.payload, "CAL-08")
        self.assertEqual(facts["metrics"][0]["from"], "2026-03-02T10:00:00+00:00")
        self.assertEqual(facts["metrics"][0]["to"], "2026-04-01T10:00:00+00:00")
        self.assertIsNone(facts["metrics"][1]["from"])
        self.assertIsNone(facts["metrics"][1]["to"])
        wire = json.dumps(adapted.payload)
        self.assertNotIn("texto-privado-cliente-invalido", wire)
        self.assertNotIn("bucket-secreto", wire)

    def test_h06_3_preserve_macie_public_types_and_pseudonymize_custom_identifiers(self) -> None:
        custom_arn = "arn:aws:macie2:us-east-1:123456789012:custom-data-identifier/secret-custom-rule"
        report = _make_report([
            {
                "measurement_id": "CUM-01",
                "units": [
                    _make_unit(
                        "u-cum01",
                        ["res-s3-1"],
                        {
                            "classification_tags": None,
                            "macie": {
                                "availability": "available",
                                "query_complete": True,
                                "finding_count": 2,
                                "unique_documents": 2,
                                "counts_by_type": {
                                    "SensitiveData:S3Object/Personal": 1,
                                    "SensitiveData:S3Object/Financial": 1,
                                },
                                "occurrences_by_data_type": {
                                    "EMAIL_ADDRESS": 5,
                                    "CREDIT_CARD_NUMBER": 2,
                                    custom_arn: 1,
                                },
                                "findings": [
                                    {
                                        "document_ref": "doc-secret-payroll-2026.pdf",
                                        "category": "CLASSIFICATION",
                                        "type": "SensitiveData:S3Object/Personal",
                                        "occurrence_count": 5,
                                        "severity": "High",
                                        "detections": [
                                            {"type": "EMAIL_ADDRESS", "occurrence_count": 5},
                                            {"type": custom_arn, "occurrence_count": 1},
                                        ],
                                    },
                                    {
                                        "document_ref": "doc-secret-cards-2026.pdf",
                                        "category": "CLASSIFICATION",
                                        "type": "SensitiveData:S3Object/Financial",
                                        "occurrence_count": 2,
                                        "severity": "High",
                                        "detections": [
                                            {"type": "CREDIT_CARD_NUMBER", "occurrence_count": 2},
                                            {"type": "PrivateClientEntityName", "occurrence_count": 1},
                                        ],
                                    },
                                ],
                            },
                        },
                    )
                ],
            }
        ])
        san = sanitize_report(report)
        macie_san = san["measurements"][0]["units"][0]["facts"]["macie"]
        self.assertEqual(macie_san["findings"][0]["type"], "SensitiveData:S3Object/Personal")
        self.assertEqual(macie_san["findings"][0]["detections"][0]["type"], "EMAIL_ADDRESS")
        self.assertTrue(macie_san["findings"][0]["detections"][1]["type"].startswith("macie_custom-"))
        self.assertEqual(macie_san["findings"][1]["type"], "SensitiveData:S3Object/Financial")
        self.assertEqual(macie_san["findings"][1]["detections"][0]["type"], "CREDIT_CARD_NUMBER")
        self.assertIsNone(macie_san["findings"][1]["detections"][1]["type"])
        self.assertIn("SensitiveData:S3Object/Personal", macie_san["counts_by_type"])
        self.assertIn("EMAIL_ADDRESS", macie_san["occurrences_by_data_type"])

        adapted = adapt_e6_report(report)
        macie_ad = _fact_by_mid(adapted.payload, "CUM-01")["macie"]
        self.assertEqual(macie_ad["findings"][0]["type"], "SensitiveData:S3Object/Personal")
        self.assertEqual(macie_ad["findings"][0]["detections"][0]["type"], "EMAIL_ADDRESS")
        self.assertTrue(macie_ad["findings"][0]["detections"][1]["type"].startswith("macie_custom-"))
        self.assertEqual(macie_ad["findings"][1]["type"], "SensitiveData:S3Object/Financial")
        self.assertEqual(macie_ad["findings"][1]["detections"][0]["type"], "CREDIT_CARD_NUMBER")
        self.assertIsNone(macie_ad["findings"][1]["detections"][1]["type"])
        self.assertEqual(macie_ad["counts_by_type"]["SensitiveData:S3Object/Personal"], 1)
        self.assertEqual(macie_ad["occurrences_by_data_type"]["EMAIL_ADDRESS"], 5)

        wire = json.dumps(adapted.payload)
        for leak in (
            "secret-custom-rule",
            "PrivateClientEntityName",
            "doc-secret-payroll-2026.pdf",
            "doc-secret-cards-2026.pdf",
            "123456789012",
        ):
            self.assertNotIn(leak, wire)

    def test_h06_4_cal07_failure_reasons_normalized_without_leaking_free_text(self) -> None:
        report = _make_report([
            {
                "measurement_id": "CAL-07",
                "units": [
                    _make_unit(
                        "u-cal07",
                        ["res-kb-1"],
                        {
                            "jobs": [
                                {
                                    "job_id": "job-fail-1",
                                    "status": "FAILED",
                                    "started_at": "2026-04-01T08:00:00+00:00",
                                    "finished_at": "2026-04-01T08:02:00+00:00",
                                    "failure_reasons": [
                                        "ACCESS_DENIED",
                                        "ThrottlingException",
                                        "ValidationException: Invalid PDF s3://cliente-secreto/hr/salarios.pdf",
                                        "Customer ACME Corp file /mnt/private/contrato.docx could not be parsed",
                                        "MOTIVO_LIBRE_OMITIDO",
                                    ],
                                }
                            ]
                        },
                    )
                ],
            }
        ])
        san, audit = sanitize_report_with_audit(report, allow_original_values=True)
        san_reasons = san["measurements"][0]["units"][0]["facts"]["jobs"][0]["failure_reasons"]
        self.assertEqual(
            san_reasons,
            ["ACCESS_DENIED", "THROTTLING", "VALIDATION_ERROR", "UNKNOWN_REASON", "MOTIVO_LIBRE_OMITIDO"],
        )
        for cat in san_reasons:
            self.assertIn(cat, NORMALIZED_FAILURE_REASON_CATEGORIES)

        # Free-text originals must NEVER appear in audit even when allow_original_values=True
        audit_wire = json.dumps(audit)
        for leak in ("cliente-secreto", "salarios.pdf", "ACME Corp", "contrato.docx"):
            self.assertNotIn(leak, audit_wire)

        adapted = adapt_e6_report(report)
        ad_reasons = _fact_by_mid(adapted.payload, "CAL-07")["jobs"][0]["failure_reasons"]
        self.assertEqual(
            ad_reasons,
            ["ACCESS_DENIED", "THROTTLING", "VALIDATION_ERROR", "UNKNOWN_REASON", "MOTIVO_LIBRE_OMITIDO"],
        )
        payload_wire = json.dumps(adapted.payload)
        for leak in ("cliente-secreto", "salarios.pdf", "ACME Corp", "contrato.docx"):
            self.assertNotIn(leak, payload_wire)

    def test_h06_5_and_h06_7_seg03_external_account_refs_and_public_access_block_account(self) -> None:
        ext_acct_1 = "210987654321"
        ext_acct_2 = "333444555666"
        report = _make_report([
            {
                "measurement_id": "SEG-03",
                "units": [
                    _make_unit(
                        "u-seg03",
                        ["res-s3-1"],
                        {
                            "resource_ref": "res-s3-1",
                            "external_account_refs": [ext_acct_1, ext_acct_2],
                            "public_access_block": {
                                "account": {
                                    "BlockPublicAcls": True,
                                    "IgnorePublicAcls": True,
                                    "BlockPublicPolicy": True,
                                    "RestrictPublicBuckets": False,
                                },
                                "bucket": {
                                    "BlockPublicAcls": False,
                                    "IgnorePublicAcls": False,
                                    "BlockPublicPolicy": False,
                                    "RestrictPublicBuckets": False,
                                },
                                "combined": {
                                    "BlockPublicAcls": True,
                                    "IgnorePublicAcls": True,
                                    "BlockPublicPolicy": True,
                                    "RestrictPublicBuckets": False,
                                },
                            },
                        },
                    )
                ],
            }
        ])
        san = sanitize_report(report)
        san_seg03 = san["measurements"][0]["units"][0]["facts"]
        self.assertEqual(len(san_seg03["external_account_refs"]), 2)
        self.assertNotIn(ext_acct_1, san_seg03["external_account_refs"])
        self.assertNotIn(ext_acct_2, san_seg03["external_account_refs"])

        adapted = adapt_e6_report(report)
        ad_seg03 = _fact_by_mid(adapted.payload, "SEG-03")
        self.assertEqual(ad_seg03["external_account_refs"], ["acct-ext-01", "acct-ext-02"])
        self.assertEqual(
            adapted.reference_map.external_account_by_ref,
            {"acct-ext-01": ext_acct_1, "acct-ext-02": ext_acct_2},
        )
        self.assertEqual(
            ad_seg03["public_access_block"]["account"],
            {
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": False,
            },
        )

        # No 12-digit account ID (real or 900... fictitious) may appear in prompt payload
        payload_wire = json.dumps(adapted.payload)
        self.assertIsNone(ACCOUNT_12_RE.search(payload_wire))
        self.assertNotIn(ext_acct_1, payload_wire)
        self.assertNotIn(ext_acct_2, payload_wire)

    def test_h06_6_seg04_permissions_boundary_ref_preserved_as_opaque_ref(self) -> None:
        boundary_arn = "arn:aws:iam::123456789012:policy/OrgSecretBoundaryPolicy"
        report = _make_report([
            {
                "measurement_id": "SEG-04",
                "units": [
                    _make_unit(
                        "u-seg04-with-pb",
                        ["res-role-1"],
                        {
                            "role_ref": "res-role-1",
                            "permissions_boundary_ref": boundary_arn,
                            "boundary_statements": [],
                        },
                    ),
                    _make_unit(
                        "u-seg04-without-pb",
                        ["res-role-2"],
                        {
                            "role_ref": "res-role-2",
                            "permissions_boundary_ref": None,
                            "boundary_statements": None,
                        },
                    ),
                ],
            }
        ])
        adapted = adapt_e6_report(report)
        seg04_units = [f["values"]["facts"] for f in adapted.payload["facts"] if f["measurement_id"] == "SEG-04"]
        self.assertEqual(seg04_units[0]["permissions_boundary_ref"], "PB-001")
        self.assertIsNone(seg04_units[1]["permissions_boundary_ref"])
        self.assertEqual(adapted.reference_map.policy_by_ref, {"PB-001": boundary_arn})

        payload_wire = json.dumps(adapted.payload)
        self.assertNotIn("OrgSecretBoundaryPolicy", payload_wire)
        self.assertNotIn("arn:aws:iam::", payload_wire)
        self.assertIsNone(ACCOUNT_12_RE.search(payload_wire))

    def test_h07_cum06_s3_lifecycle_object_lock_survives_end_to_end(self) -> None:
        report = _make_report([
            {
                "measurement_id": "CUM-06",
                "units": [
                    _make_unit(
                        "u-cum06",
                        ["res-s3-1"],
                        {
                            "resource_ref": "res-s3-1",
                            "kb_deletion_policy": "RETAIN",
                            "s3_lifecycle": {
                                "versioning_status": "Enabled",
                                "rules": [],
                                "object_lock": {
                                    "enabled": True,
                                    "default_mode": "COMPLIANCE",
                                    "default_retention_days": 365,
                                    "default_retention_years": None,
                                },
                            },
                        },
                    )
                ],
            }
        ])
        san, audit = sanitize_report_with_audit(report, allow_original_values=True)
        expected_lock = {
            "enabled": True,
            "default_mode": "COMPLIANCE",
            "default_retention_days": 365,
            "default_retention_years": None,
        }
        self.assertEqual(
            san["measurements"][0]["units"][0]["facts"]["s3_lifecycle"]["object_lock"],
            expected_lock,
        )
        self.assertEqual(audit["summary"]["potential_technical_losses_count"], 0)

        adapted = adapt_e6_report(report)
        ad_cum06 = _fact_by_mid(adapted.payload, "CUM-06")
        self.assertEqual(ad_cum06["s3_lifecycle"]["object_lock"], expected_lock)
        self.assertNotIn("object_lock", ad_cum06)

    def test_privacy_invariants_block_tags_secrets_arns_and_account_outside_pab(self) -> None:
        report = _make_report([
            {
                "measurement_id": "SEG-03",
                "units": [
                    _make_unit(
                        "u-seg03-priv",
                        ["res-s3-1"],
                        {
                            "resource_ref": "res-s3-1",
                            "account": "999888777666",
                            "tags": {"Owner": "maria.perez@cliente.com", "CostCenter": "FIN-SECRET-99"},
                            "custom_metadata_values": {"client_secret": "AKIAIOSFODNN7EXAMPLE"},
                            "error_message": "Fallo accediendo a s3://bucket-cliente-acme-prod/confidencial.pdf",
                            "public_access_block": {
                                "account": {
                                    "BlockPublicAcls": True,
                                    "IgnorePublicAcls": True,
                                    "BlockPublicPolicy": True,
                                    "RestrictPublicBuckets": True,
                                }
                            },
                        },
                    )
                ],
            }
        ])
        san, audit = sanitize_report_with_audit(report, allow_original_values=True)
        adapted = adapt_e6_report(report)
        ad_seg03 = _fact_by_mid(adapted.payload, "SEG-03")
        # Root 'account' remains omitted, while public_access_block.account survives
        self.assertNotIn("account", ad_seg03)
        self.assertTrue(ad_seg03["public_access_block"]["account"]["BlockPublicAcls"])
        self.assertNotIn("tags", ad_seg03)
        self.assertNotIn("custom_metadata_values", ad_seg03)
        self.assertNotIn("error_message", ad_seg03)

        for blob in (json.dumps(san), json.dumps(adapted.payload), json.dumps(audit)):
            for forbidden in (
                "123456789012",
                "999888777666",
                "maria.perez@cliente.com",
                "FIN-SECRET-99",
                "AKIAIOSFODNN7EXAMPLE",
                "bucket-cliente-acme-prod",
                "confidencial.pdf",
                "kb-cliente-confidencial",
                "RoleClienteSugerido",
            ):
                self.assertNotIn(forbidden, blob)


if __name__ == "__main__":
    import unittest
    unittest.main()

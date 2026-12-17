"""Comprehensive F1 regression suite (S6): contextual sanitization, semantic preservation,
evidence adapter projection, S5 audit coverage, and security edge cases.
"""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys
from unittest import TestCase

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from backend.assessment.e6_catalog import CATALOG
from backend.assessment.e6_html import validate
from backend.assessment.e6_sanitize import (
    AUDIT_BY_TYPE_KEYS,
    SANITIZER_VERSION,
    WITHHELD,
    _Projection,
    sanitize_report,
    sanitize_report_with_audit,
)
from backend.recommendations.evidence_adapter import (
    EVIDENCE_ADAPTER_VERSION,
    SensitiveLeakError,
    adapt_e6_report,
)
from test_e6_evidence import fixture_scan, measurement


SCENARIOS_PATH = Path(__file__).resolve().parent / "scenarios" / "v2_controlled_scenarios.json"


def _load_scenarios() -> list[dict]:
    return list(json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))["scenarios"])


def _scenario_by_id(scenario_id: str) -> dict:
    return next(item for item in _load_scenarios() if item["scenario_id"] == scenario_id)


def _find_fact(payload: dict, measurement_id: str) -> dict:
    return next(f for f in payload["facts"] if f["measurement_id"] == measurement_id)


class F1FindingsH01ToH05Tests(TestCase):
    """Verify resolution of experimental findings H01-H05 without losing security controls."""

    def test_versions_are_updated_to_f1_targets(self) -> None:
        # Migración R1.4: e6_sanitize 2.2 -> 2.3 y evidence_adapter 1.1 -> 1.2 (preservando piso F1 >= 2.2 / >= 1.1)
        san_ver = tuple(int(p) for p in SANITIZER_VERSION.split("."))
        adp_ver = tuple(int(p) for p in EVIDENCE_ADAPTER_VERSION.split("."))
        self.assertGreaterEqual(san_ver, (2, 2))
        self.assertGreaterEqual(adp_ver, (1, 1))
        self.assertEqual(SANITIZER_VERSION, "2.3")
        self.assertEqual(EVIDENCE_ADAPTER_VERSION, "1.3")

    def test_h01_encryption_scope_preserved_and_unknown_detected(self) -> None:
        report = _scenario_by_id("V2-09-AWS-MANAGED-ENCRYPTION")["e6_report"]

        # Canonical controlled tokens for encryption_scope are all preserved
        for scope_val in ("storage", "managed_storage", "ingestion_transient", "key", "source_and_managed_storage"):
            with self.subTest(encryption_scope=scope_val):
                candidate = deepcopy(report)
                candidate["measurements"][0]["units"][0]["facts"]["encryption_scope"] = scope_val
                sanitized, audit = sanitize_report_with_audit(candidate, allow_original_values=True)
                self.assertEqual(
                    sanitized["measurements"][0]["units"][0]["facts"]["encryption_scope"],
                    scope_val,
                )
                self.assertEqual(audit["summary"]["potential_technical_losses_count"], 0)
                adapted = adapt_e6_report(candidate)
                seg_fact = _find_fact(adapted.payload, "SEG-01-06")
                self.assertEqual(seg_fact["values"]["facts"]["encryption_scope"], scope_val)

        # Unknown encryption_scope fails closed to None and is flagged in audit
        unknown_case = deepcopy(report)
        unknown_case["measurements"][0]["units"][0]["facts"]["encryption_scope"] = "external_unknown_scope"
        san_unk, aud_unk = sanitize_report_with_audit(unknown_case, allow_original_values=False)
        self.assertIsNone(san_unk["measurements"][0]["units"][0]["facts"]["encryption_scope"])
        self.assertEqual(aud_unk["summary"]["potential_technical_losses_count"], 1)
        loss = aud_unk["summary"]["potential_technical_losses"][0]
        self.assertEqual(loss["field"], "encryption_scope")
        self.assertEqual(loss["rule"], "FIELD_TOKENS_MISSING_RULE")
        self.assertIsNone(loss["original_value"])

    def test_h02_v207_numeric_counts_preserved_in_sanitizer_and_adapter(self) -> None:
        report = _scenario_by_id("V2-07-INGESTION-FAILURES-NO-ALARMS")["e6_report"]

        # Current sanitizer + evidence_adapter preserve all three exact counts
        san, aud = sanitize_report_with_audit(report, allow_original_values=True)
        self.assertEqual(san["measurements"][0]["units"][0]["facts"]["failed_count"], 3)
        self.assertEqual(san["measurements"][1]["units"][0]["facts"]["associated_alarm_count"], 0)
        self.assertEqual(san["measurements"][1]["units"][0]["facts"]["associated_delivery_count"], 0)
        self.assertEqual(aud["summary"]["potential_technical_losses_count"], 0)

        adapted = adapt_e6_report(report)
        cal07 = _find_fact(adapted.payload, "CAL-07")
        vis05 = _find_fact(adapted.payload, "VIS-05-M02")
        self.assertEqual(cal07["values"]["facts"]["failed_count"], 3)
        self.assertEqual(vis05["values"]["facts"]["associated_alarm_count"], 0)
        self.assertEqual(vis05["values"]["facts"]["associated_delivery_count"], 0)

    def test_h03_contextual_metrics_name_and_namespace_official_vs_custom(self) -> None:
        report = deepcopy(_scenario_by_id("V2-08-ARCHITECTURE-INCOMPATIBILITY")["e6_report"])
        cal08_facts = report["measurements"][1]["units"][0]["facts"]
        cal08_facts["metrics"].append(
            {
                "namespace": "Custom/PrivateApp",
                "name": "SecretCustomerLatency",
                "dimensions": [
                    {"Name": "Operation", "Value": "Retrieve"},
                    {"Name": "TenantBucket", "Value": "private-tenant-secret-bucket"},
                ],
                "datapoints": 42.0,
            }
        )
        # Also inject a non-metrics dict carrying "name" to verify global "name" remains blocked
        report["measurements"][0]["units"][0]["facts"]["parsing"]["name"] = "PrivateParsingResourceName"

        san, aud = sanitize_report_with_audit(report, allow_original_values=True)
        metrics_san = san["measurements"][1]["units"][0]["facts"]["metrics"]
        self.assertEqual(metrics_san[0]["namespace"], "AWS/Bedrock/KnowledgeBases")
        self.assertEqual(metrics_san[0]["name"], "Invocations")

        self.assertTrue(metrics_san[1]["namespace"].startswith("namespace-"))
        self.assertTrue(metrics_san[1]["name"].startswith("metrica-"))
        self.assertNotIn("Custom/PrivateApp", json.dumps(san))
        self.assertNotIn("SecretCustomerLatency", json.dumps(san))
        self.assertNotIn("private-tenant-secret-bucket", json.dumps(san))
        self.assertNotIn("PrivateParsingResourceName", json.dumps(san))
        self.assertEqual(metrics_san[1]["dimensions"][0], {"Name": "Operation", "Value": "Retrieve"})
        self.assertTrue(metrics_san[1]["dimensions"][1]["Value"].startswith("referencia-"))

        adapted = adapt_e6_report(report)
        cal08_adapted = _find_fact(adapted.payload, "CAL-08")
        vis04_adapted = _find_fact(adapted.payload, "VIS-04-M01")
        adapted_metrics = cal08_adapted["values"]["facts"]["metrics"]
        self.assertEqual(adapted_metrics[0]["namespace"], "AWS/Bedrock/KnowledgeBases")
        self.assertEqual(adapted_metrics[0]["name"], "Invocations")
        self.assertTrue(adapted_metrics[1]["namespace"].startswith("namespace-"))
        self.assertTrue(adapted_metrics[1]["name"].startswith("metrica-"))
        self.assertNotIn("name", vis04_adapted["values"]["facts"]["parsing"])
        self.assertNotIn("PrivateParsingResourceName", json.dumps(adapted.payload))
        self.assertEqual(aud["summary"]["potential_technical_losses_count"], 0)

    def test_h04_controlled_limitations_vs_external_or_private_free_text(self) -> None:
        report = deepcopy(_scenario_by_id("V2-08-ARCHITECTURE-INCOMPATIBILITY")["e6_report"])
        report["limitations"] = [
            "Hasta 100 páginas por listado. Las muestras no se extrapolan.",
            "Hasta 25 páginas por listado. Las muestras no se extrapolan.",
            "Escaneo detenido: ACCESS_DENIED.",
            "Nota externa con secreto AKIAIOSFODNN7EXAMPLE y correo ops@corp.invalid",
            "Nota externa no catalogada sin secretos ni patrones privados.",
            "IP interna 10.20.30.40 o ARN arn:aws:s3:::private-bucket-name",
        ]

        san, aud = sanitize_report_with_audit(report, allow_original_values=True)
        lims = san["limitations"]
        self.assertIn("La modalidad MANAGED no expone índice vectorial externo ni SearchableDocuments.",
                      san["measurements"][1]["units"][0]["limitations"])
        self.assertIn("Hasta 100 páginas por listado. Las muestras no se extrapolan.", lims)
        self.assertIn("Hasta 25 páginas por listado. Las muestras no se extrapolan.", lims)
        self.assertIn("Escaneo detenido: ACCESS_DENIED.", lims)
        self.assertIn(WITHHELD, lims)

        wire = json.dumps(san)
        for leak in ("AKIAIOSFODNN7EXAMPLE", "ops@corp.invalid", "10.20.30.40", "private-bucket-name",
                     "Nota externa no catalogada"):
            self.assertNotIn(leak, wire)

        # Private-pattern limitations classified as sensitive_removed (class C); uncatalogued safe text as class D loss
        lim_events = [t for t in aud["transformations"] if t["normalized_path"] == "$.limitations[]"]
        by_rule = {e["rule"]: e for e in lim_events}
        self.assertIn("FREE_TEXT_WITHHELD", by_rule)
        self.assertEqual(by_rule["FREE_TEXT_WITHHELD"]["transformation_type"], "sensitive_removed")
        self.assertEqual(by_rule["FREE_TEXT_WITHHELD"]["sensitivity_class"], "C")
        self.assertIn("CONTROLLED_TEXT_WITHHELD", by_rule)
        self.assertEqual(by_rule["CONTROLLED_TEXT_WITHHELD"]["transformation_type"], "potential_semantic_loss")
        self.assertEqual(by_rule["CONTROLLED_TEXT_WITHHELD"]["sensitivity_class"], "D")

        adapted = adapt_e6_report(report)
        cal08 = _find_fact(adapted.payload, "CAL-08")
        self.assertEqual(
            cal08["limitations"],
            ["La modalidad MANAGED no expone índice vectorial externo ni SearchableDocuments."],
        )

    def test_h05_audit_categories_stages_unique_fields_and_alias_loss_detection(self) -> None:
        # 1. All 6 controlled V2 scenarios must have 0 technical losses under sanitizer + evidence_adapter
        for sc in _load_scenarios():
            sid = sc["scenario_id"]
            with self.subTest(scenario_id=sid):
                report = sc["e6_report"]
                _san, san_aud = sanitize_report_with_audit(report, allow_original_values=True)
                adapted = adapt_e6_report(report)
                summary = san_aud["summary"]
                self.assertEqual(set(summary["by_type"].keys()), set(AUDIT_BY_TYPE_KEYS) | {"potential_technical_loss"})
                self.assertEqual(summary["total_transformation_events"], len(san_aud["transformations"]))
                self.assertLessEqual(summary["affected_unique_fields_count"], summary["total_transformation_events"])
                self.assertEqual(summary["potential_technical_losses_count"], 0)
                self.assertEqual(summary["potential_technical_losses"], [])
                self.assertIsNotNone(adapted.adapter_audit)

        # 2. Verify confirmed_semantic_loss detection when an official AWS token is aliased via IDENTIFYING_TEXT
        v208 = _scenario_by_id("V2-08-ARCHITECTURE-INCOMPATIBILITY")["e6_report"]
        proj = _Projection(v208, capture_audit=True, allow_original_values=True)
        aliased = proj.reference("Invocations", ("measurements", "1", "units", "0", "facts", "metrics", "0", "name"),
                                 rule="IDENTIFYING_TEXT", field="name")
        self.assertTrue(aliased.startswith("referencia-"))
        alias_audit = proj.build_audit()
        self.assertEqual(alias_audit["summary"]["by_type"]["confirmed_semantic_loss"], 1)
        self.assertEqual(alias_audit["summary"]["potential_technical_losses_count"], 1)

        # 3. Verify sanitizer + adapter audit categories when triggered
        mutated = deepcopy(_scenario_by_id("V2-09-AWS-MANAGED-ENCRYPTION")["e6_report"])
        mutated["measurements"][0]["units"][0]["facts"]["unknown_numeric_metric"] = 123
        mutated["measurements"][0]["units"][0]["facts"]["linked_ingestion_window_ref"] = {
            "measurement_id": "CAL-07",
            "unit_id": None,
            "unit_ids": [],
            "unit_refs": [],
        }
        mutated["measurements"][0]["units"][0]["facts"]["extra_dict"] = {"k": 1}
        # Re-use a report skipped_by_config to trigger technical_value_transformed in adapter as well
        mutated["measurements"][1]["units"][0]["status"] = "NOT_MEASURED"
        mutated["measurements"][1]["units"][0]["reason_codes"] = ["OPT_IN_DISABLED"]
        mutated["measurements"][1]["units"][0]["indicators"][0]["status"] = "NOT_MEASURED"
        mutated["measurements"][1]["units"][0]["indicators"][0]["value"] = None
        mutated["measurements"][1]["units"][0]["indicators"][0]["reason_codes"] = ["OPT_IN_DISABLED"]

        _san_m, aud_m = sanitize_report_with_audit(mutated, allow_original_values=True)
        ad_m = adapt_e6_report(mutated)
        by_type = aud_m["summary"]["by_type"]
        self.assertGreater(by_type["preserved"], 0)
        self.assertGreater(by_type["pseudonymized"], 0)
        self.assertGreater(by_type["sensitive_removed"], 0)
        self.assertGreater(by_type["redundant_removed"], 0)
        self.assertGreater(by_type["potential_semantic_loss"], 0)
        self.assertGreater(aud_m["summary"]["potential_technical_losses_count"], 0)
        adapter_types = {ev["transformation_type"] for ev in ad_m.adapter_audit["transformations"]}
        self.assertIn("technical_value_transformed", adapter_types)
        self.assertIn("adapter_omitted", adapter_types)


class F1All18MeasurementsAndCommonComponentsTests(TestCase):
    """Verify semantic preservation across all 18 E6 measurements and common components."""

    def test_all_18_measurements_present_and_adapted_across_architectures(self) -> None:
        expected_ids = set(CATALOG.keys())
        self.assertEqual(len(expected_ids), 18)

        for kind in ("MANAGED", "OPENSEARCH_SERVERLESS", "S3_VECTORS"):
            with self.subTest(architecture=kind):
                report, _ = fixture_scan(kind, opt_in=True)
                self.assertEqual({m["measurement_id"] for m in report["measurements"]}, expected_ids)

                sanitized = sanitize_report(report)
                validate(sanitized)
                self.assertEqual({m["measurement_id"] for m in sanitized["measurements"]}, expected_ids)

                adapted = adapt_e6_report(report)
                self.assertEqual({f["measurement_id"] for f in adapted.payload["facts"]}, expected_ids)
                regional_evs = [ev for ev in adapted.payload["evidence"] if ev.get("service") != "sts"]
                self.assertTrue(regional_evs)
                for ev in regional_evs:
                    self.assertIn("region", ev)

    def test_common_components_omitted_operations_region_reason_and_model_arns(self) -> None:
        report, _ = fixture_scan("MANAGED", opt_in=False)
        self.assertTrue(report.get("omitted_operations"))
        # Add technical reason on a relationship and both public + private model ARNs on VIS-04-M01
        report["relationships"][0]["reason"] = "OPT_IN_DISABLED"
        vis04 = measurement(report, "VIS-04-M01")["units"][0]["facts"]
        public_embed_arn = "arn:aws:bedrock:us-east-1::foundation-model/amazon.titan-embed-text-v2:0"
        public_parse_arn = "arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-3-haiku-20240307-v1:0"
        private_custom_arn = "arn:aws:bedrock:us-east-1:123456789012:custom-model/secret-customer-model"
        vis04["embeddings"] = {
            "model_arn": public_embed_arn,
            "dimensions": 1024,
            "data_type": "FLOAT32",
        }
        vis04["parsing"] = {
            "strategy": "BEDROCK_FOUNDATION_MODEL",
            "model_arn": public_parse_arn,
        }
        vis04["model_refs"] = [
            {"role": "embedding", "arn": public_embed_arn, "region": "us-east-1"},
            {"role": "custom", "arn": private_custom_arn, "region": "us-east-1"},
        ]

        san, aud = sanitize_report_with_audit(report, allow_original_values=True)
        # H06: omitted_operations preserved in sanitized E6
        self.assertTrue(san.get("omitted_operations"))
        for op in san["omitted_operations"]:
            self.assertEqual(op["executed"], False)
            self.assertIn("service", op)
            self.assertIn("operation", op)

        # H15 & H21 in adapter
        adapted = adapt_e6_report(report)
        self.assertTrue(adapted.payload.get("omitted_operations"))
        self.assertEqual(adapted.payload["architecture"][0]["reason"], "OPT_IN_DISABLED")
        regional_evs = [ev for ev in adapted.payload["evidence"] if ev.get("region") is not None]
        self.assertTrue(regional_evs)
        self.assertTrue(all(ev.get("region") == "us-east-1" for ev in regional_evs))

        vis04_ad = _find_fact(adapted.payload, "VIS-04-M01")["values"]["facts"]
        self.assertEqual(vis04_ad["embeddings"]["model_arn"], public_embed_arn)
        self.assertEqual(vis04_ad["parsing"]["model_arn"], public_parse_arn)
        self.assertEqual(vis04_ad["model_refs"][0]["arn"], public_embed_arn)
        self.assertNotIn("arn", vis04_ad["model_refs"][1])
        self.assertNotIn("secret-customer-model", json.dumps(adapted.payload))
        self.assertNotIn("123456789012", json.dumps(adapted.payload))

    def test_targeted_f1_fixes_across_measurements_h07_to_h21(self) -> None:
        report, _ = fixture_scan("OPENSEARCH_SERVERLESS", opt_in=True)

        # H07: root limitation template
        self.assertTrue(
            any(lim.startswith("Hasta ") and lim.endswith("Las muestras no se extrapolan.")
                for lim in report["limitations"])
        )

        # H10: RES-01-M01 ownership_candidates
        res01 = measurement(report, "RES-01-M01")["units"][0]["facts"]
        res01["ownership_candidates"] = [{"key": "OwnerTeam", "value": None, "match_reason": "nombre de clave indicativo"}]

        # H19: VIS-02-M02 extended formats
        vis02_02 = measurement(report, "VIS-02-M02")["units"][0]["facts"]
        vis02_02["documents"] = [
            {"document_ref": "doc-abc123", "format": fmt, "eligibility": "unsupported_format", "reason_code": "UNSUPPORTED_FORMAT"}
            for fmt in ("ZIP", "PPT", "PPTX", "JSON", "XML", "EML", "AVRO", "PARQUET", "GZ", "TAR")
        ]

        # H15: VIS-04-M01 POST_CHUNKING transformation stage
        vis04 = measurement(report, "VIS-04-M01")["units"][0]["facts"]
        vis04["transformations"] = [{"type": "LAMBDA", "stage": "POST_CHUNKING", "resource_ref": "r-lambda-1"}]

        # H16: VIS-05-M02 logging_destinations & alarms
        vis05 = measurement(report, "VIS-05-M02")["units"][0]["facts"]
        vis05["logging_destinations"] = [
            {"type": "CWL", "configuration_status": "configured", "association_evidence": "private-delivery-source"},
            {"type": "FH", "configuration_status": "unresolved"},
            {"type": "XRAY", "configuration_status": "configured"},
        ]
        vis05["alarms"] = [
            {
                "namespace": "AWS/Bedrock/KnowledgeBases",
                "metric_name": "InvocationLatency",
                "state": "ALARM",
                "comparison_operator": "GreaterThanThreshold",
                "threshold": 2000.0,
                "period_seconds": 60,
                "evaluation_periods": 3,
                "actions_enabled": True,
            }
        ]

        # H08 & H20: CAL-07 recurring_reasons + numberOf* statistics
        cal07 = measurement(report, "CAL-07")["units"][0]["facts"]
        cal07["recurring_reasons"] = [{"reason": "ACCESS_DENIED", "count": 2}]
        cal07["jobs"] = [
            {
                "job_id": "job-1",
                "status": "COMPLETE",
                "statistics": {
                    "numberOfDocumentsScanned": 10,
                    "numberOfDocumentsFailed": 1,
                    "numberOfDocumentsDeleted": 2,
                    "numberOfNewDocumentsIndexed": 5,
                    "numberOfModifiedDocumentsIndexed": 2,
                    "numberOfMetadataDocumentsScanned": 10,
                    "numberOfMetadataDocumentsModified": 1,
                },
            }
        ]

        # H09: CAL-08 count struct
        cal08 = measurement(report, "CAL-08")["units"][0]["facts"]
        cal08["count"] = {
            "value": 120,
            "meaning": "AOSS SearchableDocuments (Sum de 60 segundos)",
            "granularity": "index",
        }

        # H17: SEG-01-06 key_details PendingDeletion + grants_summary
        seg01 = measurement(report, "SEG-01-06")["units"][0]["facts"]
        seg01["key_details"] = {
            "state": "PendingDeletion",
            "grants_summary": [
                {"grantee": "arn:aws:iam::111122223333:role/PrivateAppRole", "operations": ["Decrypt", "GenerateDataKey"]}
            ],
        }

        # H14: SEG-03 other_writers, source_vpce, patterns, data_access_rules.permissions
        seg03 = measurement(report, "SEG-03")["units"][0]["facts"]
        seg03["other_writers"] = ["arn:aws:iam::111122223333:role/ExternalWriter"]
        seg03["network_rules"] = [{"source_vpce": ["vpce-0123456789abcdef0"], "patterns": ["collection/private-col"]}]
        seg03["data_access_rules"] = [{"permissions": ["aoss:ReadDocument", "aoss:WriteDocument"]}]

        # H21: SEG-04 linked_functions literal roles
        seg04 = measurement(report, "SEG-04")["units"][0]["facts"]
        seg04["linked_functions"] = ["knowledge_base", "agent"]

        # H13: SEG-07 DataResources, FieldSelectors & boolean delivery error flags
        seg07 = measurement(report, "SEG-07")["units"][0]["facts"]
        seg07["trails"] = [
            {
                "is_logging": True,
                "last_delivery_error": False,
                "last_cloudwatch_delivery_error": True,
                "selectors": [
                    {
                        "DataResources": [{"Type": "AWS::S3::Object", "Values": ["arn:aws:s3:::private-bkt/docs/"]}],
                        "FieldSelectors": [{"Field": "eventCategory", "Equals": ["Data"]}],
                    }
                ],
            }
        ]

        # H11: CUM-01 classification_tags + macie severity/method/detections
        cum01 = measurement(report, "CUM-01")["units"][0]["facts"]
        cum01["classification_tags"] = [{"key": "DataClass", "value": None, "match_reason": "nombre de clave indicativo"}]
        cum01["macie"] = {
            "availability": "available",
            "findings": [
                {
                    "category": "CLASSIFICATION",
                    "severity": "High",
                    "occurrence_count": 3,
                    "detections": [{"count": 3, "severity": "High"}],
                }
            ],
            "coverage": {"method": "Macie GetResourceProfile. Estadística del bucket completo."},
        }

        # H18: CUM-02 uses_embedding_profile + SYSTEM_DEFINED
        cum02 = measurement(report, "CUM-02")["units"][0]["facts"]
        cum02["processing_profiles"] = [{"profile_type": "SYSTEM_DEFINED", "role": "embedding"}]
        report["relationships"][0]["relation_type"] = "uses_embedding_profile"

        # H12: CUM-06 object_lock COMPLIANCE + plan_copy_actions + s3_lifecycle
        cum06 = measurement(report, "CUM-06")["units"][0]["facts"]
        cum06["object_lock"] = {"enabled": True, "default_mode": "COMPLIANCE"}
        cum06["replication_delete_marker_status"] = {"enabled": True}
        cum06["plan_copy_actions"] = [{"destination_vault": "arn:aws:backup:us-east-1:111122223333:backup-vault:priv-vault"}]
        cum06["s3_lifecycle"] = {
            "rules": [
                {
                    "status": "Enabled",
                    "noncurrent_expiration": {"NoncurrentDays": 90, "NewerNoncurrentVersions": 3},
                    "transitions": [{"StorageClass": "GLACIER", "days": 30}],
                }
            ]
        }

        san = sanitize_report(report)
        adapted = adapt_e6_report(report)

        # Verify key H07-H21 outputs survived without leaking private strings
        self.assertTrue(any("Hasta 100 páginas" in l for l in san["limitations"]))
        self.assertEqual(measurement(san, "RES-01-M01")["units"][0]["facts"]["ownership_candidates"][0]["match_reason"], "nombre de clave indicativo")
        self.assertEqual([d["format"] for d in measurement(san, "VIS-02-M02")["units"][0]["facts"]["documents"]],
                         ["ZIP", "PPT", "PPTX", "JSON", "XML", "EML", "AVRO", "PARQUET", "GZ", "TAR"])
        self.assertEqual(measurement(san, "VIS-04-M01")["units"][0]["facts"]["transformations"][0]["stage"], "POST_CHUNKING")
        self.assertEqual([d["type"] for d in measurement(san, "VIS-05-M02")["units"][0]["facts"]["logging_destinations"]], ["CWL", "FH", "XRAY"])
        self.assertEqual(measurement(san, "VIS-05-M02")["units"][0]["facts"]["alarms"][0]["state"], "ALARM")
        self.assertEqual(measurement(san, "CAL-07")["units"][0]["facts"]["recurring_reasons"], [{"reason": "ACCESS_DENIED", "count": 2}])
        self.assertEqual(measurement(san, "CAL-07")["units"][0]["facts"]["jobs"][0]["statistics"]["numberOfNewDocumentsIndexed"], 5)
        self.assertEqual(measurement(san, "CAL-08")["units"][0]["facts"]["count"]["value"], 120)
        self.assertEqual(measurement(san, "SEG-01-06")["units"][0]["facts"]["key_details"]["state"], "PendingDeletion")
        self.assertEqual(measurement(san, "SEG-03")["units"][0]["facts"]["data_access_rules"][0]["permissions"], ["aoss:ReadDocument", "aoss:WriteDocument"])
        self.assertEqual(measurement(san, "SEG-04")["units"][0]["facts"]["linked_functions"], ["knowledge_base", "agent"])
        self.assertFalse(measurement(san, "SEG-07")["units"][0]["facts"]["trails"][0]["last_delivery_error"])
        self.assertTrue(measurement(san, "SEG-07")["units"][0]["facts"]["trails"][0]["last_cloudwatch_delivery_error"])
        self.assertEqual(measurement(san, "CUM-01")["units"][0]["facts"]["macie"]["coverage"]["method"],
                         "Macie GetResourceProfile. Estadística del bucket completo.")
        self.assertEqual(measurement(san, "CUM-02")["units"][0]["facts"]["processing_profiles"][0]["profile_type"], "SYSTEM_DEFINED")
        self.assertEqual(san["relationships"][0]["relation_type"], "uses_embedding_profile")
        self.assertEqual(measurement(san, "CUM-06")["units"][0]["facts"]["object_lock"]["default_mode"], "COMPLIANCE")
        self.assertEqual(measurement(san, "CUM-06")["units"][0]["facts"]["s3_lifecycle"]["rules"][0]["noncurrent_expiration"]["NoncurrentDays"], 90)

        wire = json.dumps(san) + json.dumps(adapted.payload)
        for private_val in ("OwnerTeam", "private-delivery-source", "PrivateAppRole", "ExternalWriter",
                            "vpce-0123456789abcdef0", "private-col", "private-bkt", "priv-vault", "111122223333"):
            self.assertNotIn(private_val, wire)


class F1EdgeCasesSecurityAndIdempotenceTests(TestCase):
    """Verify edge values, secret redaction, statuses, historical contracts, and idempotence."""

    def test_falsy_and_null_technical_values_preserved(self) -> None:
        report = deepcopy(_scenario_by_id("V2-07-INGESTION-FAILURES-NO-ALARMS")["e6_report"])
        report["measurements"][0]["units"][0]["facts"].update(
            failed_count=0,
            complete_with_doc_errors=0,
            history_complete=False,
        )
        v208 = deepcopy(_scenario_by_id("V2-08-ARCHITECTURE-INCOMPATIBILITY")["e6_report"])
        v208["measurements"][1]["units"][0]["facts"]["metrics"][0]["datapoints"] = 0.0

        adapted_207 = adapt_e6_report(report)
        cal07 = _find_fact(adapted_207.payload, "CAL-07")
        self.assertEqual(cal07["values"]["facts"]["failed_count"], 0)
        self.assertEqual(cal07["values"]["facts"]["complete_with_doc_errors"], 0)
        self.assertIs(cal07["values"]["facts"]["history_complete"], False)

        adapted_208 = adapt_e6_report(v208)
        cal08 = _find_fact(adapted_208.payload, "CAL-08")
        self.assertEqual(cal08["values"]["facts"]["metrics"][0]["datapoints"], 0.0)
        self.assertIsNone(cal08["values"]["facts"]["index_ref"])

    def test_security_redaction_of_secrets_arns_accounts_emails_and_ips(self) -> None:
        report = deepcopy(_scenario_by_id("V2-09-AWS-MANAGED-ENCRYPTION")["e6_report"])
        ak = "AKIAIOSFODNN7EXAMPLE"
        pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----"
        bearer = "Bearer super-secret-token-value-12345"
        email = "security-admin@internal.corp"
        ip = "192.168.10.25"
        priv_acct = "777788889999"
        priv_arn = f"arn:aws:iam::{priv_acct}:role/SensitiveRole"

        report["evidence"][0]["error_message"] = f"{ak} {bearer} {email} {ip}"
        report["evidence"][0]["request_summary"] = {"pem": pem, "account": priv_acct}
        report["limitations"] = [f"Secret {ak} {pem} {bearer} {email} {ip} {priv_arn}"]
        report["measurements"][0]["units"][0]["facts"]["unknown_secret_holder"] = f"{ak} {priv_arn}"

        san, aud = sanitize_report_with_audit(report, allow_original_values=True)
        adapted = adapt_e6_report(report)
        wire = json.dumps(san) + json.dumps(adapted.payload) + json.dumps(aud)

        for secret in (ak, "BEGIN RSA PRIVATE KEY", "super-secret-token-value", email, ip, priv_acct, "SensitiveRole"):
            self.assertNotIn(secret, wire)

        # Adapter leak scanner also blocks any private pattern in business_context
        with self.assertRaises(SensitiveLeakError):
            adapt_e6_report(report, business_context=[
                {"key": "ctx", "value": f"token {ak}", "provenance": "manual", "scope_refs": []}
            ])

    def test_cross_references_relationships_and_all_measurement_statuses(self) -> None:
        report = deepcopy(_scenario_by_id("V2-07-INGESTION-FAILURES-NO-ALARMS")["e6_report"])
        # Exercise all 4 measurement/unit statuses: MEASURED, PARTIALLY_MEASURED, NOT_MEASURED, NOT_APPLICABLE
        report["measurements"][0]["status"] = "PARTIALLY_MEASURED"
        report["measurements"][0]["units"][0]["status"] = "PARTIALLY_MEASURED"
        report["measurements"][1]["status"] = "NOT_MEASURED"
        report["measurements"][1]["units"][0]["status"] = "NOT_MEASURED"
        report["measurements"][1]["units"][0]["reason_codes"] = ["OPT_IN_DISABLED"]
        report["measurements"][1]["units"][0]["facts"] = {}
        report["measurements"][1]["units"][0]["indicators"][0]["status"] = "NOT_APPLICABLE"
        report["measurements"][1]["units"][0]["indicators"][0]["value"] = None
        report["measurements"][1]["units"][0]["indicators"][0]["reason_codes"] = ["UNSUPPORTED_CAPABILITY"]
        report["measurements"][1]["units"][0]["indicators"][1]["status"] = "NOT_MEASURED"
        report["measurements"][1]["units"][0]["indicators"][1]["value"] = None
        report["measurements"][1]["units"][0]["indicators"][1]["reason_codes"] = ["OPT_IN_DISABLED"]
        report["summary"]["status_counts"] = {
            "measured": 0, "partially_measured": 1, "not_measured": 1, "not_applicable": 0
        }
        report["summary"]["fully_measured_pct"] = 0.0

        san = sanitize_report(report)
        adapted = adapt_e6_report(report)
        f0 = _find_fact(adapted.payload, "CAL-07")
        f1 = _find_fact(adapted.payload, "VIS-05-M02")
        self.assertEqual(f0["status"], "PARTIALLY_MEASURED")
        self.assertEqual(f1["status"], "NOT_MEASURED")
        self.assertEqual(f1["omission_reason"], "skipped_by_config")
        self.assertEqual(f1["values"]["indicators"][0]["status"], "NOT_APPLICABLE")
        # Scope & evidence cross-references map 1-to-1 to opaque R-XXX / E-XXX
        self.assertTrue(all(r.startswith("R-") for r in f0["scope_refs"]))
        self.assertTrue(all(e.startswith("E-") for e in f0["evidence_refs"]))
        self.assertEqual(len(adapted.payload["architecture"]), len(report["relationships"]))

    def test_historical_schema_versions_1_0_and_1_1_supported(self) -> None:
        base = _scenario_by_id("V2-09-AWS-MANAGED-ENCRYPTION")["e6_report"]
        for schema_ver, catalog_ver, src_fmt in (("1.0", "2026-11-28", "PDF"), ("1.1", "2026-12-04", "MULTIFORMAT")):
            with self.subTest(schema_version=schema_ver):
                hist = deepcopy(base)
                hist["schema_version"] = schema_ver
                hist["catalog_version"] = catalog_ver
                hist["scope"]["source_format"] = src_fmt
                san, aud = sanitize_report_with_audit(hist, allow_original_values=False)
                adapted = adapt_e6_report(hist)
                self.assertEqual(adapted.payload["source_contract"], f"E6 v{schema_ver}")
                self.assertEqual(san["schema_version"], schema_ver)
                self.assertEqual(aud["summary"]["potential_technical_losses_count"], 0)

    def test_idempotence_reimport_of_sanitized_report_produces_zero_losses(self) -> None:
        for sid in (
            "V2-07-INGESTION-FAILURES-NO-ALARMS",
            "V2-08-ARCHITECTURE-INCOMPATIBILITY",
            "V2-09-AWS-MANAGED-ENCRYPTION",
        ):
            with self.subTest(scenario_id=sid):
                orig = _scenario_by_id(sid)["e6_report"]
                san1, aud1 = sanitize_report_with_audit(orig, allow_original_values=False)
                san2, aud2 = sanitize_report_with_audit(san1, allow_original_values=False)
                self.assertEqual(aud1["summary"]["potential_technical_losses_count"], 0)
                self.assertEqual(aud2["summary"]["potential_technical_losses_count"], 0)

                ad1 = adapt_e6_report(orig)
                ad2 = adapt_e6_report(san1)
                self.assertEqual(ad1.payload["facts"], ad2.payload["facts"])
                self.assertEqual(ad1.payload["evidence"], ad2.payload["evidence"])
                self.assertEqual(ad1.payload["resources"], ad2.payload["resources"])
                self.assertEqual(ad1.payload["architecture"], ad2.payload["architecture"])
                self.assertEqual(ad1.payload["limitations"], ad2.payload["limitations"])
                # Re-sanitizing an already-sanitized report must remain synthetic and never leak real accounts
                self.assertTrue(san1["scope"]["account_ref"].startswith("9000000000"))
                self.assertTrue(san2["scope"]["account_ref"].startswith("9000000000"))
                with_real_acct = deepcopy(orig)
                with_real_acct["scope"]["account_ref"] = "222233334444"
                s_real_1 = sanitize_report(with_real_acct)
                s_real_2 = sanitize_report(s_real_1)
                self.assertNotIn("222233334444", json.dumps(s_real_1))
                self.assertNotIn("222233334444", json.dumps(s_real_2))

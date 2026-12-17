"""Privacy and evidence contract of the offline E6 export."""

from copy import deepcopy
import json
from unittest import TestCase

from backend.assessment.e6 import run
from backend.assessment.e6_html import validate
from backend.assessment.engine import scan_scope
from backend.assessment.e6_sanitize import sanitize_report
from backend.api.integration_schemas import E6Report
from test_e6_evidence import CONNECTION, EvidenceSession, fixture_scan, main, measurement, vector_scope


class SanitizedExportTests(TestCase):
    def test_preserves_both_versions_and_quantitative_evidence(self):
        source, _ = fixture_scan("MANAGED")
        for version, catalog, source_format in (
            ("1.0", "2026-11-28", "PDF"), ("1.1", "2026-12-03", "MULTIFORMAT"),
        ):
            with self.subTest(version=version):
                original = deepcopy(source)
                original.update(schema_version=version, catalog_version=catalog)
                original["scope"]["source_format"] = source_format
                sanitized = sanitize_report(original)
                E6Report.model_validate(sanitized)
                validate(sanitized)
                self.assertEqual((sanitized["schema_version"], sanitized["catalog_version"]), (version, catalog))
                self.assertEqual(sanitized["scope"]["source_format"], source_format)
                self.assertEqual(sanitized["scope"]["regions"], original["scope"]["regions"])
                self.assertEqual(sanitized["summary"], original["summary"])
                self.assertEqual(len(sanitized["measurements"]), 18)
                for before, after in zip(original["measurements"], sanitized["measurements"], strict=True):
                    for field in ("measurement_id", "status", "summary"):
                        self.assertEqual(before[field], after[field])
                    for old, new in zip(before["units"], after["units"], strict=True):
                        self.assertEqual(old["status"], new["status"])
                        for left, right in zip(old["indicators"], new["indicators"], strict=True):
                            if type(left["value"]) in {int, float, bool} or left["value"] is None:
                                for field in ("value", "numerator", "denominator", "status"):
                                    self.assertEqual(left[field], right[field], left["key"])

    def test_redacts_nested_secrets_and_keeps_cross_references(self):
        original, _ = fixture_scan("MANAGED")
        resource = original["resources"][0]
        ref, original_account = resource["resource_id"], original["scope"]["account_ref"]
        private_arn = f"arn:aws:iam:::{'role/qa-private-role'}"
        resource.update(name="QA_PRIVATE_RESOURCE", arn=private_arn)
        resource["attributes"].update(native_id="QA_PRIVATE_ID", endpoint="https://internal.invalid",
                                      api_key="QA_UNKNOWN_SECRET",
                                      configuration={"maxTokens": 256, "parameters": {
                                          "secretAccessKey": "QA_AWS_SECRET", "PrivateCustomName": 659374,
                                      }})
        unit = original["measurements"][0]["units"][0]
        unit["facts"].update(resource_ref=ref, model_arn=private_arn, document_ref="secret/customer.txt",
                             custom_metadata_keys=["customer-token"], custom_metadata_values={"value": "PII_VALUE"},
                             tags={"owner": "SECRET_OWNER"}, prefix_filters=["10.24.8.50"],
                             unknown_field={"count": 999931})
        unit["indicators"].append({**unit["indicators"][0],
                                   "key": "qa_secret_observed_1", "value": 287943261})
        event = original["evidence"][0]
        event.update(error_code="AccessDenied", error_message="Email hidden@private.invalid",
                     request_summary={"evidence": [{"authorization": "Bearer QA_BEARER"}]})
        original["limitations"] += ["QA_LIMITATION 192.168.100.10"]
        original["measurements"][0]["title"] = "QA_TENANT_TITLE"
        original_copy = deepcopy(original)

        export = sanitize_report(original)
        wire = json.dumps(export)
        for private in (original_account, ref, private_arn, "QA_PRIVATE", "internal.invalid", "QA_UNKNOWN_SECRET",
                        "QA_AWS_SECRET", "PrivateCustomName", "659374", "secret/customer.txt", "customer-token",
                        "PII_VALUE", "SECRET_OWNER", "10.24.8.50", "999931", "hidden@", "QA_BEARER",
                        "192.168.100.10", "QA_TENANT_TITLE", "qa_secret_observed_1", "287943261"):
            self.assertNotIn(private, wire)
        self.assertEqual(export, sanitize_report(original))
        self.assertEqual(original, original_copy)
        validate(export)
        asset = export["resources"][0]
        facts = export["measurements"][0]["units"][0]["facts"]
        self.assertEqual(asset["resource_id"], facts["resource_ref"])
        self.assertEqual(asset["arn"], facts["model_arn"])
        self.assertTrue(asset["arn"].startswith("arn:aws:iam::"))
        self.assertEqual(asset["attributes"]["configuration"]["maxTokens"], 256)
        self.assertEqual(export["evidence"][0]["error_code"], "AccessDenied")
        self.assertEqual(export["evidence"][0]["request_summary"], {})
        self.assertGreater(len(export["limitations"]), 1)

    def test_recovers_only_verified_public_aws_vocabulary(self):
        report, _ = fixture_scan("MANAGED", opt_in=False)
        unit = report["measurements"][0]["units"][0]
        account = report["scope"]["account_ref"]
        foreign = "900000000001"
        public_model = "amazon.titan-embed-text-v2:0"
        public_arn = f"arn:aws:bedrock:us-east-1::foundation-model/{public_model}"
        private_model = f"arn:aws:bedrock:us-east-1:{foreign}:custom-model/{public_model}-private"
        private_role = f"arn:aws:iam::{account}:role/private-path/tenant-*?Role"
        unit["facts"].update(
            embedding_model=public_model, model_arn=public_arn, model_id=private_model,
            object_ownership="BucketOwnerEnforced", kb_deletion_policy="DELETE", data_deletion_policy=None,
            distance_metric="euclidean", expected_data_type="FLOAT32",
            acl_grants=[{"type": "CanonicalUser", "permission": "FULL_CONTROL",
                         "group_uri": "https://internal.invalid/tenant"}],
            actions=["s3:GetObject", "s3:Get*Object", "kms:Decrypt", "*", "s3:QaPrivateAction*"],
            not_actions="iam:PassRole", effect="Deny",
            conditions={"ForAnyValue:StringEquals": [
                "aws:PrincipalArn", "aws:RequestTag/QA_PRIVATE_TAG", "unverified.example:sub",
            ], "PRIVATE_OPERATOR": ["aws:PrincipalArn"]},
            scope_condition_values={"StringEquals": {"aws:PrincipalArn": private_role}},
            resource_patterns=[private_role, f"arn:aws:iam::{foreign}:role/private-path/*",
                               "arn:aws:s3:::qa-private-bucket/qa-confidential/*"],
            external_account_refs=[foreign],
            description="Bearer QA_SECRET_TOKEN", configuration={"unknown_dict": {"count": 4455819}},
        )
        for event, service, op in zip(report["evidence"], ["sts", "s3", "s3vectors", "s3"],
                                     ["get_caller_identity", "get_bucket_ownership_controls",
                                      "ListVectors", "PRIVATE_OPERATION"]):
            event.update(service=service, operation=op)
        report["evidence"][0].update(outcome="access_denied", error_code="AccessDeniedException",
                                     error_message="private-endpoint: 10.200.13.1")
        source = deepcopy(report)
        export = sanitize_report(report)
        self.assertEqual(source, report)
        out = export["measurements"][0]["units"][0]["facts"]
        for key in ("embedding_model", "model_arn", "object_ownership", "kb_deletion_policy",
                    "data_deletion_policy", "distance_metric", "expected_data_type", "not_actions", "effect"):
            self.assertEqual(out[key], unit["facts"][key])
        self.assertEqual(out["acl_grants"], [{"type": "CanonicalUser", "permission": "FULL_CONTROL", "group_uri": None}])
        self.assertEqual(out["actions"], ["s3:GetObject", "s3:Get*Object", "kms:Decrypt", "*", None])
        self.assertEqual(set(out["conditions"]), {"ForAnyValue:StringEquals"})
        keys = out["conditions"]["ForAnyValue:StringEquals"]
        self.assertEqual(keys[0], "aws:PrincipalArn")
        self.assertTrue(keys[1].startswith("aws:RequestTag/etiqueta-"))
        self.assertEqual(len(keys), 2)
        self.assertTrue(out["resource_patterns"][0].startswith(f"arn:aws:iam::{export['scope']['account_ref']}:role/"))
        self.assertRegex(out["resource_patterns"][0], r":role/segmento-\d+/segmento-\d+\*\?segmento-\d+$")
        self.assertTrue(out["resource_patterns"][1].startswith(f"arn:aws:iam::{out['external_account_refs'][0]}:role/"))
        self.assertNotEqual(export["scope"]["account_ref"], out["external_account_refs"][0])
        self.assertTrue(out["resource_patterns"][2].startswith("arn:aws:s3:::"))
        self.assertTrue(out["resource_patterns"][2].endswith("/*"))
        self.assertEqual([e["operation"] for e in export["evidence"][:4]],
                         ["GetCallerIdentity", "GetBucketOwnershipControls", "ListVectors", "unknown"])
        self.assertEqual(export["evidence"][0]["outcome"], "access_denied")
        self.assertEqual(export["evidence"][0]["error_code"], "AccessDeniedException")
        documented_omissions = export["sanitization"]["omissions"]
        self.assertTrue(any(e["path"].endswith("/actions/4") for e in documented_omissions))
        self.assertFalse(any(e["path"].endswith("/data_deletion_policy") for e in documented_omissions))
        for private in (account, foreign, "private-path", "tenant-", "qa-private-bucket", "qa-confidential",
                        "QA_PRIVATE_TAG", "PRIVATE_OPERATOR", "unverified.example", "QA_SECRET_TOKEN", "4455819",
                        "10.200.13.1", "PRIVATE_OPERATION", private_model):
            self.assertNotIn(private, json.dumps(export))

    def test_scopes_policy_statements_and_preserves_shared_references(self):
        report, _ = fixture_scan("MANAGED")
        unit = next(m for m in report["measurements"] if m["measurement_id"] == "RES-01-M01")["units"][0]
        other = deepcopy(unit)
        other["unit_id"] = "different-unit"
        resource_id, another_resource = [r["resource_id"] for r in report["resources"][:2]]
        report["measurements"][0]["units"].append(other)
        statement = {"statement_ref": "statement-1", "conditions": {"Bool": ["aws:SecureTransport"]}}
        for role, row in ((resource_id, unit), (another_resource, other)):
            row["facts"].update(role_ref=role, configuration_ref=resource_id, document_ref="tenant/document.pdf",
                                linked_ingestion_window_ref={"unit_ids": [unit["unit_id"]]},
                                policies=[{"policy_ref": name, "type": "inline", "statements": [statement]}
                                          for name in ("private-policy-a", "private-policy-b")],
                                trust_statements=[statement],
                                wildcard_statements=[{"policy_ref": "private-policy-b", "statement_ref": "statement-1"}])
        export = sanitize_report(report)
        first, second = export["measurements"][0]["units"][0], export["measurements"][0]["units"][-1]
        self.assertEqual(first["facts"]["document_ref"], second["facts"]["document_ref"])
        self.assertEqual(first["facts"]["configuration_ref"], export["resources"][0]["resource_id"])
        self.assertEqual(second["facts"]["linked_ingestion_window_ref"]["unit_ids"], [first["unit_id"]])
        refs = set()
        for row in (first, second):
            facts = row["facts"]
            left, right = facts["policies"]
            wildcard, = facts["wildcard_statements"]
            self.assertEqual(wildcard["policy_ref"], right["policy_ref"])
            self.assertEqual(wildcard["statement_ref"], right["statements"][0]["statement_ref"])
            refs.update((left["statements"][0]["statement_ref"], right["statements"][0]["statement_ref"],
                         facts["trust_statements"][0]["statement_ref"]))
        self.assertEqual(len(refs), 6)

    def test_rejects_primary_collisions_and_dangling_unit_references(self):
        report, _ = fixture_scan("MANAGED")
        report["relationships"].append(deepcopy(report["relationships"][0]))
        with self.assertRaisesRegex(ValueError, "duplicados"):
            sanitize_report(report)
        report["relationships"].pop()
        report["measurements"][0]["units"][0]["facts"]["linked_ingestion_window_ref"] = {"unit_ids": ["orphan"]}
        with self.assertRaisesRegex(ValueError, "unidades que no existen"):
            sanitize_report(report)

    def test_preserves_nested_measurement_links_and_resolves_units(self):
        report, _ = fixture_scan("MANAGED")
        vis_facts = measurement(report, "VIS-05-M02")["units"][0]["facts"]
        cal = measurement(report, "CAL-07")["units"][0]
        linked = vis_facts["linked_ingestion_window_ref"]
        linked["unit_ids"] = [cal["unit_id"]]
        vis_facts["configuration"] = {"summary": {"measurement_id": "CAL-07", "unit_refs": [cal["unit_id"]]}}
        original = deepcopy(report)

        export = sanitize_report(report)
        self.assertEqual(report, original)
        facts = measurement(export, "VIS-05-M02")["units"][0]["facts"]
        target = measurement(export, "CAL-07")["units"][0]["unit_id"]
        self.assertEqual(facts["linked_ingestion_window_ref"]["measurement_id"], "CAL-07")
        self.assertEqual(facts["linked_ingestion_window_ref"]["unit_ids"], [target])
        self.assertEqual(facts["linked_ingestion_window_ref"]["window"], linked["window"])
        self.assertEqual(facts["configuration"]["summary"], {"measurement_id": "CAL-07", "unit_refs": [target]})
        self.assertTrue(any(row["facts"].get("links_to_freshness") == ["CAL-02"]
                            for row in measurement(export, "CUM-06")["units"]))

        for bad_id in ("CAL-02", "QA_PRIVATE_MEASUREMENT"):
            with self.subTest(target=bad_id):
                linked["measurement_id"] = bad_id
                with self.assertRaisesRegex(ValueError, "medición"):
                    sanitize_report(report)

    def test_records_optional_links_to_measurements_outside_partial_scan(self):
        snapshot = vector_scope("MANAGED")
        report = run(snapshot, scan_scope(snapshot), ["VIS-05-M02", "CUM-06"], CONNECTION,
                     EvidenceSession("MANAGED"), main.CLIENT_CONFIG, opt_in=False)
        self.assertTrue(any(row["facts"].get("links_to_freshness") == ["CAL-02"]
                            for row in measurement(report, "CUM-06")["units"]))
        export = sanitize_report(report)
        self.assertEqual(export["scope"]["selection"], report["scope"]["selection"])
        self.assertEqual(export["summary"], report["summary"])
        self.assertIsNone(measurement(export, "VIS-05-M02")["units"][0]["facts"]["linked_ingestion_window_ref"])
        self.assertTrue(all(not row["facts"].get("links_to_freshness")
                            for row in measurement(export, "CUM-06")["units"]))
        self.assertGreaterEqual(export["sanitization"]["interventions"]["medicion_fuera_del_alcance"], 2)

        vis = measurement(report, "VIS-05-M02")["units"][0]
        vis["facts"]["linked_ingestion_window_ref"]["unit_ids"] = [vis["unit_id"]]
        with self.assertRaisesRegex(ValueError, "medición"):
            sanitize_report(report)

    def test_preserves_only_contract_metadata_keys_and_residency_bases(self):
        report, _ = fixture_scan("MANAGED")
        metadata = measurement(report, "VIS-02-M01")["units"][0]["facts"]
        metadata["optional_fields"] = [
            {"key": "description", "present": True, "value_preview": "QA_PRIVATE_DESCRIPTION"},
            {"key": "QA_PRIVATE_FIELD", "description": "QA_PRIVATE_CONTENT", "present": False},
        ]
        residence = measurement(report, "CUM-02")["units"][0]["facts"]
        public_bases = ["ARN o configuración E5", "S3 GetBucketLocation o cabecera de HeadBucket"]
        residence["locations"] = [{"location_basis": value} for value in [
            *public_bases, "QA_PRIVATE_BASIS", "name",
        ]]
        export = sanitize_report(report)

        fields = measurement(export, "VIS-02-M01")["units"][0]["facts"]["optional_fields"]
        self.assertEqual(fields[0], {"key": "description", "present": True, "value_preview": None})
        self.assertNotEqual(fields[1]["key"], "QA_PRIVATE_FIELD")
        self.assertIsNone(fields[1]["description"])
        locations = measurement(export, "CUM-02")["units"][0]["facts"]["locations"]
        self.assertEqual([row["location_basis"] for row in locations[:2]], public_bases)
        self.assertEqual([row["location_basis"] for row in locations[2:]],
                         ["Detalle omitido para compartir el diagnóstico."] * 2)
        self.assertNotIn("QA_PRIVATE", json.dumps(export))

    def test_preserves_only_documented_agentcore_encryption_context_keys(self):
        report, _ = fixture_scan("MANAGED")
        facts = measurement(report, "SEG-04")["units"][0]["facts"]
        public_keys = [
            "kms:EncryptionContext:aws:bedrock-agentcore-gateway:arn",
            "kms:EncryptionContext:aws:bedrock-agentcore-policy:policy-engine-arn",
        ]
        private = "kms:EncryptionContext:aws:bedrock-agentcore-gateway:arn:QA_PRIVATE_SUFFIX"
        facts["conditions"] = {"StringLike": [*public_keys, private]}
        facts["scope_condition_values"] = {"StringLike": {key: "QA_PRIVATE_RESOURCE" for key in public_keys}}
        export = sanitize_report(report)

        after = measurement(export, "SEG-04")["units"][0]["facts"]
        self.assertEqual(after["conditions"], {"StringLike": public_keys})
        self.assertIsNone(after["scope_condition_values"])
        self.assertEqual(export["sanitization"]["interventions"]["condiciones_no_reconocidas"], 1)
        self.assertNotIn("QA_PRIVATE", json.dumps(export))

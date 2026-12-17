"""Validation of the frozen V2-INT-01 diagnosis and its offline agent input."""

from datetime import datetime, timedelta
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from backend.assessment.e6_catalog import CATALOG
from backend.assessment.e6_model import MEASURED, NA, PARTIAL, UNKNOWN
from scripts.v2_int_01.generator import SyntheticAwsSession, build_scenario


ARTIFACTS = Path(__file__).parent / "scenarios" / "v2_int_01"


class IntegralScenarioTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((ARTIFACTS / "e6-report.json").read_bytes())
        cls.measurements = {row["measurement_id"]: row for row in cls.report["measurements"]}
        cls.resources = {row["resource_id"]: row for row in cls.report["resources"]}
        cls.evidence = {row["evidence_id"]: row for row in cls.report["evidence"]}
        cls.edges = cls.report["relationships"]
        cls.health = {row["facts"]["storage_type"]: row for row in cls.measurements["CAL-08"]["units"]}
        cls.kb = {mode: row["scope_refs"][0] for mode, row in cls.health.items()}

    def linked(self, start, relation):
        end, = (edge["to_resource_id"] for edge in self.edges
                if edge["from_resource_id"] == start and edge["relation_type"] == relation)
        return end

    def unit(self, mid, *, scope=None, fact=None):
        units = self.measurements[mid]["units"]
        if scope is not None:
            units = [row for row in units if scope in row["scope_refs"]]
        if fact is not None:
            key, expected = fact
            units = [row for row in units if key in row["facts"] and row["facts"][key] == expected]
        self.assertEqual(len(units), 1, (mid, scope, fact, [row["unit_id"] for row in units]))
        return units[0]

    def assert_read(self, unit, service, operation, outcome="success"):
        self.assertIn((service, operation, outcome), {
            (self.evidence[ref]["service"], self.evidence[ref]["operation"], self.evidence[ref]["outcome"])
            for ref in unit["evidence_refs"]
        })

    def assert_ratio(self, unit, key, value, numerator, denominator, status=MEASURED):
        indicator, = (row for row in unit["indicators"] if row["key"] == key)
        self.assertEqual((indicator["value"], indicator["numerator"], indicator["denominator"], indicator["status"]),
                         (value, numerator, denominator, status))
        return indicator

    def test_e6_report_has_18_traceable_measurements(self):
        self.assertEqual(len(self.report["measurements"]), 18)
        self.assertEqual(self.measurements.keys(), CATALOG.keys())
        self.assertEqual(set(self.health), {"S3_VECTORS", "MANAGED"})
        self.assertEqual(set(self.report["scope"]["selected_cases"]), set(self.kb.values()))
        self.assertEqual(sum(r["type"] == "knowledge_base" for r in self.resources.values()), 2)
        for mode, kb in self.kb.items():
            source = self.linked(kb, "has_data_source")
            bucket = self.linked(source, "reads_from_bucket")
            self.assertEqual(self.resources[bucket]["type"], "s3_bucket")
            with self.subTest(mode=mode):
                index_edges = [r for r in self.edges if r["from_resource_id"] == kb
                               and r["relation_type"] in {"uses_vector_storage", "uses_index"}]
                self.assertEqual(len(index_edges), 2 if mode == "S3_VECTORS" else 0)
        start = datetime.fromisoformat(self.report["started_at"])
        self.assertEqual(datetime.fromisoformat(self.report["scope"]["history_window"]["from"]), start - timedelta(days=30))
        self.assertEqual(datetime.fromisoformat(self.report["scope"]["history_window"]["to"]), start)
        for measurement in self.measurements.values():
            self.assertTrue(measurement["units"], measurement["measurement_id"])
            for unit in measurement["units"]:
                with self.subTest(unit=unit["unit_id"], measurement=measurement["measurement_id"]):
                    self.assertTrue(set(unit["scope_refs"]) <= self.resources.keys())
                    self.assertTrue(unit["evidence_refs"])
                    self.assertTrue(set(unit["evidence_refs"]) <= self.evidence.keys())
                    for indicator in unit["indicators"]:
                        self.assertTrue(set(indicator["evidence_refs"]) <= set(unit["evidence_refs"]))

    def test_visibility_and_quality_use_document_and_job_populations(self):
        for mode, kb in self.kb.items():
            with self.subTest(mode=mode):
                vector = mode == "S3_VECTORS"
                total, sidecars, changed, indexed = (100, 20, 30, 80) if vector else (80, 80, 0, 80)
                tags = self.unit("RES-01-M01", scope=kb)["facts"]
                self.assertEqual(bool(tags["ownership_candidates"]), not vector)
                if not vector:
                    arn = self.resources[kb]["arn"]
                    aws_tags = SyntheticAwsSession().answer("bedrock-agent", "list_tags_for_resource",
                                                           {"resourceArn": arn})["tags"]
                    self.assertIn("environment", aws_tags)
                    self.assertEqual(tags["custom_tag_count"], 3)
                    self.assertTrue(any(k.startswith("tag-") for k in tags["custom_tag_keys"]))
                description = self.unit("VIS-02-M01", scope=kb)
                self.assertEqual(description["facts"]["additional_present_count"], int(not vector))
                self.assert_read(description, "bedrock-agent", "get_knowledge_base")
                metadata = self.unit("VIS-02-M02", scope=kb)
                self.assert_ratio(metadata, "sidecar_coverage_pct", sidecars / total * 100, sidecars, total)
                self.assert_read(metadata, "s3", "list_objects_v2")
                processing = self.unit("VIS-04-M01", scope=kb)
                self.assertIs(processing["facts"]["managed_configuration"], not vector)
                self.assertEqual(processing["facts"]["parsing"]["strategy"], "BEDROCK_DEFAULT" if vector else "MANAGED_PARSER")
                self.assertEqual(processing["facts"]["chunking"]["origin"], "default")
                self.assert_read(processing, "bedrock-agent", "get_data_source")
                signals = self.unit("VIS-05-M02", scope=kb)
                self.assertEqual(signals["status"], MEASURED)
                self.assertIs(signals["facts"]["association_complete"], True)
                self.assertEqual(len(signals["facts"]["logging_destinations"]), int(not vector))
                self.assertEqual(len(signals["facts"]["alarms"]), int(not vector))
                if not vector:
                    self.assertEqual(signals["facts"]["logging_destinations"][0]["configuration_status"], "configured")
                    self.assertEqual(signals["facts"]["alarms"][0]["state"], "INSUFFICIENT_DATA")
                self.assert_read(signals, "logs", "describe_delivery_sources")
                self.assert_read(signals, "cloudwatch", "describe_alarms")
                freshness = self.unit("CAL-02", scope=kb)
                self.assert_ratio(freshness, "modified_after_finish_pct", 100 * changed / total, changed, total)
                self.assert_read(freshness, "bedrock-agent", "list_ingestion_jobs")
                self.assert_read(freshness, "s3", "list_objects_v2")
                finish = datetime.fromisoformat(freshness["facts"]["latest_complete_job"]["finished_at"])
                latest = datetime.fromisoformat(freshness["facts"]["latest_source_change_at"])
                self.assertEqual(latest > finish, vector)
                if not vector:
                    self.assertEqual(freshness["facts"]["hours_since_complete"], 60 * 24)
                coverage = self.unit("CAL-04", scope=kb)
                self.assert_ratio(coverage, "indexed_pct_of_verified", indexed / total * 100, indexed, total)
                self.assertEqual(coverage["facts"]["status_counts"].get("FAILED", 0), total - indexed)
                self.assertEqual(coverage["facts"]["status_unknown_count"], 0)
                self.assert_read(coverage, "bedrock-agent", "list_knowledge_base_documents")
                reliability = self.unit("CAL-07", scope=kb)
                self.assertEqual(reliability["facts"]["status_counts"], {"COMPLETE": 1, "FAILED": 3} if vector else {})
                expected_rate = (25, 1, 4, MEASURED) if vector else (None, 0, 0, NA)
                rate = self.assert_ratio(reliability, "complete_execution_pct", *expected_rate)
                self.assertEqual(rate["reason_codes"], [] if vector else ["ZERO_DENOMINATOR"])
                self.assert_read(reliability, "bedrock-agent", "list_ingestion_jobs")
                if vector:
                    self.assert_read(reliability, "bedrock-agent", "get_ingestion_job")
                    window = reliability["facts"]["window"]
                    since, until = (datetime.fromisoformat(window[key]) for key in ("from", "to"))
                    for job in reliability["facts"]["jobs"]:
                        start = datetime.fromisoformat(job["started_at"])
                        end = datetime.fromisoformat(job["finished_at"])
                        self.assertTrue(since <= start <= end <= until)
                        self.assertEqual(end == finish, job["status"] == "COMPLETE")

    def test_missing_bedrock_record_does_not_become_a_confirmed_failure(self):
        original = SyntheticAwsSession.answer

        def omit_one_status(session, service, operation, params):
            response = original(session, service, operation, params)
            if service == "bedrock-agent" and operation == "list_knowledge_base_documents":
                for index, row in enumerate(response["documentDetails"]):
                    if row["status"] == "FAILED":
                        del response["documentDetails"][index]
                        break
            return response

        with patch.object(SyntheticAwsSession, "answer", omit_one_status):
            report = build_scenario()["report"]
        coverage, = [m for m in report["measurements"] if m["measurement_id"] == "CAL-04"]
        vector, = [u for u in coverage["units"] if self.kb["S3_VECTORS"] in u["scope_refs"]]
        self.assertEqual(vector["facts"]["status_counts"], {"INDEXED": 80, "FAILED": 19, "UNKNOWN": 1})
        self.assert_ratio(vector, "verified_pct", 99, 99, 100)
        self.assert_ratio(vector, "indexed_minimum_pct_of_eligible", 80, 80, 100)

    def test_omitted_vector_query_and_denied_macie_are_distinct(self):
        vector, managed = self.health["S3_VECTORS"], self.health["MANAGED"]
        self.assertEqual(vector["status"], PARTIAL)
        self.assertEqual(vector["facts"]["compatibility"], "match")
        self.assertEqual(vector["facts"]["presence"], "unknown")
        presence, = [i for i in vector["indicators"] if i["key"] == "presence"]
        self.assertEqual((presence["status"], presence["value"], presence["reason_codes"]),
                         (UNKNOWN, None, ["NOT_AUTHORIZED"]))
        self.assertIs(vector["facts"]["direct_visibility"], True)
        self.assert_read(vector, "s3vectors", "get_index")
        self.assertIs(managed["facts"]["direct_visibility"], False)
        self.assertIsNone(managed["facts"]["index_ref"])
        self.assertIsNone(managed["facts"]["configuration"])
        self.assertEqual(managed["facts"]["presence"], "not_exposed")
        omitted = {(row["service"], row["operation"]): row for row in self.report["omitted_operations"]}
        self.assertFalse(omitted["s3vectors", "list_vectors"]["executed"])
        self.assertEqual(omitted["s3vectors", "list_vectors"]["reason"], "OPT_IN_DISABLED")
        backup_queries = [row for (service, _), row in omitted.items() if service == "backup"]
        self.assertTrue(backup_queries)
        self.assertTrue(all(not row["executed"] and row["reason"] == "OPT_IN_DISABLED" for row in backup_queries))
        self.assertNotIn(("macie2", "get_macie_session"), omitted)
        self.assertFalse(any(row["operation"] == "list_vectors" or row["service"] == "backup"
                             for row in self.evidence.values()))
        for kb in self.kb.values():
            macie = self.unit("CUM-01", scope=kb, fact=("classification_tags", None))
            self.assertEqual(macie["status"], UNKNOWN)
            self.assertIn("ACCESS_DENIED", macie["reason_codes"])
            self.assertIsNone(macie["facts"]["macie"]["finding_count"])
            self.assert_read(macie, "macie2", "get_macie_session", "access_denied")

    def test_security_and_retention_use_scoped_evidence(self):
        for mode, kb in self.kb.items():
            with self.subTest(mode=mode):
                vector = mode == "S3_VECTORS"
                source = self.linked(kb, "has_data_source")
                bucket = self.linked(source, "reads_from_bucket")
                role = self.linked(kb, "uses_role")
                crypto = self.unit("SEG-01-06", scope=bucket, fact=("encryption_scope", "storage"))
                self.assertIs(crypto["facts"]["encryption_configured"], True)
                self.assertEqual(crypto["facts"]["key_management"], "service_owned" if vector else "customer_managed")
                self.assert_read(crypto, "s3", "get_bucket_encryption")
                if vector:
                    layers = [(self.linked(kb, relation), "storage") for relation in ("uses_vector_storage", "uses_index")]
                else:
                    layers = [(source, "ingestion_transient"), (kb, "managed_storage")]
                for resource, layer in layers:
                    layer_crypto = self.unit("SEG-01-06", scope=resource, fact=("encryption_scope", layer))
                    self.assertIs(layer_crypto["facts"]["encryption_configured"], True)
                    self.assertEqual(layer_crypto["facts"]["key_management"], crypto["facts"]["key_management"])
                transport = self.unit("SEG-02", scope=bucket)
                self.assertEqual(bool(transport["facts"]["secure_transport_deny_statements"]), not vector)
                self.assertIs(transport["facts"]["bucket_scope_covered"], not vector)
                self.assertIs(transport["facts"]["object_scope_covered"], not vector)
                self.assert_read(transport, "s3", "get_bucket_policy")
                exposure = self.unit("SEG-03", scope=bucket)
                self.assertEqual(list(exposure["facts"]["public_access_block"]["combined"].values()), [True] * 4)
                self.assert_read(exposure, "s3", "get_public_access_block")
                iam = self.unit("SEG-04", scope=role)
                self.assert_read(iam, "iam", "get_role_policy")
                if vector:
                    broad = [r for r in iam["facts"]["wildcard_statements"] if r["action_wildcard"]]
                    self.assertTrue(broad)
                    self.assertTrue(all(r["has_conditions"] for r in broad))
                else:
                    self.assertTrue(iam["facts"]["declared_actions"])
                    self.assertFalse(any("*" in a for a in iam["facts"]["declared_actions"]))
                    self.assertNotIn("*", iam["facts"]["declared_resource_patterns"])
                for resource in (bucket, kb):
                    audit = self.unit("SEG-07", scope=resource)
                    events = {category: [r for r in audit["facts"]["event_coverage"] if r["event_category"] == category]
                              for category in ("Data", "Management")}
                    self.assertEqual([r["configured"] for r in events["Management"]], [True, True])
                    self.assertEqual([r["configured"] for r in events["Data"]], [None, None] if vector else [True, True])
                    self.assertEqual([bool(r["active_trail_refs"]) for r in events["Data"]], [not vector, not vector])
                    if vector:
                        self.assertIn("SELECTOR_SCOPE_UNRESOLVED", audit["reason_codes"])
                    self.assert_read(audit, "cloudtrail", "get_event_selectors")
                malware = self.unit("SEG-08", scope=kb)
                self.assertEqual(malware["facts"]["relevant_plan_count"], int(not vector))
                self.assertEqual(malware["facts"]["prefix_coverage"], "none" if vector else "full")
                if not vector:
                    self.assertEqual(malware["facts"]["plans"][0]["status"], "ACTIVE")
                self.assert_read(malware, "guardduty", "list_malware_protection_plans")
                tags = self.unit("CUM-01", scope=kb, fact=("macie", None))
                self.assertEqual(bool(tags["facts"]["classification_tags"]), not vector)
                related, = (r for r in self.measurements["CUM-02"]["units"]
                            if source in r["scope_refs"] and "replication_rules" in r["facts"])
                replicas = [r for r in related["facts"]["locations"] if r["role"] == "replica"]
                self.assertEqual([(r["region"], r["certainty"]) for r in replicas],
                                 [] if vector else [("us-west-2", "configured")])
                self.assertEqual(self.resources[bucket]["region"], "us-east-1")
                tied = self.unit("CUM-06", scope=source, fact=("kb_deletion_policy", "DELETE"))
                lifecycle = tied["facts"]["s3_lifecycle"]
                self.assertEqual(lifecycle["versioning_status"], "not_configured" if vector else "Enabled")
                self.assertEqual(bool(lifecycle["rules"]), not vector)
                self.assertIsNone(tied["facts"]["backup_retention"])
                self.assert_read(tied, "s3", "get_bucket_versioning")
        backing = self.linked(self.kb["S3_VECTORS"], "uses_vector_storage")
        policy = self.unit("SEG-03", scope=backing)
        self.assertEqual(policy["status"], UNKNOWN)
        self.assertEqual(policy["reason_codes"], ["ACCESS_DENIED"])
        self.assertIsNone(policy["facts"]["policy_present"])
        self.assertIsNone(policy["facts"]["bucket_policy"])
        self.assert_read(policy, "s3vectors", "get_vector_bucket_policy", "access_denied")
        managed_policy = self.unit("SEG-03", scope=self.kb["MANAGED"])
        self.assertEqual(managed_policy["status"], UNKNOWN)
        self.assertIsNone(managed_policy["facts"]["policy_present"])
        self.assert_read(managed_policy, "bedrock-agent", "get_resource_policy", "access_denied")

    def test_sanitized_context_preserves_semantics_without_the_evaluation(self):
        text = (ARTIFACTS / "entrada-saneada.json").read_text()
        payload = json.loads(text)
        self.assertEqual(set(payload["measurement_definitions"]), set(CATALOG))
        self.assertNotIn("business_context", payload)
        self.assertNotIn("guidance", payload)
        self.assertNotRegex(text, r'\b(?:O0[1-6]|P0[1-9]|P10|C0[1-9]|V2-INT-01)\b|(?i:Data_Lens_Validacion|Escenario controlado integral)')
        self.assertNotIn("https://docs.aws.amazon.com/", text)
        self.assertNotIn(self.report["scope"]["account_ref"], text)
        for resource in self.resources.values():
            if resource["type"] in {"knowledge_base", "s3_bucket", "vector_bucket", "vector_index"} and resource["arn"]:
                self.assertNotIn(resource["arn"], text)

        def scoped(mid, kb):
            return [row for row in payload["facts"] if row["measurement_id"] == mid
                    and kb in row["scope_refs"]]

        kb_refs = {row["values"]["facts"]["storage_type"]: row["scope_refs"][0]
                   for row in payload["facts"] if row["measurement_id"] == "CAL-08"}
        self.assertEqual(kb_refs.keys(), self.kb.keys())
        for mode, kb in kb_refs.items():
            vector = mode == "S3_VECTORS"
            with self.subTest(mode=mode):
                for mid, key, expected in (
                    ("CAL-02", "modified_after_finish_count", 30 if vector else 0),
                    ("CAL-04", "status_unknown_count", 0),
                    ("CAL-04", "status_counts", {"FAILED": 20, "INDEXED": 80, "UNKNOWN": 0} if vector else
                     {"INDEXED": 80, "UNKNOWN": 0}),
                    ("CAL-07", "status_counts", {"COMPLETE": 1, "FAILED": 3} if vector else {}),
                    ("CAL-08", "presence", "unknown" if vector else "not_exposed"),
                    ("VIS-05-M02", "association_complete", True),
                ):
                    row, = scoped(mid, kb)
                    self.assertEqual(row["values"]["facts"][key], expected)
                macie, = [r for r in scoped("CUM-01", kb) if r["values"]["facts"].get("macie")]
                self.assertIn("ACCESS_DENIED", macie["reason_codes"])
                self.assertIsNone(macie["values"]["facts"]["macie"]["finding_count"])
                reliability, = scoped("CAL-07", kb)
                expected_rate = (25, 1, 4, MEASURED) if vector else (None, 0, 0, NA)
                self.assert_ratio(reliability["values"], "complete_execution_pct", *expected_rate)
                observability, = scoped("VIS-05-M02", kb)
                self.assertEqual(observability["status"], MEASURED)
                self.assertEqual(bool(observability["values"]["facts"]["alarms"]), not vector)
                deletion, = [r["values"]["facts"] for r in scoped("CUM-06", kb)
                             if r["values"]["facts"].get("kb_deletion_policy") == "DELETE"]
                self.assertIsNone(deletion["backup_retention"])
        replica, = [edge for edge in payload["architecture"] if edge["relation_type"] == "replicates_to"]
        self.assertEqual(replica["certainty"], "configured")
        regions = {r["resource_ref"]: r.get("region") for r in payload["resources"]}
        self.assertEqual(regions[replica["to_ref"]], "us-west-2")
        vector_bucket, = [r["resource_ref"] for r in payload["resources"] if r["type"] == "vector_bucket"]
        exposure, = scoped("SEG-03", vector_bucket)
        self.assertIsNone(exposure["values"]["facts"]["policy_present"])
        self.assertIn("ACCESS_DENIED", exposure["reason_codes"])
        crypto, = scoped("SEG-01-06", vector_bucket)
        self.assertIs(crypto["values"]["facts"]["encryption_configured"], True)
        self.assertEqual(crypto["values"]["facts"]["key_management"], "service_owned")
        self.assertIn(("s3vectors", "list_vectors", "OPT_IN_DISABLED", False),
                      {(r["service"], r["operation"], r["reason"], r["executed"]) for r in payload["omitted_operations"]})
        self.assertIn(("macie2", "GetMacieSession", "access_denied"),
                      {(r["service"], r["operation"], r["outcome"]) for r in payload["evidence"]})

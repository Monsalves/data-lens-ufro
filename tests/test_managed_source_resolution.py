"""Exercise the same Managed S3 source through the real E5 and E6 entry points."""

from copy import deepcopy
from datetime import timedelta
import json
from unittest import TestCase

from botocore.exceptions import ClientError

import backend.main as main
from backend.assessment.aws_projection import ReadProjection
from backend.assessment.e6 import SOURCE_DEPENDENT, run
from backend.assessment.e6_catalog import CATALOG
from backend.assessment.e6_html import validate
from backend.assessment.e6_sanitize import sanitize_report
from backend.assessment.engine import scan_scope
from backend.diagnostics.diagnostic_aws import DiagnosticSession
from test_assessment import ACCOUNT, BUCKET, CONNECTION, KB1, SOURCE
from test_e6_evidence import EvidenceSession
from test_topology import e4_report
from backend.discovery.topology import MANAGED_CONNECTOR, resolve_topology, select_bases


CONNECTOR = {
    "type": "S3", "version": "1", "aclEnabled": True, "metadataFilesPrefix": "metadata/",
    "connectionConfiguration": {"bucketName": BUCKET, "bucketOwnerAccountId": ACCOUNT,
                                "secretArn": "SYNTHETIC_SECRET_DO_NOT_KEEP"},
    "filterConfiguration": {"inclusionPrefixes": ["docs/"], "exclusionPrefixes": ["docs/excluded/"],
                            "maxFileSizeInMegaBytes": "25"},
    "aclConfiguration": {"globalAccessControlListS3Uri": f"s3://{BUCKET}/security/acl.json"},
    "password": "SYNTHETIC_PASSWORD_DO_NOT_KEEP",
}


def response(parameters):
    return {"dataSource": {"knowledgeBaseId": KB1, "dataSourceId": SOURCE, "name": "Fuente sintética",
            "status": "AVAILABLE", "dataSourceConfiguration": {"type": MANAGED_CONNECTOR,
                "managedKnowledgeBaseConnectorConfiguration": {"connectorParameters": parameters,
                    "mediaExtractionConfiguration": {"imageExtractionConfiguration": {
                        "imageExtractionStatus": "ENABLED"}}}}}}


class ManagedSession(EvidenceSession):
    def __init__(self, parameters, *, failure=None, classic=False):
        super().__init__()
        self.parameters = parameters
        self.failure = failure
        self.classic = classic
        if classic:
            self.kind = "S3_VECTORS"

    def answer(self, service, operation, params):
        if operation in {"list_data_sources", "get_data_source"}:
            self.calls.append((service, operation, params))
            if operation == "list_data_sources":
                return {"dataSourceSummaries": [{"knowledgeBaseId": KB1, "dataSourceId": SOURCE,
                                                 "name": "Fuente sintética", "status": "AVAILABLE"}]}
            if self.failure:
                raise ClientError({"Error": {"Code": self.failure, "Message": "SYNTHETIC_ERROR_DO_NOT_KEEP"}}, operation)
            result = response(self.parameters)
            if self.classic:
                result["dataSource"]["dataSourceConfiguration"] = {
                    "type": "S3", "s3Configuration": {"bucketArn": f"arn:aws:s3:::{BUCKET}", "inclusionPrefixes": ["docs/"]}}
            return result
        return super().answer(service, operation, params)


def resolve(parameters, **options):
    snapshot = e4_report()
    reviewed, selected = select_bases(snapshot, [KB1])
    return resolve_topology(reviewed, selected, DiagnosticSession(ManagedSession(parameters, **options), ACCOUNT),
                            CONNECTION, main.CLIENT_CONFIG)


def diagnose(e5, session):
    return run(e5, scan_scope(e5), set(CATALOG), CONNECTION, DiagnosticSession(session, ACCOUNT), main.CLIENT_CONFIG)


def source_at(e5):
    return e5["topology"]["items"][0]["data_sources"]["items"][0]


def groups(result):
    return {row["measurement_id"]: row for row in result["measurements"]}


class ManagedSourceTests(TestCase):
    def test_serialized_response_retains_connector_through_e6_minimization(self):
        raw = response(json.dumps(CONNECTOR))
        projected = ReadProjection().response("bedrock-agent", "get_data_source", raw, {})
        managed = projected["dataSource"]["dataSourceConfiguration"]["managedKnowledgeBaseConnectorConfiguration"]
        self.assertEqual(managed["connectorParameters"].get("type"), "S3")
        self.assertNotIn("DO_NOT_KEEP", json.dumps(projected))

    def test_serialized_source_resolved_in_e5_reaches_e6_collectors(self):
        parameters = json.dumps(CONNECTOR)
        e5 = resolve(parameters)
        self.assertEqual(source_at(e5)["resolution_status"], "configured")
        session = ManagedSession(parameters)
        result = diagnose(e5, session)
        self.assertTrue(any(row["relation_type"] == "has_data_source" and row["certainty"] == "verified"
                            for row in result["relationships"]))
        self.assertIn("list_knowledge_base_documents", {operation for _, operation, _ in session.calls})

    def test_managed_dictionary_and_serialized_shapes_are_equivalent(self):
        e5 = resolve(CONNECTOR)
        serialized = json.dumps(CONNECTOR)
        self.assertEqual(source_at(e5), source_at(resolve(serialized)))
        local, encoded = ManagedSession(CONNECTOR), ManagedSession(serialized)
        local_report, encoded_report = diagnose(e5, local), diagnose(resolve(serialized), encoded)
        validate(encoded_report)
        self.assertEqual(set(groups(encoded_report)), set(CATALOG))
        self.assertEqual({mid: (row["status"], row["reason_codes"]) for mid, row in groups(local_report).items()},
                         {mid: (row["status"], row["reason_codes"]) for mid, row in groups(encoded_report).items()})
        self.assertEqual({(service, operation) for service, operation, _ in local.calls},
                         {(service, operation) for service, operation, _ in encoded.calls})
        for trace in (local.calls, encoded.calls):
            self.assertTrue(all(params["ExpectedBucketOwner"] == ACCOUNT for service, _, params in trace if service == "s3"))
            self.assertFalse({operation for _, operation, _ in trace} & {
                "get_object", "get_vectors", "list_vectors", "get_log_events", "filter_log_events", "retrieve", "invoke_model"})
        measured = groups(encoded_report)
        self.assertEqual(measured["CAL-04"]["units"][0]["facts"]["indexed_count"], 1)
        self.assertEqual(measured["VIS-02-M02"]["units"][0]["facts"]["matched_document_count"], 1)
        self.assertEqual(measured["CAL-07"]["status"], "MEASURED")
        self.assertEqual(measured["CAL-08"]["status"], "NOT_MEASURED")
        self.assertIn("UNSUPPORTED_CAPABILITY", measured["CAL-08"]["reason_codes"])
        for mid in SOURCE_DEPENDENT:
            self.assertNotIn("ASSOCIATION_UNRESOLVED", measured[mid]["reason_codes"], mid)
        self.assertNotIn("DO_NOT_KEEP", json.dumps(encoded_report))

    def test_uninterpretable_or_incomplete_connector_has_specific_reason(self):
        cases = [('{"bad":', "SOURCE_CONFIGURATION_UNINTERPRETABLE"), ('[]', "SOURCE_CONFIGURATION_UNINTERPRETABLE"),
                 (False, "SOURCE_CONFIGURATION_UNINTERPRETABLE"), (None, "REQUIRED_CONFIGURATION_FIELD_MISSING"),
                 ({}, "REQUIRED_CONFIGURATION_FIELD_MISSING"), ({"type": "S3"}, "REQUIRED_CONFIGURATION_FIELD_MISSING"),
                 ({**CONNECTOR, "filterConfiguration": {"inclusionPrefixes": "docs/"}}, "SOURCE_CONFIGURATION_UNINTERPRETABLE"),
                 ({**CONNECTOR, "connectionConfiguration": {"bucketName": BUCKET, "bucketOwnerAccountId": "invalid"}},
                  "SOURCE_CONFIGURATION_UNINTERPRETABLE")]
        for parameters, expected in cases:
            with self.subTest(expected=expected, kind=type(parameters).__name__):
                e5 = resolve(parameters)
                self.assertEqual(source_at(e5)["reason"], expected)
                session = ManagedSession(parameters)
                report = diagnose(e5, session)
                by_group = groups(report)
                self.assertIn(expected, by_group["CAL-04"]["reason_codes"])
                self.assertNotIn(expected, by_group["CAL-08"]["reason_codes"])
                self.assertFalse(any(service == "s3" for service, _, _ in session.calls))
                self.assertIn(expected, groups(sanitize_report(report))["CAL-04"]["reason_codes"])

    def test_unsupported_connector_keeps_kb_job_history_without_s3(self):
        parameters = json.dumps({"type": "SHAREPOINT", "connectionConfiguration": {"secretArn": "DO_NOT_KEEP"}})
        projected = ReadProjection().response("bedrock-agent", "get_data_source", response(parameters), {})
        self.assertNotIn("connectionConfiguration", json.dumps(projected))
        e5 = resolve(parameters)
        self.assertEqual(source_at(e5)["reason"], "UNSUPPORTED_CAPABILITY")
        session = ManagedSession(parameters)
        measured = groups(diagnose(e5, session))
        self.assertIn("UNSUPPORTED_CAPABILITY", measured["CAL-04"]["reason_codes"])
        self.assertEqual(measured["CAL-07"]["status"], "MEASURED")
        self.assertFalse(any(service == "s3" for service, _, _ in session.calls))

    def test_vector_s3_source_still_resolves(self):
        e5 = resolve(None, classic=True)
        self.assertEqual(source_at(e5)["s3"]["inclusion_prefixes"], ["docs/"])
        session = ManagedSession(None, classic=True)
        self.assertEqual(groups(diagnose(e5, session))["CAL-04"]["status"], "MEASURED")

    def test_filter_configuration_and_managed_processing_survive_projection(self):
        params = deepcopy(CONNECTOR)
        params["filterConfiguration"].update(inclusionPatterns=["SYNTHETIC_REGEX_DO_NOT_KEEP"],
                                             unsupportedPredicate="SYNTHETIC_FILTER_DO_NOT_KEEP")
        e5 = resolve(json.dumps(params))
        source = source_at(e5)
        self.assertEqual(source["s3"]["exclusion_prefixes"], ["docs/excluded/"])
        self.assertEqual(source["managed_scope"]["metadata_files_prefix"], "metadata/")
        self.assertEqual(source["managed_scope"]["filter_configuration"], {
            "maxFileSizeInMegaBytes": "25", "inclusionPatterns": ["present"], "additional_filter_present": True})
        self.assertNotIn("DO_NOT_KEEP", json.dumps(e5))
        session = ManagedSession(params)
        session.objects = [
            {"Key": "docs/admitted.pdf", "Size": 128, "LastModified": session.time - timedelta(days=1)},
            {"Key": "docs/excluded/ignored.pdf", "Size": 128, "LastModified": session.time},
            {"Key": "docs/oversized.pdf", "Size": 26 * 1024**2, "LastModified": session.time},
        ]
        report = groups(diagnose(e5, session))
        facts = report["CAL-04"]["units"][0]["facts"]
        self.assertEqual(facts["excluded_object_count"], 1)
        self.assertEqual(facts["unsupported_format_count"], 1)
        self.assertIn("FILTER_UNRESOLVED", report["CAL-04"]["reason_codes"])
        self.assertEqual({params["Prefix"] for service, op, params in session.calls
                          if (service, op) == ("s3", "list_objects_v2")}, {"docs/"})

    def test_external_bucket_has_no_s3_reads(self):
        params = deepcopy(CONNECTOR)
        params["connectionConfiguration"]["bucketOwnerAccountId"] = "987654321012"
        e5 = resolve(params)
        self.assertEqual(source_at(e5)["reason"], "OUT_OF_SCOPE")
        session = ManagedSession(json.dumps(params))
        report = groups(diagnose(e5, session))
        self.assertIn("OUT_OF_SCOPE", report["CAL-04"]["reason_codes"])
        self.assertFalse(any(service == "s3" for service, _, _ in session.calls))

    def test_changed_source_scope_between_e5_and_e6_is_not_used(self):
        e5 = resolve(CONNECTOR)
        for field, value in (("inclusionPrefixes", ["other/"]), ("maxFileSizeInMegaBytes", "40")):
            with self.subTest(field=field):
                changed = deepcopy(CONNECTOR)
                changed["filterConfiguration"][field] = value
                session = ManagedSession(json.dumps(changed))
                report = diagnose(e5, session)
                self.assertIn("SOURCE_CHANGED_SINCE_E5", groups(sanitize_report(report))["CAL-04"]["reason_codes"])
                self.assertFalse(any(service == "s3" for service, _, _ in session.calls))

    def test_aws_permission_and_scope_errors_remain_distinct(self):
        e5 = resolve(CONNECTOR)
        for aws_code, expected in (("AccessDeniedException", "ACCESS_DENIED"),
                                   ("DiagnosticResourceOutOfScope", "OUT_OF_SCOPE"),
                                   ("ResourceNotFoundException", "RESOURCE_NOT_FOUND")):
            with self.subTest(aws_code=aws_code):
                self.assertEqual(source_at(resolve(CONNECTOR, failure=aws_code))["reason"], expected)
                report = diagnose(e5, ManagedSession(CONNECTOR, failure=aws_code))
                self.assertIn(expected, groups(report)["CAL-04"]["reason_codes"])
                self.assertNotIn("SYNTHETIC_ERROR_DO_NOT_KEEP", json.dumps(report))

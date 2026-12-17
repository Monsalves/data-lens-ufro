"""Contract, evidence isolation and AWS request-shape tests for E6 v1.0."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from botocore import xform_name
from botocore.exceptions import ClientError
from botocore.session import Session
from botocore.validate import validate_parameters

import backend.main as main
from backend.assessment.e6 import run, select
from backend.assessment.e6_catalog import CATALOG
from backend.assessment.e6_html import render, validate
from backend.assessment.engine import scan_scope
from backend.discovery.review import Review
from backend.discovery.topology import MANAGED_CONNECTOR
from test_assessment import ACCOUNT, BUCKET, BUCKET_ARN, CONNECTION, KB1, KB_ARN, REGION, ROLE, SOURCE, FixtureSession, e5_report

VECTOR_BUCKET = f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/fixture-vector"
VECTOR_INDEX = VECTOR_BUCKET + "/index/fixture-index"
COLLECTION = f"arn:aws:aoss:{REGION}:{ACCOUNT}:collection/fixturecollection"
SOURCE_DOCUMENT = f"s3://{BUCKET}/docs/PRIVATE_FILENAME.pdf"
KMS = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/00000000-0000-4000-8000-000000000001"
TRAIL = f"arn:aws:cloudtrail:{REGION}:{ACCOUNT}:trail/fixture"
LOG = f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/fixture"
DELIVERY = f"arn:aws:logs:{REGION}:{ACCOUNT}:delivery-destination:fixture"
VAULT = f"arn:aws:backup:{REGION}:{ACCOUNT}:backup-vault:fixture-vault"
POINT = f"arn:aws:backup:{REGION}:{ACCOUNT}:recovery-point:fixture-point"
PLAN = f"arn:aws:backup:{REGION}:{ACCOUNT}:backup-plan:fixture-plan"
MODELS = Session()


def vector_scope(kind):
    snapshot = e5_report()
    item = snapshot["topology"]["items"][0]
    if kind == "S3_VECTORS":
        item["vector_store"] = {"type": kind, "status": "resolved", "index_arn": VECTOR_INDEX}
    if kind == "OPENSEARCH_SERVERLESS":
        item["vector_store"] = {"type": kind, "status": "resolved", "collection_arn": COLLECTION,
                                "index_name": "fixture-index", "field_mapping": {"vectorField": "embedding"}}
    if kind != "MANAGED":
        item["knowledge_base"]["type"] = "VECTOR"
    return snapshot


class EvidenceSession(FixtureSession):
    def __init__(self, kind="MANAGED", *, partial=False, filtered=False, empty=False, private_name=False,
                 bedrock_listing_denied=False, source_configuration_denied=False, objects=None, indexed_keys=None,
                 macie_key=None, object_listing_denied=False, second_object_page=None, source_ingestion=None):
        super().__init__()
        self.kind, self.partial, self.filtered, self.empty = kind, partial, filtered, empty
        self.private_name = private_name
        self.bedrock_listing_denied = bedrock_listing_denied
        self.source_configuration_denied = source_configuration_denied
        self.objects = objects
        self.indexed_keys = indexed_keys
        self.macie_key = macie_key
        self.object_listing_denied = object_listing_denied
        self.second_object_page = second_object_page
        self.source_ingestion = source_ingestion or {}
        self.model = MODELS
        self.time = datetime.now(timezone.utc) - timedelta(days=2)

    def answer(self, service, operation, params):
        if operation == "get_data_source" and self.source_configuration_denied:
            self.calls.append((service, operation, params))
            raise ClientError({"Error": {"Code": "AccessDeniedException"}}, operation)
        if operation == "list_objects_v2" and self.object_listing_denied:
            self.calls.append((service, operation, params))
            raise ClientError({"Error": {"Code": "AccessDenied"}}, operation)
        service_model = self.model.get_service_model(service)
        shape = next(service_model.operation_model(op).input_shape for op in service_model.operation_names
                     if xform_name(op) == operation)
        if shape:
            validate_parameters(params, shape)
        key = ("docs/PRIVATE_FILENAME.pdf", "docs/updated.pdf")
        now = self.time
        raw = None
        if operation == "get_knowledge_base":
            cfg = {"type": "MANAGED"} if self.kind == "MANAGED" else {"type": "VECTOR",
                "vectorKnowledgeBaseConfiguration": {"embeddingModelArn": f"arn:aws:bedrock:{REGION}::foundation-model/baseline",
                  "embeddingModelConfiguration": {"bedrockEmbeddingModelConfiguration": {"dimensions": 1024, "embeddingDataType": "FLOAT32"}}}}
            storage = None
            if self.kind == "S3_VECTORS":
                storage = {"type": self.kind, "s3VectorsConfiguration": {"indexArn": VECTOR_INDEX}}
            elif self.kind == "OPENSEARCH_SERVERLESS":
                storage = {"type": self.kind, "opensearchServerlessConfiguration": {"collectionArn": COLLECTION,
                             "vectorIndexName": "fixture-index", "fieldMapping": {"vectorField": "embedding"}}}
            raw = {"knowledgeBase": {"knowledgeBaseId": KB1, "knowledgeBaseArn": KB_ARN, "name":
                   "</script><img src=x onerror=alert(1)>" if self.private_name else "KB de documentación (sintética)",
                   "description": "DO_NOT_EXPORT_DESCRIPTION", "roleArn": ROLE, "status": "ACTIVE",
                   "knowledgeBaseConfiguration": cfg, **({"storageConfiguration": storage} if storage else {})}}
            if self.kind == "MANAGED":
                raw["knowledgeBase"]["knowledgeBaseConfiguration"]["managedKnowledgeBaseConfiguration"] = {
                    "embeddingModelType": "MANAGED"}
            if self.source_ingestion:
                raw["knowledgeBase"]["knowledgeBaseConfiguration"]["managedKnowledgeBaseConfiguration"] = {
                    "embeddingModelType": "CUSTOM",
                    "embeddingModelArn": f"arn:aws:bedrock:{REGION}::foundation-model/shared-embedding",
                    "embeddingModelConfiguration": {"bedrockEmbeddingModelConfiguration": {
                        "dimensions": 768, "embeddingDataType": "FLOAT32"}},
                }
        if operation == "get_data_source" and params.get("dataSourceId") in self.source_ingestion:
            source_id = params["dataSourceId"]
            source_name, prefix, ingestion = self.source_ingestion[source_id]
            raw = {"dataSource": {"knowledgeBaseId": KB1, "dataSourceId": source_id, "name": source_name,
                "status": "AVAILABLE", "dataSourceConfiguration": {"type": "S3", "s3Configuration": {
                    "bucketArn": BUCKET_ARN, "inclusionPrefixes": [prefix]}},
                "vectorIngestionConfiguration": ingestion}}
        if operation == "get_data_source" and self.filtered:
            raw = {"dataSource": {"knowledgeBaseId": KB1, "dataSourceId": SOURCE, "name": "Fuente filtrada",
                "status": "AVAILABLE", "dataSourceConfiguration": {"type": MANAGED_CONNECTOR,
                    "managedKnowledgeBaseConnectorConfiguration": {"connectorParameters": {
                        "type": "S3", "connectionConfiguration": {"bucketName": BUCKET},
                        "filterConfiguration": {"inclusionPrefixes": ["docs/"], "includeRegex": ["manual.*"]}}}}}}
        if operation == "get_bucket_location":
            raw = {"LocationConstraint": None}
        if operation == "get_bucket_tagging":
            raw = {"TagSet": [{"Key": "Classification", "Value": "DO_NOT_EXPORT_VALUE"}, {"Key": "aws:created", "Value": "aws"}]}
        if operation == "list_tags_for_resource":
            tags = {"Owner": "DO_NOT_EXPORT_OWNER"} if service != "opensearchserverless" else [{"key": "Owner", "value": "DO_NOT_EXPORT_OWNER"}]
            raw = {"tags": tags}
        if operation == "list_objects_v2":
            if params.get("ContinuationToken"):
                raw = ({"IsTruncated": True, "Contents": [], "NextContinuationToken": "DO_NOT_EXPORT_CURSOR"}
                       if self.partial else {"IsTruncated": False, "Contents": self.second_object_page or []})
            else:
                default_objects = [
                    {"Key": key[0], "LastModified": now - timedelta(days=1), "Size": 256},
                    {"Key": key[1], "LastModified": now + timedelta(hours=2), "Size": 256},
                    {"Key": key[0] + ".metadata.json", "Size": 32},
                    {"Key": "docs/orphan.pdf.metadata.json", "Size": 32},
                ]
                raw = {"IsTruncated": self.partial,
                       "Contents": [] if self.empty else self.objects if self.objects is not None else default_objects}
                if self.partial or self.second_object_page is not None:
                    raw["IsTruncated"] = True
                    raw["NextContinuationToken"] = "DO_NOT_EXPORT_CURSOR"
        if operation == "list_knowledge_base_documents" and self.bedrock_listing_denied:
            self.calls.append((service, operation, params))
            raise ClientError({"Error": {"Code": "AccessDeniedException"}}, operation)
        if operation in {"list_knowledge_base_documents", "get_knowledge_base_documents"}:
            indexed = self.indexed_keys if self.indexed_keys is not None else [key[0]]
            raw = {"documentDetails": [] if self.empty else [
                {"identifier": {"s3": {"uri": f"s3://{BUCKET}/{document_key}"}}, "status": "INDEXED",
                 "knowledgeBaseId": KB1, "dataSourceId": SOURCE, "statusReason": "DO_NOT_EXPORT_DOC_REASON"}
                for document_key in indexed]}
        if operation in {"list_ingestion_jobs", "get_ingestion_job"}:
            job = {"ingestionJobId": "ABCDEFGHIJ", "status": "COMPLETE", "startedAt": now - timedelta(hours=1),
                   "updatedAt": now, "statistics": {"numberOfDocumentsScanned": 2, "numberOfDocumentsFailed": 1}}
            raw = {"ingestionJobSummaries": [job]} if operation == "list_ingestion_jobs" else {"ingestionJob": job}
        if operation == "head_object":
            raw = {"Metadata": {"reference": "DO_NOT_EXPORT_META"}, "ServerSideEncryption": "AES256"}
        if operation == "get_bucket_encryption":
            raw = {"ServerSideEncryptionConfiguration": {"Rules": [
                {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": KMS}}]}}
        if operation == "get_bucket_policy":
            raw = {"Policy": json.dumps({"Statement": [{"Effect": "Deny", "Principal": "*", "Action": "s3:*",
                        "Resource": [BUCKET_ARN, BUCKET_ARN + "/*"], "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]})}
        if operation == "get_bucket_policy_status":
            raw = {"PolicyStatus": {"IsPublic": False}}
        if operation == "get_public_access_block":
            raw = {"PublicAccessBlockConfiguration": {"BlockPublicAcls": True, "IgnorePublicAcls": True,
                                                       "BlockPublicPolicy": True, "RestrictPublicBuckets": True}}
        if operation == "get_bucket_ownership_controls":
            raw = {"OwnershipControls": {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]}}
        if operation == "get_bucket_acl":
            raw = {"Grants": []}
        if operation == "get_role":
            raw = {"Role": {"Arn": ROLE, "AssumeRolePolicyDocument": {"Statement": [
                {"Effect": "Allow", "Action": "sts:AssumeRole", "Principal": {"Service": "bedrock.amazonaws.com"},
                 "Condition": {"StringEquals": {"aws:SourceAccount": ACCOUNT}}}]}}}
        if operation == "list_attached_role_policies":
            raw = {"AttachedPolicies": []}
        if operation == "list_role_policies":
            raw = {"PolicyNames": ["fixture-inline"]}
        if operation == "get_role_policy":
            raw = {"PolicyDocument": {"Statement": [{"Effect": "Allow", "Action": "s3:Get*", "Resource": BUCKET_ARN + "/*"}]}}
        if operation == "list_trails":
            raw = {"Trails": [{"TrailARN": TRAIL, "HomeRegion": REGION}]}
        if operation == "get_trail":
            raw = {"Trail": {"Name": "fixture", "TrailARN": TRAIL, "HomeRegion": REGION, "IsMultiRegionTrail": False,
                             "LogFileValidationEnabled": True}}
        if operation == "get_trail_status":
            raw = {"IsLogging": True}
        if operation == "get_event_selectors":
            raw = {"EventSelectors": [{"ReadWriteType": "All", "IncludeManagementEvents": True,
                    "DataResources": [{"Type": "AWS::S3::Object", "Values": [BUCKET_ARN + "/docs/"]}]}]}
        if operation == "list_malware_protection_plans":
            raw = {"MalwareProtectionPlans": [{"MalwareProtectionPlanId": "plan"}]}
        if operation == "get_malware_protection_plan":
            raw = {"Status": "ACTIVE", "ProtectedResource": {"S3Bucket": {"BucketName": BUCKET, "ObjectPrefixes": ["docs/"]}}}
        if operation == "describe_delivery_sources":
            raw = {"deliverySources": [{"name": "fixture", "resourceArns": [KB_ARN], "logType": "APPLICATION_LOGS"}]}
        if operation == "describe_deliveries":
            raw = {"deliveries": [{"deliveryDestinationArn": DELIVERY, "deliveryDestinationType": "CWL"}]}
        if operation == "get_delivery_destination":
            raw = {"deliveryDestination": {"deliveryDestinationConfiguration": {"destinationResourceArn": LOG}}}
        if operation == "describe_log_groups":
            raw = {"logGroups": [{"logGroupArn": LOG, "retentionInDays": 30}]}
        if operation == "describe_alarms":
            raw = {"MetricAlarms": [{"MetricName": "Invocations", "Dimensions": [{"Name": "KnowledgeBaseId",
                    "Value": f"knowledge-base/{KB1}"}], "ActionsEnabled": True}]}
        if operation == "get_metric_data":
            raw = {"MetricDataResults": [{"Id": row["Id"], "Timestamps": [max(now, params["StartTime"])], "Values": [20.0], "StatusCode": "Complete"}
                                          for row in params["MetricDataQueries"]]}
        if operation == "get_macie_session":
            raw = {"status": "ENABLED"}
        if operation == "list_findings":
            raw = {"findingIds": ["fixture-macie-one", "fixture-macie-two"]}
        if service == "macie2" and operation == "get_findings":
            base = {"category": "CLASSIFICATION", "type": "SensitiveData:S3Object/Personal",
                    "resourcesAffected": {"s3Bucket": {"name": BUCKET}, "s3Object": {
                        "key": self.macie_key or key[0], "versionId": "DO_NOT_EXPORT_VERSION"}},
                    "classificationDetails": {"result": {"sensitiveData": [{"detections": [
                        {"type": "EMAIL_ADDRESS", "count": 2, "occurrences": {"pages": [{"pageNumber": 2}]}}
                    ]}]}}, "description": "DO_NOT_EXPORT_CLASSIFICATION"}
            raw = {"findings": [{**base, "id": "fixture-macie-one", "updatedAt": now},
                                {**base, "id": "fixture-macie-two", "updatedAt": now + timedelta(hours=1)}]}
        if service == "macie2" and operation == "get_resource_profile":
            raw = {"statistics": {"totalItemsClassified": 1}, "profileUpdatedAt": now}
        if operation == "get_bucket_lifecycle_configuration":
            raw = {"Rules": [{"ID": "regla-fixture", "Status": "Enabled", "Filter": {"Prefix": "docs/"}, "Expiration": {"Days": 365}}]}
        if operation == "get_bucket_versioning":
            raw = {"Status": "Enabled"}
        if operation == "list_recovery_points_by_resource":
            raw = {"RecoveryPoints": [{"RecoveryPointArn": POINT, "BackupVaultName": "fixture-vault", "Status": "COMPLETED"}]}
        if operation == "describe_recovery_point":
            raw = {"BackupVaultArn": VAULT, "Status": "COMPLETED", "Lifecycle": {"DeleteAfterDays": 45},
                   "CalculatedLifecycle": {"DeleteAt": now + timedelta(days=45)},
                   "CreatedBy": {"BackupPlanArn": PLAN, "BackupPlanId": "fixture-plan", "BackupPlanVersion": "v1",
                                 "BackupRuleId": "rule-fixture"}}
        if operation == "get_backup_plan":
            raw = {"BackupPlan": {"Rules": [{"RuleId": "rule-fixture", "Lifecycle": {"DeleteAfterDays": 45}}]}}
        if operation == "list_copy_jobs":
            raw = {"CopyJobs": []}
        if operation == "describe_key":
            raw = {"KeyMetadata": {"Arn": KMS, "KeyState": "Enabled", "Enabled": True, "KeyManager": "CUSTOMER",
                                   "KeySpec": "SYMMETRIC_DEFAULT", "KeyUsage": "ENCRYPT_DECRYPT", "Origin": "AWS_KMS"}}
        if operation == "get_key_rotation_status":
            raw = {"KeyRotationEnabled": True}
        if operation == "get_key_policy":
            raw = {"Policy": '{"Statement":[]}'}
        if operation == "list_grants":
            raw = {"Grants": []}
        if operation == "get_resource_policy":
            raw = {"policy": '{"Statement":[]}'}
        if operation == "get_findings" and service == "securityhub":
            raw = {"Findings": [{"Id": "fixture-finding", "Resources": [{"Id": KB_ARN}, {"Id": BUCKET_ARN}],
                                 "RecordState": "ACTIVE", "Compliance": {"Status": "FAILED"}, "Workflow": {"Status": "NEW"},
                                 "Severity": {"Label": "LOW"}}]}
        if operation == "get_account_authorization_details":
            raw = {"RoleDetailList": [{"Arn": ROLE, "RolePolicyList": [{"PolicyName": "fixture",
                   "PolicyDocument": {"Statement": [{"Effect": "Allow", "Action": "bedrock:Retrieve", "Resource": KB_ARN}]}}]}]}
        if operation == "get_vector_bucket":
            raw = {"vectorBucket": {"vectorBucketArn": VECTOR_BUCKET, "encryptionConfiguration": {"sseType": "AES256"}}}
        if operation == "get_index":
            raw = {"index": {"dimension": 1024, "dataType": "float32", "distanceMetric": "cosine"}} if service == "s3vectors" else {
                "indexSchema": {"mappings": {"properties": {"embedding": {"dimension": 1024, "data_type": "float32"}}}}}
        if operation == "get_vector_bucket_policy":
            raw = {"policy": '{"Statement":[]}'}
        if operation == "list_vectors":
            raw = {"vectors": [{"key": "DO_NOT_EXPORT_VECTOR_KEY"}], "nextToken": "DO_NOT_EXPORT_CURSOR"}
        if operation == "batch_get_collection":
            raw = {"collectionDetails": [{"arn": COLLECTION, "name": "fixture-collection",
                   "status": "ACTIVE", "description": "DO_NOT_EXPORT_COLLECTION_DESCRIPTION", "kmsKeyArn": "auto"}]}
        if operation == "list_security_policies":
            raw = {"securityPolicySummaries": []}
        if operation == "list_access_policies":
            raw = {"accessPolicySummaries": []}
        if operation == "list_metrics":
            raw = {"Metrics": [{"MetricName": "SearchableDocuments", "Dimensions": [
                {"Name": "CollectionId", "Value": "fixturecollection"},
                {"Name": "IndexName", "Value": "fixture-index"}]}]}
        if operation in {"get_object_lock_configuration", "get_bucket_replication"}:
            self.calls.append((service, operation, params))
            raise ClientError({"Error": {"Code": "ObjectLockConfigurationNotFoundError" if operation ==
                "get_object_lock_configuration" else "ReplicationConfigurationNotFoundError"}}, operation)
        if raw is None:
            raw = super().answer(service, operation, params)
            if operation == "get_data_source":
                raw["dataSource"]["vectorIngestionConfiguration"] = {}
            return raw
        self.calls.append((service, operation, params))
        return raw


def fixture_scan(kind="MANAGED", *, opt_in=True, **kwargs):
    snapshot, session = vector_scope(kind), EvidenceSession(kind, **kwargs)
    if session.filtered:
        source = snapshot["topology"]["items"][0]["data_sources"]["items"][0]
        source.update(type=MANAGED_CONNECTOR)
        source["s3"]["additional_filters"] = True
    report = run(snapshot, scan_scope(snapshot), list(CATALOG), CONNECTION, session, main.CLIENT_CONFIG, opt_in=opt_in)
    validate(report)
    return report, session


def measurement(report, mid):
    return next(m for m in report["measurements"] if m["measurement_id"] == mid)


def indicator(unit, key):
    return next(i for i in unit["indicators"] if i["key"] == key)


class EvidenceTests(TestCase):
    def test_object_inventory_access_denial_keeps_document_totals_unknown(self):
        report, _ = fixture_scan(object_listing_denied=True)
        sidecars, = measurement(report, "VIS-02-M02")["units"]
        self.assertIsNone(sidecars["facts"]["eligible_document_count"])
        self.assertIsNone(sidecars["facts"]["objects_discovered_count"])
        self.assertIn("ACCESS_DENIED", sidecars["reason_codes"])
        self.assertIsNone(indicator(sidecars, "sidecar_coverage_pct")["value"])

    def test_unsupported_only_inventory_is_not_reported_as_an_empty_source(self):
        objects = [{"Key": "docs/archive.zip", "Size": 512}]
        report, _ = fixture_scan(objects=objects)
        sidecars, = measurement(report, "VIS-02-M02")["units"]
        self.assertEqual(sidecars["facts"]["objects_discovered_count"], 1)
        self.assertEqual(sidecars["facts"]["eligible_document_count"], 0)
        self.assertEqual(sidecars["facts"]["unsupported_format_count"], 1)
        result = indicator(sidecars, "sidecar_coverage_pct")
        self.assertIsNone(result["value"])
        self.assertEqual(result["denominator"], 0)
        self.assertIn("ZERO_DENOMINATOR", result["reason_codes"])

    def test_document_inventory_includes_all_pages_before_calculating_counts(self):
        first_page = [{"Key": "docs/guide.pdf", "Size": 128}]
        second_page = [{"Key": "docs/guide.pdf.metadata.json", "Size": 24}]
        report, session = fixture_scan(objects=first_page, second_object_page=second_page)
        unit, = measurement(report, "VIS-02-M02")["units"]
        self.assertTrue(unit["facts"]["listing_complete"])
        self.assertEqual(unit["facts"]["objects_discovered_count"], 2)
        self.assertEqual(unit["facts"]["eligible_document_count"], 1)
        self.assertEqual(unit["facts"]["matched_document_count"], 1)
        self.assertEqual(sum(op == "list_objects_v2" for _, op, _ in session.calls), 2)

    def test_processing_configuration_keeps_managed_and_unknown_sources_distinct(self):
        managed, _ = fixture_scan("MANAGED")
        managed_unit, = measurement(managed, "VIS-04-M01")["units"]
        self.assertEqual(managed_unit["status"], "MEASURED")
        self.assertEqual({row["origin"] for row in managed_unit["facts"]["observations"]}, {"default", "managed"})
        self.assertTrue(all(row["status"] == "MEASURED" for row in managed_unit["facts"]["observations"]))

        custom, _ = fixture_scan("S3_VECTORS")
        custom_unit, = measurement(custom, "VIS-04-M01")["units"]
        self.assertEqual(custom_unit["status"], "MEASURED")
        self.assertEqual({row["origin"] for row in custom_unit["facts"]["observations"]}, {"default", "explicit"})
        self.assertTrue(all(row["status"] == "MEASURED" for row in custom_unit["facts"]["observations"]))

    def test_processing_configuration_permission_error_is_not_a_quality_failure(self):
        report, session = fixture_scan(source_configuration_denied=True)
        unit, = measurement(report, "VIS-04-M01")["units"]
        self.assertEqual(unit["status"], "NOT_MEASURED")
        self.assertIn("ACCESS_DENIED", unit["reason_codes"])
        self.assertEqual(len([call for call in session.calls if call[1] == "get_data_source"]), 1)

    def test_shared_kb_keeps_processing_per_source_and_deduplicates_embedding_configuration(self):
        second_source = "SOURCE0002"
        snapshot = vector_scope("MANAGED")
        sources = snapshot["topology"]["items"][0]["data_sources"]["items"]
        sources[0]["s3"]["inclusion_prefixes"] = ["docs/"]
        sources.append({"id": second_source, "name": "Fuente dos", "type": "S3",
                        "s3": {**sources[0]["s3"], "inclusion_prefixes": ["archive/"]}})
        source_ingestion = {
            SOURCE: ("Fuente uno", "docs/", {"parsingConfiguration": {
                "parsingStrategy": "BEDROCK_FOUNDATION_MODEL",
                "bedrockFoundationModelConfiguration": {
                    "modelArn": f"arn:aws:bedrock:{REGION}::foundation-model/parser-one"}},
                "chunkingConfiguration": {"chunkingStrategy": "FIXED_SIZE",
                    "fixedSizeChunkingConfiguration": {"maxTokens": 300, "overlapPercentage": 10}}}),
            second_source: ("Fuente dos", "archive/", {"parsingConfiguration": {
                "parsingStrategy": "BEDROCK_DATA_AUTOMATION"},
                "chunkingConfiguration": {"chunkingStrategy": "HIERARCHICAL",
                    "hierarchicalChunkingConfiguration": {"levelConfigurations": [{"maxTokens": 200}],
                                                           "overlapTokens": 20}}}),
        }
        session = EvidenceSession(source_ingestion=source_ingestion)
        report = run(snapshot, scan_scope(snapshot), ["VIS-04-M01"], CONNECTION, session,
                     main.CLIENT_CONFIG)
        validate(report)

        units = measurement(report, "VIS-04-M01")["units"]
        self.assertEqual(len(units), 2)
        self.assertEqual(len({unit["facts"]["source_ref"] for unit in units}), 2)
        self.assertEqual({unit["facts"]["parsing"]["strategy"] for unit in units},
                         {"BEDROCK_FOUNDATION_MODEL", "BEDROCK_DATA_AUTOMATION"})
        self.assertEqual({unit["facts"]["chunking"]["strategy"] for unit in units},
                         {"FIXED_SIZE", "HIERARCHICAL"})
        embeddings = [unit["facts"]["embeddings"] for unit in units]
        self.assertEqual(len({row["model_arn"] for row in embeddings}), 1)
        self.assertEqual(len({row["configuration_ref"] for row in embeddings}), 1)
        self.assertTrue(all(row["shared_by_kb"] for row in embeddings))
        self.assertEqual(sum(operation == "get_knowledge_base" for _, operation, _ in session.calls), 1)
        self.assertEqual(sum(operation == "get_data_source" for _, operation, _ in session.calls), 2)

    def test_source_metrics_are_not_applicable_when_complete_inventory_has_no_sources(self):
        snapshot = vector_scope("MANAGED")
        item = snapshot["topology"]["items"][0]
        item["data_sources"] = {"status": "complete", "items": [], "evidence_indices": []}
        report = run(snapshot, scan_scope(snapshot), ["VIS-02-M02", "CAL-04"], CONNECTION,
                     EvidenceSession(), main.CLIENT_CONFIG)
        validate(report)
        for measurement_id in ("VIS-02-M02", "CAL-04"):
            units = measurement(report, measurement_id)["units"]
            self.assertTrue(units)
            self.assertTrue(all(unit["status"] == "NOT_APPLICABLE" for unit in units))

    def test_multiformat_scan_keeps_eligibility_and_indexing_separate(self):
        keys = ["docs/manual.PDF", "docs/guide.docx", "docs/table.csv", "docs/archive.zip", "docs/no-extension"]
        objects = [{"Key": key, "Size": 256, "LastModified": datetime.now(timezone.utc)} for key in keys]
        objects += [{"Key": "docs/guide.docx.metadata.json", "Size": 32},
                    {"Key": "docs/orphan.txt.metadata.json", "Size": 32}]
        report, session = fixture_scan(objects=objects, indexed_keys=keys[:2], macie_key="docs/archive.zip")

        sidecars, = measurement(report, "VIS-02-M02")["units"]
        self.assertEqual(sidecars["facts"]["objects_discovered_count"], 7)
        self.assertEqual(sidecars["facts"]["eligible_document_count"], 3)
        self.assertEqual(sidecars["facts"]["unknown_eligibility_count"], 1)
        self.assertEqual(sidecars["facts"]["unsupported_format_count"], 1)
        self.assertEqual(sidecars["facts"]["auxiliary_object_count"], 2)
        self.assertFalse(sidecars["facts"]["eligibility_complete"])
        self.assertEqual(sidecars["facts"]["matched_document_count"], 1)
        self.assertIsNone(sidecars["facts"]["unmatched_document_count"])
        self.assertIsNone(indicator(sidecars, "sidecar_coverage_pct")["value"])

        freshness, = measurement(report, "CAL-02")["units"]
        indexing, = measurement(report, "CAL-04")["units"]
        self.assertEqual(freshness["facts"]["eligible_document_count"], 3)
        self.assertEqual(indexing["facts"]["eligible_document_count"], 3)
        self.assertEqual(indexing["facts"]["indexed_count"], 2)
        self.assertFalse(indexing["facts"]["eligibility_complete"])

        macie = next(unit["facts"]["macie"] for unit in measurement(report, "CUM-01")["units"]
                     if unit["facts"]["macie"])
        self.assertEqual(macie["unique_documents"], 1)
        self.assertTrue(macie["findings"][0]["document_ref"].startswith("doc-"))
        self.assertEqual(macie["coverage"]["scope"], "bucket")
        self.assertIsNone(macie["coverage"]["denominator"])
        self.assertFalse({"get_object", "put_object", "delete_object", "start_ingestion_job", "retrieve",
                          "invoke_model", "get_log_events"} & {op for _, op, _ in session.calls})

    def test_full_contract_and_storage_modes(self):
        for kind in ("MANAGED", "S3_VECTORS", "OPENSEARCH_SERVERLESS"):
            with self.subTest(kind=kind):
                report, session = fixture_scan(kind)
                self.assertEqual(Counter(m["pillar"] for m in report["measurements"]),
                                 {"responsibility": 1, "visibility": 4, "quality": 4, "security": 6, "compliance": 3})
                self.assertEqual(report["catalog_version"], "2026-12-04")
                self.assertEqual(report["enrichments"], [])
                self.assertNotIn("SEG-01-M02", measurement(report, "SEG-01-06")["original_ids"])
                self.assertFalse(any(u["facts"].get("object_sample") for u in measurement(report, "SEG-01-06")["units"]))
                self.assertFalse(any(u["facts"].get("sample") for u in measurement(report, "VIS-02-M01")["units"]))
                quality, = measurement(report, "CAL-02")["units"]
                self.assertEqual(indicator(quality, "modified_after_finish_pct")["value"], 50)
                indexed, = measurement(report, "CAL-04")["units"]
                self.assertEqual(indexed["facts"]["status_counts"], {"INDEXED": 1, "UNKNOWN": 1})
                macie = next(u["facts"]["macie"] for u in measurement(report, "CUM-01")["units"] if u["facts"]["macie"])
                self.assertEqual(macie["finding_count"], 1)
                self.assertNotIn("pages", macie["findings"][0])
                self.assertEqual(macie["occurrences_by_data_type"], {"EMAIL_ADDRESS": 2})
                backups = next(u["facts"]["backup_retention"] for u in measurement(report, "CUM-06")["units"]
                               if u["facts"].get("backup_retention"))
                self.assertEqual(backups[0]["delete_after_days"], 45)
                self.assertEqual(backups[0]["plan_rule_lifecycle"], {"DeleteAfterDays": 45})
                self.assertEqual([op for _, op, _ in session.calls].count("list_objects_v2"), 1)
                self.assertEqual([op for _, op, _ in session.calls].count("list_ingestion_jobs"), 1)
                self.assertFalse({op for _, op, _ in session.calls} & {
                    "head_object", "get_object_tagging", "get_account_authorization_details", "get_agent_version",
                    "get_object", "retrieve", "start_ingestion_job", "get_log_events", "query_vectors", "get_vectors",
                })
                self.assertNotIn("securityhub", {svc for svc, _, _ in session.calls})
                vector, = measurement(report, "CAL-08")["units"]
                self.assertEqual(vector["facts"]["presence"],
                                 {"MANAGED": "not_exposed", "S3_VECTORS": "nonempty", "OPENSEARCH_SERVERLESS": "unknown"}[kind])
                if kind == "OPENSEARCH_SERVERLESS":
                    self.assertEqual(vector["facts"]["compatibility"], "match")
                    self.assertEqual(vector["facts"]["count"]["value"], 20)
                    self.assertEqual(vector["facts"]["count"]["granularity"], "index")
                if kind == "S3_VECTORS":
                    self.assertEqual([args for _, op, args in session.calls if op == "list_vectors"],
                                     [{"indexArn": VECTOR_INDEX, "maxResults": 1, "returnData": False, "returnMetadata": False}])
                html = render(report)
                self.assertEqual(render(report), html)
                self.assertNotIn("DO_NOT_EXPORT", json.dumps(report))
                self.assertNotIn("PRIVATE_FILENAME", html)

    def test_partial_listing_suppresses_coverage_and_keeps_observed_counts(self):
        report, _ = fixture_scan(partial=True)
        unit, = measurement(report, "VIS-02-M02")["units"]
        self.assertEqual(unit["facts"]["matched_document_count"], 1)
        self.assertEqual(unit["status"], "PARTIALLY_MEASURED")
        self.assertIsNone(indicator(unit, "sidecar_coverage_pct")["value"])
        self.assertIsNone(unit["facts"]["orphan_sidecar_count"])
        self.assertIn("PAGINATION_INCOMPLETE", unit["reason_codes"])

    def test_indexing_bounded_fallback_is_a_lower_bound(self):
        report, session = fixture_scan(bedrock_listing_denied=True)
        unit, = measurement(report, "CAL-04")["units"]
        self.assertEqual(unit["status"], "PARTIALLY_MEASURED")
        self.assertEqual(unit["facts"]["identifier_fallback_sample_size"], 2)
        self.assertIsNone(indicator(unit, "verified_pct")["value"])
        self.assertEqual(indicator(unit, "indexed_minimum_pct_of_eligible")["value"], 50)
        self.assertIn("get_knowledge_base_documents", [operation for _, operation, _ in session.calls])
        self.assertNotIn("PRIVATE_FILENAME", json.dumps(report))

    def test_empty_inventory_has_explicit_zero_denominator(self):
        report, _ = fixture_scan(empty=True)
        unit, = measurement(report, "VIS-02-M02")["units"]
        result = indicator(unit, "sidecar_coverage_pct")
        self.assertEqual((result["value"], result["denominator"], result["reason_codes"]), (None, 0, ["ZERO_DENOMINATOR"]))
        self.assertEqual(unit["status"], "MEASURED")

    def test_optional_apis_are_not_called_without_opt_in(self):
        report, session = fixture_scan(opt_in=False)
        self.assertTrue({"iam", "guardduty"}.issubset({svc for svc, _, _ in session.calls}))
        self.assertFalse({"macie2", "logs", "cloudwatch", "securityhub", "backup"} & {svc for svc, _, _ in session.calls})
        self.assertFalse({"head_object", "get_account_authorization_details"} & {op for _, op, _ in session.calls})
        self.assertEqual(report["enrichments"], [])

    def test_cli_writes_escaped_matching_files(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            snapshot, output = base / "snapshot.json", base / "scan"
            snapshot.write_text(json.dumps(vector_scope("MANAGED")), encoding="utf-8")
            stdout = StringIO()
            with patch.object(main, "connect_session", return_value=(CONNECTION, EvidenceSession(private_name=True))), \
                 redirect_stdout(stdout), redirect_stderr(StringIO()):
                code = main.main(["scan", str(snapshot), "--output-dir", str(output)])
            self.assertEqual(code, 0)
            payload = json.loads((output / "scan.json").read_text())
            html = (output / "scan-report.html").read_text()
            self.assertEqual(payload, json.loads(stdout.getvalue()))
            self.assertIn(payload["scan_id"], html)
            self.assertIn("&lt;/script&gt;&lt;img", html)

            class Tags(HTMLParser):
                def handle_starttag(self, tag, attrs):
                    self.assert_safe(tag, attrs)

            parser = Tags()
            parser.assert_safe = lambda tag, attrs: self.assertNotIn(tag, {"script", "img", "iframe"})
            parser.feed(html)

    def test_unresolved_filters_do_not_trigger_pdf_sampling(self):
        report, session = fixture_scan(filtered=True)
        unit, = measurement(report, "VIS-02-M02")["units"]
        self.assertIn("FILTER_UNRESOLVED", unit["reason_codes"])
        self.assertIsNone(indicator(unit, "sidecar_coverage_pct")["value"])
        self.assertFalse(any(op == "head_object" for _, op, _ in session.calls))

    def test_shared_knowledge_base_keeps_cases_and_avoids_duplicate_units(self):
        snapshot, session = vector_scope("MANAGED"), EvidenceSession()
        review_source = {**snapshot, "stage": "E4", "runtimes": {"status": "complete", "items": [
            *snapshot["runtimes"]["items"],
            {"id": "second-runtime", "name": "Segundo Runtime", "endpoints": [{"name": "DEFAULT", "live_version": "2"}]},
        ]}}
        review = Review(review_source)
        for ref, agent in review.agents.items():
            if agent["agent_id"] == "second-runtime":
                review.apply({"action": "manual", "agent_scope_id": ref, "knowledge_base_id": KB1,
                              "reason": "Fixture"}, "QA")
        revisions = review.result()
        for selection in snapshot["topology"]["selected"]:
            selection["confirmed_link_ids"] = [link["id"] for link in revisions["review"]["links"]]
        snapshot.update(runtimes=review_source["runtimes"], review=revisions["review"])
        report = run(snapshot, scan_scope(snapshot), ["CAL-04"], CONNECTION, session, main.CLIENT_CONFIG)
        validate(report)
        self.assertEqual(len(report["scope"]["selected_cases"]), 2)
        self.assertEqual(len(measurement(report, "CAL-04")["units"]), 1)
        self.assertEqual(sum(op == "list_objects_v2" for _, op, _ in session.calls), 1)

    def test_scan_artifacts_exclude_secrets_and_raw_errors(self):
        report, _ = fixture_scan()
        for event in report["evidence"]:
            self.assertNotIn("DO_NOT_EXPORT", json.dumps(event))
        from backend.assessment.e6_model import safe
        self.assertEqual(safe({"AWS_SESSION_TOKEN": "temporary-secret", "description": "password=p&x"}), {
            "AWS_SESSION_TOKEN": "[omitido]", "description": "[omitido]",
        })

    def test_scope_mismatch_stops_before_any_read(self):
        snapshot, session = vector_scope("MANAGED"), EvidenceSession()
        report = run(snapshot, scan_scope(snapshot), list(CATALOG),
                     {**CONNECTION, "region": "us-west-2"}, session, main.CLIENT_CONFIG)
        self.assertEqual(report["scan_status"], "failed")
        self.assertEqual(len(report["measurements"]), 18)
        self.assertFalse(session.calls)

    def test_pillar_and_legacy_measurement_alias_selection(self):
        self.assertEqual(select(["CAL-04-M02"], ["Calidad"]), ["CAL-04"])
        self.assertEqual(len(select([], ["Cumplimiento y privacidad"])), 3)

    def test_non_commercial_partition_stops_before_any_read(self):
        for partition in ("aws-cn", "aws-us-gov"):
            with self.subTest(partition=partition):
                snapshot, session = vector_scope("MANAGED"), EvidenceSession()
                snapshot["identity"]["arn"] = f"arn:{partition}:iam::{ACCOUNT}:user/test"
                conn = {**CONNECTION, "identity": {**CONNECTION["identity"], "arn": f"arn:{partition}:iam::{ACCOUNT}:user/test"}}
                report = run(snapshot, scan_scope(snapshot), list(CATALOG), conn, session, main.CLIENT_CONFIG)
                self.assertEqual(report["scan_status"], "failed")
                self.assertIn("ASSESSMENT_SCOPE_MISMATCH", measurement(report, "SEG-01-06")["reason_codes"])
                self.assertFalse(session.calls)

    def test_s3_vectors_uses_vector_bucket_arn_and_blocks_foreign_scope(self):
        report, session = fixture_scan("S3_VECTORS")
        policy_calls = [args for _, op, args in session.calls if op == "get_vector_bucket_policy"]
        self.assertTrue(policy_calls)
        self.assertTrue(all("vectorBucketArn" in args and "vectorBucketName" not in args for args in policy_calls))
        self.assertEqual({args["vectorBucketArn"] for args in policy_calls}, {VECTOR_BUCKET})

        from backend.diagnostics.diagnostic_aws import DiagnosticSession
        snapshot = vector_scope("S3_VECTORS")
        foreign_bucket = f"arn:aws:s3vectors:{REGION}:999999999999:bucket/foreign-vector"
        diag = DiagnosticSession(EvidenceSession("S3_VECTORS"), ACCOUNT)
        with self.assertRaises(ClientError):
            diag.client("s3vectors", region_name=REGION).get_vector_bucket_policy(vectorBucketArn=foreign_bucket)

    def test_t08_access_denied_does_not_reduce_denominator_and_seg04_separates_suggested_role(self):
        report, _ = fixture_scan(object_listing_denied=True)
        vis02 = measurement(report, "VIS-02-M02")
        self.assertEqual(vis02["status"], "NOT_MEASURED")
        self.assertNotEqual(vis02["status"], "NOT_APPLICABLE")
        self.assertIn("ACCESS_DENIED", vis02["reason_codes"])

        snapshot = vector_scope("MANAGED")
        runtime_arn = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/runtime"
        suggested_role = f"arn:aws:iam::{ACCOUNT}:role/suggested-runtime"
        review_source = {
            **snapshot, "stage": "E3",
            "runtimes": {"status": "complete", "items": [{
                "id": "runtime", "name": "Runtime", "arn": runtime_arn,
                "endpoints": [{"name": "DEFAULT", "live_version": "2"}],
            }]},
            "relations": {
                "status": "complete",
                "C01": {"status": "complete", "observations": [], "items": []},
                "C02": {"status": "complete", "observations": [], "items": []},
                "C03": {"status": "complete", "observations": [], "items": []},
                "C04": {"status": "complete", "observations": [], "items": [{
                    "agent_id": "runtime", "agent_name": "Runtime", "agent_type": "Runtime",
                    "endpoint": "DEFAULT", "version": "2",
                    "knowledge_base": {"id": KB1, "name": "Documentos"},
                    "discovery_status": "SUGGESTED",
                    "suggested_role_arns": [suggested_role],
                    "segments": [{"kind": "iam_source_role", "source_arn": runtime_arn,
                                  "target_arn": suggested_role, "discovery_status": "SUGGESTED",
                                  "evidence_indices": [0]}],
                    "evidence_indices": [0],
                }]},
                "C05": {"status": "complete", "observations": [], "items": []},
            },
        }
        review = Review(review_source)
        link_id = next(iter(review.links))
        review.apply({"action": "confirm", "link_id": link_id, "reason": "QA"}, "QA")
        e4 = review.result()
        snapshot["runtimes"] = review_source["runtimes"]
        snapshot["relations"] = review_source["relations"]
        snapshot["review"] = e4["review"]
        snapshot["topology"]["selected"] = [{"knowledge_base_id": KB1, "confirmed_link_ids": [link_id],
                                             "selection": "confirmed_links"}]

        class RoleSession(EvidenceSession):
            def answer(self, service, operation, params):
                if operation == "get_role" and params.get("RoleName") == "suggested-runtime":
                    self.calls.append((service, operation, params))
                    return {"Role": {"Arn": suggested_role, "AssumeRolePolicyDocument": {"Statement": [
                        {"Effect": "Allow", "Action": "sts:AssumeRole", "Principal": {"Service": "bedrock-agentcore.amazonaws.com"}}
                    ]}}}
                return super().answer(service, operation, params)

        report = run(snapshot, scan_scope(snapshot), ["SEG-04"], CONNECTION, RoleSession(), main.CLIENT_CONFIG)
        validate(report)
        seg04 = measurement(report, "SEG-04")
        self.assertEqual(seg04["status"], "PARTIALLY_MEASURED")
        self.assertIn("ASSOCIATION_UNRESOLVED", seg04["reason_codes"])
        role_edges = [rel for rel in report["relationships"] if rel["relation_type"] == "uses_role"]
        self.assertEqual({rel["certainty"] for rel in role_edges}, {"configured", "suggested"})
        self.assertTrue(any(rel["certainty"] == "suggested" and rel["provenance"] == "iam_policy" for rel in role_edges))

    def test_t09_encryption_management_modes_and_unknown_kms_state(self):
        class CryptoSession(EvidenceSession):
            def __init__(self, mode):
                super().__init__("OPENSEARCH_SERVERLESS" if mode == "aoss_policy" else "MANAGED")
                self.crypto_mode = mode

            def answer(self, service, operation, params):
                if operation == "get_bucket_encryption":
                    self.calls.append((service, operation, params))
                    if self.crypto_mode == "service_owned":
                        return {"ServerSideEncryptionConfiguration": {"Rules": [
                            {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]}}
                    return {"ServerSideEncryptionConfiguration": {"Rules": [
                        {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": KMS}}]}}
                if operation == "describe_key":
                    self.calls.append((service, operation, params))
                    if self.crypto_mode == "kms_denied":
                        raise ClientError({"Error": {"Code": "AccessDeniedException"}}, operation)
                    manager = "AWS" if self.crypto_mode == "aws_managed" else "CUSTOMER"
                    return {"KeyMetadata": {"Arn": KMS, "KeyState": "Enabled", "Enabled": True,
                                            "KeyManager": manager, "KeySpec": "SYMMETRIC_DEFAULT",
                                            "KeyUsage": "ENCRYPT_DECRYPT", "Origin": "AWS_KMS"}}
                if operation == "batch_get_collection" and self.crypto_mode == "aoss_policy":
                    self.calls.append((service, operation, params))
                    return {"collectionDetails": [{"arn": COLLECTION, "name": "fixture-collection",
                                                   "status": "ACTIVE", "description": "desc"}]}
                if operation == "list_security_policies" and self.crypto_mode == "aoss_policy" and params.get("type") == "encryption":
                    self.calls.append((service, operation, params))
                    return {"securityPolicySummaries": [{"name": "enc-pol", "type": "encryption"}]}
                if operation == "get_security_policy" and self.crypto_mode == "aoss_policy":
                    self.calls.append((service, operation, params))
                    return {"securityPolicyDetail": {"name": "enc-pol", "type": "encryption", "policy": json.dumps({
                        "Rules": [{"ResourceType": "collection", "Resource": ["collection/fixture-collection"]}],
                        "AWSOwnedKey": True,
                    })}}
                return super().answer(service, operation, params)

        for mode, expected_mgmt in (("service_owned", "service_owned"), ("aws_managed", "aws_managed"),
                                    ("customer_managed", "customer_managed"), ("kms_denied", "unknown")):
            with self.subTest(mode=mode):
                snapshot = vector_scope("MANAGED")
                report = run(snapshot, scan_scope(snapshot), ["SEG-01-06"], CONNECTION,
                             CryptoSession(mode), main.CLIENT_CONFIG, opt_in=True)
                units = measurement(report, "SEG-01-06")["units"]
                storage_unit = next(u for u in units if u["facts"].get("encryption_scope") == "storage")
                self.assertEqual(storage_unit["facts"]["key_management"], expected_mgmt)
                self.assertIsNone(storage_unit["facts"]["object_sample"])
                self.assertIn("no acredita el cifrado histórico", storage_unit["limitations"][0])

        aoss_snapshot = vector_scope("OPENSEARCH_SERVERLESS")
        aoss_report = run(aoss_snapshot, scan_scope(aoss_snapshot), ["SEG-01-06"], CONNECTION,
                          CryptoSession("aoss_policy"), main.CLIENT_CONFIG, opt_in=True)
        aoss_unit = next(u for u in measurement(aoss_report, "SEG-01-06")["units"]
                         if u["facts"].get("encryption_scope") == "storage")
        self.assertEqual(aoss_unit["facts"]["key_management"], "service_owned")
        self.assertEqual(aoss_unit["facts"]["algorithm"], "AWS_OWNED")

    def test_t10_list_vectors_empty_and_truncated_states(self):
        class VectorPresenceSession(EvidenceSession):
            def __init__(self, payload):
                super().__init__("S3_VECTORS")
                self.payload = payload

            def answer(self, service, operation, params):
                if operation == "list_vectors":
                    self.calls.append((service, operation, params))
                    return self.payload
                return super().answer(service, operation, params)

        for payload, expected_presence in (({"vectors": []}, "empty"),
                                           ({"vectors": [], "nextToken": "DO_NOT_EXPORT"}, "unknown")):
            with self.subTest(expected_presence=expected_presence):
                snapshot = vector_scope("S3_VECTORS")
                report = run(snapshot, scan_scope(snapshot), ["CAL-08"], CONNECTION,
                             VectorPresenceSession(payload), main.CLIENT_CONFIG, opt_in=True)
                unit, = measurement(report, "CAL-08")["units"]
                self.assertEqual(unit["facts"]["presence"], expected_presence)
                self.assertNotIn("DO_NOT_EXPORT", json.dumps(report))

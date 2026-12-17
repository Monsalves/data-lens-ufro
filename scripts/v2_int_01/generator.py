"""Synthetic API inputs for the V2-INT-01 controlled scenario.

This module is deliberately isolated under scripts. It does not create AWS
resources or use credentials. The generated E5 and E6 reports are synthetic
and must not be described as observations from an AWS account.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from contextlib import ExitStack
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import NAMESPACE_URL, UUID, uuid5

from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backend.main as main
from backend.assessment.e6 import run as run_e6
from backend.assessment.e6_catalog import CATALOG
from backend.assessment.e6_html import validate as validate_e6
from backend.assessment.engine import scan_scope
from backend.discovery.review import Review
from backend.discovery.topology import resolve_topology, select_bases
from scripts.v2_int_01.evidence_security import answer_security, managed_key_arn, source_key_arn
import backend.assessment.aws_reader as aws_reader
import backend.assessment.e6_model as e6_model
import backend.discovery.inventory as inventory
import backend.discovery.topology as topology_module
import backend.assessment.aws_projection as aws_projection


ACCOUNT = "867530914276"
REGION = "us-east-1"
KB_A = "KBA7N4Q2X9"
KB_B = "KBB3M8R6T1"
SOURCE_A = "DSA7N4Q2X9"
SOURCE_B = "DSB3M8R6T1"
BUCKET_A = "dl-v2int01-source-a-867530914276"
BUCKET_B = "dl-v2int01-source-b-867530914276"
VECTOR_BUCKET = "dl-v2int01-vectors-867530914276"
INDEX_ARN = f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/{VECTOR_BUCKET}/index/v2int01-docs"
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz else NOW.replace(tzinfo=None)


def _frozen_runtime():
    fixed_uuid = UUID("8d2d1d80-1c4c-4a3a-ae71-2ff4ea0b8c43")
    return [
        patch.object(aws_reader, "datetime", _FrozenDateTime),
        patch.object(inventory, "datetime", _FrozenDateTime),
        patch.object(topology_module, "datetime", _FrozenDateTime),
        patch.object(aws_reader, "uuid4", lambda: fixed_uuid),
        patch.object(e6_model, "uuid4", lambda: fixed_uuid),
        patch.object(aws_projection, "token_bytes", lambda _size: b"v2-int-01-fixed-projection-key-0000"),
    ]


def _error(operation: str, code: str = "AccessDeniedException") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "Synthetic scenario response"}}, operation)


class SyntheticAwsSession:
    """Strict AWS session double for topology and E6 metadata reads."""

    region_name = REGION

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []

    def client(self, service: str, **kwargs):
        session = self

        class Client:
            def __getattr__(self, operation):
                return lambda **params: session.answer(service, operation, params)

        return Client()

    def answer(self, service: str, operation: str, params: dict):
        self.calls.append((service, operation, dict(params)))
        now = NOW
        kb_arn_b = f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/{KB_B}"
        bucket_arn_b = f"arn:aws:s3:::{BUCKET_B}"
        security_answer = answer_security(service, operation, params, account=ACCOUNT, region=REGION,
                                          kb_arn_b=kb_arn_b, bucket_arn_b=bucket_arn_b)
        if security_answer is not None:
            return security_answer

        if service == "bedrock-agent" and operation == "get_knowledge_base":
            kb_id = params["knowledgeBaseId"]
            if kb_id not in {KB_A, KB_B}:
                raise _error(operation, "ResourceNotFoundException")
            managed = kb_id == KB_B
            config = {"type": "MANAGED"} if managed else {
                "type": "VECTOR",
                "vectorKnowledgeBaseConfiguration": {
                    "embeddingModelArn": f"arn:aws:bedrock:{REGION}::foundation-model/amazon.titan-embed-text-v2:0",
                    "embeddingModelConfiguration": {"bedrockEmbeddingModelConfiguration": {
                        "dimensions": 1024, "embeddingDataType": "FLOAT32"}},
                },
            }
            data = {
                "knowledgeBaseId": kb_id,
                "knowledgeBaseArn": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/{kb_id}",
                "name": f"Data-Lens synthetic collection {kb_id[-4:]}",
                "roleArn": f"arn:aws:iam::{ACCOUNT}:role/dl-v2int01-{kb_id[-4:].lower()}",
                "status": "ACTIVE", "knowledgeBaseConfiguration": config,
                "createdAt": now - timedelta(days=90), "updatedAt": now - timedelta(days=60),
            }
            if managed:
                data["description"] = "Knowledge base for the controlled assessment."
            if not managed:
                data["storageConfiguration"] = {"type": "S3_VECTORS", "s3VectorsConfiguration": {
                    "vectorBucketArn": f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/{VECTOR_BUCKET}",
                    "indexName": "v2int01-docs",
                }}
            if managed:
                data["knowledgeBaseConfiguration"]["managedKnowledgeBaseConfiguration"] = {
                    "embeddingModelType": "MANAGED",
                    "serverSideEncryptionConfiguration": {"kmsKeyArn": managed_key_arn(ACCOUNT, REGION)}}
            return {"knowledgeBase": data}

        if service == "bedrock-agent" and operation == "list_data_sources":
            kb_id = params["knowledgeBaseId"]
            source_id = SOURCE_A if kb_id == KB_A else SOURCE_B
            return {"dataSourceSummaries": [{"knowledgeBaseId": kb_id, "dataSourceId": source_id,
                    "name": "Controlled source", "status": "AVAILABLE",
                    "updatedAt": now - timedelta(days=60)}]}

        if service == "bedrock-agent" and operation == "get_data_source":
            kb_id = params["knowledgeBaseId"]
            source_id = SOURCE_A if kb_id == KB_A else SOURCE_B
            bucket = BUCKET_A if kb_id == KB_A else BUCKET_B
            if params["dataSourceId"] != source_id:
                raise _error(operation, "ResourceNotFoundException")
            config = ({"type": "S3", "s3Configuration": {"bucketArn": f"arn:aws:s3:::{bucket}",
                       "inclusionPrefixes": ["corpus/"]}} if kb_id == KB_A else
                      {"type": "MANAGED_KNOWLEDGE_BASE_CONNECTOR", "managedKnowledgeBaseConnectorConfiguration": {
                       "connectorParameters": {"type": "S3", "connectionConfiguration": {
                           "bucketName": bucket, "bucketOwnerAccountId": ACCOUNT},
                           "filterConfiguration": {"inclusionPrefixes": ["corpus/"]}}}})
            return {"dataSource": {"knowledgeBaseId": kb_id, "dataSourceId": source_id,
                    "name": "Controlled source", "status": "AVAILABLE",
                    "dataSourceConfiguration": config, "vectorIngestionConfiguration": {},
                    **({"serverSideEncryptionConfiguration": {"kmsKeyArn": managed_key_arn(ACCOUNT, REGION)}}
                       if kb_id == KB_B else {}), "dataDeletionPolicy": "DELETE",
                    "createdAt": now - timedelta(days=90), "updatedAt": now - timedelta(days=60)}}

        if service == "s3vectors" and operation == "get_index":
            if params.get("indexArn") != INDEX_ARN:
                raise _error(operation, "ResourceNotFoundException")
            return {"index": {"indexArn": INDEX_ARN, "indexName": "v2int01-docs",
                    "vectorBucketName": VECTOR_BUCKET, "dimension": 1024,
                    "dataType": "float32", "distanceMetric": "cosine",
                    "creationTime": now - timedelta(days=95),
                    "encryptionConfiguration": {"sseType": "AES256"}}}

        if operation == "list_tags_for_resource":
            arn = params.get("resourceArn", "")
            tags = ({"owner": "team-b", "environment": "validation", "classification": "internal"}
                    if KB_B in arn else {})
            return {"tags": tags}

        if service == "s3" and operation == "get_bucket_tagging":
            if params.get("Bucket") == BUCKET_A:
                raise _error(operation, "NoSuchTagSet")
            return {"TagSet": [{"Key": "owner", "Value": "team-b"},
                    {"Key": "environment", "Value": "validation"},
                    {"Key": "classification", "Value": "internal"}]}

        if service == "s3" and operation == "list_objects_v2":
            bucket = params["Bucket"]
            if bucket not in {BUCKET_A, BUCKET_B}:
                raise _error(operation, "NoSuchBucket")
            managed = bucket == BUCKET_B
            count = 80 if managed else 100
            modified_count = 0 if managed else 30
            sidecar_count = count if managed else 20
            contents = []
            for index in range(count):
                modified = index < modified_count
                contents.append({"Key": f"corpus/doc-{index + 1:03}.pdf",
                                 "LastModified": now - timedelta(
                                     days=10 if modified else 90 if managed else 45), "Size": 1024})
            contents.extend({"Key": f"corpus/doc-{index + 1:03}.pdf.metadata.json", "Size": 100,
                             "LastModified": now - timedelta(days=90 if managed else 10)}
                            for index in range(sidecar_count))
            return {"Contents": contents, "IsTruncated": False, "KeyCount": len(contents)}

        if service == "bedrock-agent" and operation == "list_knowledge_base_documents":
            kb_id = params["knowledgeBaseId"]
            source_id = SOURCE_A if kb_id == KB_A else SOURCE_B
            bucket = BUCKET_A if kb_id == KB_A else BUCKET_B
            count = 80 if kb_id == KB_B else 100
            documents = []
            for index in range(count):
                if kb_id == KB_B:
                    status = "INDEXED"
                    observed_at = now - timedelta(days=60)
                elif index >= 20:
                    status = "INDEXED"
                    observed_at = now - timedelta(days=20)
                else:
                    status = "FAILED"
                    failure_day = 9 if index < 10 else 8 if index < 17 else 7
                    observed_at = now - timedelta(days=failure_day)
                documents.append({"knowledgeBaseId": kb_id, "dataSourceId": source_id,
                    "identifier": {"dataSourceType": "S3", "s3": {
                        "uri": f"s3://{bucket}/corpus/doc-{index + 1:03}.pdf"}},
                    "status": status, "updatedAt": observed_at})
            return {"documentDetails": documents}

        if service == "bedrock-agent" and operation == "list_ingestion_jobs":
            if params["knowledgeBaseId"] == KB_B:
                return {"ingestionJobSummaries": [{"knowledgeBaseId": KB_B, "dataSourceId": SOURCE_B,
                        "ingestionJobId": "JOBV2B0001", "status": "COMPLETE",
                        "startedAt": now - timedelta(days=60, hours=1),
                        "updatedAt": now - timedelta(days=60)}]}
            return {"ingestionJobSummaries": [
                {"knowledgeBaseId": KB_A, "dataSourceId": SOURCE_A,
                 "ingestionJobId": "JOBV2A0001", "status": "COMPLETE",
                 "startedAt": now - timedelta(days=20, hours=1),
                 "updatedAt": now - timedelta(days=20)},
                *[{"knowledgeBaseId": KB_A, "dataSourceId": SOURCE_A,
                   "ingestionJobId": f"JOBV2A000{index + 2}", "status": "FAILED",
                   "startedAt": now - timedelta(days=(9 - index), hours=1),
                   "updatedAt": now - timedelta(days=(9 - index))} for index in range(3)],
            ]}

        if service == "bedrock-agent" and operation == "get_ingestion_job":
            if params["knowledgeBaseId"] == KB_B:
                if params["ingestionJobId"] != "JOBV2B0001":
                    raise _error(operation, "ResourceNotFoundException")
                return {"ingestionJob": {"knowledgeBaseId": KB_B, "dataSourceId": SOURCE_B,
                        "ingestionJobId": "JOBV2B0001", "status": "COMPLETE",
                        "startedAt": now - timedelta(days=60, hours=1), "updatedAt": now - timedelta(days=60),
                        "statistics": {"numberOfDocumentsScanned": 80, "numberOfDocumentsFailed": 0}}}
            job_id = params["ingestionJobId"]
            failed = job_id != "JOBV2A0001"
            failed_job_days = {"JOBV2A0002": 9, "JOBV2A0003": 8, "JOBV2A0004": 7}
            day = 20 if not failed else failed_job_days[job_id]
            return {"ingestionJob": {"knowledgeBaseId": KB_A, "dataSourceId": SOURCE_A,
                    "ingestionJobId": job_id, "status": "FAILED" if failed else "COMPLETE",
                    "startedAt": now - timedelta(days=day, hours=1),
                    "updatedAt": now - timedelta(days=day),
                    **({"statistics": {"numberOfDocumentsScanned": 80, "numberOfDocumentsFailed": 0}}
                       if not failed else {"statistics": {
                           "numberOfDocumentsScanned": {"JOBV2A0002": 10, "JOBV2A0003": 7, "JOBV2A0004": 3}[job_id],
                           "numberOfDocumentsFailed": {"JOBV2A0002": 10, "JOBV2A0003": 7, "JOBV2A0004": 3}[job_id]}})}}

        if service == "s3" and operation == "get_bucket_location":
            if params["Bucket"] == BUCKET_B:
                return {"LocationConstraint": "us-east-1"}
            if params["Bucket"] == f"{BUCKET_B}-replica":
                return {"LocationConstraint": "us-west-2"}
            return {"LocationConstraint": None}

        if service == "s3" and operation == "get_bucket_replication":
            if params["Bucket"] == BUCKET_A:
                raise _error(operation, "ReplicationConfigurationNotFoundError")
            return {"ReplicationConfiguration": {"Role": f"arn:aws:iam::{ACCOUNT}:role/dl-v2int01-replication",
                    "Rules": [{"ID": "replica-corpus", "Status": "Enabled", "Filter": {"Prefix": "corpus/"},
                        "Priority": 1, "DeleteMarkerReplication": {"Status": "Enabled"},
                        "SourceSelectionCriteria": {"SseKmsEncryptedObjects": {"Status": "Enabled"}},
                        "Destination": {"Bucket": f"arn:aws:s3:::{BUCKET_B}-replica", "Account": ACCOUNT,
                                        "StorageClass": "STANDARD", "EncryptionConfiguration": {
                                            "ReplicaKmsKeyID": source_key_arn(ACCOUNT, "us-west-2")}}}]}}

        if service == "s3" and operation == "get_bucket_versioning":
            return {"Status": "Enabled"} if params["Bucket"] in {BUCKET_B, f"{BUCKET_B}-replica"} else {}

        if service == "s3" and operation == "get_bucket_lifecycle_configuration":
            if params["Bucket"] == BUCKET_A:
                raise _error(operation, "NoSuchLifecycleConfiguration")
            return {"Rules": [{"ID": "expire-corpus", "Status": "Enabled", "Filter": {"Prefix": "corpus/"},
                    "Expiration": {"Days": 365}, "NoncurrentVersionExpiration": {"NoncurrentDays": 90}}]}

        if service == "s3" and operation == "get_object_lock_configuration":
            raise _error(operation, "ObjectLockConfigurationNotFoundError")

        if service == "guardduty" and operation == "list_malware_protection_plans":
            return {"MalwareProtectionPlans": [{"MalwareProtectionPlanId": "plan-v2int01-b"}]}

        if service == "guardduty" and operation == "get_malware_protection_plan":
            return {"Status": "ACTIVE", "ProtectedResource": {"S3Bucket": {
                "BucketName": BUCKET_B, "ObjectPrefixes": ["corpus/"]}}}

        if service == "iam" and operation == "get_role":
            role_arn = params["RoleName"]
            role_id = "AROA" + uuid5(NAMESPACE_URL, f"data-lens/{ACCOUNT}/role/{role_arn}").hex[:12].upper()
            return {"Role": {"RoleName": role_arn, "RoleId": role_id,
                    "Path": "/", "CreateDate": NOW - timedelta(days=90),
                    "Arn": f"arn:aws:iam::{ACCOUNT}:role/{role_arn}",
                    "AssumeRolePolicyDocument": {"Statement": [{"Effect": "Allow", "Action": "sts:AssumeRole",
                        "Principal": {"Service": "bedrock.amazonaws.com"},
                        "Condition": {"StringEquals": {"aws:SourceAccount": ACCOUNT}}}]}}}

        if service == "iam" and operation == "list_attached_role_policies":
            return {"AttachedPolicies": []}

        if service == "iam" and operation == "list_role_policies":
            return {"PolicyNames": ["scenario-inline-policy"]}

        if service == "iam" and operation == "get_role_policy":
            role_a = f"dl-v2int01-{KB_A[-4:].lower()}"
            if params["RoleName"] == role_a:
                statements = [
                    {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": f"arn:aws:s3:::{BUCKET_A}",
                     "Condition": {"StringLike": {"s3:prefix": "corpus/*"}}},
                    {"Effect": "Allow", "Action": "s3:Get*", "Resource": f"arn:aws:s3:::{BUCKET_A}/*",
                     "Condition": {"StringEquals": {"s3:ResourceAccount": ACCOUNT}}},
                    {"Effect": "Allow", "Action": ["s3vectors:GetIndex", "s3vectors:ListVectors",
                                                       "s3vectors:PutVectors", "s3vectors:GetVectors",
                                                       "s3vectors:DeleteVectors", "s3vectors:QueryVectors"],
                     "Resource": INDEX_ARN},
                    {"Effect": "Allow", "Action": "bedrock:InvokeModel",
                     "Resource": f"arn:aws:bedrock:{REGION}::foundation-model/amazon.titan-embed-text-v2:0"},
                ]
            else:
                statements = [
                    {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": f"arn:aws:s3:::{BUCKET_B}",
                     "Condition": {"StringLike": {"s3:prefix": "corpus/*"}}},
                    {"Effect": "Allow", "Action": "s3:GetObject", "Resource": f"arn:aws:s3:::{BUCKET_B}/corpus/*"},
                    {"Effect": "Allow", "Action": "kms:Decrypt", "Resource": source_key_arn(ACCOUNT, REGION)},
                ]
            return {"RoleName": params["RoleName"], "PolicyName": params["PolicyName"],
                    "PolicyDocument": {"Version": "2012-10-17", "Statement": statements}}

        if service == "s3vectors" and operation == "get_vector_bucket":
            return {"vectorBucket": {"vectorBucketArn": f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/{VECTOR_BUCKET}",
                    "vectorBucketName": VECTOR_BUCKET,
                    "encryptionConfiguration": {"sseType": "AES256"},
                    "creationTime": NOW - timedelta(days=100)}}

        if (service, operation) in {("s3vectors", "get_vector_bucket_policy"),
                                     ("macie2", "get_macie_session"),
                                     ("bedrock-agent", "get_resource_policy")}:
            raise _error(operation)

        raise AssertionError(f"No synthetic response defined for {service}.{operation}")


def _reviewed_inventory() -> dict:
    source = {
        "stage": "E1", "status": "complete", "scan_id": "V2INT01-SYNTH-E1",
        "region": REGION, "identity": {"account_id": ACCOUNT,
        "arn": f"arn:aws:iam::{ACCOUNT}:user/dl-v2int01-evaluator"},
        "error": None, "evidence": [],
        "agents_classic": {"status": "complete", "items": []},
        "harnesses": {"status": "complete", "items": []},
        "runtimes": {"status": "complete", "items": []},
        "knowledge_bases": {"status": "complete", "items": [
            {"id": KB_A, "name": "Controlled collection A",
             "arn": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/{KB_A}"},
            {"id": KB_B, "name": "Controlled collection B",
             "arn": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/{KB_B}"},
        ]},
    }
    return Review(source).result()


def build_scenario() -> dict:
    """Run synthetic E5 discovery and the real E6 collectors for both KBs.

    Returns the E5 snapshot, E6 scope and report, synthetic session, and
    connection envelope. The E6 report contains no recommendation-evaluation
    material.
    """
    reviewed = _reviewed_inventory()
    _, selected = select_bases(reviewed, [KB_A, KB_B])
    connection = {"status": "connected", "region": REGION,
                  "identity": reviewed["identity"], "evidence": []}
    session = SyntheticAwsSession()
    opt_in_operations = {"s3vectors": {"list_vectors"}, "backup": set(aws_reader.OPT_IN["backup"])}
    with ExitStack() as stack:
        for context in _frozen_runtime():
            stack.enter_context(context)
        stack.enter_context(patch.object(aws_reader, "OPT_IN", opt_in_operations))
        stack.enter_context(patch.object(e6_model, "OPT_IN", opt_in_operations))
        snapshot = resolve_topology(reviewed, selected, session, connection, main.CLIENT_CONFIG)
        if snapshot.get("status") != "complete":
            raise RuntimeError(f"Synthetic E5 topology did not resolve: {snapshot.get('status')}")
        scope = scan_scope(snapshot)
        report = run_e6(snapshot, scope, list(CATALOG), connection, session,
                        main.CLIENT_CONFIG, opt_in=False, days=30)
        report["scan_id"] = "V2-INT-01"
    validate_e6(report)
    return {"snapshot": snapshot, "scope": scope, "report": report,
            "session": session, "connection": connection}

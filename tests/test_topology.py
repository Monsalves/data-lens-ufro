"""E5 topology exercises installed AWS SDK models with synthetic responses."""
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from botocore.stub import Stubber

import backend.main as main
from backend.discovery.review import Review
from test_inventory import offline_session
from backend.discovery.topology import resolve_topology, select_bases

ACCOUNT = "123456789012"
REGION = "us-east-1"
KB1, KB2 = "KB00000001", "KB00000002"
SOURCE = "SRC0000001"
BUCKET = f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/vectors"
INDEX = f"{BUCKET}/index/documents"
COLLECTION_ID = "collection123"
COLLECTION = f"arn:aws:aoss:{REGION}:{ACCOUNT}:collection/{COLLECTION_ID}"
CALLER = f"arn:aws:iam::{ACCOUNT}:user/test"
NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)
DATES = {"createdAt": NOW, "updatedAt": NOW}
CLASSIC = "bedrock-agent"


def e4_report(*, confirmed=True):
    def section(items):
        return {"status": "complete", "items": items}

    source = {
        "stage": "E1", "status": "complete", "scan_id": "fixture-e5", "region": REGION,
        "identity": {"account_id": ACCOUNT, "arn": CALLER}, "error": None,
        "evidence": [{"service": "sts", "operation": "get_caller_identity", "ok": True}],
        "agents_classic": section([]), "harnesses": section([]), "runtimes": section([
            {"id": "runtime", "name": "Runtime", "endpoints": [{"name": "DEFAULT", "live_version": "2"}]},
        ]),
        "knowledge_bases": section([{"id": KB1, "name": "Documentos"}, {"id": KB2, "name": "Independiente"}]),
    }
    review = Review(source)
    if confirmed:
        review.apply({"action": "manual", "agent_scope_id": next(iter(review.agents)),
                      "knowledge_base_id": KB1, "reason": "Fixture"}, "QA")
    return review.result()


class TopologyTests(TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.session = offline_session()
        clients = {name: self.session.client(name) for name in (CLASSIC, "s3vectors", "opensearchserverless", "sts")}
        self.stubs = {name: self.stack.enter_context(Stubber(client)) for name, client in clients.items()}
        self.stack.enter_context(patch.object(self.session, "client", side_effect=lambda service, **_: clients[service]))
        self.connection = {"region": REGION, "status": "connected", "identity": {"account_id": ACCOUNT, "arn": CALLER},
                           "evidence": [{"service": "sts", "operation": "get_caller_identity", "ok": True}]}

    def resolve(self, selected=None):
        source, selection = select_bases(e4_report(), selected)
        result = resolve_topology(source, selection, self.session, self.connection, main.CLIENT_CONFIG)
        for stub in self.stubs.values():
            stub.assert_no_pending_responses()
        return result

    def kb(self, kb_id, kind, storage=None):
        configuration = {"type": kind}
        if kind == "VECTOR":
            configuration["vectorKnowledgeBaseConfiguration"] = {
                "embeddingModelArn": f"arn:aws:bedrock:{REGION}::foundation-model/fixture"}
        info = {
            "knowledgeBaseId": kb_id, "name": kb_id, "status": "ACTIVE", "knowledgeBaseConfiguration": configuration,
            "knowledgeBaseArn": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/{kb_id}",
            "roleArn": f"arn:aws:iam::{ACCOUNT}:role/fixture", **DATES,
        }
        if storage:
            info["storageConfiguration"] = storage
        self.stubs[CLASSIC].add_response("get_knowledge_base", {"knowledgeBase": info}, {"knowledgeBaseId": kb_id})

    def sources(self, kb_id, config=None, token=None):
        sample = [{"knowledgeBaseId": kb_id, "dataSourceId": SOURCE, "name": "Fuente",
                   "status": "AVAILABLE", "updatedAt": NOW}] if config else []
        params = {"knowledgeBaseId": kb_id, "maxResults": 100}
        response = {"dataSourceSummaries": sample}
        if token:
            response["nextToken"] = token
        self.stubs[CLASSIC].add_response("list_data_sources", response, params)
        if token:
            self.stubs[CLASSIC].add_client_error("list_data_sources", service_error_code="AccessDeniedException",
                                                expected_params={**params, "nextToken": token}, http_status_code=403)
        if config:
            self.stubs[CLASSIC].add_response("get_data_source", {"dataSource": {
                "knowledgeBaseId": kb_id, "dataSourceId": SOURCE, "name": "Fuente", "status": "AVAILABLE",
                "dataSourceConfiguration": config, **DATES,
            }}, {"knowledgeBaseId": kb_id, "dataSourceId": SOURCE})

    def test_classic_s3_document_source_and_s3_vectors_index(self):
        self.kb(KB1, "VECTOR", {"type": "S3_VECTORS", "s3VectorsConfiguration": {
            "vectorBucketArn": BUCKET, "indexName": "documents",
        }})
        self.sources(KB1, {"type": "S3", "s3Configuration": {
            "bucketArn": "arn:aws:s3:::documents-fixture", "inclusionPrefixes": ["documents/"],
        }})
        self.stubs["s3vectors"].add_response("get_index", {"index": {
            "indexArn": INDEX, "indexName": "documents", "vectorBucketName": "vectors",
            "dataType": "float32", "distanceMetric": "cosine", "dimension": 1024, "creationTime": NOW,
        }}, {"indexArn": INDEX})
        result = self.resolve()
        item, = result["topology"]["items"]
        self.assertEqual((result["stage"], result["status"]), ("E5", "complete"))
        self.assertEqual(item["selection"], "confirmed_links")
        self.assertEqual(item["data_sources"]["items"][0]["s3"]["inclusion_prefixes"], ["documents/"])
        self.assertEqual(item["vector_store"]["index"]["dimension"], 1024)
        self.assertEqual(result["evidence"][item["evidence_indices"][0]]["operation"], "get_knowledge_base")
        json.dumps(result)

    def test_aoss_control_plane_confirms_collection_and_index_for_direct_selection(self):
        self.kb(KB2, "VECTOR", {"type": "OPENSEARCH_SERVERLESS", "opensearchServerlessConfiguration": {
            "collectionArn": COLLECTION, "vectorIndexName": "documents",
            "fieldMapping": {"vectorField": "embed", "textField": "text", "metadataField": "metadata"},
        }})
        self.sources(KB2)
        aoss = self.stubs["opensearchserverless"]
        aoss.add_response("batch_get_collection", {"collectionDetails": [
            {"id": COLLECTION_ID, "arn": COLLECTION, "status": "ACTIVE", "name": "documents", "type": "VECTORSEARCH"},
        ]}, {"ids": [COLLECTION_ID]})
        aoss.add_response("get_index", {"indexSchema": {"mappings": {"properties": {
            "embed": {"type": "knn_vector", "dimension": 768}, "text": {"type": "text"},
        }}}}, {"id": COLLECTION_ID, "indexName": "documents"})
        result = self.resolve([KB2])
        item, = result["topology"]["items"]
        self.assertEqual(item["confirmed_link_ids"], [])
        self.assertEqual(item["vector_store"]["status"], "resolved")
        self.assertEqual(item["vector_store"]["index"]["vector_fields"]["embed"]["dimension"], 768)
        self.assertEqual(item["data_sources"]["status"], "complete")

    def test_managed_storage_and_partial_source_pages_keep_observed_source(self):
        self.kb(KB1, "MANAGED")
        connector = {"type": "S3", "connectionConfiguration": {"bucketName": "managed-docs", "token": "SECRET"},
                     "filterConfiguration": {"inclusionPrefixes": ["docs/"], "exclusionPatterns": ["HIDDEN_REGEX"]}}
        self.sources(KB1, {"type": "MANAGED_KNOWLEDGE_BASE_CONNECTOR",
                           "managedKnowledgeBaseConnectorConfiguration": {"connectorParameters": json.dumps(connector)}},
                     token="HIDDEN_CURSOR")
        result = self.resolve()
        item, = result["topology"]["items"]
        self.assertEqual(result["status"], "partial")
        self.assertEqual(item["vector_store"]["status"], "managed")
        self.assertEqual(item["data_sources"]["status"], "partial")
        self.assertTrue(item["data_sources"]["items"][0]["s3"]["additional_filters"])
        for secret in ("SECRET", "HIDDEN_REGEX", "HIDDEN_CURSOR"):
            self.assertNotIn(secret, json.dumps(result))

    def test_access_denied_preserves_declared_index_without_claiming_resolution(self):
        self.kb(KB1, "VECTOR", {"type": "S3_VECTORS", "s3VectorsConfiguration": {"indexArn": INDEX}})
        self.sources(KB1)
        self.stubs["s3vectors"].add_client_error("get_index", service_error_code="AccessDeniedException",
                                                expected_params={"indexArn": INDEX}, http_status_code=403)
        result = self.resolve()
        store = result["topology"]["items"][0]["vector_store"]
        self.assertEqual((store["status"], store["index_arn"]), ("partial", INDEX))
        self.assertEqual(result["evidence"][store["evidence_indices"][0]]["http_status"], 403)

    def test_mismatched_account_blocks_all_topology_calls(self):
        self.connection["identity"]["account_id"] = "999999999999"
        result = self.resolve()
        self.assertEqual(result["error"]["code"], "ReviewScopeMismatch")
        self.assertEqual(result["topology"]["items"], [])

    def test_cli_empty_selection_does_not_initialize_credentials(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "reviewed.json"
            source.write_text(json.dumps(e4_report(confirmed=False)), encoding="utf-8")
            output = StringIO()
            with patch.object(main, "command_settings") as settings, redirect_stdout(output):
                code = main.main(["resolve", str(source)])
            settings.assert_not_called()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["topology"]["status"], "empty")

    def test_cli_uses_e4_region_and_preserves_review_provenance(self):
        self.kb(KB2, "MANAGED")
        self.sources(KB2)
        self.stubs["sts"].add_response("get_caller_identity", {
            "Account": ACCOUNT, "Arn": CALLER, "UserId": "fixture-user",
        }, {})
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "reviewed.json"
            config = Path(tmp) / "config.yaml"
            snapshot = e4_report()
            source.write_text(json.dumps(snapshot), encoding="utf-8")
            config.write_text("aws:\n  region: us-west-2\n", encoding="utf-8")
            output = StringIO()
            with patch.object(main, "create_session", return_value=self.session) as create, redirect_stdout(output):
                code = main.main(["resolve", str(source), "--config", str(config), "--knowledge-base", KB2])
            self.assertEqual(create.call_args.args[0].region, REGION)
        for stub in self.stubs.values():
            stub.assert_no_pending_responses()
        report = json.loads(output.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(report["review"], snapshot["review"])
        self.assertEqual(report["topology"]["selected"][0]["knowledge_base_id"], KB2)
        self.assertEqual(report["evidence"][1]["service"], "sts")

    def test_direct_kb_without_agents_and_shared_kb_deduplication_preserve_role_separation(self):
        def section(items):
            return {"status": "complete", "items": items}

        direct_source = {
            "stage": "E1", "status": "complete", "scan_id": "fixture-direct", "region": REGION,
            "identity": {"account_id": ACCOUNT, "arn": CALLER}, "error": None,
            "evidence": [{"service": "sts", "operation": "get_caller_identity", "ok": True}],
            "agents_classic": section([]), "harnesses": section([]), "runtimes": section([]),
            "knowledge_bases": section([{"id": KB2, "name": "SoloKB"}]),
        }
        direct_e4 = Review(direct_source).result()
        self.assertEqual(direct_e4["review"]["agents"], [])
        self.assertEqual([kb["id"] for kb in direct_e4["review"]["C07"]], [KB2])
        self.kb(KB2, "MANAGED")
        self.sources(KB2)
        direct_snapshot, direct_selection = select_bases(direct_e4, [KB2])
        direct_result = resolve_topology(direct_snapshot, direct_selection, self.session, self.connection, main.CLIENT_CONFIG)
        self.assertEqual(direct_result["status"], "complete")
        self.assertEqual(len(direct_result["topology"]["items"]), 1)
        self.assertEqual(direct_result["topology"]["items"][0]["confirmed_link_ids"], [])

        inferred_role = f"arn:aws:iam::{ACCOUNT}:role/inferred-runtime"
        shared_source = {
            "stage": "E3", "status": "complete", "scan_id": "fixture-shared", "region": REGION,
            "identity": {"account_id": ACCOUNT, "arn": CALLER}, "error": None,
            "evidence": [{"service": "sts", "operation": "get_caller_identity", "ok": True}],
            "agents_classic": section([{"id": "classic", "name": "Classic", "aliases": [{"id": "prod", "versions": ["2"]}]}]),
            "harnesses": section([]),
            "runtimes": section([{"id": "runtime", "name": "Runtime", "endpoints": [{"name": "DEFAULT", "live_version": "1"}]}]),
            "knowledge_bases": section([{"id": KB1, "name": "Compartida"}]),
            "relations": {
                "status": "complete",
                "C01": {"status": "complete", "observations": [], "items": [{
                    "agent_id": "classic", "agent_name": "Classic", "alias_id": "prod", "version": "2",
                    "knowledge_base": {"id": KB1, "name": "Compartida"}, "discovery_status": "VERIFIED_CONFIG",
                    "segments": [{"kind": "classic_kb", "source_arn": "a", "target_arn": "b",
                                  "discovery_status": "VERIFIED_CONFIG", "evidence_indices": [0]}],
                    "evidence_indices": [0],
                }]},
                "C02": {"status": "complete", "observations": [], "items": []},
                "C03": {"status": "complete", "observations": [], "items": []},
                "C04": {"status": "complete", "observations": [], "items": [{
                    "agent_id": "runtime", "agent_name": "Runtime", "agent_type": "Runtime",
                    "endpoint": "DEFAULT", "version": "1",
                    "knowledge_base": {"id": KB1, "name": "Compartida"}, "discovery_status": "SUGGESTED",
                    "suggested_role_arns": [inferred_role],
                    "segments": [{"kind": "iam_source_role", "source_arn": "r", "target_arn": inferred_role,
                                  "discovery_status": "SUGGESTED", "evidence_indices": [0]}],
                    "evidence_indices": [0],
                }]},
                "C05": {"status": "complete", "observations": [], "items": []},
            },
        }
        review = Review(shared_source)
        for link_id in list(review.links):
            review.apply({"action": "confirm", "link_id": link_id, "reason": "Confirmado QA"}, "QA")
        shared_e4 = review.result()
        self.kb(KB1, "MANAGED")
        self.sources(KB1)
        shared_snapshot, shared_selection = select_bases(shared_e4, None)
        shared_result = resolve_topology(shared_snapshot, shared_selection, self.session, self.connection, main.CLIENT_CONFIG)
        for stub in self.stubs.values():
            stub.assert_no_pending_responses()
        item, = shared_result["topology"]["items"]
        self.assertEqual(item["knowledge_base_id"], KB1)
        self.assertEqual(len(item["confirmed_link_ids"]), 2)
        self.assertEqual({row["discovery_status"] for row in item["link_provenance"]}, {"VERIFIED_CONFIG", "SUGGESTED"})
        self.assertEqual(item["suggested_role_arns"], [inferred_role])
        self.assertEqual(item["knowledge_base"]["role_arn"], f"arn:aws:iam::{ACCOUNT}:role/fixture")
        self.assertNotEqual(item["knowledge_base"]["role_arn"], inferred_role)


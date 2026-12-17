"""I3 persistence with synthetic records and an optional private MongoDB test server."""

from concurrent.futures import ThreadPoolExecutor
from os import getenv
from threading import Barrier
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from pymongo import MongoClient

from backend.storage.integration_storage import MemoryStore, MongoStore, StorageConflict, StorageError


ACCOUNT = "123456789012"
OTHER = "210987654321"
NOW = "2026-12-02T10:00:00+00:00"
LATER = "2026-12-02T11:00:00+00:00"
SUMMARY = {
    "id": "scan-fixture", "name": "Diagnóstico de prueba", "account_id": ACCOUNT, "region": "us-east-1",
    "started_at": NOW, "finished_at": NOW, "status": "partial",
}
CONNECTION = {
    "id": "connection-fixture", "account_id": ACCOUNT, "name": "Conexión sintética", "region": "us-east-1",
    "identity_arn": f"arn:aws:iam::{ACCOUNT}:user/fixture", "verified_at": NOW, "state": "verified",
}
EVENT = {
    "action": "confirm", "reason": "Vínculo de prueba", "actor": "operador", "source": "operator",
    "timestamp_utc": NOW, "link_id": "link-fixture",
}
CONTENT = b'{"name":"synthetic","report":{"scan_id":"scan-fixture","evidence":[]},"recommendations":[]}'
RECOMMENDATIONS = {
    "status": "completed", "model_id": "fixture.model", "generated_at": NOW,
    "usage": {"input_tokens": 42, "output_tokens": 23},
    "items": [{
        "id": "REC-1", "finding": "Hallazgo sintético", "action": "Revisar el recurso sintético",
        "reason": "Evidencia observada", "priority": "low", "origin": "ai",
        "measurement_refs": ["RES-01-M01"], "unit_refs": ["u-fixture"],
        "resource_refs": ["r-fixture"], "evidence_refs": ["fixture:3"],
        "practices": [{"id": "fixture-reference", "title": "Referencia AWS",
                       "url": "https://docs.aws.amazon.com/tag-editor/latest/userguide/tagging.html"}],
    }],
}
MONGO_TEST_URI = getenv("DATALENS_TEST_MONGO_URI")


class StoreContract:
    def test_snapshot_retry_conflict_and_account_scope(self):
        self.store.save_scan(SUMMARY, CONTENT)
        self.store.save_scan(SUMMARY, CONTENT)
        with self.assertRaises(StorageConflict):
            self.store.save_scan(SUMMARY, CONTENT + b" ")
        with self.assertRaises(StorageConflict):
            self.store.save_scan(dict(SUMMARY, name="Distinto"), CONTENT)
        self.assertIsNone(self.store.get_scan(OTHER, SUMMARY["id"]))
        self.assertEqual(self.store.list_scans(OTHER), [])
        self.store.save_scan(dict(SUMMARY, account_id=OTHER), CONTENT)
        self.assertEqual(self.store.get_scan(ACCOUNT, SUMMARY["id"]), CONTENT)
        self.assertEqual(self.store.get_scan(OTHER, SUMMARY["id"]), CONTENT)
        self.store.save_scan(dict(SUMMARY, id="later", finished_at=LATER), CONTENT)
        self.assertEqual([row["id"] for row in self.store.list_scans(ACCOUNT)], ["later", SUMMARY["id"]])

    def test_allowlisted_connection_metadata_and_review_scope(self):
        self.store.save_connection(dict(CONNECTION, profile="private-profile", source="private-source"))
        self.assertEqual(self.store.list_connections(), [dict(CONNECTION, state="unverified")])
        with self.assertRaises(StorageConflict):
            self.store.save_connection(dict(CONNECTION, account_id=OTHER))
        args = ACCOUNT, CONNECTION["id"], "discovery-fixture"
        self.store.save_review(*args, 2, [dict(EVENT, session_token="synthetic-secret")])
        self.store.save_review(*args, 2, [EVENT])
        with self.assertRaises(StorageConflict):
            self.store.save_review(*args, 2, [dict(EVENT, reason="Motivo distinto")])
        manual = dict(EVENT, action="manual", agent_scope_id="scope-fixture", knowledge_base_id="kb-fixture")
        self.store.save_review(*args, 3, [manual])
        rows = self.store.list_reviews(*args)
        self.assertEqual([row["revision"] for row in rows], [2, 3])
        self.assertEqual(rows[0]["events"], [EVENT])
        self.assertEqual(rows[1]["events"], [manual])
        self.assertEqual(self.store.list_reviews(OTHER, *args[1:]), [])
        self.assertEqual(self.store.list_reviews(ACCOUNT, "other-connection", args[2]), [])
        self.assertEqual(self.store.list_reviews(ACCOUNT, args[1], "other-discovery"), [])

    def test_invalid_metadata_has_a_generic_error(self):
        with self.assertRaises(StorageError) as caught:
            self.store.save_connection(dict(CONNECTION, name="password=fixture-private"))
        self.assertNotIn("fixture-private", str(caught.exception))

    def test_recommendations_reference_a_saved_scan_without_changing_it(self):
        scan = SUMMARY["id"]
        self.store.save_scan(SUMMARY, CONTENT)
        self.assertEqual(self.store.get_scan_summary(ACCOUNT, scan), SUMMARY)
        self.assertIsNone(self.store.get_scan_summary(OTHER, scan))
        self.assertIsNone(self.store.get_recommendations(ACCOUNT, scan))
        with self.assertRaises(StorageError):
            self.store.save_recommendations(OTHER, scan, RECOMMENDATIONS)
        self.store.save_recommendations(ACCOUNT, scan, dict(RECOMMENDATIONS, raw_response="private-fixture"))
        self.store.save_recommendations(ACCOUNT, scan, RECOMMENDATIONS)
        with self.assertRaises(StorageConflict):
            self.store.save_recommendations(ACCOUNT, scan, dict(RECOMMENDATIONS, model_id="another.model"))
        self.assertEqual(self.store.get_recommendations(ACCOUNT, scan), RECOMMENDATIONS)
        self.assertIsNone(self.store.get_recommendations(OTHER, scan))
        self.assertEqual(self.store.get_scan(ACCOUNT, scan), CONTENT)

    def test_recovery_uses_only_a_committed_terminal_history_for_the_same_run_scope(self):
        scan = SUMMARY["id"]
        self.store.save_scan(SUMMARY, CONTENT)

        def active_run(run_id):
            return {
                "run_id": run_id,
                "account_id": ACCOUNT,
                "scan_id": scan,
                "status": "running",
                "generated_at": LATER,
                "model_id": "fixture.model",
                "guidance_enabled": False,
                "requested_settings": {"mode": "default"},
                "effective_limits": {"max_events": 20},
                "events": [{"sequence": 1, "kind": "running", "label": "En curso", "elapsed_seconds": 1}],
                "last_sequence": 1,
                "elapsed_seconds": 1,
                "rounds": 0,
                "queries": 0,
                "input_tokens": None,
                "output_tokens": None,
                "estimated_cost_usd": None,
                "error": None,
                "items": [],
            }

        interrupted_id = "run-recovery-no-history"
        recovered_id = "run-recovery-with-history"
        self.store.save_recommendation_execution(active_run(interrupted_id))
        self.store.save_recommendation_run({
            **RECOMMENDATIONS,
            "run_id": recovered_id,
            "account_id": ACCOUNT,
            "scan_id": scan,
            "status": "completed_empty",
            "generated_at": LATER,
            "items": [],
        })
        self.store.save_recommendation_execution(active_run(recovered_id))

        self.store.recover_recommendation_executions()

        interrupted = self.store.get_recommendation_execution(ACCOUNT, scan, interrupted_id)
        self.assertEqual(interrupted["status"], "failed")
        self.assertEqual(interrupted["error"]["code"], "RecommendationInterrupted")
        self.assertEqual(interrupted["events"][-1]["kind"], "failed")
        self.assertEqual(interrupted["events"][-1]["sequence"], 2)

        recovered = self.store.get_recommendation_execution(ACCOUNT, scan, recovered_id)
        self.assertEqual(recovered["status"], "completed_empty")
        self.assertIsNone(recovered["error"])
        self.assertEqual(recovered["events"][-1]["kind"], "completed_empty")
        self.assertEqual(recovered["events"][-1]["label"], "Estado final recuperado del historial")
        self.assertEqual(recovered["events"][-1]["sequence"], 2)

    def test_recommendation_event_pages_survive_checkpointing_and_terminal_cancellation(self):
        scan = SUMMARY["id"]
        run_id = "run-paged-events"
        self.store.save_scan(SUMMARY, CONTENT)

        def checkpoint(start, end, *, status="running"):
            events = [{"sequence": sequence, "kind": "query_completed", "label": f"Consulta {sequence}"}
                      for sequence in range(start, end + 1)]
            if status == "cancelled":
                events = [{"sequence": end, "kind": "cancelled", "label": "Generación cancelada"}]
            return {
                "run_id": run_id, "account_id": ACCOUNT, "scan_id": scan, "status": status,
                "generated_at": LATER, "model_id": "fixture.model", "guidance_enabled": False,
                "requested_settings": {"mode": "default"}, "effective_limits": {},
                "events": events, "last_sequence": end, "elapsed_seconds": 1,
                "rounds": 101, "queries": 605, "input_tokens": 6050,
                "output_tokens": 855, "estimated_cost_usd": None, "error": None, "items": [],
            }

        self.store.save_recommendation_execution(checkpoint(1, 250))
        self.store.save_recommendation_execution(checkpoint(251, 500))
        self.store.save_recommendation_execution(checkpoint(501, 605))
        terminal = self.store.save_recommendation_execution(checkpoint(606, 606, status="cancelled"))
        self.assertEqual(terminal["status"], "cancelled")
        self.assertEqual((terminal["rounds"], terminal["queries"], terminal["input_tokens"],
                          terminal["output_tokens"]), (101, 605, 6050, 855))

        collected = []
        after = 0
        while True:
            page = self.store.recommendation_event_page(terminal, after, 200)
            if not page:
                break
            collected.extend(page)
            after = page[-1]["sequence"]
        self.assertEqual([event["sequence"] for event in collected], list(range(1, 606)) + [606])
        self.assertEqual(collected[-1]["kind"], "cancelled")
        self.assertEqual(self.store.get_scan(ACCOUNT, scan), CONTENT)

    def test_adr004_recommendations_contract_and_safety_guards(self):
        scan = SUMMARY["id"]
        self.store.save_scan(SUMMARY, CONTENT)

        def make_item(idx, *, priority="undetermined", rec_type="EVIDENCE_CHECK", practices=(), evidence_refs=()):
            return {
                "id": f"rec_00000000000{idx}",
                "type": rec_type,
                "title": f"Verificar evidencia {idx}",
                "finding": f"Verificar evidencia {idx}",
                "action": f"Completar lectura faltante {idx}",
                "rationale": "La evidencia observada fue parcial.",
                "reason": "La evidencia observada fue parcial.",
                "priority": priority,
                "evidence_confidence": "LIMITED",
                "pillar": "security",
                "pillars": ["security"],
                "alternatives": [{"action": "Revisar rol", "condition": "Si aplica IAM", "tradeoff": "Mayor alcance"}],
                "prerequisites": ["Confirmar cuenta"],
                "tradeoffs": ["Requiere permisos adicionales"],
                "missing_context": ["Falta política de bucket"],
                "validation_steps": ["Ejecutar nueva lectura"],
                "finding_refs": [f"F-00{idx}"],
                "measurement_refs": ["SEG-02"],
                "unit_refs": [f"u-fixture-{idx}"],
                "resource_refs": [],
                "evidence_refs": list(evidence_refs),
                "knowledge_ids": ["BP-001"] if practices else [],
                "practices": list(practices),
                "origin": "ai",
            }

        full_record = {
            "status": "completed",
            "model_id": "us.anthropic.claude-sonnet-4-5-v1",
            "generated_at": LATER,
            "usage": {"input_tokens": 250, "output_tokens": 90},
            "limitations": ["Cobertura parcial en S3"],
            "no_recommendations_reason": "",
            "latency_ms": 420,
            "stop_reason": "end_turn",
            "retries": 1,
            "versions": {
                "corpus_version": "0.6",
                "prompt_version": "1.0",
                "schema_version": "0.1",
                "retriever_version": "1.0",
                "engine_version": "1.0",
                "source_contract": "E6 v1.1",
            },
            "inference_config": {"profile": "qa-inferencia", "region": "us-east-1", "max_tokens": 4096},
            "retrieval_summary": {"selected_count": 1, "discarded_count": 0, "selected_ids": ["BP-001"]},
            "items": [make_item(i) for i in range(1, 7)],  # > 5 items allowed
        }
        self.store.save_recommendations(ACCOUNT, scan, dict(full_record, raw_response="strip-me"))
        self.store.save_recommendations(ACCOUNT, scan, full_record)
        self.assertEqual(self.store.get_recommendations(ACCOUNT, scan), full_record)

        with self.assertRaises(StorageConflict):
            self.store.save_recommendations(ACCOUNT, scan, dict(full_record, stop_reason="max_tokens"))

        empty_scan = "scan-empty"
        self.store.save_scan(dict(SUMMARY, id=empty_scan), CONTENT)
        empty_record = {
            "status": "completed_empty",
            "model_id": "us.anthropic.claude-sonnet-4-5-v1",
            "generated_at": LATER,
            "usage": {"input_tokens": 100, "output_tokens": 15},
            "limitations": [],
            "no_recommendations_reason": "No se detectaron brechas accionables.",
            "items": [],
        }
        self.store.save_recommendations(ACCOUNT, empty_scan, empty_record)
        self.assertEqual(self.store.get_recommendations(ACCOUNT, empty_scan), empty_record)

        retryable_scan = "scan-retryable"
        self.store.save_scan(dict(SUMMARY, id=retryable_scan), CONTENT)
        for bad_status in ("failed", "in_progress", "not_generated"):
            with self.assertRaises(StorageError):
                self.store.save_recommendations(ACCOUNT, retryable_scan, {
                    "status": bad_status, "generated_at": LATER, "items": [],
                })
        self.assertIsNone(self.store.get_recommendations(ACCOUNT, retryable_scan))

        secret = "AKIAIOSFODNN7EXAMPLE"
        secret_payloads = (
            dict(full_record, limitations=[f"clave {secret}"]),
            dict(full_record, versions={"note": "password=top-secret-value"}),
            dict(full_record, inference_config={"token": "Bearer secret-token-value-123"}),
            dict(full_record, items=[dict(make_item(1), rationale=f"usar {secret}")]),
            dict(full_record, items=[dict(make_item(1), alternatives=[{"action": "a", "condition": f"c {secret}", "tradeoff": "t"}])]),
        )
        for bad in secret_payloads:
            with self.assertRaises(StorageError) as caught:
                self.store.save_recommendations(ACCOUNT, retryable_scan, bad)
            self.assertNotIn("top-secret-value", str(caught.exception))
            self.assertNotIn(secret, str(caught.exception))
        self.assertIsNone(self.store.get_recommendations(ACCOUNT, retryable_scan))


class TestMemoryStore(StoreContract, TestCase):
    def setUp(self):
        self.store = MemoryStore()
        self.addCleanup(self.store.close)


class TestMongoInitialization(TestCase):
    def test_invalid_uri_is_sanitized(self):
        store = MongoStore("mongodb://synthetic-user:private-sentinel@fixture.invalid:invalid", "datalens_fixture")
        with self.assertRaises(StorageError) as caught:
            store.initialize()
        self.assertNotIn("private-sentinel", str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)

    def test_explicit_mongo_scheme_and_nonempty_database_required(self):
        with patch('backend.storage.integration_storage.MongoClient') as client:
            with self.assertRaises(StorageError):
                MongoStore("localhost", "datalens_fixture").initialize()
            with self.assertRaises(StorageError):
                MongoStore("mongodb://localhost", "").initialize()
            client.assert_not_called()


@skipUnless(MONGO_TEST_URI, "Requiere un servidor MongoDB de pruebas explícito")
class TestMongoStore(StoreContract, TestCase):
    def setUp(self):
        self.database = f"datalens_test_{uuid4().hex}"
        self.store = MongoStore(MONGO_TEST_URI, self.database)
        self.store.initialize()
        self.addCleanup(self.clear_database)
        self.addCleanup(self.store.close)

    def clear_database(self):
        with MongoClient(MONGO_TEST_URI, serverSelectionTimeoutMS=3000) as client:
            client.drop_database(self.database)

    def test_large_snapshot_and_metadata_survive_a_new_store_instance(self):
        content = b'{"name":"synthetic","report":{"evidence":["' + b"x" * (17 * 1024 * 1024) + b'"]}}'
        self.store.save_connection(CONNECTION)
        args = ACCOUNT, CONNECTION["id"], "discovery-fixture"
        self.store.save_review(*args, 2, [EVENT])
        self.store.save_scan(SUMMARY, content)
        self.store.close()
        self.store = MongoStore(MONGO_TEST_URI, self.database)
        self.addCleanup(self.store.close)
        self.store.initialize()
        self.assertEqual(self.store.list_connections(), [dict(CONNECTION, state="unverified")])
        self.assertEqual(self.store.list_reviews(*args)[0]["events"], [EVENT])
        self.assertEqual(self.store.list_scans(ACCOUNT), [SUMMARY])
        self.assertEqual(self.store.get_scan(ACCOUNT, SUMMARY["id"]), content)

    def test_concurrent_duplicate_upload_keeps_only_winning_chunks(self):
        start_upload = Barrier(2, timeout=10)
        upload = self.store._bucket.upload_from_stream_with_id

        def overlapping_upload(*args, **kwargs):
            start_upload.wait()
            return upload(*args, **kwargs)

        with patch.object(self.store._bucket, "upload_from_stream_with_id", side_effect=overlapping_upload):
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(self.store.save_scan, SUMMARY, CONTENT) for _ in range(2)]
                for result in futures:
                    result.result(timeout=15)

        self.assertEqual(self.store.get_scan(ACCOUNT, SUMMARY["id"]), CONTENT)
        self.assertEqual(self.store._files.count_documents({}), 1)
        self.assertEqual(self.store._chunks.count_documents({}), 1)

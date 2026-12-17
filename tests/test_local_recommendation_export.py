"""Verify automatic exports with stored synthetic diagnostics and no AWS requests."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient

from backend.api.integration_api import create_app
from backend.api.integration_schemas import RecommendationRun
from backend.storage.integration_storage import MemoryStore
from backend.reporting.local_recommendation_export import ROOT_NAME, downloads_directory, export_execution
from backend.recommendations.autonomous_settings import ORIENTATION
from backend.recommendations.mcp_e6_adapter import prepare_e6_input
from test_integration_api import ORIGIN, PREFIX
from test_recommendations_api import ACCOUNT, REGION, SENTINEL, archive, archived_fixture

SONNET = "global.anthropic.claude-sonnet-5-5"
OPUS = "us.anthropic.claude-opus-4-5-20251101-v1:0"
STAMP = "2026-12-11T15:00:00Z"
RUNS = "/recommendation-runs"


def simulated_result(report, config, *, orientation, **_kwargs):
    case = prepare_e6_input(report, orientation=orientation, origin="aws_live")
    result = {
        "model_id": config.model_id, "generated_at": STAMP, "items": [],
        "context_breakdown": {"preparation": case.context_preparation},
    }
    if orientation == "skills":
        return {**result, "status": "failed", "error": {"code": "SimulatedFailure", "message": "Fallo simulado."}}
    return {**result, "status": "completed", "items": [{
        "id": "rec-fixture", "action": f"Revisar la evidencia ({orientation})", "finding": "Hallazgo sintético",
        "reason": "Fundamento sintético", "priority": "medium", "measurement_refs": [], "unit_refs": [],
        "resource_refs": [], "evidence_refs": [], "practices": [], "origin": "ai",
    }]}


class ExportApiTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = MemoryStore()
        self.report = archived_fixture()
        self.original = archive(self.store, self.report)
        self.scan = f"/accounts/{ACCOUNT}/scans/{self.report['scan_id']}"
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = Path(directory.name)
        config = home / "xdg"
        config.mkdir()
        (config / "user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/Descargas de prueba"\n', encoding="utf-8")
        env = patch.dict("os.environ", HOME=str(home), XDG_CONFIG_HOME=str(config))
        env.start()
        self.addCleanup(env.stop)
        self.root = home / "Descargas de prueba" / ROOT_NAME

    async def client_for(self, model, **options):
        app = create_app(store=self.store, recommendation_model_id=model, inference_region=REGION,
                         inference_profile="fixture", local_profiles=True, **options)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        client = AsyncClient(transport=ASGITransport(app=app), base_url=ORIGIN)
        self.addAsyncCleanup(client.aclose)
        return client

    async def get(self, path, client):
        return await client.get(PREFIX + path)

    async def post(self, path, body, client):
        return await client.post(PREFIX + path, json=body, headers={"Origin": ORIGIN})

    async def run_to_completion(self, client, orientation, cache, *, enabled=True):
        started = await self.post(self.scan + RUNS, {
            "confirm": True, "orientation": orientation,
            "execution_settings": {"mode": "custom", "max_rounds": 9, "prompt_caching": cache},
        }, client)
        self.assertEqual(started.status_code, 202, started.text)
        path = self.scan + RUNS + "/" + started.json()["run_id"]
        for _ in range(120):
            polled = await self.get(path, client)
            self.assertEqual(polled.status_code, 200, polled.text)
            result = polled.json()
            status = result["local_export"]
            if result["status"] in {"completed", "failed"} and (
                    not enabled or status and status["status"] != "pending"):
                return path, result
            await asyncio.sleep(.05)
        self.fail("La ejecución simulada no terminó")

    async def verify_exports(self, client, path, run, expected_files):
        status = run["local_export"]
        self.assertEqual(status["status"], "completed")
        folder = Path(status["path"])
        self.assertEqual(folder.parents[1], self.root)
        self.assertEqual({file.name for file in folder.iterdir()}, expected_files)

        history = await self.get(path + "/technical-history", client)
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.content, (folder / "historial-tecnico.html").read_bytes())
        self.assertIn(run["run_id"], history.text)
        self.assertIn("max_rounds", history.text)

        payload = await self.get(path + "/initial-payload", client)
        if "entrada-saneada.json" in expected_files:
            self.assertEqual(payload.status_code, 200)
            self.assertEqual(payload.content, (folder / "entrada-saneada.json").read_bytes())
            self.assertEqual(sha256(payload.content).hexdigest(),
                             run["result"]["context_breakdown"]["preparation"]["sha256"])
            self.assertNotIn(SENTINEL, payload.text)
        else:
            self.assertEqual(payload.status_code, 409)
        return folder

    async def test_success_failure_and_persistent_numbering(self):
        first = await self.client_for(SONNET, local_auto_export=True, recommendation_runner=simulated_result)
        self.assertFalse(self.root.exists())
        path, run = await self.run_to_completion(first, ORIENTATION, True)
        all_files = {"recomendaciones.html", "historial-tecnico.html", "entrada-saneada.json"}
        folder = await self.verify_exports(first, path, run, all_files)
        self.assertEqual(folder.name, "001_MotorAutonomo_Sonnet55_ConCache")
        report = (folder / "recomendaciones.html").read_text()
        self.assertIn(run["run_id"], report)
        self.assertIn(self.report["scan_id"], report)
        self.assertIn(f"Revisar la evidencia ({ORIENTATION})", report)
        self.assertIn('id="dl-download-html"', report)
        original = {file.name: file.read_bytes() for file in folder.iterdir()}

        # A fresh app instance has no in-memory numbering or export status.
        restarted = await self.client_for(OPUS, local_auto_export=True, recommendation_runner=simulated_result)
        self.assertIsNone((await self.get(path, restarted)).json()["local_export"])
        path, run = await self.run_to_completion(restarted, "guides", True)
        second = await self.verify_exports(restarted, path, run, all_files)
        self.assertEqual(second.name, "002_Guias_Opus45_ConCache")
        self.assertIn("Revisar la evidencia (guides)", (second / "recomendaciones.html").read_text())
        path, run = await self.run_to_completion(restarted, "skills", False)
        failed = await self.verify_exports(restarted, path, run, all_files - {"recomendaciones.html"})
        self.assertEqual(failed.name, "003_Skills_Opus45_SinCache")
        self.assertIn("Fallo simulado.", (failed / "historial-tecnico.html").read_text())
        self.assertEqual({file.name: file.read_bytes() for file in folder.iterdir()}, original)
        self.assertEqual(self.store.get_scan(ACCOUNT, self.report["scan_id"]), self.original)

    async def test_resolved_text_matches_api_html_and_reopened_history(self):
        action = "Revisar R-001 y conservar la referencia R-999."
        raw_text = '{\n  "recommendations": [{"action": "' + action + '"}]\n}\n'

        def runner(report, config, **kwargs):
            result = simulated_result(report, config, **kwargs)
            result["items"][0]["action"] = action
            result["limitations"] = ["Alcance de R-001."]
            result["original_model_responses"] = [raw_text]
            return result

        client = await self.client_for(SONNET, local_auto_export=True, recommendation_runner=runner)
        path, run = await self.run_to_completion(client, ORIENTATION, True)
        expected = f"Revisar {SENTINEL} y conservar la referencia R-999."
        html = Path(run["local_export"]["path"], "recomendaciones.html").read_text()
        self.assertIn(expected, html)
        self.assertIn(f"Alcance de {SENTINEL}.", html)
        self.assertNotIn(action, html)
        self.assertEqual(run["items"][0]["action"], expected)
        self.assertEqual(run["result"]["items"][0]["action"], expected)

        restarted = await self.client_for(SONNET)
        for endpoint, select in (
            (path, lambda value: value["result"]),
            (self.scan + RUNS, lambda value: value[0]),
            (self.scan + "/recommendations", lambda value: value),
        ):
            response = await self.get(endpoint, restarted)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(select(response.json())["items"][0]["action"], expected)
            self.assertNotIn("original_model_responses", response.text)
        stored = self.store.get_recommendation_run(ACCOUNT, self.report["scan_id"], run["run_id"])
        self.assertEqual(stored["items"][0]["action"], action)
        self.assertEqual(stored["original_model_responses"], [raw_text])
        self.assertEqual(self.store.get_scan(ACCOUNT, self.report["scan_id"]), self.original)

    async def test_legacy_single_result_uses_its_saved_snapshot(self):
        raw = simulated_result(self.report, type("Config", (), {"model_id": SONNET})(), orientation="autonomous")
        item = raw["items"][0]
        item.update(action="Revisar R-001 y R-999.", type="EVIDENCE_CHECK",
                    measurement_refs=["M-001"], unit_refs=["U-001"])
        self.store.save_recommendations(ACCOUNT, self.report["scan_id"], raw)
        client = await self.client_for(SONNET)
        response = await self.get(self.scan + "/recommendations", client)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"][0]["action"], f"Revisar {SENTINEL} y R-999.")
        saved = self.store.get_recommendations(ACCOUNT, self.report["scan_id"])
        self.assertEqual(saved["items"][0]["action"], "Revisar R-001 y R-999.")
        self.assertEqual(self.store.get_scan(ACCOUNT, self.report["scan_id"]), self.original)

    async def test_failure_before_preparation_exports_history(self):
        def fail(*_args, **_kwargs):
            raise RuntimeError("simulated provider exception")

        client = await self.client_for(SONNET, local_auto_export=True, recommendation_runner=fail)
        path, result = await self.run_to_completion(client, "autonomous", True)
        folder = await self.verify_exports(client, path, result, {"historial-tecnico.html"})
        self.assertEqual(folder.name, "001_Autonomo_Sonnet55_ConCache")

    async def test_renderer_failure_still_exports_history_and_exact_payload(self):
        client = await self.client_for(SONNET, local_auto_export=True, recommendation_runner=simulated_result)
        with patch('backend.reporting.local_recommendation_export._render_report', side_effect=OSError):
            path, run = await self.run_to_completion(client, "autonomous", False)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["local_export"]["status"], "partial")
        folder = Path(run["local_export"]["path"])
        self.assertEqual({file.name for file in folder.iterdir()}, {"historial-tecnico.html", "entrada-saneada.json"})
        manual = await self.get(path + "/initial-payload", client)
        self.assertEqual(manual.content, (folder / "entrada-saneada.json").read_bytes())

    async def test_disabled_export_and_io_failure_leave_recommendations_available(self):
        disabled = await self.client_for(SONNET, recommendation_runner=simulated_result)
        _, run = await self.run_to_completion(disabled, "autonomous", False, enabled=False)
        self.assertIsNone(run["local_export"])
        self.assertFalse(self.root.exists())

        enabled = await self.client_for(SONNET, local_auto_export=True, recommendation_runner=simulated_result)
        self.root.parent.mkdir()
        target = self.root.parent.parent / "outside"
        target.mkdir()
        self.root.symlink_to(target, target_is_directory=True)
        path, run = await self.run_to_completion(enabled, "autonomous", False)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["local_export"]["status"], "failed")
        self.assertEqual(list(target.iterdir()), [])
        self.assertEqual((await self.get(path + "/technical-history", enabled)).status_code, 200)
        self.assertEqual((await self.get(path + "/initial-payload", enabled)).status_code, 200)


class ExportFilesystemTests(TestCase):
    def test_simultaneous_reservations_with_distinct_labels(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", HOME=directory, XDG_CONFIG_HOME=""):
            self.assertEqual(downloads_directory(), Path(directory) / "Downloads")

            def write(index):
                execution = RecommendationRun(
                    run_id=f"rr_{index}", scan_id="scan-fixture", account_id=ACCOUNT, status="failed",
                    generated_at=STAMP, orientation="skills" if index % 2 else "autonomous",
                    model_id=SONNET, effective_limits={"prompt_caching": bool(index % 2)},
                )
                result = export_execution(execution, "../Diagnóstico controlado", history=lambda: [execution.run_id],
                                          snapshot=None, payload=None)
                self.assertEqual(result["status"], "completed")
                folder = Path(result["path"])
                self.assertEqual((folder / "historial-tecnico.html").read_text(), execution.run_id)
                return int(folder.name.split("_", 1)[0])

            with ThreadPoolExecutor(max_workers=8) as pool:
                numbers = list(pool.map(write, range(24)))
            self.assertEqual(sorted(numbers), list(range(1, 25)))

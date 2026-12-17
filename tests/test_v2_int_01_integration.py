"""Exercise the normal E6 import and experimental orientations with offline service doubles."""

from asyncio import sleep
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
import json

from httpx import ASGITransport, AsyncClient

from backend.api.integration_api import create_app
from backend.storage.integration_storage import MemoryStore
from backend.recommendations.mcp_e6_adapter import run_mcp_recommendations
from backend.recommendations.mcp_engine import SKILL_ORIENTATION
from scripts.v2_int_01.freeze import FIXTURES, TITLE, fixture_files
from test_mcp_engine import _MCP, _Runtime, _Session
from test_strands_recommendations import MODEL, final


ORIGIN = "http://127.0.0.1:8830"
PREFIX = "/api/v1"


class V2Int01IntegrationTests(IsolatedAsyncioTestCase):
    def test_frozen_files_regenerate_byte_for_byte(self):
        for name, expected in fixture_files().items():
            with self.subTest(file=name):
                self.assertEqual(sha256((FIXTURES / name).read_bytes()).digest(), sha256(expected).digest())

    async def test_import_strands_and_automatic_exports(self):
        expected = (FIXTURES / "entrada-saneada.json").read_bytes()
        expected_hash = sha256(expected).hexdigest()
        report = json.loads((FIXTURES / "e6-report.json").read_bytes())
        runtimes = []

        def runner(report, config, **kwargs):
            runtime = _Runtime([final()])
            mcp = _MCP()
            runtimes.append((runtime, mcp))
            return run_mcp_recommendations(report, config, **kwargs,
                                           session_factory=lambda _: _Session(runtime),
                                           mcp_client_factory=lambda: mcp)

        store = MemoryStore()
        with TemporaryDirectory() as directory, patch(
                'backend.reporting.local_recommendation_export.downloads_directory', return_value=Path(directory)):
            app = create_app(store=store, recommendation_model_id=MODEL, inference_region="us-east-1",
                             inference_profile="fixture", local_profiles=True, local_auto_export=True,
                             recommendation_runner=runner)
            async with app.router.lifespan_context(app), AsyncClient(
                    transport=ASGITransport(app=app), base_url=ORIGIN,
                    headers={"Origin": ORIGIN}) as client:
                imported = await client.post(PREFIX + "/scans/import", json={"report": report, "name": TITLE})
                self.assertEqual(imported.status_code, 201, imported.text)
                summary = imported.json()
                self.assertEqual(summary["name"], TITLE)
                path = PREFIX + f"/accounts/{summary['account_id']}/scans/{summary['id']}"
                before = (await client.get(path)).json()
                self.assertEqual(len(before["report"]["measurements"]), 18)
                self.assertEqual(sum(row["type"] == "knowledge_base" for row in before["report"]["resources"]), 2)

                modes = (("autonomous", "Autonomo"), ("skills", "Skills"),
                         ("on_demand", "AutonomoBajoDemanda"), ("grounded", "AutonomoFundamentado"))
                for i, (orientation, label) in enumerate(modes, 1):
                    with self.subTest(orientation=orientation):
                        await self.check_simulated_execution(client, path, orientation,
                                                             f"{i:03d}_{label}_Sonnet55_SinCache", expected, expected_hash)
                self.assertEqual((await client.get(path)).json(), before)
                duplicate = await client.post(PREFIX + "/scans/import", json={"report": report})
                self.assertEqual(duplicate.json(), summary)

        (autonomous, auto_mcp), (skills, skills_mcp), (on_demand, demand_mcp), (grounded, grounded_mcp) = runtimes
        first, = autonomous.requests
        skill_request, = skills.requests
        second = deepcopy(skill_request)
        self.assertEqual(first["messages"][0]["content"][0]["text"].encode(), expected)
        self.assertEqual(first["messages"], second["messages"])
        self.assertEqual(first["modelId"], MODEL)
        self.assertNotIn("cachePoint", json.dumps([first, second]))
        self.assertEqual(second["system"].pop(1), {"text": SKILL_ORIENTATION})
        self.assertEqual(second["system"].pop(1)["text"].count("<skill>"), 7)
        tools = second["toolConfig"]["tools"]
        self.assertEqual(sum(tool["toolSpec"]["name"] == "skills" for tool in tools), 1)
        second["toolConfig"]["tools"] = [tool for tool in tools if tool["toolSpec"]["name"] != "skills"]
        self.assertEqual(first, second)
        indexed, = on_demand.requests
        grounded_request, = grounded.requests
        self.assertEqual(grounded_request["messages"], indexed["messages"])
        initial = indexed["messages"][0]["content"][0]["text"].encode()
        self.assertLess(len(initial), len(expected))
        self.assertEqual(len(json.loads(initial)["measurement_results"]), 18)
        self.assertFalse(any(mcp.entered for mcp in (auto_mcp, skills_mcp, demand_mcp, grounded_mcp)))

    async def check_simulated_execution(self, client, path, orientation, folder_name, expected, expected_hash):
        endpoint = path + "/recommendation-runs"
        config = {"mode": "unbounded", "prompt_caching": False}
        started = await client.post(endpoint, json={"confirm": True, "orientation": orientation,
                                                    "execution_settings": config})
        self.assertEqual(started.status_code, 202, started.text)
        run_path = endpoint + "/" + started.json()["run_id"]
        deadline = monotonic() + 15
        while monotonic() < deadline:
            run = (await client.get(run_path)).json()
            exported = run["local_export"]
            if exported and exported["status"] != "pending":
                break
            await sleep(.05)
        else:
            self.fail(f"La exportación simulada excedió el plazo. Estado {run['status']}.")

        result = run["result"]
        self.assertEqual(run["status"], "completed_empty", result.get("error"))
        self.assertFalse(result["guidance_enabled"])
        version = "strands-grounding-resilience-1.0" if orientation == "grounded" else "strands-native-1.1.4"
        self.assertEqual(result["versions"]["engine_version"], version)
        self.assertEqual(result["context_breakdown"]["preparation"]["sha256"], expected_hash)
        if orientation in ("on_demand", "grounded"):
            breakdown = result["context_breakdown"]
            self.assertLess(breakdown["initial_diagnostic_bytes"], len(expected))
            self.assertEqual(len(breakdown["initial_diagnostic_sha256"]), 64)
            self.assertEqual(result["inference_config"]["local_evidence_calls"], [])
        self.assertEqual(exported["status"], "completed")
        folder = Path(exported["path"])
        self.assertEqual(folder.name, folder_name)
        self.assertEqual({file.name for file in folder.iterdir()},
                         {"entrada-saneada.json", "historial-tecnico.html", "recomendaciones.html"})
        self.assertEqual((folder / "entrada-saneada.json").read_bytes(), expected)
        if orientation in ("on_demand", "grounded"):
            history = (folder / "historial-tecnico.html").read_text()
            report = (folder / "recomendaciones.html").read_text()
            self.assertIn("Diagnóstico inicial bajo demanda", history)
            self.assertNotIn("Consultas de evidencia local", report)
        payload = await client.get(run_path + "/initial-payload")
        self.assertEqual(payload.content, expected)

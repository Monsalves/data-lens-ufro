"""Native AgentSkills on the real SDK loop. All service calls use offline doubles."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from strands.vended_plugins.skills import Skill

from backend.recommendations import approved_skills
from backend.recommendations.execution import ExecutionSettings
from backend.recommendations.mcp_engine import SKILL_ORIENTATION, SYSTEM_PROMPT
from scenarios import load_v2_scenarios
import test_strands_recommendations as native
from test_mcp_engine import SOURCE_ID, _MCP, _Runtime, _response, _tool


def activate(tid, name="data-governance"):
    return _tool(tid, "skills", {"skill_name": name})


def batch(*calls):
    return _response("tool_use", list(calls))


class AgentSkillsTests(TestCase):
    invoke = native.StrandsRecommendationsTests.invoke

    def skills(self, *responses, **kwargs):
        self.runtime = _Runtime([*responses, native.final()])
        return self.invoke(self.runtime, orientation="skills", **kwargs)

    def test_orientation_is_the_only_wire_change_from_da83e5d(self):
        # SHA-256 of both simulated Converse requests in order, before the new instruction.
        baseline = {
            ("autonomous", False): "52487cc80feb38f4f4418f19f0a1efb833fcbf7c7edfb126e36670b20a1d40e5",
            ("autonomous", True): "300909226f04bb60ae78a334f980aec70b90938f124366ae45f88f25865d356f",
            ("guides", False): "a8e5154471c2afc1d1e3eba816aceb31d21e60c65b030dad34cedaabf1d30c37",
            ("guides", True): "0b37ba3c4c39005699046879c440345b73bca11941d0a66c501b0a649d8d8cd3",
            ("skills", False): "b53f78838a02926764170f4a556ed4294dab5f8318efb9d5c837bbf626667b84",
            ("skills", True): "58af5781991f001eb8ebedfad17e580ecac2e4300ed48f461ae446b1e648ef1a",
        }
        report = next(s["e6_report"] for s in load_v2_scenarios() if s["protocol_ref"] == "V2-07")
        for (mode, caching), expected in baseline.items():
            with self.subTest(mode=mode, caching=caching):
                runtime = _Runtime([batch(native.search()), native.final()])
                result = self.invoke(runtime, report=report, orientation=mode,
                                     execution_settings=ExecutionSettings(mode="unbounded", prompt_caching=caching))
                self.assertEqual(result["status"], "completed_empty", result.get("error"))
                versions, sizes = result["versions"], result["context_breakdown"]
                requests = deepcopy(runtime.requests)
                if mode == "skills":
                    self.assertEqual(result["inference_config"]["skills"]["calls"], [])
                    self.assertEqual(result["queries"], 1)
                    self.assertEqual(versions["skill_orientation_version"], "skill-orientation-1.2")
                    self.assertEqual(versions["skill_orientation_sha256"],
                                     "dec628397095459231eae0eae15bfae62628fcc46e8cc4cdbe36178e16e7dc83")
                    self.assertEqual(sizes["skill_orientation_bytes"], 1074)
                    self.assertEqual(sizes["skill_orientation_estimated_tokens"], 269)
                    self.assertEqual(sizes["skill_discovery_bytes"], 1984)
                    self.assertEqual(sizes["effective_system_prompt_bytes"], 8241)
                    self.assertEqual(sizes["skill_context_bytes"], 3438)
                    for req in requests:
                        self.assertEqual(req["system"].pop(1), {"text": SKILL_ORIENTATION})
                        self.assertEqual(sha256(SKILL_ORIENTATION.encode()).hexdigest(), versions["skill_orientation_sha256"])
                        self.assertEqual(req["system"][1]["text"].count("<skill>"), 7)
                        spec = next(t["toolSpec"] for t in req["toolConfig"]["tools"]
                                    if t.get("toolSpec", {}).get("name") == "skills")
                        self.assertEqual(spec["inputSchema"]["json"]["required"], ["skill_name"])
                else:
                    self.assertNotIn("skill_orientation_version", versions)
                    self.assertNotIn("skill_orientation_sha256", versions)
                    self.assertNotIn("skill_orientation_bytes", sizes)
                wire = json.dumps(requests, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                self.assertNotIn(SKILL_ORIENTATION, wire)
                self.assertEqual(sha256(wire.encode()).hexdigest(), expected)

    def test_final_review_instructions_reach_converse_after_document_research(self):
        name = "diagnostic-investigation"
        result = self.skills(batch(native.search()),
                             batch(_tool("r", "document_read", {"source_id": SOURCE_ID})),
                             batch(activate("review", name)),
                             execution_settings=ExecutionSettings(mode="unbounded", prompt_caching=True))
        self.assertEqual(result["status"], "completed_empty", result.get("error"))
        self.assertEqual(result["inference_config"]["skills"]["activated"], [name])
        review, = result["inference_config"]["skills"]["calls"]
        self.assertEqual(review["round"], 3)
        self.assertEqual([e["kind"] for e in self.events
                          if e["kind"] in {"mcp_search", "mcp_read", "skill_activated", "bedrock_started"}],
                         ["bedrock_started", "mcp_search", "bedrock_started", "mcp_read",
                          "bedrock_started", "skill_activated", "bedrock_started"])
        instructions = Skill.from_content((approved_skills.ROOT / "skills" / name / "SKILL.md").read_text(),
                                          strict=True).instructions
        *before_activation, final_request = self.runtime.requests
        self.assertNotIn(json.dumps(instructions, ensure_ascii=False),
                         json.dumps(before_activation, ensure_ascii=False))
        tool_result = final_request["messages"][-1]["content"][0]["toolResult"]
        self.assertEqual(tool_result["toolUseId"], "review")
        self.assertEqual(tool_result["content"], [{"text": instructions}])

    def test_six_diagnoses_preserve_original_payloads_and_disable_cleanly(self):
        for scenario in load_v2_scenarios():
            original = deepcopy(scenario["e6_report"])
            with self.subTest(case=scenario["scenario_id"]):
                def request(**options):
                    runtime = _Runtime([native.final()])
                    result = self.invoke(runtime, report=scenario["e6_report"], **options)
                    self.assertEqual(result["status"], "completed_empty", result.get("error"))
                    return runtime.requests[0]
                baseline = request()
                guided = request(guidance_enabled=True)
                self.assertEqual(guided, request(orientation="guides"))
                skills = request(orientation="skills")
                self.assertEqual(baseline["messages"], skills["messages"])
                self.assertNotIn("guidance", json.loads(skills["messages"][0]["content"][0]["text"]))
                self.assertEqual(baseline, request(orientation="autonomous"))
                self.assertEqual(scenario["e6_report"], original)

    def test_only_approved_metadata_then_exact_selected_bodies_and_isolation(self):
        entries = json.loads((approved_skills.ROOT / "manifiesto.json").read_text())["archivos"]
        for entry in entries:
            with self.subTest(name=entry["name"]):
                result = self.skills(batch(activate("s", entry["name"])))
                self.assertEqual(result["status"], "completed_empty", result.get("error"))
                first, second = self.runtime.requests
                system = "".join(b.get("text","") for b in first["system"])
                self.assertTrue(system.startswith(SYSTEM_PROMPT))
                self.assertEqual(system.count("<skill>"), 7)
                self.assertNotIn("<location>", system)
                self.assertNotIn(str(approved_skills.ROOT), json.dumps(self.runtime.requests))
                self.assertEqual({t["toolSpec"]["name"] for t in first["toolConfig"]["tools"]},
                                 {"document_read", "document_search", "skills"})
                trace = result["inference_config"]["skills"]
                self.assertEqual(trace["available"], [e["name"] for e in entries])
                self.assertEqual(trace["activated"], [entry["name"]])
                for e in entries:
                    skill = Skill.from_content((approved_skills.ROOT / e["archivo"]).read_text(), strict=True)
                    self.assertIn(skill.description, system)
                    self.assertNotIn(skill.instructions, system)
                    if e == entry:
                        self.assertEqual(second["messages"][-1]["content"][0]["toolResult"]["content"],
                                         [{"text": skill.instructions}])
                call, = trace["calls"]
                self.assertEqual((call["round"], call["bytes"]), (1, entry["activacion_bytes"]))
                self.assertGreaterEqual(call["duration_ms"], 0)
                self.assertFalse(self.mcp.entered)
                self.assertEqual((result["queries"], result["sources"]), (0, []))
                self.assertEqual(result["context_breakdown"]["skill_context_bytes"],
                                 len(system.removeprefix(SYSTEM_PROMPT).encode()) + 380 + entry["activacion_bytes"])
        self.assertEqual(self.skills()["inference_config"]["skills"]["activated"], [])

    def test_mixed_batch_deduplication_and_query_budget(self):
        result = self.skills(batch(activate("s"), native.search(), activate("d"),
                                   _tool("r", "document_read", {"source_id": SOURCE_ID})),
                             batch(activate("d2"), activate("s2", "vector-storage")),
                             execution_settings=ExecutionSettings(mode="custom", max_queries=2))
        self.assertEqual(result["status"], "completed_empty", result.get("error"))
        self.assertEqual((result["queries"], result["rounds"]), (2, 3))
        self.assertEqual(len(result["sources"]), 1)
        trace = result["inference_config"]["skills"]
        self.assertEqual(trace["activated"], ["data-governance", "vector-storage"])
        self.assertEqual([e.get("reason") for e in trace["calls"]], [None, "AlreadyActivated", "AlreadyActivated", None])
        self.assertEqual([e["round"] for e in trace["calls"]], [1, 1, 2, 2])
        self.assertEqual([e["kind"] for e in self.events if e["kind"].startswith("skill_")],
                         ["skill_activated", "skill_rejected", "skill_rejected", "skill_activated"])
        results = self.runtime.requests[1]["messages"][-1]["content"]
        self.assertEqual([r["toolResult"]["toolUseId"] for r in results], ["s", "q1", "d", "r"])

    def test_rejected_arguments_are_never_echoed_or_sent_to_mcp(self):
        marker = "../../private@example.org"
        args = [{"skill_name": marker}, {"skill_name":"vector-storage", "path":marker}, {}, None, {"skill_name":[marker]}]
        result = self.skills(batch(*[_tool(f"s{i}", "skills", a) for i, a in enumerate(args)]))
        self.assertEqual(result["status"], "completed_empty", result.get("error"))
        self.assertEqual([r["reason"] for r in result["inference_config"]["skills"]["calls"]],
                         ["UnknownSkill"] + ["InvalidArguments"] * 4)
        self.assertNotIn(marker, json.dumps([result, self.events, self.runtime.requests]))
        self.assertFalse(self.mcp.entered)
        self.assertEqual(result["queries"], 0)

    def test_cache_usage_and_corrective_turn_cannot_activate_or_search(self):
        for enabled in (True, False):
            first = batch(activate("s"))
            if enabled:
                first["usage"].update(cacheReadInputTokens=100, cacheWriteInputTokens=200)
            result = self.skills(first, _response("end_turn", [{"text":"{}"}]),
                                 batch(activate("x", "vector-storage"), native.search()),
                                 execution_settings=ExecutionSettings(mode="unbounded", prompt_caching=enabled))
            self.assertEqual(result["status"], "completed_empty", result.get("error"))
            self.assertEqual(result["inference_config"]["skills"]["activated"], ["data-governance"])
            self.assertEqual(result["inference_config"]["skills"]["calls"][-1]["reason"], "CorrectionBlocked")
            self.assertFalse(self.mcp.entered)
            self.assertEqual(result["retries"], 2)
            self.assertTrue(all(bool(p) == enabled for p in result["inference_config"]["cache_points"]))
            self.assertEqual(result["usage_detail"]["input_tokens"], 40)
            if enabled:
                self.assertEqual(result["usage_detail"]["cache_read_input_tokens"], 100)
                self.assertEqual(result["usage_detail"]["cache_write_input_tokens"], 200)

    def test_tampering_fails_before_provider_and_never_discloses_paths(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "manifiesto.json"
            manifest.write_text("{}")
            with patch.object(approved_skills, "ROOT", root):
                result = self.skills()
                self.assertEqual(result["error"]["code"], "SkillIntegrityError")
                self.assertNotIn(tmp, json.dumps(result))
                self.assertFalse(self.runtime.requests)

    def test_cancel_and_round_limit_block_the_next_action(self):
        result = self.skills(batch(activate("s"), native.search()),
                             cancel_requested=lambda: any(e["kind"] == "skill_activated" for e in self.events))
        self.assertEqual(result["error"]["code"], "RecommendationCancelled")
        self.assertFalse(self.mcp.entered)
        result = self.skills(batch(activate("s")), execution_settings=ExecutionSettings(mode="custom", max_rounds=1))
        self.assertEqual(result["error"]["code"], "RecommendationRoundLimit")
        self.assertEqual(result["inference_config"]["skills"]["calls"], [])

    def test_replay_ids_and_hybrid_are_blocked(self):
        result = self.skills(batch(activate("s")), batch(activate("s", "vector-storage")))
        self.assertEqual(result["error"]["code"], "InvalidRecommendationOutput")
        self.assertEqual(result["inference_config"]["skills"]["activated"], ["data-governance"])
        with self.assertRaises(ValueError):
            self.skills(guidance_enabled=True)

    def test_external_tool_is_never_dispatched_or_counted_as_a_search(self):
        result = self.skills(batch(_tool("t", "retrieve_skill", {"url": "https://example.org/private"})))
        self.assertEqual(result["error"]["code"], "ToolNotAllowed")
        self.assertFalse(self.mcp.entered)
        self.assertEqual(result["inference_config"]["document_calls"], [])
        self.assertNotIn("example.org", json.dumps([result, self.events]))

    def test_repeated_rejected_rounds_stop_even_without_user_limits(self):
        result = self.skills(*(batch(activate(f"s{i}", "bad")) for i in range(3)),
                             execution_settings=ExecutionSettings(mode="unbounded"))
        self.assertEqual(result["error"]["code"], "SkillRecoveryLimit")
        self.assertEqual((result["rounds"], result["queries"]), (3, 0))

    def test_modified_file_or_symlink_fails_closed(self):
        import shutil
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "copy"
            shutil.copytree(approved_skills.ROOT, root)
            target = root / "skills" / "data-governance" / "SKILL.md"
            raw = target.read_bytes()
            target.write_bytes(raw[:-1] + b"!")
            with patch.object(approved_skills, "ROOT", root):
                self.assertEqual(self.skills()["error"]["code"], "SkillIntegrityError")
                target.unlink()
                target.symlink_to(approved_skills.ROOT / target.relative_to(root))
                self.assertEqual(self.skills()["error"]["code"], "SkillIntegrityError")
                self.assertFalse(self.runtime.requests)

    def test_skill_cannot_replace_a_citable_source(self):
        from test_mcp_output_validation import _Base
        fixture = _Base()
        fixture.setUp()
        invalid = fixture.payload(fixture.item(source_ids=["data-governance"]))
        result = self.skills(batch(activate("s")), _response("end_turn", [{"text":invalid}]), report=fixture.report)
        self.assertEqual(result["status"], "completed_empty", result.get("error"))
        self.assertEqual(result["retries"], 1)
        self.assertIn("source_ids", result["attempts"][1]["validation_error"]["field"])
        self.assertEqual(result["sources"], [])

    def test_activated_context_counts_toward_next_request_limit(self):
        from backend.recommendations.execution import TECHNICAL
        first = self.skills()
        cap = first["context_breakdown"]["request_body_bytes"] + 100
        with patch.dict(TECHNICAL, max_message_bytes=cap):
            result = self.skills(batch(activate("s")))
        self.assertEqual(result["error"]["code"], "RecommendationContextLimit")
        self.assertEqual(result["rounds"], 1)
        self.assertEqual(result["inference_config"]["skills"]["activated"], ["data-governance"])
        self.assertEqual(result["context_breakdown"]["skill_instructions_bytes"], 0)

"""Offline invariants of the initial diagnostic message."""
from copy import deepcopy
from hashlib import sha256
from unittest import TestCase

from backend.recommendations.evidence_adapter import adapt_e6_report, assert_no_sensitive_leaks
from backend.recommendations.mcp_context import payload_text
from backend.recommendations.mcp_e6_adapter import prepare_e6_input
from backend.recommendations.execution import ExecutionSettings
from scenarios import load_v2_scenarios
from test_e6_evidence import fixture_scan
from test_f32_evidence_survival import _build_full_18_measurement_report


class ContextTests(TestCase):
    def test_controlled_cases_preserve_evidence_indicators_and_architecture(self):
        reports = [s["e6_report"] for s in load_v2_scenarios()]
        reports.append(_build_full_18_measurement_report())
        reports.extend(fixture_scan("MANAGED", **opts)[0] for opts in (
            {"opt_in": False}, {"object_listing_denied": True}, {"partial": True}))
        for report in reports:
            with self.subTest(scan=report["scan_id"]):
                original = deepcopy(report)
                base = adapt_e6_report(report)
                case = prepare_e6_input(report, guidance_enabled=True, origin="synthetic_scenario")
                p = case.payload
                self.assertEqual(report, original)
                self.assertEqual(case.reference_map, base.reference_map)
                self.assertEqual(p["architecture"], base.payload["architecture"])
                self.assertEqual(p["limitations"], base.payload["limitations"])
                self.assertEqual(p.get("omitted_operations"), base.payload.get("omitted_operations"))
                self.assertEqual(len(p["measurement_results"]), len(report["measurements"]))
                self.assertEqual([{k: v for k, v in r.items() if k != "evidence_refs"} for r in p["resources"]],
                                 base.payload["resources"])
                detail = {e["evidence_ref"] for e in p["evidence"]}
                for before, after in zip(base.payload["facts"], p["facts"], strict=True):
                    self.assertEqual({k: v for k, v in before.items()
                                      if k not in ("limitations", "reason_codes") or v}, after)
                    self.assertTrue(set(after["evidence_refs"]) <= detail)
                for section in ("resources", "architecture", "measurement_results"):
                    for item in p[section]:
                        self.assertTrue(set(item.get("evidence_refs", [])) <= detail)
                assert_no_sensitive_leaks(p, report)

    def test_distinguishes_operational_coverage_and_exclusive_links(self):
        report = fixture_scan("MANAGED")[0]
        rows = report["evidence"]
        def append(**fields):
            ref = f"extra-{len(rows)}"
            rows.append({**rows[0], "evidence_id": ref, "scope_refs": [], **fields})
            return ref
        for _ in range(100):
            append(request_summary={"private": "never-export-me"})
        resource = append()
        report["resources"][0]["evidence_refs"].append(resource)
        measurement = report["measurements"][0]
        aggregate = append()
        measurement["evidence_refs"].append(aggregate)
        indicator = append()
        measurement["units"][0]["indicators"][0]["evidence_refs"].append(indicator)
        nested = append()
        measurement["units"][0]["facts"]["nested"] = {"evidence_refs": [nested]}
        scoped = append(scope_refs=[report["resources"][0]["resource_id"]])
        denied = [append(outcome="access_denied", error_code="AccessDenied") for _ in range(2)]
        partial = append(pagination_complete=False, sample_size=0)
        case = prepare_e6_input(report)
        p, stats = case.payload, case.context_preparation
        self.assertEqual(p, prepare_e6_input(report).payload)
        self.assertEqual(stats["original"], stats["sent"] + stats["compacted"] + stats["excluded"])
        self.assertGreaterEqual(stats["excluded"], 100)
        self.assertLess(stats["after_bytes"], stats["before_bytes"])
        for name in ("before", "after"):
            self.assertEqual(stats[name + "_bytes"], sum(stats[name + "_components"].values()))
        self.assertEqual(stats["sha256"], sha256(payload_text(p).encode()).hexdigest())
        self.assertNotIn("never-export-me", payload_text(p))
        ids = case.reference_map.evidence_by_ref
        self.assertTrue({resource, aggregate, indicator, nested, scoped} <= {ids[e["evidence_ref"]] for e in p["evidence"]})
        self.assertIn(resource, [ids[r] for r in p["resources"][0]["evidence_refs"]])
        self.assertIn(aggregate, [ids[r] for r in p["measurement_results"][0]["evidence_refs"]])
        groups = p["query_coverage"]
        group = next(g for g in groups if g.get("error_code") == "AccessDenied")
        self.assertEqual([ids[r] for r in group["source_evidence_refs"]], denied)
        page = next(g for g in groups if g.get("pagination_complete") is False)
        self.assertEqual(page["sample_size"], 0)
        self.assertIn(partial, [ids[r] for r in page["source_evidence_refs"]])
        allowed = set().union(*case.reference_map.finding_evidence_refs.values())
        self.assertTrue(allowed.isdisjoint(group["source_evidence_refs"]))

    def test_sonnet_output_limits(self):
        model = "us.anthropic.claude-sonnet-5-5"
        for settings, expected in ((ExecutionSettings(mode="unbounded"), 128000),
                                   (ExecutionSettings(mode="custom"), 128000),
                                   (ExecutionSettings(mode="custom", max_output_tokens=9876), 9876),
                                   (ExecutionSettings(), 4096)):
            self.assertEqual(settings.effective(model)["effective_max_output_tokens"], expected)
        with self.assertRaises(ValueError):
            ExecutionSettings(mode="custom", max_output_tokens=128001).effective(model)
        self.assertIsNone(ExecutionSettings(mode="unbounded").effective("unverified")["effective_max_output_tokens"])

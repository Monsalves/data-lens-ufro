"""Synthetic contract tests for per-run recommendation execution settings."""

from unittest import TestCase
from unittest.mock import patch

from pydantic import ValidationError

from backend.recommendations.execution import DEFAULTS, TECHNICAL, ExecutionSettings


class ExecutionSettingsTests(TestCase):
    def test_default_settings_preserve_current_recommendation_limits(self):
        settings = ExecutionSettings()

        effective = settings.effective()
        self.assertEqual({key: effective[key] for key in DEFAULTS}, DEFAULTS)
        self.assertEqual({key: effective[key] for key in TECHNICAL}, TECHNICAL)
        self.assertEqual(effective["provider"], {
            "max_context_tokens": None,
            "max_output_tokens": None,
            "inference_timeout_seconds": None,
            "source_url": None,
        })
        self.assertEqual(effective["effective_max_output_tokens"], 4096)
        self.assertEqual(effective["effective_read_timeout_seconds"], 10)
        self.assertIn("technical_guards", effective)

    def test_custom_limits_allow_more_than_six_queries_and_five_rounds(self):
        settings = ExecutionSettings(
            mode="custom", max_rounds=12, max_queries=18, max_seconds=180,
            max_total_tokens=128_000, max_estimated_cost_usd=None,
            read_timeout_seconds=600, max_output_tokens=8192,
        )

        effective = settings.effective("unknown.synthetic-model")
        self.assertEqual(effective["max_rounds"], 12)
        self.assertEqual(effective["max_queries"], 18)
        self.assertEqual(effective["read_timeout_seconds"], 600)
        self.assertEqual(effective["max_output_tokens"], 8192)
        self.assertEqual(effective["effective_max_output_tokens"], 8192)
        self.assertEqual(effective["effective_read_timeout_seconds"], 600)

    def test_custom_nulls_remove_only_the_selected_user_limits(self):
        settings = ExecutionSettings(
            mode="custom",
            max_rounds=12,
            max_queries=None,
            max_seconds=180,
            max_total_tokens=128_000,
            max_estimated_cost_usd=None,
            read_timeout_seconds=60,
            max_output_tokens=None,
        )

        effective = settings.effective()
        self.assertEqual(effective["max_rounds"], 12)
        self.assertIsNone(effective["max_queries"])
        self.assertEqual(effective["max_seconds"], 180)
        self.assertEqual(effective["max_total_tokens"], 128_000)
        self.assertIsNone(effective["max_estimated_cost_usd"])
        self.assertEqual(effective["read_timeout_seconds"], 60)
        self.assertIsNone(effective["max_output_tokens"])
        self.assertIsNone(effective["effective_max_output_tokens"])
        self.assertEqual(effective["effective_read_timeout_seconds"], 60)

    def test_unbounded_removes_user_ceilings_but_retains_technical_guards(self):
        settings = ExecutionSettings(mode="unbounded")

        effective = settings.effective()
        for key in DEFAULTS:
            self.assertIsNone(effective[key], key)
        self.assertIsNone(effective["effective_max_output_tokens"])
        for key, value in TECHNICAL.items():
            self.assertEqual(effective[key], value, key)
        self.assertEqual(effective["mcp_request_timeout_seconds"], 60)

    def test_documented_provider_limits_are_exposed_and_restrict_custom_output(self):
        provider = {
            "max_context_tokens": 200_000,
            "max_output_tokens": 2_048,
            "inference_timeout_seconds": 45,
            "source_url": "https://provider.example/models/fixture",
        }
        with patch('backend.recommendations.execution.public_model_limits', return_value=provider):
            default = ExecutionSettings().effective("fixture.model")
            self.assertEqual(default["provider"], provider)
            self.assertEqual(default["effective_max_output_tokens"], 2_048)
            self.assertEqual(default["effective_read_timeout_seconds"], 10)
            custom = ExecutionSettings(mode="custom", max_output_tokens=1024).effective("fixture.model")
            self.assertEqual(custom["effective_max_output_tokens"], 1024)
            self.assertEqual(custom["effective_read_timeout_seconds"], 45)
            with self.assertRaises(ValueError):
                ExecutionSettings(mode="custom", max_output_tokens=2049).effective("fixture.model")

    def test_known_model_capabilities_are_verified_and_unknown_models_stay_unknown(self):
        known = ExecutionSettings().effective("us.anthropic.claude-haiku-4-5-20251001-v1:0")
        self.assertEqual(known["provider"]["max_context_tokens"], 200_000)
        self.assertEqual(known["provider"]["max_output_tokens"], 64_000)
        self.assertEqual(known["provider"]["inference_timeout_seconds"], 3600)
        self.assertTrue(known["provider"]["source_url"].startswith("https://docs.aws.amazon.com/bedrock/"))
        self.assertEqual(known["effective_max_output_tokens"], 4096)
        self.assertEqual(known["effective_read_timeout_seconds"], 10)

        unknown = ExecutionSettings(mode="custom", read_timeout_seconds=None).effective("unknown.model")
        self.assertEqual(unknown["provider"], {
            "max_context_tokens": None, "max_output_tokens": None,
            "inference_timeout_seconds": None, "source_url": None,
        })
        self.assertIsNone(unknown["effective_read_timeout_seconds"])

    def test_invalid_or_non_finite_limits_are_rejected(self):
        invalid = [
            {"mode": "unexpected"},
            {"mode": "custom", "max_rounds": 0},
            {"mode": "custom", "max_queries": -1},
            {"mode": "custom", "max_seconds": float("nan")},
            {"mode": "custom", "max_estimated_cost_usd": float("inf")},
            {"mode": "custom", "max_output_tokens": 0},
            {"mode": "custom", "max_rounds": True},
            {"mode": "custom", "unknown_limit": 2},
        ]

        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                ExecutionSettings.model_validate(payload)

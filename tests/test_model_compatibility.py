"""Model compatibility and pricing, checked against the published AWS model cards and Price List.

Sources: Bedrock model cards for Claude Haiku 5.5 / Haiku 4.5 / Sonnet 5.5, the Claude effort documentation and
the AWS Price List API (AmazonBedrockFoundationModels, AmazonBedrock), consulted on 2026-12-12.
"""

from unittest import TestCase

from backend.recommendations.inference import (
    InferenceConfig, OperationError, _build_output_config, describe_model_capabilities, detect_inference_mode,
)
from backend.recommendations.mcp_capabilities import (
    prompt_cache_support, public_model_limits, supports_mcp_structured_output,
)
from backend.recommendations.telemetry import (
    AttemptTelemetry, calculate_cost_estimate, calculate_tiered_cost_estimate, lookup_pricing_rate,
)

HAIKU_55 = "global.anthropic.claude-haiku-5-5"
HAIKU_45 = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
NOVA_LITE = "us.amazon.nova-lite-v1:0"


def _attempt(number, input_tokens, output_tokens, *, read=0, write=0, model_id=HAIKU_55):
    return AttemptTelemetry(
        attempt_number=number, model_id=model_id, region="us-east-1",
        inference_mode="cross_region_inference_profile", input_tokens=input_tokens, output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens + read + write, cache_read_input_tokens=read,
        cache_write_input_tokens=write, usage_status="measured", status="succeeded")


class EffortCapabilityTests(TestCase):
    def test_effort_is_limited_to_documented_models(self):
        capable = ("global.anthropic.claude-haiku-5-5", "au.anthropic.claude-haiku-5-5",
                   "us.anthropic.claude-sonnet-5-5", "anthropic.claude-sonnet-4-6",
                   "anthropic.claude-opus-4-5-20251101-v1:0")
        incapable = (HAIKU_45, "us.anthropic.claude-sonnet-4-20250514-v1:0",
                     "anthropic.claude-sonnet-4-5-20250929-v1:0", "anthropic.claude-opus-4-1-20250805-v1:0",
                     "us.anthropic.claude-3-7-sonnet-20250219-v1:0", NOVA_LITE)
        for model_id in capable:
            with self.subTest(model_id=model_id):
                self.assertTrue(describe_model_capabilities(model_id)["supports_effort"])
        for model_id in incapable:
            with self.subTest(model_id=model_id):
                self.assertFalse(describe_model_capabilities(model_id)["supports_effort"])

    def test_request_with_effort_is_rejected_locally_for_haiku_45_and_built_for_haiku_55(self):
        low = InferenceConfig(profile="p", region="us-east-1", model_id=HAIKU_55, effort="low")
        self.assertEqual(_build_output_config(low, None), {"effort": "low"})
        rejected = InferenceConfig(profile="p", region="us-east-1", model_id=HAIKU_45, effort="low")
        with self.assertRaises(OperationError) as error:
            _build_output_config(rejected, None)
        self.assertEqual(error.exception.code, "IncompatibleInferenceParameter")

    def test_every_geographic_prefix_of_haiku_55_is_an_inference_profile(self):
        for prefix in ("us", "ca", "eu", "au", "jp", "global"):
            with self.subTest(prefix=prefix):
                self.assertEqual(detect_inference_mode(f"{prefix}.anthropic.claude-haiku-5-5"),
                                 "cross_region_inference_profile")
                self.assertTrue(supports_mcp_structured_output(f"{prefix}.anthropic.claude-haiku-5-5"))


class LimitsAndCachingTests(TestCase):
    def test_haiku_limits_follow_the_model_cards(self):
        five = public_model_limits(HAIKU_55)
        self.assertEqual((five["max_context_tokens"], five["max_output_tokens"]), (1_000_000, 128_000))
        four = public_model_limits(HAIKU_45)
        self.assertEqual((four["max_context_tokens"], four["max_output_tokens"]), (200_000, 64_000))
        self.assertEqual(public_model_limits(NOVA_LITE)["max_output_tokens"], 10_000)

    def test_explicit_caching_minimums_differ_by_model(self):
        self.assertEqual(prompt_cache_support(HAIKU_55)["min_tokens"], 512)
        self.assertEqual(prompt_cache_support(HAIKU_45)["min_tokens"], 4096)
        nova = prompt_cache_support(NOVA_LITE)
        self.assertNotIn("tools", nova["fields"])
        self.assertEqual(nova["max_cached_tokens"], 20000)
        self.assertIsNone(prompt_cache_support("us.anthropic.claude-sonnet-4-20250514-v1:0"))


class PricingTests(TestCase):
    def test_haiku_55_rates_for_global_and_regional_profiles(self):
        expected = {
            "global.anthropic.claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01, 0.50, 2.50),
            "us.anthropic.claude-haiku-5-5": (0.11, 0.55, 0.1375, 0.011, 0.55, 2.75),
        }
        for model_id, (inp, out, write, read, long_inp, long_out) in expected.items():
            with self.subTest(model_id=model_id):
                rate = lookup_pricing_rate(model_id, "us-east-1")
                self.assertEqual((rate["input_per_1m"], rate["output_per_1m"], rate["cache_write_per_1m"],
                                  rate["cache_read_per_1m"]), (inp, out, write, read))
                long = lookup_pricing_rate(model_id, "us-east-1", tier="long_context")
                self.assertEqual((long["input_per_1m"], long["output_per_1m"]), (long_inp, long_out))
        eu = lookup_pricing_rate("eu.anthropic.claude-haiku-5-5", "eu-west-1")
        self.assertEqual(eu["input_per_1m"], 0.11)
        self.assertIsNone(lookup_pricing_rate("us.anthropic.claude-haiku-5-5", "eu-west-1"))

    def test_models_without_a_long_context_tier_keep_the_flat_rate(self):
        self.assertIsNone(lookup_pricing_rate(HAIKU_45, "us-east-1", tier="long_context"))
        self.assertIsNone(calculate_tiered_cost_estimate(
            [_attempt(1, 1000, 100, model_id=HAIKU_45)], model_id=HAIKU_45, region="us-east-1"))

    def test_each_request_is_priced_in_its_own_context_tier(self):
        small = _attempt(1, 20_000, 2_000)
        large = _attempt(2, 150_000, 4_000)
        cached = _attempt(3, 10_000, 1_000, read=95_000)  # 105K prompt tokens: long-context tier
        cost = calculate_tiered_cost_estimate([small, large, cached], model_id=HAIKU_55, region="us-east-1")
        standard = (20_000 * 0.10 + 2_000 * 0.50) / 1e6
        long = ((150_000 + 10_000) * 0.50 + (4_000 + 1_000) * 2.50 + 95_000 * 0.05) / 1e6
        self.assertAlmostEqual(cost["estimated_cost_usd"], standard + long, places=6)
        self.assertEqual(cost["context_tiers"]["standard"]["requests"], 1)
        self.assertEqual(cost["context_tiers"]["long_context"]["requests"], 2)
        flat = calculate_cost_estimate({"input_tokens": 180_000, "output_tokens": 7_000,
                                        "cache_read_input_tokens": 95_000, "usage_status": "measured"},
                                       model_id=HAIKU_55, region="us-east-1")
        self.assertLess(flat["estimated_cost_usd"], cost["estimated_cost_usd"])

    def test_projection_above_the_threshold_uses_long_context_rates(self):
        projection = {"input_tokens": 120_000, "output_tokens": 10_000}
        cost = calculate_tiered_cost_estimate([], model_id=HAIKU_55, region="us-east-1", projection=projection)
        self.assertAlmostEqual(cost["estimated_cost_usd"], (120_000 * 0.50 + 10_000 * 2.50) / 1e6, places=6)

    def test_nova_lite_cache_tokens_are_priced_instead_of_blocking_the_estimate(self):
        cost = calculate_cost_estimate({"input_tokens": 1000, "output_tokens": 100,
                                        "cache_read_input_tokens": 20_000, "cache_write_input_tokens": 3000,
                                        "usage_status": "measured"}, model_id=NOVA_LITE, region="us-east-1")
        self.assertEqual(cost["status"], "calculated")
        self.assertAlmostEqual(cost["estimated_cost_usd"], (1000 * 0.06 + 100 * 0.24 + 20_000 * 0.015) / 1e6,
                               places=6)

    def test_haiku_45_regional_premium_matches_the_price_list(self):
        self.assertEqual(lookup_pricing_rate(HAIKU_45, "us-east-1")["input_per_1m"], 1.1)
        self.assertEqual(lookup_pricing_rate("global.anthropic.claude-haiku-4-5-20251001-v1:0",
                                             "us-east-1")["output_per_1m"], 5.0)

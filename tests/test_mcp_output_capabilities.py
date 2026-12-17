from unittest import TestCase

from backend.recommendations.mcp_capabilities import public_model_limits, supports_mcp_structured_output


class StructuredOutputCapabilityTests(TestCase):
    def test_documented_model_ids_and_aws_managed_profiles(self):
        for model_id in (
            "anthropic.claude-sonnet-5-5",
            "us.anthropic.claude-sonnet-5-5",
            "global.anthropic.claude-sonnet-5-5",
            "jp.anthropic.claude-sonnet-4-6",
            "in.anthropic.claude-haiku-4-5-20251001-v1:0",
            "arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-sonnet-4-5-20250929-v1:0",
            "arn:aws:bedrock:us-east-1:000000000000:inference-profile/us.anthropic.claude-sonnet-5",
        ):
            with self.subTest(model_id=model_id):
                self.assertTrue(supports_mcp_structured_output(model_id))

    def test_unknown_or_unsupported_model_ids_use_text_fallback(self):
        for model_id in (
            None,
            "us.anthropic.claude-sonnet-4-20250514-v1:0",
            "us.amazon.nova-pro-v1:0",
            "us.anthropic.claude-sonnet-5-5-unverified",
            "ca.anthropic.claude-sonnet-unknown",
            "arn:aws:bedrock:us-east-1:000000000000:application-inference-profile/us.anthropic.claude-sonnet-5-5",
            "arn:aws:bedrock:us-east-1:000000000000:provisioned-model/anthropic.claude-sonnet-5-5",
        ):
            with self.subTest(model_id=model_id):
                self.assertFalse(supports_mcp_structured_output(model_id))

    def test_geo_profile_uses_the_same_published_limits(self):
        self.assertEqual(
            public_model_limits("ca.anthropic.claude-sonnet-5-5"),
            public_model_limits("anthropic.claude-sonnet-5-5"),
        )

"""Verified provider limits and explicit local transport/retention policies.

Unknown model capabilities stay null; never infer numeric limits from model names.
"""
import re

LOCAL_REQUEST_MAX_BYTES = 16 * 1024 * 1024
# MongoDB's document ceiling also bounds in-memory retained orchestration data.
# Persistence separately checks the complete BSON envelope before storing it.
MAX_RETAINED_BYTES = 16 * 1024 * 1024
MCP_REQUEST_TIMEOUT_SECONDS = 60
MCP_TIMEOUT_SOURCE = "https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle#timeouts"
MONGO_DOCUMENT_SOURCE = "https://www.mongodb.com/docs/manual/reference/limits/#bson-document-size"
NOVA_MODELS_SOURCE = "https://docs.aws.amazon.com/nova/latest/userguide/what-is-nova.html"
STRUCTURED_OUTPUT_RECOMMENDED_READ_TIMEOUT_SECONDS = 120

# Exact IDs only (regional inference-profile prefixes may wrap these IDs).
_CARDS = "https://docs.aws.amazon.com/bedrock/latest/userguide/"
# AWS model cards confirm Converse and structured outputs on bedrock-runtime:
# https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards-anthropic.html
_STRUCTURED_OUTPUT_MODELS = frozenset({
    "anthropic.claude-haiku-4-5-20251001-v1:0",
    "anthropic.claude-haiku-5-5",
    "anthropic.claude-sonnet-4-5-20250929-v1:0",
    "anthropic.claude-sonnet-4-6",
    "anthropic.claude-sonnet-5",
    "anthropic.claude-sonnet-5-5",
})
# Explicit prompt caching as published in each model card and in
# https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html. Models absent from this table are
# "unverified": the engine does not claim support for them. Haiku 4.5 needs 4,096 tokens per checkpoint, so a
# shorter prefix is silently not cached; Nova Lite caches at most 20K tokens and accepts no checkpoint in tools.
PROMPT_CACHE_MODELS = {
    "anthropic.claude-haiku-4-5-20251001-v1:0": {
        "min_tokens": 4096, "max_checkpoints": 4, "fields": ("system", "messages", "tools"), "ttl": ("5m", "1h")},
    "anthropic.claude-haiku-5-5": {
        "min_tokens": 512, "max_checkpoints": 4, "fields": ("system", "messages", "tools"), "ttl": ("5m", "1h")},
    "anthropic.claude-sonnet-5-5": {
        "min_tokens": 512, "max_checkpoints": 4, "fields": ("system", "messages", "tools"), "ttl": ("5m", "1h")},
    "amazon.nova-lite-v1:0": {
        "min_tokens": 1000, "max_checkpoints": 4, "fields": ("system", "messages"), "ttl": ("5m",),
        "max_cached_tokens": 20000},
}
MODEL_LIMITS = {
    "anthropic.claude-sonnet-4-20250514-v1:0": {
        "max_context_tokens": 200000, "max_output_tokens": 64000,
        "inference_timeout_seconds": 3600,
        "source_url": _CARDS + "model-card-anthropic-claude-sonnet-4.html"},
    "anthropic.claude-haiku-4-5-20251001-v1:0": {
        "max_context_tokens": 200000, "max_output_tokens": 64000,
        "inference_timeout_seconds": 3600,
        "source_url": _CARDS + "model-card-anthropic-claude-haiku-4-5.html"},
    "anthropic.claude-sonnet-5-5": {
        "max_context_tokens": 1000000, "max_output_tokens": 128000,
        "source_url": _CARDS + "model-card-anthropic-claude-sonnet-5-5.html"},
    "anthropic.claude-haiku-5-5": {
        "max_context_tokens": 1000000, "max_output_tokens": 128000,
        "source_url": _CARDS + "model-card-anthropic-claude-haiku-5-5.html"},
    "anthropic.claude-3-5-haiku-20241022-v1:0": {
        "max_context_tokens": 200000,
        "source_url": "https://docs.aws.amazon.com/us_en/bedrock/latest/userguide/model-card-anthropic-claude-3-5-haiku.html"},
    "anthropic.claude-3-7-sonnet-20250219-v1:0": {
        "max_output_tokens": 64000,
        "inference_timeout_seconds": 3600,
        "source_url": "https://aws.amazon.com/blogs/aws/anthropics-claude-3-7-sonnet-the-first-hybrid-reasoning-model-is-now-available-in-amazon-bedrock/"},
    **{f"amazon.nova-{name}-v1:0": {"max_context_tokens": context, "max_output_tokens": 10000,
        "inference_timeout_seconds": 3600, "source_url": NOVA_MODELS_SOURCE}
        for name, context in (("micro", 128000), ("lite", 300000), ("pro", 300000), ("premier", 1000000))},
}


def _base_model_id(model_id: str | None) -> str:
    canonical = re.sub(r"^arn:aws(?:-[a-z0-9-]+)?:bedrock:[a-z0-9-]+:(?:[0-9]{12})?:"
                       r"(?:foundation-model|inference-profile)/", "", model_id or "")
    return re.sub(r"^(?:us|eu|ap|apac|ca|au|jp|in|sa|me|af|il|global)\.", "", canonical)


def supports_mcp_structured_output(model_id: str | None) -> bool:
    """Recognize documented models, including their AWS-managed inference profiles."""
    return _base_model_id(model_id) in _STRUCTURED_OUTPUT_MODELS


def prompt_cache_support(model_id: str | None) -> dict | None:
    """Documented explicit-caching limits, or None when the model is not verified for caching."""
    row = PROMPT_CACHE_MODELS.get(_base_model_id(model_id))
    return dict(row) if row else None


def public_model_limits(model_id=None):
    return {"max_context_tokens": None, "max_output_tokens": None,
            "inference_timeout_seconds": None, "source_url": None,
            **MODEL_LIMITS.get(_base_model_id(model_id), {})}

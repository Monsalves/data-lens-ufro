"""Default configuration and documented reasoning parameters for recommendations."""

import json
from pathlib import Path
from typing import Literal

from backend.recommendations.inference import OperationError
from backend.recommendations.mcp_capabilities import _base_model_id, prompt_cache_support

ORIENTATION = "autonomous_optimized"
DEFAULTS = json.loads((Path(__file__).parent / "artifacts/autonomous_defaults.json").read_text())
Effort = Literal["low", "medium", "high"]

# Only documented model IDs and Bedrock-managed profiles inherit these capabilities.
# https://docs.aws.amazon.com/bedrock/latest/userguide/claude-messages-adaptive-thinking.html
_ADAPTIVE_CLAUDE = frozenset({
    "anthropic.claude-haiku-5-5", "anthropic.claude-sonnet-5-5", "anthropic.claude-opus-5-5",
    "anthropic.claude-sonnet-5", "anthropic.claude-sonnet-4-6", "anthropic.claude-opus-4-6",
})
# https://docs.aws.amazon.com/nova/latest/nova2-userguide/using-converse-api.html
_NOVA = frozenset({"amazon.nova-2-lite-v1:0", "amazon.nova-lite-1-5-v1:0"})


def reasoning_capabilities(model_id):
    base = _base_model_id(model_id)
    levels = ["low", "medium", "high"] if base in _ADAPTIVE_CLAUDE or base in _NOVA else []
    return {"levels": levels, "default": DEFAULTS["reasoning_effort"] if levels else None}


def effective_effort(model_id, requested):
    capability = reasoning_capabilities(model_id)
    if requested is not None and requested not in capability["levels"]:
        raise OperationError("IncompatibleInferenceParameter",
                             "El modelo seleccionado no admite el esfuerzo de razonamiento solicitado.", 422)
    return requested or capability["default"]


def reasoning_fields(model_id, effort):
    if effort is None:
        return None
    if _base_model_id(model_id) in _NOVA:
        return {"reasoningConfig": {"type": "enabled", "maxReasoningEffort": effort}}
    return {"thinking": {"type": "adaptive"}, "output_config": {"effort": effort}}


def configuration(model_id, settings, *, reasoning_effort=None, documentation_mcp=None,
                  review_enabled=False, verifier_model_id=None, verifier_effort=None):
    selected = {
        "model_id": model_id,
        "reasoning_effort": reasoning_effort,
        "documentation_mcp": documentation_mcp,
        "review_enabled": review_enabled,
        "verifier_model_id": verifier_model_id,
        "verifier_effort": verifier_effort,
        "prompt_caching": settings.prompt_caching,
    }
    effective = {
        **selected,
        "reasoning_effort": effective_effort(model_id, reasoning_effort),
        "documentation_mcp": documentation_mcp or DEFAULTS["documentation_mcp"],
        "prompt_caching": settings.prompt_caching and prompt_cache_support(model_id) is not None,
    }
    if review_enabled:
        reviewer = verifier_model_id or DEFAULTS["verifier_model_id"]
        effective.update(verifier_model_id=reviewer, verifier_effort=effective_effort(reviewer, verifier_effort))
    return {"requested_configuration": selected, "effective_configuration": effective}

"""Common sanitized input contract for the autonomous recommendation engine."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping

if TYPE_CHECKING:
    from backend.recommendations.evidence_adapter import AdaptedCase, ReferenceMap


@dataclass(frozen=True)
class RecommendationInput:
    """Sanitized diagnosis and the case-specific metadata needed by the engine."""

    payload: dict[str, Any]
    measurement_definitions: dict[str, str]
    guidance: dict[str, str]
    reference_map: ReferenceMap
    original_report: Mapping[str, Any]
    guidance_version: str
    context_preparation: dict[str, Any] | None = None
    adapter_version: str | None = None
    full_diagnostic: dict[str, Any] | None = None


def recommendation_input_from_adapted(
    adapted: AdaptedCase,
    *,
    measurement_definitions: Mapping[str, str],
    guidance: Mapping[str, str] | None = None,
    original_report: Mapping[str, Any] | None = None,
    guidance_version: str = "none",
) -> RecommendationInput:
    """Create the engine contract from any compatible sanitized adapter output."""
    definitions = dict(measurement_definitions)
    selected_guidance = dict(guidance or {})
    payload = deepcopy(adapted.payload)
    payload["measurement_definitions"] = definitions
    if selected_guidance:
        payload["guidance"] = selected_guidance
    return RecommendationInput(
        payload=payload,
        measurement_definitions=definitions,
        guidance=selected_guidance,
        reference_map=adapted.reference_map,
        original_report=original_report or {},
        guidance_version=guidance_version,
        adapter_version=(adapted.adapter_audit or {}).get("evidence_adapter_version"),
    )

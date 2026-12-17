"""Telemetry aggregation, Amazon Bedrock cost estimation, and safe experimental export (R13 / R14)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import csv
from dataclasses import asdict, dataclass
import io
import json
import math
from pathlib import Path
import re
from typing import Any, Literal


DEFAULT_PRICING_PATH = Path(__file__).resolve().parent / "artifacts" / "bedrock_pricing_v1.0.json"

EXPORT_CSV_COLUMNS: tuple[str, ...] = (
    "experiment_id",
    "created_at",
    "mode",
    "source_type",
    "scan_id",
    "scenario_id",
    "corpus_version",
    "uses_unapproved_artifacts",
    "prompt_version",
    "schema_version",
    "model_id",
    "region",
    "inference_mode",
    "status",
    "recommendations_count",
    "estimated_input_tokens",
    "real_input_tokens",
    "real_output_tokens",
    "real_total_tokens",
    "usage_status",
    "estimated_cost_usd",
    "cost_status",
    "latency_ms",
    "retries",
    "stop_reason",
    "error_code",
)

_USAGE_STATUSES = frozenset({"measured", "partial", "unknown"})
_ATTEMPT_STATUSES = frozenset({"succeeded", "validation_failed", "invocation_failed"})
_INFERENCE_PROFILE_PREFIX_RE = re.compile(r"^(?:us|eu|ap|apac|ca|au|jp|in|sa|me|af|il|global)\.", re.IGNORECASE)
_CANONICAL_VERSION_SUFFIX_RE = re.compile(r"(?:-[0-9]{8}(?:-v[0-9]+(?::[0-9]+)?)?|-v[0-9]+(?::[0-9]+)?|:[0-9]+)")

_SENSITIVE_EXACT_KEYS = frozenset({
    "credentials",
    "credential",
    "secret",
    "secrets",
    "token",
    "tokens",
    "access_key",
    "access_key_id",
    "secret_access_key",
    "session_token",
    "aws_access_key_id",
    "aws_secret_access_key",
    "aws_session_token",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "client_secret",
    "private_key",
    "authorization",
    "bearer",
    "raw_prompt",
    "raw_response",
    "system_prompt",
    "user_prompt",
    "prompt_text",
    "raw_messages",
    "raw_report",
    "raw_snapshot",
})

_SENSITIVE_KEY_FRAGMENT_RE = re.compile(
    r"(?:secret|password|passwd|credential|private_key|access_key|session_token|api_key|"
    r"raw_prompt|raw_response|system_prompt|user_prompt|authorization|bearer)",
    re.IGNORECASE,
)

_SECRET_VALUE_RE = re.compile(
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?i:\bBearer\s+\S+)|"
    r"(?i:\b(?:secret[_ -]?access[_ -]?key|session[_ -]?token|password|client[_ -]?secret|api[_ -]?key)\s*[:=]\s*\S+)"
)


def _is_non_negative_int(value: Any) -> bool:
    return type(value) is int and value >= 0


def _is_positive_int(value: Any) -> bool:
    return type(value) is int and value > 0


@dataclass(frozen=True)
class AttemptTelemetry:
    """Telemetry captured for a single model invocation attempt."""

    attempt_number: int
    model_id: str | None
    region: str | None
    inference_mode: str | None
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    cache_read_input_tokens: int | None = None
    cache_write_input_tokens: int | None = None
    usage_status: Literal["measured", "partial", "unknown"] = "unknown"
    latency_ms: int | None = None
    stop_reason: str | None = None
    status: Literal["succeeded", "validation_failed", "invocation_failed"] = "invocation_failed"
    error_code: str | None = None
    error_message: str | None = None
    is_retry: bool = False
    validation_error: dict[str, Any] | None = None
    estimated_cost_usd: float | None = None

    def __post_init__(self) -> None:
        if not _is_positive_int(self.attempt_number):
            raise ValueError("attempt_number debe ser un entero positivo.")
        if self.usage_status not in _USAGE_STATUSES:
            raise ValueError("usage_status debe ser 'measured', 'partial' o 'unknown'.")
        if self.status not in _ATTEMPT_STATUSES:
            raise ValueError("status debe ser 'succeeded', 'validation_failed' o 'invocation_failed'.")
        if type(self.is_retry) is not bool:
            raise ValueError("is_retry debe ser booleano.")
        for field_name in (
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "cache_read_input_tokens",
            "cache_write_input_tokens",
            "latency_ms",
        ):
            value = getattr(self, field_name)
            if value is not None and not _is_non_negative_int(value):
                raise ValueError(f"{field_name} debe ser None o un entero no negativo.")

    def to_dict(self) -> dict[str, Any]:
        """Serialize the attempt telemetry record into a plain dictionary."""
        record = asdict(self)
        for field in ("validation_error", "estimated_cost_usd"):
            if record[field] is None:
                del record[field]
        return record


@dataclass(frozen=True)
class ExperimentLimits:
    """Guardrail limits enforced before and during experimental recommendation runs."""

    max_context_tokens: int = 180_000
    max_context_bytes: int = 600_000
    max_output_tokens: int | None = None
    max_invocations: int | None = None
    max_estimated_cost_usd: float | None = None

    def __post_init__(self) -> None:
        if not _is_positive_int(self.max_context_tokens):
            raise ValueError("max_context_tokens debe ser un entero positivo.")
        if not _is_positive_int(self.max_context_bytes):
            raise ValueError("max_context_bytes debe ser un entero positivo.")
        if self.max_output_tokens is not None and not _is_positive_int(self.max_output_tokens):
            raise ValueError("max_output_tokens debe ser None o un entero positivo.")
        if self.max_invocations is not None and not _is_positive_int(self.max_invocations):
            raise ValueError("max_invocations debe ser None o un entero positivo.")
        if self.max_estimated_cost_usd is not None:
            if (
                type(self.max_estimated_cost_usd) is bool
                or not isinstance(self.max_estimated_cost_usd, (int, float))
                or not math.isfinite(float(self.max_estimated_cost_usd))
                or float(self.max_estimated_cost_usd) <= 0.0
            ):
                raise ValueError("max_estimated_cost_usd debe ser None o un número finito positivo.")
            object.__setattr__(self, "max_estimated_cost_usd", float(self.max_estimated_cost_usd))

    def to_dict(self) -> dict[str, Any]:
        """Serialize limits into a plain dictionary."""
        return asdict(self)


def aggregate_attempt_telemetry(attempts: Sequence[AttemptTelemetry]) -> dict[str, Any]:
    """Aggregate token usage and latency across all invocation attempts, including discarded retries.

    Never assumes 0 when an attempt lacks token metrics: missing metrics produce
    ``usage_status='unknown'`` (when no attempt has measured tokens) or
    ``usage_status='partial'`` (when some attempts are measured and others are not).
    """
    input_sum: int | None = None
    output_sum: int | None = None
    total_sum: int | None = None
    cache_read_sum: int | None = None
    cache_write_sum: int | None = None
    latency_sum: int | None = None

    measured_attempts = 0
    unknown_usage_attempts = 0
    incomplete_attempts_count = 0

    for attempt in attempts:
        if not isinstance(attempt, AttemptTelemetry):
            raise TypeError("attempts debe contener instancias de AttemptTelemetry.")

        if attempt.latency_ms is not None:
            latency_sum = (latency_sum or 0) + attempt.latency_ms

        if attempt.cache_read_input_tokens is not None:
            cache_read_sum = (cache_read_sum or 0) + attempt.cache_read_input_tokens
        if attempt.cache_write_input_tokens is not None:
            cache_write_sum = (cache_write_sum or 0) + attempt.cache_write_input_tokens

        has_in = attempt.input_tokens is not None
        has_out = attempt.output_tokens is not None
        has_total = attempt.total_tokens is not None

        if attempt.input_tokens is not None:
            input_sum = (input_sum or 0) + attempt.input_tokens
        if attempt.output_tokens is not None:
            output_sum = (output_sum or 0) + attempt.output_tokens
        if attempt.total_tokens is not None:
            total_sum = (total_sum or 0) + attempt.total_tokens
        elif has_in and has_out:
            total_sum = (total_sum or 0) + attempt.input_tokens + attempt.output_tokens

        if attempt.usage_status == "measured" and has_in and has_out:
            measured_attempts += 1
        elif has_in and has_out and attempt.usage_status != "partial":
            measured_attempts += 1
        elif has_in or has_out or has_total:
            incomplete_attempts_count += 1
        else:
            unknown_usage_attempts += 1
            incomplete_attempts_count += 1

    total_attempts = len(attempts)
    if total_attempts == 0:
        usage_status: Literal["measured", "partial", "unknown"] = "unknown"
    elif measured_attempts == total_attempts and incomplete_attempts_count == 0:
        usage_status = "measured"
    elif input_sum is None and output_sum is None and total_sum is None:
        usage_status = "unknown"
    else:
        usage_status = "partial"

    if usage_status == "unknown":
        input_sum = None
        output_sum = None
        total_sum = None

    return {
        "input_tokens": input_sum,
        "output_tokens": output_sum,
        "total_tokens": total_sum,
        "cache_read_input_tokens": cache_read_sum,
        "cache_write_input_tokens": cache_write_sum,
        "usage_status": usage_status,
        "measured_attempts": measured_attempts,
        "unknown_usage_attempts": unknown_usage_attempts,
        "incomplete_attempts_count": incomplete_attempts_count,
        "total_attempts": total_attempts,
        "total_latency_ms": latency_sum,
    }


def load_pricing_catalog(path: str | Path | None = None) -> dict[str, Any]:
    """Load and validate the versioned Amazon Bedrock public pricing catalog."""
    target = Path(path) if path is not None else DEFAULT_PRICING_PATH
    payload = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("El catálogo de precios debe ser un objeto JSON.")
    for required_key in ("pricing_version", "currency", "effective_date", "source_url", "disclaimer", "rates"):
        if required_key not in payload:
            raise ValueError(f"Falta la clave obligatoria '{required_key}' en el catálogo de precios.")
    if not isinstance(payload["rates"], list):
        raise ValueError("La clave 'rates' del catálogo de precios debe ser una lista.")
    return payload


def _extract_model_identifier_and_mode(
    model_id: str,
    inference_mode: str | None,
) -> tuple[str, str]:
    normalized = model_id.strip()
    effective_mode = inference_mode.strip() if isinstance(inference_mode, str) and inference_mode.strip() else None

    if normalized.startswith("arn:"):
        if ":inference-profile/" in normalized:
            normalized = normalized.split(":inference-profile/", 1)[1]
            if effective_mode is None:
                effective_mode = "cross_region_inference_profile"
        elif ":foundation-model/" in normalized:
            normalized = normalized.split(":foundation-model/", 1)[1]
            if effective_mode is None:
                effective_mode = "on_demand"

    if effective_mode is None:
        if _INFERENCE_PROFILE_PREFIX_RE.match(normalized):
            effective_mode = "cross_region_inference_profile"
        else:
            effective_mode = "on_demand"

    return normalized, effective_mode


def _matches_canonical_prefix(model_identifier: str, prefix: str) -> bool:
    norm_id = model_identifier.lower()
    norm_prefix = prefix.lower()
    if norm_id == norm_prefix:
        return True
    if not norm_id.startswith(norm_prefix):
        return False
    suffix = norm_id[len(norm_prefix):]
    return bool(_CANONICAL_VERSION_SUFFIX_RE.fullmatch(suffix))


def _match_rate_pattern(model_identifier: str, entry: Mapping[str, Any]) -> str | None:
    norm_id = model_identifier.lower()
    exact_ids = entry.get("exact_model_ids") or ()
    for candidate in exact_ids:
        if norm_id == str(candidate).lower():
            return str(candidate)

    prefixes = entry.get("canonical_prefixes") or ()
    for prefix in prefixes:
        if _matches_canonical_prefix(model_identifier, str(prefix)):
            return str(prefix)
    return None


def lookup_pricing_rate(
    model_id: str | None,
    region: str | None,
    inference_mode: str | None = None,
    *,
    catalog: Mapping[str, Any] | None = None,
    tier: str | None = None,
) -> dict[str, Any] | None:
    """Return an explicit rate card for (model_id, region, inference_mode), or None when unlisted.

    ``tier="long_context"`` selects the published higher rates for prompts above the model's threshold. The
    default card always carries ``long_context`` so callers can price each request in its own tier.
    """
    if not isinstance(model_id, str) or not model_id.strip():
        return None
    if not isinstance(region, str) or not region.strip():
        return None

    loaded_catalog = catalog if catalog is not None else load_pricing_catalog()
    normalized_region = region.strip()
    effective_model_id, effective_mode = _extract_model_identifier_and_mode(model_id, inference_mode)

    for entry in loaded_catalog.get("rates", []):
        if not isinstance(entry, Mapping):
            continue
        if entry.get("inference_mode") != effective_mode:
            continue
        regions = entry.get("regions") or ()
        if normalized_region not in regions:
            continue
        matched_pattern = _match_rate_pattern(effective_model_id, entry)
        if matched_pattern is None:
            continue
        rates = entry
        long_context = entry.get("long_context") if isinstance(entry.get("long_context"), Mapping) else None
        if tier == "long_context":
            if long_context is None:
                return None
            rates = long_context
        return {
            "model_family": entry.get("model_family"),
            "matched_pattern": matched_pattern,
            "inference_mode": effective_mode,
            "region": normalized_region,
            "tier": "long_context" if tier == "long_context" else "standard",
            "long_context": dict(long_context) if long_context is not None else None,
            "input_per_1m": rates["input_per_1m"],
            "output_per_1m": rates["output_per_1m"],
            "cache_write_per_1m": rates.get("cache_write_per_1m"),
            "cache_read_per_1m": rates.get("cache_read_per_1m"),
            "currency": loaded_catalog["currency"],
            "pricing_version": loaded_catalog["pricing_version"],
            "effective_date": loaded_catalog["effective_date"],
            "source_url": loaded_catalog["source_url"],
            "disclaimer": loaded_catalog["disclaimer"],
        }
    return None


def _not_calculated(catalog: Mapping[str, Any], reason: str) -> dict[str, Any]:
    return {
        "status": "not_calculated",
        "reason": reason,
        "estimated_cost_usd": None,
        "currency": catalog["currency"],
        "pricing_version": catalog["pricing_version"],
        "effective_date": catalog["effective_date"],
        "source_url": catalog["source_url"],
        "disclaimer": catalog["disclaimer"],
    }


def calculate_cost_estimate(
    usage: Mapping[str, Any] | None,
    *,
    model_id: str | None,
    region: str | None,
    inference_mode: str | None = None,
    pricing_path: str | Path | None = None,
    tier: str | None = None,
) -> dict[str, Any]:
    """Calculate referential USD cost estimate from measured usage and explicit catalog rates."""
    catalog = load_pricing_catalog(pricing_path)
    rate_card = lookup_pricing_rate(model_id, region, inference_mode, catalog=catalog, tier=tier)
    if rate_card is None:
        return _not_calculated(
            catalog,
            "No existe una tarifa explícita en el catálogo para el modelo, región y modalidad indicados.",
        )

    if usage is None or not isinstance(usage, Mapping):
        return _not_calculated(catalog, "No hay métricas de consumo disponibles.")

    usage_status = usage.get("usage_status")
    if usage_status == "unknown":
        return _not_calculated(catalog, "El consumo de tokens es desconocido (usage_status='unknown').")

    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    if input_tokens is None or output_tokens is None:
        return _not_calculated(catalog, "Faltan métricas medidas de input_tokens u output_tokens.")
    if not _is_non_negative_int(input_tokens) or not _is_non_negative_int(output_tokens):
        return _not_calculated(catalog, "Las métricas input_tokens y output_tokens deben ser enteros no negativos.")

    cache_read = usage.get("cache_read_input_tokens")
    cache_write = usage.get("cache_write_input_tokens")
    if cache_read is not None and not _is_non_negative_int(cache_read):
        return _not_calculated(catalog, "cache_read_input_tokens debe ser un entero no negativo.")
    if cache_write is not None and not _is_non_negative_int(cache_write):
        return _not_calculated(catalog, "cache_write_input_tokens debe ser un entero no negativo.")

    if cache_read and rate_card.get("cache_read_per_1m") is None:
        return _not_calculated(catalog, "El catálogo no incluye tarifa cache_read para este modelo.")
    if cache_write and rate_card.get("cache_write_per_1m") is None:
        return _not_calculated(catalog, "El catálogo no incluye tarifa cache_write para este modelo.")

    raw_input_cost = (input_tokens / 1_000_000.0) * float(rate_card["input_per_1m"])
    raw_output_cost = (output_tokens / 1_000_000.0) * float(rate_card["output_per_1m"])
    raw_cache_read_cost = ((cache_read or 0) / 1_000_000.0) * float(rate_card.get("cache_read_per_1m") or 0.0)
    raw_cache_write_cost = ((cache_write or 0) / 1_000_000.0) * float(rate_card.get("cache_write_per_1m") or 0.0)

    input_cost_usd = round(raw_input_cost, 6)
    output_cost_usd = round(raw_output_cost, 6)
    cache_read_cost_usd = round(raw_cache_read_cost, 6)
    cache_write_cost_usd = round(raw_cache_write_cost, 6)
    estimated_cost_usd = round(
        raw_input_cost + raw_output_cost + raw_cache_read_cost + raw_cache_write_cost,
        6,
    )

    is_partial_usage = (
        usage_status == "partial"
        or bool(usage.get("unknown_usage_attempts"))
        or bool(usage.get("incomplete_attempts_count"))
    )

    return {
        "status": "calculated",
        "estimated_cost_usd": estimated_cost_usd,
        "input_cost_usd": input_cost_usd,
        "output_cost_usd": output_cost_usd,
        "cache_read_cost_usd": cache_read_cost_usd,
        "cache_write_cost_usd": cache_write_cost_usd,
        "rate_card": rate_card,
        "currency": catalog["currency"],
        "effective_date": catalog["effective_date"],
        "source_url": catalog["source_url"],
        "pricing_version": catalog["pricing_version"],
        "is_partial_usage": is_partial_usage,
        "disclaimer": catalog["disclaimer"],
    }


def _prompt_tokens(row: Mapping[str, Any]) -> int:
    return sum(int(row.get(key) or 0) for key in ("input_tokens", "cache_read_input_tokens",
                                                   "cache_write_input_tokens"))


def calculate_tiered_cost_estimate(
    attempts: Sequence[AttemptTelemetry],
    *,
    model_id: str | None,
    region: str | None,
    inference_mode: str | None = None,
    projection: Mapping[str, Any] | None = None,
    pricing_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Price every request in its own context tier (prompts above the threshold bill at higher rates).

    Returns None when the model has no long-context tier or any attempt lacks measured tokens, so callers keep
    the aggregate calculation (and its partial/unknown semantics) in those cases.
    """
    catalog = load_pricing_catalog(pricing_path)
    base = lookup_pricing_rate(model_id, region, inference_mode, catalog=catalog)
    tier = base.get("long_context") if base else None
    if not tier:
        return None
    threshold = int(tier["threshold_prompt_tokens"])
    rows = []
    for attempt in attempts:
        if attempt.input_tokens is None or attempt.output_tokens is None:
            return None
        rows.append({"input_tokens": attempt.input_tokens, "output_tokens": attempt.output_tokens,
                     "cache_read_input_tokens": attempt.cache_read_input_tokens or 0,
                     "cache_write_input_tokens": attempt.cache_write_input_tokens or 0})
    if projection:
        rows.append({key: int(projection.get(key) or 0) for key in (
            "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_write_input_tokens")})
    buckets = {"standard": dict.fromkeys(("input_tokens", "output_tokens", "cache_read_input_tokens",
                                          "cache_write_input_tokens"), 0),
               "long_context": dict.fromkeys(("input_tokens", "output_tokens", "cache_read_input_tokens",
                                              "cache_write_input_tokens"), 0)}
    for row in rows:
        bucket = buckets["long_context" if _prompt_tokens(row) > threshold else "standard"]
        for key in bucket:
            bucket[key] += row[key]
    parts = {name: calculate_cost_estimate({**usage, "usage_status": "measured"}, model_id=model_id, region=region,
                                           inference_mode=inference_mode, pricing_path=pricing_path, tier=name)
             for name, usage in buckets.items()}
    if any(part["estimated_cost_usd"] is None for part in parts.values()):
        return None
    total = dict(parts["standard"])
    for key in ("estimated_cost_usd", "input_cost_usd", "output_cost_usd", "cache_read_cost_usd",
                "cache_write_cost_usd"):
        total[key] = round(sum(part[key] for part in parts.values()), 6)
    total["context_tiers"] = {name: {"requests": sum(1 for row in rows if (_prompt_tokens(row) > threshold)
                                                    == (name == "long_context")),
                                     "estimated_cost_usd": part["estimated_cost_usd"]}
                              for name, part in parts.items()}
    return total


def estimate_pre_invocation_cost(
    estimated_input_tokens: int,
    max_output_tokens: int,
    *,
    model_id: str | None,
    region: str | None,
    inference_mode: str | None = None,
    pricing_path: str | Path | None = None,
) -> dict[str, Any]:
    """Compute a referential upper-bound cost estimate before invoking Bedrock."""
    if not _is_non_negative_int(estimated_input_tokens):
        raise ValueError("estimated_input_tokens debe ser un entero no negativo.")
    if not _is_non_negative_int(max_output_tokens):
        raise ValueError("max_output_tokens debe ser un entero no negativo.")

    estimate = calculate_cost_estimate(
        {
            "input_tokens": estimated_input_tokens,
            "output_tokens": max_output_tokens,
            "usage_status": "measured",
        },
        model_id=model_id,
        region=region,
        inference_mode=inference_mode,
        pricing_path=pricing_path,
    )
    estimate["is_upper_bound_estimate"] = True
    estimate["estimated_input_tokens"] = estimated_input_tokens
    estimate["max_output_tokens"] = max_output_tokens
    return estimate


def check_estimated_budget(
    *,
    estimated_input_tokens: int,
    max_output_tokens: int,
    model_id: str | None,
    region: str | None,
    inference_mode: str | None = None,
    max_estimated_cost_usd: float,
    attempts: Sequence[AttemptTelemetry] = (),
    accumulated_cost_estimate: Mapping[str, Any] | None = None,
    accumulated_usage_status: str | None = None,
    pricing_path: str | Path | None = None,
) -> dict[str, Any]:
    """Validate whether the next invocation (plus accumulated attempts) stays within max_estimated_cost_usd."""
    next_attempt_cost = estimate_pre_invocation_cost(
        estimated_input_tokens,
        max_output_tokens,
        model_id=model_id,
        region=region,
        inference_mode=inference_mode,
        pricing_path=pricing_path,
    )
    next_usd = next_attempt_cost.get("estimated_cost_usd")
    if next_attempt_cost.get("status") != "calculated" or next_usd is None:
        return {
            "allowed": False,
            "error_code": "EstimatedBudgetPricingUnavailable",
            "message": (
                "Existe un límite presupuestario estimado, pero no hay una tarifa oficial conocida "
                "para este modelo, región y modalidad; se bloquea la invocación. "
                "El presupuesto estimado es referencial y no equivale a la facturación real de AWS."
            ),
            "next_attempt_cost": next_attempt_cost,
            "accumulated_cost_usd": None,
            "projected_total_usd": None,
        }

    accumulated_cost_usd = 0.0
    if attempts:
        eff_cost = accumulated_cost_estimate
        eff_usage_status = accumulated_usage_status
        if eff_cost is None or eff_usage_status is None:
            aggregated = aggregate_attempt_telemetry(attempts)
            eff_usage_status = str(aggregated["usage_status"])
            eff_cost = calculate_cost_estimate(
                aggregated,
                model_id=model_id,
                region=region,
                inference_mode=inference_mode,
                pricing_path=pricing_path,
            )
        acc_usd = eff_cost.get("estimated_cost_usd") if isinstance(eff_cost, Mapping) else None
        acc_status = eff_cost.get("status") if isinstance(eff_cost, Mapping) else None
        has_unmeasured_attempt = (
            any(att.usage_status == "unknown" for att in attempts)
            or eff_usage_status == "unknown"
        )
        if has_unmeasured_attempt or acc_status != "calculated" or acc_usd is None:
            return {
                "allowed": False,
                "error_code": "EstimatedBudgetExceeded",
                "message": (
                    f"El consumo acumulado de intentos previos no pudo medirse completamente bajo el "
                    f"presupuesto máximo estimado ({float(max_estimated_cost_usd):.6f} USD); se bloquea "
                    "el reintento. El presupuesto estimado es referencial y no equivale a la "
                    "facturación real de AWS."
                ),
                "next_attempt_cost": next_attempt_cost,
                "accumulated_cost_usd": acc_usd,
                "projected_total_usd": None,
            }
        accumulated_cost_usd = float(acc_usd)

    projected_total_usd = round(accumulated_cost_usd + float(next_usd), 6)
    if projected_total_usd > float(max_estimated_cost_usd):
        if attempts:
            message = (
                f"El costo acumulado estimado de intentos previos ({accumulated_cost_usd:.6f} USD) "
                f"más la estimación del siguiente intento ({float(next_usd):.6f} USD) totaliza "
                f"{projected_total_usd:.6f} USD y supera el presupuesto máximo estimado del experimento "
                f"({float(max_estimated_cost_usd):.6f} USD); se bloquea el reintento. "
                "El presupuesto estimado es referencial y no equivale a la facturación real de AWS."
            )
        else:
            message = (
                f"El costo estimado previo ({float(next_usd):.6f} USD) supera el presupuesto máximo "
                f"estimado del experimento ({float(max_estimated_cost_usd):.6f} USD); se bloquea la "
                "invocación. El presupuesto estimado es referencial y no equivale a la facturación "
                "real de AWS."
            )
        return {
            "allowed": False,
            "error_code": "EstimatedBudgetExceeded",
            "message": message,
            "next_attempt_cost": next_attempt_cost,
            "accumulated_cost_usd": accumulated_cost_usd,
            "projected_total_usd": projected_total_usd,
        }

    return {
        "allowed": True,
        "error_code": None,
        "message": None,
        "next_attempt_cost": next_attempt_cost,
        "accumulated_cost_usd": accumulated_cost_usd,
        "projected_total_usd": projected_total_usd,
    }


def _is_sensitive_key(key: str) -> bool:
    normalized = key.strip().lower()
    if normalized in _SENSITIVE_EXACT_KEYS:
        return True
    if normalized.endswith("_token") and not normalized.endswith("_tokens"):
        return True
    return bool(_SENSITIVE_KEY_FRAGMENT_RE.search(normalized))


def _sanitize_value(value: Any, *, depth: int = 0) -> Any:
    if depth > 12:
        return "[TRUNCATED]"
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return _SECRET_VALUE_RE.sub("[REDACTED]", value)
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if _is_sensitive_key(key_str):
                continue
            sanitized[key_str] = _sanitize_value(item, depth=depth + 1)
        return sanitized
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item, depth=depth + 1) for item in value]
    return _SECRET_VALUE_RE.sub("[REDACTED]", str(value))


def sanitize_experiment_for_export(record: Mapping[str, Any]) -> dict[str, Any]:
    """Strip sensitive keys and redact secret patterns from an experiment record for safe export."""
    if not isinstance(record, Mapping):
        raise TypeError("record debe ser un mapping.")
    sanitized = _sanitize_value(record, depth=0)
    return sanitized if isinstance(sanitized, dict) else {}


def export_experiments_json(records: Sequence[Mapping[str, Any]]) -> str:
    """Export sanitized experiment records as a formatted JSON string."""
    sanitized = [sanitize_experiment_for_export(record) for record in records]
    return json.dumps(sanitized, ensure_ascii=False, indent=2)


def _first_present(*values: Any) -> Any:
    for value in values:
        if value is not None and value != "":
            return value
    return None


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _extract_csv_row(record: Mapping[str, Any]) -> dict[str, Any]:
    rec = sanitize_experiment_for_export(record)
    versions = _as_mapping(rec.get("versions"))
    inference_config = _as_mapping(rec.get("inference_config"))
    telemetry = _as_mapping(rec.get("telemetry"))
    usage = _as_mapping(_first_present(rec.get("usage"), telemetry.get("usage")))
    cost = _as_mapping(rec.get("cost"))
    result = _as_mapping(rec.get("result"))
    error = _as_mapping(_first_present(rec.get("error"), result.get("error")))
    prompt_metrics = _as_mapping(rec.get("prompt_metrics"))

    items = rec.get("items") if isinstance(rec.get("items"), list) else result.get("items")
    recommendations_count = _first_present(
        rec.get("recommendations_count"),
        len(items) if isinstance(items, list) else None,
    )

    real_input = _first_present(rec.get("real_input_tokens"), usage.get("input_tokens"), telemetry.get("input_tokens"))
    real_output = _first_present(rec.get("real_output_tokens"), usage.get("output_tokens"), telemetry.get("output_tokens"))
    computed_total = (
        real_input + real_output
        if type(real_input) is int and type(real_output) is int
        else None
    )
    real_total = _first_present(
        rec.get("real_total_tokens"),
        usage.get("total_tokens"),
        telemetry.get("total_tokens"),
        computed_total,
    )

    row_values = {
        "experiment_id": rec.get("experiment_id"),
        "created_at": rec.get("created_at"),
        "mode": rec.get("mode"),
        "source_type": rec.get("source_type"),
        "scan_id": rec.get("scan_id"),
        "scenario_id": rec.get("scenario_id"),
        "corpus_version": _first_present(rec.get("corpus_version"), versions.get("corpus_version")),
        "uses_unapproved_artifacts": rec.get("uses_unapproved_artifacts"),
        "prompt_version": _first_present(rec.get("prompt_version"), versions.get("prompt_version")),
        "schema_version": _first_present(rec.get("schema_version"), versions.get("schema_version")),
        "model_id": _first_present(rec.get("model_id"), inference_config.get("model_id"), result.get("model_id")),
        "region": _first_present(rec.get("region"), inference_config.get("region")),
        "inference_mode": _first_present(rec.get("inference_mode"), inference_config.get("inference_mode")),
        "status": _first_present(rec.get("status"), result.get("status")),
        "recommendations_count": recommendations_count,
        "estimated_input_tokens": _first_present(
            rec.get("estimated_input_tokens"),
            telemetry.get("estimated_input_tokens"),
            prompt_metrics.get("estimated_input_tokens"),
        ),
        "real_input_tokens": real_input,
        "real_output_tokens": real_output,
        "real_total_tokens": real_total,
        "usage_status": _first_present(rec.get("usage_status"), usage.get("usage_status"), telemetry.get("usage_status")),
        "estimated_cost_usd": _first_present(rec.get("estimated_cost_usd"), cost.get("estimated_cost_usd")),
        "cost_status": _first_present(rec.get("cost_status"), cost.get("status")),
        "latency_ms": _first_present(
            rec.get("latency_ms"),
            telemetry.get("total_latency_ms"),
            telemetry.get("latency_ms"),
            result.get("latency_ms"),
        ),
        "retries": _first_present(rec.get("retries"), telemetry.get("retries"), result.get("retries")),
        "stop_reason": _first_present(rec.get("stop_reason"), telemetry.get("stop_reason"), result.get("stop_reason")),
        "error_code": _first_present(rec.get("error_code"), error.get("code")),
    }
    return {column: ("" if row_values.get(column) is None else row_values[column]) for column in EXPORT_CSV_COLUMNS}


def export_experiments_csv(records: Sequence[Mapping[str, Any]]) -> str:
    """Export sanitized experiment records as a comparative CSV table."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(EXPORT_CSV_COLUMNS), lineterminator="\n")
    writer.writeheader()
    for record in records:
        writer.writerow(_extract_csv_row(record))
    return buffer.getvalue()

"""Independent Amazon Bedrock inference connection and Converse invocation."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
import logging
import math
import os
import re
import time
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from backend.assessment.e6_public_aws import aws_regions
import backend.main as main
from backend.discovery.topology import ACCOUNT_ID, _arn


LOGGER = logging.getLogger(__name__)

MIN_MAX_TOKENS = 256
MAX_MAX_TOKENS = 16384
DEFAULT_MAX_TOKENS = 4096
DEFAULT_READ_TIMEOUT = 120
MAX_CONVERSE_RESPONSE_BYTES = 256 * 1024

_PROFILE_RE = re.compile(r"[A-Za-z0-9_.@+-]{1,128}")
_INFERENCE_PROFILE_PREFIX_RE = re.compile(r"^(?:us|eu|ap|apac|ca|au|jp|in|sa|me|af|il|global)\.", re.IGNORECASE)
# Documented effort-capable Claude families. The numeric alternatives deliberately skip 4.0-4.1 (Opus), 4.0-4.5
# (Sonnet) and 4.x (Haiku): those models reject outputConfig.effort.
_CLAUDE_EFFORT_CAPABLE_RE = re.compile(
    r"claude-(?:opus-(?:4-[5-9]|[5-9])|sonnet-(?:4-[6-9]|[5-9])|haiku-[5-9]|fable|mythos"
    r"|sonnet-fixture|opus-fixture)(?![0-9])"
)
_VALID_CREDENTIAL_SOURCES = frozenset({"profile", "default_chain", "temporary"})
_VALID_EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})
_VALID_PROVENANCE_SOURCES = frozenset({
    "live_connection",
    "stored_scan",
    "synthetic_scenario",
    "verified_test_config",
    "operator_declared",
    "unverified_historical",
    "historical_import",
    "sanitized_import",
    "legacy_unknown",
})
_VERIFIED_PROVENANCE_SOURCES = frozenset({
    "live_connection",
    "stored_scan",
    "synthetic_scenario",
    "verified_test_config",
    "operator_declared",
})
_PSEUDONYMIZED_ACCOUNT_ZERO_RE = re.compile(r"^0{9,11}[0-9]$")
_PSEUDONYMIZED_ACCOUNT_MARKER_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:acct-|account-|cuenta-|redacted|sanitized|anonymized|anon-|pseudo-)",
    re.IGNORECASE,
)
_PSEUDONYMIZED_RESOURCE_RE = re.compile(
    r"(?:^recurso-\d{4,}$|^referencia-\d{4,}$|acct-|account-|REDACTED)",
    re.IGNORECASE,
)
_PSEUDONYMIZED_ARN_ACCOUNT_RE = re.compile(
    r"arn:aws[a-z0-9-]*:[a-z0-9-]+:[a-z0-9-]*:(?:0{9,11}[0-9]|900000000[0-9]{3}):"
)



class OperationError(Exception):
    """An error safe to show to the API caller."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 400,
        *,
        telemetry: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.telemetry = telemetry


def _parse_bool_flag(raw: Any) -> bool | None:
    if raw is None:
        return False
    text = str(raw).strip().lower()
    if text in {"", "0", "false"}:
        return False
    if text in {"1", "true"}:
        return True
    return None


def _parse_int(raw: Any, default: int, minimum: int, maximum: int) -> int | None:
    if raw is None or str(raw).strip() == "":
        return default
    text = str(raw).strip()
    if not re.fullmatch(r"[+-]?[0-9]+", text):
        return None
    value = int(text)
    if not (minimum <= value <= maximum):
        return None
    return value


def _parse_temperature(raw: Any) -> tuple[bool, float | None]:
    if raw is None or str(raw).strip() == "":
        return True, None
    try:
        value = float(str(raw).strip())
    except ValueError:
        return False, None
    if not math.isfinite(value) or not (0.0 <= value <= 1.0):
        return False, None
    return True, value


@dataclass(frozen=True)
class InstanceRoleInference:
    role_arn: str
    models: tuple[str, ...]
    max_output_tokens: int

    def __post_init__(self):
        if not re.fullmatch(r"arn:aws:iam::[0-9]{12}:role/(?:[!-~]+/)?[A-Za-z0-9_+=,.@-]{1,64}", self.role_arn):
            raise ValueError("DATA_LENS_BEDROCK_ROLE_ARN requiere el ARN IAM del rol de EC2.")

    def guard_request(self, params, model, **_):
        if model.name != "Converse" or params.get("modelId") not in self.models:
            raise OperationError("InferenceModelNotAllowed", "La operación o modelo no está autorizado.", 403)
        output = (params.get("inferenceConfig") or {}).get("maxTokens")
        if type(output) is not int or not 1 <= output <= self.max_output_tokens:
            raise OperationError("OutputTokenLimitExceeded", "La llamada supera el límite de salida del servidor.", 422)


@dataclass(frozen=True)
class InferenceConfig:
    """Immutable configuration for an independent Bedrock inference session."""

    profile: str | None
    region: str
    model_id: str
    allow_same_account_local: bool = False
    allow_same_principal_local: bool = False
    max_tokens: int = DEFAULT_MAX_TOKENS
    effort: str | None = None
    temperature: float | None = None
    read_timeout: int = DEFAULT_READ_TIMEOUT
    credential_source: str = "profile"
    instance_role: InstanceRoleInference | None = None

    def __post_init__(self) -> None:
        if self.credential_source not in _VALID_CREDENTIAL_SOURCES:
            raise ValueError("credential_source debe ser 'profile', 'default_chain' o 'temporary'.")
        if self.instance_role and (self.credential_source != "default_chain" or self.profile is not None
                                   or not self.allow_same_account_local or self.allow_same_principal_local):
            raise ValueError("La inferencia administrada requiere el rol de instancia y un principal de diagnóstico distinto.")
        if self.credential_source == "profile":
            if not isinstance(self.profile, str) or not _PROFILE_RE.fullmatch(self.profile):
                raise ValueError("profile debe ser un perfil AWS válido cuando credential_source='profile'.")
        elif self.profile is not None and (not isinstance(self.profile, str) or not _PROFILE_RE.fullmatch(self.profile)):
            raise ValueError("profile debe ser None o un perfil AWS válido.")
        if not isinstance(self.region, str) or self.region not in aws_regions():
            raise ValueError("region debe ser una región AWS reconocida por el SDK.")
        if (not isinstance(self.model_id, str) or not self.model_id.strip()
                or len(self.model_id) > 512 or any(ch.isspace() for ch in self.model_id)):
            raise ValueError("model_id debe ser un identificador o ARN de modelo válido.")
        if type(self.allow_same_account_local) is not bool:
            raise ValueError("allow_same_account_local debe ser booleano.")
        if type(self.allow_same_principal_local) is not bool:
            raise ValueError("allow_same_principal_local debe ser booleano.")
        if type(self.max_tokens) is not int or not (MIN_MAX_TOKENS <= self.max_tokens <= MAX_MAX_TOKENS):
            raise ValueError(f"max_tokens debe estar entre {MIN_MAX_TOKENS} y {MAX_MAX_TOKENS}.")
        if self.effort is not None and self.effort not in _VALID_EFFORTS:
            raise ValueError("effort debe ser uno de: low, medium, high, xhigh, max.")
        if self.temperature is not None:
            if (type(self.temperature) is bool or not isinstance(self.temperature, (int, float))
                    or not math.isfinite(self.temperature) or not (0.0 <= float(self.temperature) <= 1.0)):
                raise ValueError("temperature debe estar entre 0.0 y 1.0.")
        if type(self.read_timeout) is not int or not (5 <= self.read_timeout <= 600):
            raise ValueError("read_timeout debe estar entre 5 y 600 segundos.")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "InferenceConfig | None":
        """Build InferenceConfig from DATA_LENS_BEDROCK_* environment variables or return None if incomplete."""
        source = os.environ if env is None else env
        credential_source = (source.get("DATA_LENS_BEDROCK_CREDENTIAL_SOURCE") or "profile").strip()
        if credential_source not in {"profile", "default_chain"}:
            return None

        raw_profile = (source.get("DATA_LENS_BEDROCK_INFERENCE_PROFILE") or "").strip()
        if credential_source == "profile":
            if not _PROFILE_RE.fullmatch(raw_profile):
                return None
            profile: str | None = raw_profile
        else:
            if raw_profile and not _PROFILE_RE.fullmatch(raw_profile):
                return None
            profile = raw_profile or None

        region = (source.get("DATA_LENS_BEDROCK_INFERENCE_REGION") or "").strip()
        if region not in aws_regions():
            return None

        model_id = (source.get("DATA_LENS_BEDROCK_MODEL_ID") or "").strip()
        if not model_id or len(model_id) > 512 or any(ch.isspace() for ch in model_id):
            return None

        allow_same_account = _parse_bool_flag(source.get("DATA_LENS_BEDROCK_ALLOW_SAME_ACCOUNT_LOCAL"))
        if allow_same_account is None:
            return None

        allow_same_principal = _parse_bool_flag(source.get("DATA_LENS_BEDROCK_ALLOW_SAME_PRINCIPAL_LOCAL"))
        if allow_same_principal is None:
            return None

        max_tokens = _parse_int(source.get("DATA_LENS_BEDROCK_MAX_TOKENS"), DEFAULT_MAX_TOKENS,
                                MIN_MAX_TOKENS, MAX_MAX_TOKENS)
        if max_tokens is None:
            return None

        raw_effort = (source.get("DATA_LENS_BEDROCK_EFFORT") or "").strip().lower()
        effort = raw_effort or None
        if effort is not None and effort not in _VALID_EFFORTS:
            return None

        temp_ok, temperature = _parse_temperature(source.get("DATA_LENS_BEDROCK_TEMPERATURE"))
        if not temp_ok:
            return None

        read_timeout = _parse_int(source.get("DATA_LENS_BEDROCK_READ_TIMEOUT"), DEFAULT_READ_TIMEOUT, 5, 600)
        if read_timeout is None:
            return None

        return cls(
            profile=profile,
            region=region,
            model_id=model_id,
            allow_same_account_local=allow_same_account,
            allow_same_principal_local=allow_same_principal,
            max_tokens=max_tokens,
            effort=effort,
            temperature=temperature,
            read_timeout=read_timeout,
            credential_source=credential_source,
        )

    def safe_summary(self) -> dict[str, Any]:
        """Return non-sensitive metadata suitable for persistence and structured logs."""
        return {
            "credential_source": self.credential_source,
            "profile": self.profile,
            "region": self.region,
            "model_id": self.model_id,
            "allow_same_account_local": self.allow_same_account_local,
            "allow_same_principal_local": self.allow_same_principal_local,
            "max_tokens": self.max_tokens,
            "effort": self.effort,
            "temperature": self.temperature,
            "read_timeout": self.read_timeout,
        }


@dataclass(frozen=True)
class DiagnosticProvenance:
    """Verifiable provenance metadata for the diagnostic snapshot being analyzed."""

    evaluated_account: str | None
    diagnostic_identity_arn: str | None
    provenance_source: str
    verified: bool
    note: str | None = None

    def __post_init__(self) -> None:
        if self.provenance_source not in _VALID_PROVENANCE_SOURCES:
            raise ValueError(
                "provenance_source debe ser uno de: "
                + ", ".join(sorted(_VALID_PROVENANCE_SOURCES))
                + "."
            )
        if type(self.verified) is not bool:
            raise ValueError("verified debe ser booleano.")

    @property
    def provenance_category(self) -> str:
        """Classify provenance into verified, operator_declared, or historical_unverified."""
        if self.provenance_source == "synthetic_scenario":
            return "synthetic"
        if not self.verified or self.provenance_source == "unverified_historical":
            return "historical_unverified"
        if self.provenance_source in {"operator_declared", "verified_test_config"}:
            return "operator_declared"
        return "verified"

    def to_dict(self) -> dict[str, Any]:
        """Serialize provenance including its derived provenance_category."""
        return {
            "evaluated_account": self.evaluated_account,
            "diagnostic_identity_arn": self.diagnostic_identity_arn,
            "provenance_source": self.provenance_source,
            "provenance_category": self.provenance_category,
            "verified": self.verified,
            "note": self.note,
        }


@dataclass(frozen=True)
class ConverseResult:
    """Structured result of a single Bedrock Converse invocation."""

    text: str
    input_tokens: int | None
    output_tokens: int | None
    stop_reason: str
    model_id: str
    latency_ms: int
    total_tokens: int | None = None
    cache_read_input_tokens: int | None = None
    cache_write_input_tokens: int | None = None
    region: str | None = None
    inference_mode: str | None = None
    effective_converse_params: dict[str, Any] | None = None
    structured_output_config: dict[str, Any] | None = None
    raw_response_text: str | None = None

    @property
    def usage(self) -> dict[str, int] | None:
        if self.input_tokens is not None and self.output_tokens is not None:
            data = {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens}
            if self.cache_read_input_tokens is not None:
                data["cache_read_input_tokens"] = self.cache_read_input_tokens
            if self.cache_write_input_tokens is not None:
                data["cache_write_input_tokens"] = self.cache_write_input_tokens
            return data
        return None


def is_pseudonymized_account_ref(
    account_ref: str | None,
    report: Mapping[str, Any] | None = None,
) -> bool:
    """Detect whether an account_ref or report comes from a sanitized/pseudonymized JSON."""
    if isinstance(account_ref, str):
        candidate = account_ref.strip()
        if candidate:
            if _PSEUDONYMIZED_ACCOUNT_ZERO_RE.fullmatch(candidate):
                return True
            if candidate.startswith("900000000") and len(candidate) == 12 and candidate.isdigit():
                return True
            if _PSEUDONYMIZED_ACCOUNT_MARKER_RE.search(candidate):
                return True
            if not ACCOUNT_ID.fullmatch(candidate):
                return True

    if isinstance(report, Mapping):
        if report.get("sanitization") or report.get("sanitized") is True:
            return True
        for text_list_key in ("notes", "limitations"):
            entries = report.get(text_list_key)
            if isinstance(entries, (list, tuple)):
                for item in entries:
                    if isinstance(item, str):
                        lower = item.lower()
                        if (
                            "exportación saneada" in lower
                            or "identificadores ficticios" in lower
                            or "sanitized" in lower
                        ):
                            return True
        scope = report.get("scope")
        if isinstance(scope, Mapping):
            scope_acct = scope.get("account_ref")
            if isinstance(scope_acct, str) and scope_acct.strip() and scope_acct != account_ref:
                if is_pseudonymized_account_ref(scope_acct):
                    return True
        resources = report.get("resources")
        if isinstance(resources, list):
            for res in resources:
                if not isinstance(res, Mapping):
                    continue
                for key in ("resource_id", "name", "arn"):
                    val = res.get(key)
                    if not isinstance(val, str) or not val:
                        continue
                    if _PSEUDONYMIZED_RESOURCE_RE.search(val) or _PSEUDONYMIZED_ARN_ACCOUNT_RE.search(val):
                        return True
    return False


def _validate_diagnostic_identity_coherence(
    evaluated_account: str | None,
    diagnostic_identity_arn: str | None,
) -> str | None:
    """Validate diagnostic_identity_arn syntax and coherence with evaluated_account."""
    if diagnostic_identity_arn is None:
        return None
    if not isinstance(diagnostic_identity_arn, str):
        raise OperationError(
            "DiagnosticProvenanceInconsistent",
            "El ARN de identidad de diagnóstico no es un principal AWS válido.",
            422,
        )
    cleaned = diagnostic_identity_arn.strip()
    if not cleaned:
        return None
    parts = _arn(cleaned)
    principal = canonical_principal(cleaned)
    if (
        parts is None
        or parts[0] != "aws"
        or not ACCOUNT_ID.fullmatch(parts[3])
        or principal is None
    ):
        raise OperationError(
            "DiagnosticProvenanceInconsistent",
            "El ARN de identidad de diagnóstico no es un principal AWS válido.",
            422,
        )
    if (
        isinstance(evaluated_account, str)
        and ACCOUNT_ID.fullmatch(evaluated_account)
        and parts[3] != evaluated_account
    ):
        raise OperationError(
            "DiagnosticProvenanceInconsistent",
            "El ARN de identidad de diagnóstico no corresponde a la cuenta evaluada del diagnóstico.",
            409,
        )
    return cleaned


def validate_diagnostic_provenance(
    provenance: DiagnosticProvenance | None,
    evaluated_account: str | None,
    diagnostic_identity_arn: str | None,
    *,
    allow_same_account_local: bool = False,
    allow_unverified_import: bool = False,
) -> tuple[str | None, str | None]:
    """Validate diagnostic provenance and prevent pseudonymized accounts from authorizing inference."""
    if provenance is None:
        if evaluated_account is not None and is_pseudonymized_account_ref(evaluated_account):
            raise OperationError(
                "DiagnosticProvenanceUnverified",
                "El identificador de cuenta proporcionado parece seudonimizado o sanitizado y no "
                "puede usarse como cuenta AWS real para autorizar la inferencia. Utiliza un "
                "diagnóstico almacenado con metadatos verificados, un escenario sintético o una "
                "configuración de prueba validada.",
                409,
            )
        validated_diag_arn = _validate_diagnostic_identity_coherence(
            evaluated_account, diagnostic_identity_arn
        )
        return evaluated_account, validated_diag_arn

    if not isinstance(provenance, DiagnosticProvenance):
        raise OperationError(
            "DiagnosticProvenanceUnverified",
            "La procedencia del diagnóstico tiene un formato inválido y no puede verificarse.",
            409,
        )

    effective_account = (
        provenance.evaluated_account if provenance.evaluated_account is not None else evaluated_account
    )
    effective_diag_arn = (
        provenance.diagnostic_identity_arn
        if provenance.diagnostic_identity_arn is not None
        else diagnostic_identity_arn
    )

    if (allow_unverified_import and not provenance.verified
            and provenance.provenance_source in {"historical_import", "sanitized_import", "legacy_unknown"}):
        # Imported evidence may guide a recommendation after an explicit local
        # inference run. Its account and diagnostic identity do not authorize AWS access.
        return None, None

    is_unverified = (
        provenance.provenance_source == "unverified_historical"
        or not provenance.verified
        or provenance.provenance_source not in _VERIFIED_PROVENANCE_SOURCES
    )
    if is_unverified:
        diag_principal = canonical_principal(effective_diag_arn) if effective_diag_arn else None
        if allow_same_account_local and diag_principal is None:
            raise OperationError(
                "DiagnosticProvenanceUnverified",
                "No se puede verificar la identidad original del diagnóstico histórico. "
                "Proporciona una identidad de diagnóstico verificada o ejecuta en una cuenta AWS "
                "de inferencia dedicada con confirmación explícita.",
                409,
            )
        raise OperationError(
            "DiagnosticProvenanceUnverified",
            "No se puede verificar la procedencia del diagnóstico histórico para autorizar la "
            "inferencia de forma segura. Utiliza un diagnóstico almacenado con metadatos "
            "verificados, un escenario sintético o una configuración de prueba validada.",
            409,
        )

    if effective_account is not None and is_pseudonymized_account_ref(effective_account):
        if provenance.provenance_source in {"synthetic_scenario", "verified_test_config", "operator_declared"}:
            # Never treat a pseudonymized or synthetic account reference as a real AWS account ID.
            validated_diag_arn = _validate_diagnostic_identity_coherence(None, effective_diag_arn)
            return None, validated_diag_arn
        raise OperationError(
            "DiagnosticProvenanceUnverified",
            "La cuenta evaluada aparece seudonimizada y no puede utilizarse como identificador AWS "
            "real para autorizar la inferencia.",
            409,
        )

    validated_diag_arn = _validate_diagnostic_identity_coherence(
        effective_account, effective_diag_arn
    )
    return effective_account, validated_diag_arn


def detect_inference_mode(model_id: str) -> str:
    """Classify the Bedrock invocation modality from a model ID or ARN."""
    if not isinstance(model_id, str):
        return "on_demand"
    value = model_id.strip()
    if value.startswith("arn:"):
        lower = value.lower()
        if "provisioned-model/" in lower or lower.endswith(":provisioned-model"):
            return "provisioned"
        if "application-inference-profile/" in lower or "inference-profile/" in lower:
            return "application_inference_profile"
        return "on_demand"
    if _INFERENCE_PROFILE_PREFIX_RE.match(value):
        return "cross_region_inference_profile"
    return "on_demand"


def describe_model_capabilities(model_id: str) -> dict[str, Any]:
    """Deterministically and conservatively describe Bedrock Converse parameter capabilities."""
    mode = detect_inference_mode(model_id)
    normalized = (model_id or "").strip().lower()
    if "/" in normalized:
        family_part = normalized.rsplit("/", 1)[-1]
    else:
        family_part = normalized
    family_no_prefix = _INFERENCE_PROFILE_PREFIX_RE.sub("", family_part)

    # Effort / reasoning support (conservative allow-list aligned with Bedrock Converse).
    is_claude_legacy = any(
        token in family_no_prefix
        for token in (
            "claude-3-sonnet",
            "claude-3-haiku",
            "claude-3-opus",
            "claude-3-5-",
            "claude-3.5-",
            "claude-v2",
            "claude-instant",
        )
    )
    # Effort (outputConfig.effort) is documented only for Opus 4.5+, Sonnet 4.6+, Sonnet 5.x, Haiku 5.x and the
    # Fable/Mythos families. Haiku 4.5, Sonnet 4/4.5, Opus 4/4.1 and Claude 3.x reject it with a 400
    # (https://platform.claude.com/docs/en/build-with-claude/effort, model card of Claude Haiku 5.5).
    is_claude_effort_capable = (
        not is_claude_legacy
        and bool(_CLAUDE_EFFORT_CAPABLE_RE.search(family_no_prefix))
    )
    is_nova_effort_capable = any(
        token in family_no_prefix
        for token in ("nova-2", "nova-premier", "reasoning")
    )
    supports_effort = bool(is_claude_effort_capable or is_nova_effort_capable)

    # JSON Schema structured output format support.
    is_legacy_no_json_schema = any(
        token in family_no_prefix
        for token in ("amazon.titan-text", "ai21.j2", "cohere.command-text", "cohere.command-light")
    )
    supports_json_schema = not is_legacy_no_json_schema and (
        "anthropic.claude" in family_no_prefix
        or "claude-" in family_no_prefix
        or "amazon.nova" in family_no_prefix
        or "nova-" in family_no_prefix
        or mode in {"cross_region_inference_profile", "application_inference_profile"}
    )

    notes: list[str] = []
    if not supports_effort:
        notes.append("El modelo no admite el parámetro 'effort' en outputConfig.")
    if not supports_json_schema:
        notes.append("Se omite outputConfig.textFormat (json_schema) por compatibilidad conservadora del modelo.")

    return {
        "model_id": model_id,
        "inference_mode": mode,
        "supports_effort": supports_effort,
        "supports_temperature": True,
        "temperature_compatible_with_effort": False,
        "supports_json_schema_output_format": supports_json_schema,
        "notes": notes,
    }



def canonical_principal(arn: str) -> str | None:
    """Normalize an AWS caller ARN, stripping STS assumed-role session names."""
    if not isinstance(arn, str):
        return None
    value = arn.strip()
    if not value or any(ch.isspace() for ch in value):
        return None
    parts = _arn(value)
    if parts is None:
        return None
    partition, service, region, account, resource = parts
    if not ACCOUNT_ID.fullmatch(account) or not resource:
        return None
    if service == "sts" and resource.startswith("assumed-role/"):
        rest = resource[len("assumed-role/"):]
        segments = rest.split("/")
        role_name = segments[0]
        if not role_name or (len(segments) > 1 and any(not seg for seg in segments)):
            return None
        return f"arn:{partition}:sts:{region}:{account}:assumed-role/{role_name}"
    return f"arn:{partition}:{service}:{region}:{account}:{resource}"


def is_diagnostic_readonly_role(arn: str) -> bool:
    """Return True when the ARN corresponds to DataLensReadOnlyRole or its STS assumed-role."""
    principal = canonical_principal(arn)
    if principal is None:
        return False
    parts = _arn(principal)
    if parts is None:
        return False
    resource = parts[4]
    if resource == "assumed-role/DataLensReadOnlyRole":
        return True
    if resource.startswith("role/") and resource.rsplit("/", 1)[-1] == "DataLensReadOnlyRole":
        return True
    return False


def _same_principal(left: str, right: str) -> bool:
    """Compare IAM role and STS session representations without changing legacy DTO strings."""
    def key(value):
        principal = canonical_principal(value)
        parts = _arn(principal) if principal else None
        if parts is None:
            return None
        partition, service, region, account, resource = parts
        if service == "iam" and resource.startswith("role/"):
            return partition, account, "role", resource.rsplit("/", 1)[-1]
        if service == "sts" and resource.startswith("assumed-role/"):
            return partition, account, "role", resource.split("/")[1]
        return partition, service, region, account, resource
    left_key, right_key = key(left), key(right)
    return left_key is not None and left_key == right_key


def validate_inference_identity(
    inference_report: Mapping[str, Any],
    evaluated_account: str | None,
    diagnostic_identity_arn: str | None = None,
    allow_same_account_local: bool = False,
    allow_same_principal_local: bool = False,
) -> dict[str, Any]:
    """Enforce independent inference identity rules against the evaluated account and diagnostic principal."""
    if not isinstance(inference_report, Mapping) or inference_report.get("status") != "connected":
        raise OperationError("InferenceIdentityUnavailable", "No se pudo verificar la identidad AWS de inferencia.", 503)

    identity = inference_report.get("identity") or {}
    account = identity.get("account_id") if isinstance(identity, Mapping) else None
    arn = identity.get("arn") if isinstance(identity, Mapping) else None
    parsed = _arn(arn)
    principal = canonical_principal(arn) if isinstance(arn, str) else None
    if (not isinstance(account, str) or not ACCOUNT_ID.fullmatch(account)
            or parsed is None or parsed[3] != account or parsed[0] != "aws" or principal is None):
        raise OperationError("InferenceIdentityUnavailable", "No se pudo verificar la identidad AWS de inferencia.", 503)

    if is_diagnostic_readonly_role(arn):
        raise OperationError(
            "InferenceDiagnosticRoleForbidden",
            "No se permite usar el rol de diagnóstico de solo lectura para inferencia.",
            403,
        )

    if evaluated_account is not None and account == evaluated_account:
        if not allow_same_account_local:
            raise OperationError(
                "InferenceAccountConflict",
                "La cuenta AWS de inferencia debe ser distinta de la cuenta evaluada.",
                409,
            )
        if not allow_same_principal_local:
            diagnostic_principal = canonical_principal(diagnostic_identity_arn) if diagnostic_identity_arn else None
            if diagnostic_principal is None or _same_principal(arn, diagnostic_identity_arn):
                raise OperationError(
                    "InferenceIdentityConflict",
                    "La inferencia local en la misma cuenta requiere una identidad distinta del principal de diagnóstico.",
                    409,
                )

    return {
        "account_id": account,
        "arn": arn,
        "principal": principal,
        "region": inference_report.get("region"),
    }


def _inference_client_config(read_timeout: int) -> Config:
    base = main.CLIENT_CONFIG
    kwargs: dict[str, Any] = {
        # Keep the STS-verified session as the caller even if a Bedrock API key is configured.
        "signature_version": "v4",
        "auth_scheme_preference": "sigv4",
        "read_timeout": read_timeout,
        # Force a single attempt at the SDK layer so hidden retries never mask real Bedrock costs.
        "retries": {"mode": "standard", "total_max_attempts": 1},
    }
    for attr in (
        "connect_timeout",
        "max_pool_connections",
        "parameter_validation",
        "user_agent_extra",
        "ignore_configured_endpoint_urls",
        "use_fips_endpoint",
        "use_dualstack_endpoint",
    ):
        value = getattr(base, attr, None)
        if value is not None:
            kwargs[attr] = value
    return Config(**kwargs)


def _aws_error_code(exc: BaseException) -> str:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = (response.get("Error") or {}).get("Code")
        if isinstance(code, str) and code:
            return code
    return type(exc).__name__


def _bedrock_error(exc: BaseException) -> OperationError:
    code = _aws_error_code(exc)
    if main.failure(code)["category"] == "credentials":
        return OperationError(
            "BedrockCredentialsUnavailable",
            "Las credenciales AWS de inferencia no están disponibles o expiraron.",
            401,
        )
    if code in {"AccessDenied", "AccessDeniedException"}:
        return OperationError("BedrockAccessDenied", "AWS rechazó la invocación del modelo de recomendaciones.", 403)
    if code in {"ThrottlingException", "ServiceQuotaExceededException"}:
        return OperationError("BedrockThrottled", "Bedrock alcanzó el límite de invocación del modelo.", 503)
    if code in {"ValidationException", "ResourceNotFoundException", "ModelNotReadyException", "UnknownServiceError"}:
        return OperationError("BedrockModelUnavailable", "El modelo configurado no está disponible para esta conexión.", 503)
    return OperationError("BedrockUnavailable", "No se pudo completar la invocación de Bedrock.", 503)


def _error_category(error_code: str) -> str:
    if error_code in {"BedrockCredentialsUnavailable", "InferenceCredentialsUnavailable"}:
        return "authentication"
    if error_code in {"BedrockAccessDenied", "InferenceDiagnosticRoleForbidden"}:
        return "authorization"
    if error_code == "BedrockThrottled":
        return "quota"
    return "availability"


def _connect_inference_raw(
    config: InferenceConfig,
    *,
    session_factory: Callable[[Any], Any] | None = None,
    temporary_credentials: Any | None = None,
) -> tuple[dict[str, Any], Any]:
    if config.credential_source == "profile":
        settings = main.Settings(profile=config.profile, region=config.region, credential_source="profile")
        return main.connect_session(settings, session_factory=session_factory)
    if config.credential_source == "default_chain":
        settings = main.Settings(profile=None, region=config.region, credential_source="default_chain")
        factory = session_factory if session_factory is not None else (lambda s: boto3.Session(region_name=s.region))
        if config.instance_role is not None:
            policy = config.instance_role

            def instance_session(settings):
                session = factory(settings)
                if getattr(session.get_credentials(), "method", None) != "iam-role":
                    raise OperationError("InferenceIdentityUnavailable", "Se requieren credenciales del rol de EC2.", 503)
                session.events.register("before-parameter-build.bedrock-runtime", policy.guard_request)
                return session

            report, session = main.connect_session(settings, session_factory=instance_session)
            if report.get("status") == "connected":
                arn = report["identity"]["arn"]
                if not re.fullmatch(r"arn:aws:sts::[0-9]{12}:assumed-role/[^/]+/[^/]+", arn) or not _same_principal(arn, policy.role_arn):
                    raise OperationError("InferenceIdentityChanged", "El rol de EC2 no coincide con el autorizado.", 503)
            return report, session
        return main.connect_session(settings, session_factory=factory)
    if config.credential_source == "temporary":
        if temporary_credentials is None:
            raise OperationError(
                "InferenceCredentialsUnavailable",
                "Se requieren credenciales temporales activas para la sesión de inferencia.",
                401,
            )
        settings = main.Settings(profile=None, region=config.region, credential_source="temporary")
        if session_factory is not None:
            factory = session_factory
        elif hasattr(temporary_credentials, "create_session"):
            factory = temporary_credentials.create_session
        else:
            factory = lambda s: main.temporary_session(
                s.region,
                temporary_credentials.access_key_id,
                temporary_credentials.secret_access_key,
                temporary_credentials.session_token,
            )
        return main.connect_session(settings, session_factory=factory)
    raise OperationError("RecommendationsDisabled", "La generación de recomendaciones con Bedrock está desactivada.", 503)


def verify_inference_connection(*, credential_source, region, profile=None, temporary_credentials=None,
                                session_factory=None):
    """Verify an explicit inference identity through STS only; no scan or Bedrock permissions needed."""
    try:
        config = InferenceConfig(profile=profile, region=region, model_id="bedrock-connection-verification",
                                 credential_source=credential_source)
    except ValueError:
        raise OperationError("InvalidInferenceConnection", "Revisa la región, perfil y origen de credenciales.", 422) from None
    identity, _ = _connect_and_validate(config, None, temporary_credentials=temporary_credentials,
                                        session_factory=session_factory, credential_errors_as_unauthorized=True)
    from datetime import datetime, timezone
    return {**identity, "verified_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}


def verify_temporary_inference_session(
    temporary_credentials: Any,
    region: str,
    *,
    session_factory: Callable[[Any], Any] | None = None,
) -> dict[str, Any]:
    """Verify independent temporary AWS credentials via STS and reject DataLensReadOnlyRole."""
    if not isinstance(region, str) or region not in aws_regions():
        raise OperationError("AwsRegionInvalid", "Indica una región AWS reconocida por el SDK.", 422)
    settings = main.Settings(profile=None, region=region, credential_source="temporary")
    if session_factory is not None:
        factory = session_factory
    elif hasattr(temporary_credentials, "create_session"):
        factory = temporary_credentials.create_session
    else:
        factory = lambda s: main.temporary_session(
            s.region,
            temporary_credentials.access_key_id,
            temporary_credentials.secret_access_key,
            temporary_credentials.session_token,
        )
    report, session = main.connect_session(settings, session_factory=factory)
    if (report.get("status") != "connected" or session is None
            or report.get("region") != region or session.region_name != region):
        err = report.get("error") or {}
        if err.get("category") == "credentials":
            raise OperationError(
                "InferenceCredentialsUnavailable",
                "Las credenciales temporales de inferencia no son válidas o expiraron.",
                401,
            )
        if err.get("category") == "access":
            raise OperationError(
                "BedrockAccessDenied",
                "AWS rechazó la verificación STS de las credenciales temporales de inferencia.",
                403,
            )
        raise OperationError(
            "InferenceIdentityUnavailable",
            "No se pudo verificar la identidad AWS de inferencia mediante STS.",
            503,
        )
    identity = validate_inference_identity(
        report,
        evaluated_account=None,
        diagnostic_identity_arn=None,
        allow_same_account_local=False,
    )
    return {
        **identity,
        "verified_at": report.get("timestamp_utc"),
    }


def _provenance_status(
    provenance: DiagnosticProvenance | None,
    evaluated_account: str | None,
) -> str:
    if provenance is None:
        return "not_provided" if evaluated_account is None else "legacy_untyped"
    return "verified" if provenance.verified else "unverified"


def _connect_and_validate(
    config: InferenceConfig | None,
    evaluated_account: str | None,
    *,
    diagnostic_identity_arn: str | None = None,
    provenance: DiagnosticProvenance | None = None,
    session_factory: Callable[[Any], Any] | None = None,
    temporary_credentials: Any | None = None,
    credential_errors_as_unauthorized: bool = False,
    allow_unverified_import: bool = False,
) -> tuple[dict[str, Any], Any]:
    if not isinstance(config, InferenceConfig):
        raise OperationError("RecommendationsDisabled", "La generación de recomendaciones con Bedrock está desactivada.", 503)
    effective_account, effective_diag_arn = validate_diagnostic_provenance(
        provenance,
        evaluated_account,
        diagnostic_identity_arn,
        allow_same_account_local=config.allow_same_account_local,
        allow_unverified_import=allow_unverified_import,
    )
    report, session = _connect_inference_raw(
        config,
        session_factory=session_factory,
        temporary_credentials=temporary_credentials,
    )
    if (report.get("status") != "connected" or session is None
            or report.get("region") != config.region or session.region_name != config.region):
        err = report.get("error") or {}
        if (config.credential_source == "temporary" or credential_errors_as_unauthorized) and err.get("category") == "credentials":
            raise OperationError(
                "InferenceCredentialsUnavailable",
                "Las credenciales temporales de inferencia no son válidas o expiraron.",
                401,
            )
        raise OperationError("InferenceIdentityUnavailable", "No se pudo verificar la identidad AWS de inferencia.", 503)
    identity = validate_inference_identity(
        report,
        effective_account,
        diagnostic_identity_arn=effective_diag_arn,
        allow_same_account_local=config.allow_same_account_local,
        allow_same_principal_local=config.allow_same_principal_local,
    )
    return identity, session


def _is_inference_profile(model_id: str) -> bool:
    if _INFERENCE_PROFILE_PREFIX_RE.match(model_id):
        return True
    return model_id.startswith("arn:") and ("inference-profile/" in model_id)


def check_model_availability(
    config: InferenceConfig | None,
    evaluated_account: str | None = None,
    diagnostic_identity_arn: str | None = None,
    *,
    provenance: DiagnosticProvenance | None = None,
    session_factory: Callable[[Any], Any] | None = None,
    temporary_credentials: Any | None = None,
) -> dict[str, Any]:
    """Verify independent STS identity and Bedrock control-plane availability without sending client data."""
    prov_status = _provenance_status(provenance, evaluated_account)
    if not isinstance(config, InferenceConfig):
        return {
            "status": "disabled",
            "identity_arn": None,
            "region": None,
            "model_id": None,
            "inference_mode": None,
            "capabilities": None,
            "provenance_status": prov_status,
            "available": False,
            "error_code": "RecommendationsDisabled",
            "details": {"category": "configuration", "message": "La generación con Bedrock está desactivada."},
        }

    inference_mode = detect_inference_mode(config.model_id)
    capabilities = describe_model_capabilities(config.model_id)

    effective_account, effective_diag_arn = validate_diagnostic_provenance(
        provenance,
        evaluated_account,
        diagnostic_identity_arn,
        allow_same_account_local=config.allow_same_account_local,
    )

    report, session = _connect_inference_raw(
        config,
        session_factory=session_factory,
        temporary_credentials=temporary_credentials,
    )
    if (report.get("status") != "connected" or session is None
            or report.get("region") != config.region or session.region_name != config.region):
        err = report.get("error") or {}
        err_category = err.get("category")
        if err_category == "credentials":
            error_code = "InferenceCredentialsUnavailable"
            http_status = 401
            default_message = "Las credenciales AWS de inferencia no están disponibles o expiraron."
        elif err_category == "access":
            error_code = "BedrockAccessDenied"
            http_status = 403
            default_message = "AWS rechazó la verificación de identidad o permisos para inferencia."
        else:
            error_code = "InferenceIdentityUnavailable"
            http_status = 503
            default_message = "No se pudo verificar la identidad AWS de inferencia mediante STS."
        return {
            "status": "error",
            "identity_arn": None,
            "region": config.region,
            "model_id": config.model_id,
            "inference_mode": inference_mode,
            "capabilities": capabilities,
            "provenance_status": prov_status,
            "available": False,
            "error_code": error_code,
            "details": {
                "category": _error_category(error_code),
                "http_status": http_status,
                "aws_error_code": err.get("code"),
                "message": err.get("message") or default_message,
            },
        }

    identity = validate_inference_identity(
        report,
        effective_account,
        diagnostic_identity_arn=effective_diag_arn,
        allow_same_account_local=config.allow_same_account_local,
        allow_same_principal_local=config.allow_same_principal_local,
    )
    principal = identity["principal"]

    try:
        client = session.client(
            "bedrock",
            region_name=config.region,
            config=_inference_client_config(config.read_timeout),
            verify=True,
        )
        if _is_inference_profile(config.model_id):
            response = client.get_inference_profile(inferenceProfileIdentifier=config.model_id)
            profile_status = response.get("status")
            available = profile_status in (None, "ACTIVE")
            details = {
                "check_operation": "get_inference_profile",
                "profile_status": profile_status,
                "type": response.get("type"),
                "inference_mode": inference_mode,
            }
        else:
            response = client.get_foundation_model(modelIdentifier=config.model_id)
            model_details = response.get("modelDetails") or {}
            lifecycle_status = (model_details.get("modelLifecycle") or {}).get("status")
            available = lifecycle_status in (None, "ACTIVE")
            details = {
                "check_operation": "get_foundation_model",
                "lifecycle_status": lifecycle_status,
                "inference_types": model_details.get("inferenceTypesSupported"),
                "inference_mode": inference_mode,
            }
    except (ClientError, BotoCoreError) as exc:
        op_err = _bedrock_error(exc)
        aws_code = _aws_error_code(exc)
        LOGGER.warning(
            "Bedrock availability check failed: region=%s model_id=%s principal=%s error_code=%s",
            config.region,
            config.model_id,
            principal,
            aws_code,
        )
        return {
            "status": "error",
            "identity_arn": principal,
            "region": config.region,
            "model_id": config.model_id,
            "inference_mode": inference_mode,
            "capabilities": capabilities,
            "provenance_status": prov_status,
            "available": False,
            "error_code": op_err.code,
            "details": {
                "category": _error_category(op_err.code),
                "http_status": op_err.status,
                "aws_error_code": aws_code,
                "message": op_err.message,
            },
        }

    return {
        "status": "available" if available else "unavailable",
        "identity_arn": principal,
        "region": config.region,
        "model_id": config.model_id,
        "inference_mode": inference_mode,
        "capabilities": capabilities,
        "provenance_status": prov_status,
        "available": available,
        "error_code": None if available else "BedrockModelUnavailable",
        "details": details,
    }


def list_available_models(
    *,
    credential_source: str,
    region: str,
    profile: str | None = None,
    read_timeout: int = DEFAULT_READ_TIMEOUT,
    temporary_credentials: Any | None = None,
    session_factory: Callable[[Any], Any] | None = None,
    credential_errors_as_unauthorized: bool = False,
) -> dict[str, Any]:
    """List active Bedrock inference profiles and on-demand text foundation models in a region (read-only)."""
    try:
        probe_config = InferenceConfig(
            profile=None if credential_source == "temporary" else profile,
            region=region,
            model_id="bedrock-model-discovery",
            read_timeout=read_timeout,
            credential_source=credential_source,
        )
    except ValueError as exc:
        raise OperationError("IncompatibleInferenceParameter", str(exc), 422) from None

    identity, session = _connect_and_validate(
        probe_config,
        evaluated_account=None,
        diagnostic_identity_arn=None,
        provenance=None,
        session_factory=session_factory,
        temporary_credentials=temporary_credentials,
        credential_errors_as_unauthorized=credential_errors_as_unauthorized,
    )
    principal = identity["principal"]

    client = session.client(
        "bedrock",
        region_name=region,
        config=_inference_client_config(read_timeout),
        verify=True,
    )

    discovered: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    profile_error: OperationError | None = None
    fm_error: OperationError | None = None

    # 1. Active inference profiles (cross-region / system-defined / application)
    try:
        next_token: str | None = None
        for _ in range(3):
            req: dict[str, Any] = {"maxResults": 100}
            if next_token:
                req["nextToken"] = next_token
            resp = client.list_inference_profiles(**req)
            for item in resp.get("inferenceProfileSummaries") or []:
                if not isinstance(item, Mapping):
                    continue
                if item.get("status") not in (None, "ACTIVE"):
                    continue
                pid = item.get("inferenceProfileId")
                if not isinstance(pid, str) or not pid.strip():
                    continue
                pid = pid.strip()
                name = str(item.get("inferenceProfileName") or pid).strip()
                ptype = str(item.get("type") or "INFERENCE_PROFILE").strip()
                discovered[pid] = {
                    "model_id": pid,
                    "label": f"{name} [Perfil]",
                    "provider": pid.split(".")[1].capitalize() if len(pid.split(".")) > 1 else "AWS Bedrock",
                    "source": "inference_profile",
                    "profile_type": ptype,
                    "recommended_regions": [region],
                    "capabilities": describe_model_capabilities(pid),
                }
            next_token = resp.get("nextToken")
            if not next_token:
                break
    except (ClientError, BotoCoreError) as exc:
        profile_error = _bedrock_error(exc)
        if profile_error.status == 401:
            raise profile_error from None
        warnings.append(
            f"No se pudieron listar inference profiles ({_aws_error_code(exc)}): {profile_error.message}"
        )

    # 2. Active ON_DEMAND text foundation models
    try:
        resp = client.list_foundation_models(byOutputModality="TEXT")
        for item in resp.get("modelSummaries") or []:
            if not isinstance(item, Mapping):
                continue
            lifecycle = (item.get("modelLifecycle") or {}).get("status")
            if lifecycle not in (None, "ACTIVE"):
                continue
            inf_types = item.get("inferenceTypesSupported") or []
            if "ON_DEMAND" not in inf_types:
                continue
            mid = item.get("modelId")
            if not isinstance(mid, str) or not mid.strip() or mid.strip() in discovered:
                continue
            mid = mid.strip()
            provider = str(item.get("providerName") or "AWS Bedrock").strip()
            mname = str(item.get("modelName") or mid).strip()
            discovered[mid] = {
                "model_id": mid,
                "label": f"{provider} {mname} [On-Demand]",
                "provider": provider,
                "source": "foundation_model",
                "profile_type": "ON_DEMAND",
                "recommended_regions": [region],
                "capabilities": describe_model_capabilities(mid),
            }
    except (ClientError, BotoCoreError) as exc:
        fm_error = _bedrock_error(exc)
        if fm_error.status == 401:
            raise fm_error from None
        warnings.append(
            f"No se pudieron listar modelos fundacionales ({_aws_error_code(exc)}): {fm_error.message}"
        )

    if not discovered and profile_error is not None and fm_error is not None:
        raise profile_error

    models_sorted = sorted(
        discovered.values(),
        key=lambda m: (0 if m["source"] == "inference_profile" else 1, m["provider"].lower(), m["model_id"].lower()),
    )
    warnings.append(
        "El listado refleja modelos e inference profiles activos en la región; no garantiza formularios de uso de terceros ni permisos efectivos de InvokeModel."
    )
    return {
        "identity_arn": principal,
        "region": region,
        "count": len(models_sorted),
        "models": models_sorted,
        "warnings": warnings,
    }


def _build_inference_config(config: InferenceConfig) -> dict[str, Any]:
    capabilities = describe_model_capabilities(config.model_id)
    if config.effort is not None and not capabilities["supports_effort"]:
        raise OperationError(
            "IncompatibleInferenceParameter",
            "El modelo seleccionado no admite el parámetro 'effort' en Bedrock Converse.",
            422,
        )
    inference_config: dict[str, Any] = {"maxTokens": config.max_tokens}
    # Reasoning/effort modes in Bedrock reject non-default temperature values.
    if config.temperature is not None and (
        config.effort is None or capabilities.get("temperature_compatible_with_effort", False)
    ):
        inference_config["temperature"] = float(config.temperature)
    return inference_config


def _build_output_config(config: InferenceConfig, output_schema: Mapping[str, Any] | None) -> dict[str, Any] | None:
    capabilities = describe_model_capabilities(config.model_id)
    output_config: dict[str, Any] = {}
    if config.effort is not None:
        if not capabilities["supports_effort"]:
            raise OperationError(
                "IncompatibleInferenceParameter",
                "El modelo seleccionado no admite el parámetro 'effort' en Bedrock Converse.",
                422,
            )
        output_config["effort"] = config.effort
    if output_schema is not None:
        if capabilities["supports_json_schema_output_format"]:
            if isinstance(output_schema, Mapping) and "schema" in output_schema and "type" not in output_schema:
                raw_schema = output_schema["schema"]
                schema_str = raw_schema if isinstance(raw_schema, str) else json.dumps(raw_schema, ensure_ascii=False)
                schema_name = str(output_schema.get("name") or "recommendation_response")
            else:
                schema_str = json.dumps(output_schema, ensure_ascii=False)
                schema_name = "recommendation_response"
            output_config["textFormat"] = {
                "type": "json_schema",
                "structure": {
                    "jsonSchema": {
                        "schema": schema_str,
                        "name": schema_name,
                    }
                },
            }
        else:
            LOGGER.info(
                "Omitting outputConfig.textFormat for model_id=%s (json_schema unsupported by capability profile)",
                config.model_id,
            )
    return output_config or None


def _valid_token_count(value: Any) -> int | None:
    if type(value) is int and 0 <= value < 2**31:
        return value
    return None


def _build_safe_converse_metadata(
    config: InferenceConfig,
    inference_config_payload: Mapping[str, Any],
    output_config_payload: Mapping[str, Any] | None,
    inference_mode: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build non-sensitive metadata describing the effective Bedrock Converse parameters."""
    text_format = (
        output_config_payload.get("textFormat")
        if isinstance(output_config_payload, Mapping)
        else None
    )
    if isinstance(text_format, Mapping):
        json_schema_cfg = (
            (text_format.get("structure") or {}).get("jsonSchema")
            if isinstance(text_format.get("structure"), Mapping)
            else None
        )
        structured_output_config: dict[str, Any] = {
            "enabled": True,
            "type": text_format.get("type"),
            "schema_name": json_schema_cfg.get("name") if isinstance(json_schema_cfg, Mapping) else None,
        }
    else:
        structured_output_config = {
            "enabled": False,
            "type": None,
            "schema_name": None,
        }

    effective_converse_params: dict[str, Any] = {
        "modelId": config.model_id,
        "region": config.region,
        "inference_mode": inference_mode,
        "inferenceConfig": dict(inference_config_payload),
        "effort": (
            output_config_payload.get("effort")
            if isinstance(output_config_payload, Mapping)
            else None
        ),
        "outputConfig_present": output_config_payload is not None,
        "thinking_requested": False,
        "read_timeout": config.read_timeout,
    }
    return effective_converse_params, structured_output_config


def _extract_safe_text_blocks(blocks: Any) -> list[str]:
    """Extract only public text blocks, strictly ignoring thinking/reasoningContent blocks."""
    if not isinstance(blocks, list):
        return []
    texts: list[str] = []
    for block in blocks:
        if not isinstance(block, Mapping):
            continue
        if "reasoningContent" in block or "thinking" in block:
            continue
        if block.get("type") in {"thinking", "reasoning", "redacted_thinking"}:
            continue
        if "text" in block and isinstance(block["text"], str):
            texts.append(block["text"])
    return texts


def _parse_converse_response(
    response: Mapping[str, Any],
    model_id: str,
    latency_ms: int,
    *,
    region: str | None = None,
    inference_mode: str | None = None,
    effective_converse_params: Mapping[str, Any] | None = None,
    structured_output_config: Mapping[str, Any] | None = None,
) -> ConverseResult:
    resolved_mode = inference_mode or detect_inference_mode(model_id)

    raw_stop_reason = response.get("stopReason") if isinstance(response, Mapping) else None
    stop_reason: str | None = (
        raw_stop_reason.strip()
        if isinstance(raw_stop_reason, str) and raw_stop_reason.strip()
        else None
    )

    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cache_read_input_tokens: int | None = None
    cache_write_input_tokens: int | None = None
    usage = response.get("usage") if isinstance(response, Mapping) else None
    if isinstance(usage, Mapping):
        input_tokens = _valid_token_count(usage.get("inputTokens"))
        output_tokens = _valid_token_count(usage.get("outputTokens"))
        total_tokens = _valid_token_count(usage.get("totalTokens"))
        if total_tokens is None and input_tokens is not None and output_tokens is not None:
            total_tokens = input_tokens + output_tokens
        cache_read_input_tokens = _valid_token_count(usage.get("cacheReadInputTokens"))
        cache_write_input_tokens = _valid_token_count(usage.get("cacheWriteInputTokens"))

    if input_tokens is not None and output_tokens is not None:
        usage_status = "measured"
    elif input_tokens is not None or output_tokens is not None:
        usage_status = "partial"
    else:
        usage_status = "unknown"

    # Extract any public text blocks safely before validation so truncated/non-end_turn
    # responses still preserve raw_response_text in telemetry (never thinking/reasoningContent).
    extracted_raw_text: str | None = None
    try:
        output_obj = response.get("output") if isinstance(response, Mapping) else None
        msg_obj = output_obj.get("message") if isinstance(output_obj, Mapping) else None
        raw_blocks = msg_obj.get("content") if isinstance(msg_obj, Mapping) else None
        safe_texts = _extract_safe_text_blocks(raw_blocks)
        if safe_texts:
            joined = "".join(safe_texts)
            encoded = joined.encode("utf-8", errors="replace")
            if len(encoded) > MAX_CONVERSE_RESPONSE_BYTES:
                extracted_raw_text = encoded[:MAX_CONVERSE_RESPONSE_BYTES].decode("utf-8", errors="ignore")
            else:
                extracted_raw_text = joined
    except (TypeError, ValueError, AttributeError):
        extracted_raw_text = None

    eff_params_copy = dict(effective_converse_params) if isinstance(effective_converse_params, Mapping) else None
    struct_cfg_copy = dict(structured_output_config) if isinstance(structured_output_config, Mapping) else None

    telemetry: dict[str, Any] = {
        "model_id": model_id,
        "region": region,
        "inference_mode": resolved_mode,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "cache_read_input_tokens": cache_read_input_tokens,
        "cache_write_input_tokens": cache_write_input_tokens,
        "usage_status": usage_status,
        "latency_ms": latency_ms,
        "stop_reason": stop_reason,
        "effective_converse_params": eff_params_copy,
        "structured_output_config": struct_cfg_copy,
        "raw_response_text": extracted_raw_text,
    }

    failure = OperationError(
        "InvalidRecommendationOutput",
        "El modelo devolvió una respuesta que no se pudo validar.",
        502,
        telemetry=telemetry,
    )
    try:
        message = response["output"]["message"]
        blocks = message["content"]
        if stop_reason != "end_turn" or message["role"] != "assistant" or not isinstance(blocks, list):
            raise failure
        raw_text_candidates = [
            block["text"]
            for block in blocks
            if isinstance(block, Mapping)
            and "text" in block
            and "reasoningContent" not in block
            and "thinking" not in block
            and block.get("type") not in {"thinking", "reasoning", "redacted_thinking"}
        ]
        if not raw_text_candidates or any(not isinstance(value, str) for value in raw_text_candidates):
            raise failure
        if sum(map(len, raw_text_candidates)) > MAX_CONVERSE_RESPONSE_BYTES:
            raise failure
        text = "".join(raw_text_candidates)
        if not text.strip() or len(text.encode("utf-8")) > MAX_CONVERSE_RESPONSE_BYTES:
            raise failure
    except (KeyError, TypeError, UnicodeError):
        raise failure from None

    return ConverseResult(
        text=text,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        stop_reason=stop_reason,
        model_id=model_id,
        latency_ms=latency_ms,
        total_tokens=total_tokens,
        cache_read_input_tokens=cache_read_input_tokens,
        cache_write_input_tokens=cache_write_input_tokens,
        region=region,
        inference_mode=resolved_mode,
        effective_converse_params=eff_params_copy,
        structured_output_config=struct_cfg_copy,
        raw_response_text=text,
    )


def invoke_converse(
    config: InferenceConfig | None,
    evaluated_account: str | None,
    system_prompt: str,
    user_prompt: str,
    diagnostic_identity_arn: str | None = None,
    output_schema: Mapping[str, Any] | None = None,
    session_factory: Callable[[Any], Any] | None = None,
    *,
    provenance: DiagnosticProvenance | None = None,
    temporary_credentials: Any | None = None,
) -> ConverseResult:
    """Execute a single tool-free Bedrock Converse call using an independent verified STS identity."""
    identity, session = _connect_and_validate(
        config,
        evaluated_account,
        diagnostic_identity_arn=diagnostic_identity_arn,
        provenance=provenance,
        session_factory=session_factory,
        temporary_credentials=temporary_credentials,
    )
    assert config is not None  # Narrow type for static checkers after _connect_and_validate.

    inference_config_payload = _build_inference_config(config)
    request: dict[str, Any] = {
        "modelId": config.model_id,
        "system": [{"text": system_prompt}],
        "messages": [{"role": "user", "content": [{"text": user_prompt}]}],
        "inferenceConfig": inference_config_payload,
    }
    output_config = _build_output_config(config, output_schema)
    if output_config is not None:
        request["outputConfig"] = output_config

    inference_mode = detect_inference_mode(config.model_id)
    effective_converse_params, structured_output_config = _build_safe_converse_metadata(
        config,
        inference_config_payload,
        output_config,
        inference_mode,
    )
    started = time.monotonic()
    try:
        client = session.client(
            "bedrock-runtime",
            region_name=config.region,
            config=_inference_client_config(config.read_timeout),
            verify=True,
        )
        response = client.converse(**request)
    except (ClientError, BotoCoreError) as exc:
        latency_ms = max(0, round((time.monotonic() - started) * 1000))
        aws_code = _aws_error_code(exc)
        mapped = _bedrock_error(exc)
        mapped.telemetry = {
            "model_id": config.model_id,
            "region": config.region,
            "inference_mode": inference_mode,
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
            "usage_status": "unknown",
            "latency_ms": latency_ms,
            "stop_reason": None,
            "aws_error_code": aws_code,
            "effective_converse_params": effective_converse_params,
            "structured_output_config": structured_output_config,
            "raw_response_text": None,
        }
        LOGGER.warning(
            "Bedrock converse failed: region=%s model_id=%s mode=%s principal=%s effort=%s error_code=%s status=%s",
            config.region,
            config.model_id,
            inference_mode,
            identity["principal"],
            config.effort,
            aws_code,
            mapped.status,
        )
        raise mapped from None
    latency_ms = max(0, round((time.monotonic() - started) * 1000))

    result = _parse_converse_response(
        response,
        config.model_id,
        latency_ms,
        region=config.region,
        inference_mode=inference_mode,
        effective_converse_params=effective_converse_params,
        structured_output_config=structured_output_config,
    )
    LOGGER.info(
        "Bedrock converse completed: region=%s model_id=%s mode=%s principal=%s stop_reason=%s latency_ms=%s input_tokens=%s output_tokens=%s total_tokens=%s",
        config.region,
        result.model_id,
        result.inference_mode,
        identity["principal"],
        result.stop_reason,
        result.latency_ms,
        result.input_tokens,
        result.output_tokens,
        result.total_tokens,
    )
    return result

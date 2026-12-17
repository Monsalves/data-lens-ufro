"""Per-execution policy; null removes a user ceiling, never a technical guard."""
from threading import TIMEOUT_MAX
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field
from backend.recommendations.mcp_capabilities import (
    LOCAL_REQUEST_MAX_BYTES, MAX_RETAINED_BYTES, MCP_REQUEST_TIMEOUT_SECONDS,
    MONGO_DOCUMENT_SOURCE, MCP_TIMEOUT_SOURCE, public_model_limits,
)

from backend.recommendations.autonomous_settings import DEFAULTS as AUTONOMOUS_DEFAULTS, ORIENTATION

Orientation = Literal["autonomous_optimized", "autonomous", "guides", "skills", "on_demand", "grounded", "independent_verifier", "evidence_first"]
ON_DEMAND_ORIENTATIONS = frozenset({ORIENTATION, "on_demand", "grounded", "independent_verifier", "evidence_first"})
DEFAULT_VERIFIER_MODEL_ID = "us.anthropic.claude-sonnet-5-5"


def resolve_orientation(orientation, guidance_enabled):
    if orientation is None:
        return "guides" if guidance_enabled else "autonomous"
    if orientation not in get_args(Orientation) or (
            guidance_enabled is not None and guidance_enabled != (orientation == "guides")):
        raise ValueError("Incompatible agent orientation")
    return orientation


DEFAULTS = dict(max_rounds=5, max_queries=6, max_seconds=90, max_total_tokens=64000,
                max_estimated_cost_usd=0.25, read_timeout_seconds=10, max_output_tokens=4096)
TECHNICAL = dict(max_message_bytes=LOCAL_REQUEST_MAX_BYTES,
                 max_output_bytes=MAX_RETAINED_BYTES, max_retained_bytes=MAX_RETAINED_BYTES,
                 mcp_request_timeout_seconds=MCP_REQUEST_TIMEOUT_SECONDS)
PositiveInt = Annotated[int, Field(gt=0, le=2**53 - 1, strict=True)]
PositiveNumber = Annotated[float, Field(gt=0, allow_inf_nan=False)]
SocketTimeout = Annotated[float, Field(gt=0, le=TIMEOUT_MAX, allow_inf_nan=False)]
# Converse models maxTokens as a Smithy Integer, a signed 32-bit value.
OutputTokenLimit = Annotated[int, Field(gt=0, le=2**31 - 1, strict=True)]


class ExecutionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["default", "custom", "unbounded"] = "default"
    prompt_caching: bool = False
    max_rounds: PositiveInt | None = None
    max_queries: PositiveInt | None = None
    max_seconds: PositiveNumber | None = None
    max_total_tokens: PositiveInt | None = None
    max_estimated_cost_usd: PositiveNumber | None = None
    read_timeout_seconds: SocketTimeout | None = None
    max_output_tokens: OutputTokenLimit | None = None

    def effective(self, model_id=None, *, autonomous=False):
        defaults = AUTONOMOUS_DEFAULTS["limits"] if autonomous else DEFAULTS
        user = dict(defaults) if self.mode == "default" else {
            key: getattr(self, key) if self.mode == "custom" else None for key in defaults}
        provider = public_model_limits(model_id)
        output = user["max_output_tokens"]
        ceiling = provider["max_output_tokens"]
        # Do not reserve the entire provider maximum against an unrelated custom budget.
        if output is None and user["max_total_tokens"] is None and user["max_estimated_cost_usd"] is None:
            output = ceiling
        if output is not None and ceiling is not None and output > ceiling:
            if self.mode == "default" or autonomous:
                output = ceiling
            else:
                raise ValueError("max_output_tokens supera el máximo documentado del modelo")
        timeout = user["read_timeout_seconds"]
        provider_timeout = provider["inference_timeout_seconds"]
        if timeout is None or (autonomous and provider_timeout is not None and timeout > provider_timeout):
            timeout = provider_timeout
        return {**user, **TECHNICAL, "provider": provider, "prompt_caching": self.prompt_caching,
                "effective_max_output_tokens": output,
                "effective_read_timeout_seconds": timeout,
                "technical_guards": {
                    "request_bytes_policy": "16 MiB de payload de trabajo por ejecución para acotar memoria con trabajadores concurrentes.",
                    "retained_bytes_source": MONGO_DOCUMENT_SOURCE,
                    "retained_bytes_policy": "Presupuesto local compartido de historial, intentos y fuentes; BSON final se valida al persistir.",
                    "mcp_timeout_source": MCP_TIMEOUT_SOURCE,
                    "mcp_timeout_policy": "60 s por solicitud MCP; política local finita, independiente del timeout Bedrock.",
                    "bedrock_read_timeout_policy": "Sin tope de lectura SDK si el proveedor y el usuario omiten el valor. El plazo global, si se configura, acota cada llamada.",
                    "socket_timeout_max_seconds": TIMEOUT_MAX,
                    "bedrock_connect_timeout_seconds": 5,
                    "bedrock_sdk_attempts": 1,
                    "bedrock_max_tokens_parameter_max": 2**31 - 1,
                    "output_projection_policy": "Si maxTokens se omite, la proyección reserva solo entrada estimada; no promete un máximo de gasto/tokens. El uso real se comprueba tras cada llamada.",
                    "token_estimate_policy": "bytes UTF-8 / 2 + 512 aproxima presupuestos de usuario; no mide tokens ni prueba capacidad de contexto.",
                }}

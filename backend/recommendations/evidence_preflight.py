"""Free pre-flight for Evidence-First: stage plan, limit sanity and MCP availability.

Nothing here invokes Bedrock. The stage policy is the single source for the output-token ceiling, effort and
caching that every Evidence-First stage sends, so the plan shown before a run is the request that is built.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from time import monotonic
from typing import Any, Callable

from backend.recommendations.evidence_documentation import (
    OPTIONAL_DOCUMENTATION_TOOLS, REQUIRED_DOCUMENTATION_TOOLS, documentation_stdio_factory,
    resolve_documentation_stdio,
)
from backend.recommendations.inference import OperationError, describe_model_capabilities
from backend.recommendations.knowledge import ENDPOINT, REMOTE
from backend.recommendations.mcp_capabilities import prompt_cache_support, public_model_limits
from backend.recommendations.telemetry import lookup_pricing_rate

# role: which configured model serves the stage. output: ceiling used when the user did not set one.
# minimum: below this a single structured answer cannot fit. effort: used when the model supports effort.
STAGE_POLICY = {
    # Research is tool-driven: lower effort makes the model call fewer tools (Claude effort docs). A real Haiku 5.5 run
    # at "low" answered without a single document query.
    "evidence_research": {"role": "investigator", "output": 32768, "minimum": 4096, "effort": "medium"},
    "evidence_focused_research": {"role": "investigator", "output": 32768, "minimum": 4096, "effort": "medium"},
    "evidence_synthesis": {"role": "synthesizer", "output": 24576, "minimum": 4096, "effort": "medium"},
    "evidence_mechanical_repair": {"role": "synthesizer", "output": 16384, "minimum": 2048, "effort": "medium"},
    "evidence_verification": {"role": "verifier", "output": 4096, "minimum": 2048, "effort": "medium"},
    "evidence_semantic_repair": {"role": "synthesizer", "output": 8192, "minimum": 2048, "effort": "medium"},
    "evidence_reverification": {"role": "verifier", "output": 4096, "minimum": 2048, "effort": "medium"},
    "evidence_document_selection": {"role": "selector", "output": 8192, "minimum": 2048, "effort": None},
}
MAX_MODEL_READ_SECONDS = 180
MIN_READ_TIMEOUT_SECONDS = 30
MIN_ROUNDS = 4
RECOMMENDED_ROUNDS = 16
MIN_RUN_SECONDS = 120
MCP_CHECK_TIMEOUT_SECONDS = 75


def stage_output_tokens(stage: str, requested: int | None, provider_max: int | None) -> tuple[int, str]:
    """Ceiling for one stage. An explicit user value prevails; only the provider can lower it."""
    if requested is not None:
        if provider_max is not None and requested > provider_max:
            return provider_max, "provider"
        return requested, "user"
    default = STAGE_POLICY[stage]["output"]
    if provider_max is not None and default > provider_max:
        return provider_max, "provider"
    return default, "stage_default"


def stage_read_timeout(requested: float | None, provider_timeout: float | None) -> tuple[float, str]:
    if requested is not None:
        return (min(requested, provider_timeout) if provider_timeout else requested), "user"
    return (min(MAX_MODEL_READ_SECONDS, provider_timeout) if provider_timeout else MAX_MODEL_READ_SECONDS), \
        "stage_default"


def stage_effort(stage: str, model_id: str, explicit: str | None = None) -> str | None:
    """Effort sent to the model, or None when the model does not document the parameter."""
    if not describe_model_capabilities(model_id)["supports_effort"]:
        return None
    return explicit or STAGE_POLICY[stage]["effort"]


def requested_settings(settings) -> dict[str, Any]:
    """Values the user explicitly asked for. Preset defaults and unbounded mode request nothing."""
    custom = settings.mode == "custom"
    return {key: (getattr(settings, key) if custom else None) for key in (
        "max_rounds", "max_queries", "max_seconds", "max_total_tokens", "max_estimated_cost_usd",
        "read_timeout_seconds", "max_output_tokens")}


def stage_models(models: dict[str, str], selector_model_id: str | None) -> dict[str, str | None]:
    return {"investigator": models["investigator_model_id"], "synthesizer": models["synthesizer_model_id"],
            "verifier": models["verifier_model_id"], "selector": selector_model_id}


def stage_plan(settings, models: dict[str, str], *, selector_model_id: str | None = None,
               selector_enabled: bool = False) -> list[dict[str, Any]]:
    """Requested versus effective limits for every stage, as the engine will build them."""
    asked = requested_settings(settings)
    by_role = stage_models(models, selector_model_id)
    rows = []
    for stage, policy in STAGE_POLICY.items():
        model_id = by_role[policy["role"]]
        if model_id is None or (policy["role"] == "selector" and not selector_enabled):
            continue
        provider = public_model_limits(model_id)
        output, source = stage_output_tokens(stage, asked["max_output_tokens"], provider["max_output_tokens"])
        timeout, timeout_source = stage_read_timeout(asked["read_timeout_seconds"],
                                                     provider["inference_timeout_seconds"])
        caps = describe_model_capabilities(model_id)
        rows.append({
            "stage": stage, "role": policy["role"], "model_id": model_id,
            "requested_max_output_tokens": asked["max_output_tokens"],
            "provider_max_output_tokens": provider["max_output_tokens"],
            "effective_max_output_tokens": output, "max_output_source": source,
            "minimum_output_tokens": policy["minimum"],
            "effective_read_timeout_seconds": timeout, "read_timeout_source": timeout_source,
            "effort": stage_effort(stage, model_id), "supports_effort": caps["supports_effort"],
        })
    return rows


def _issue(severity: str, code: str, message: str, **extra) -> dict[str, Any]:
    return {"severity": severity, "code": code, "message": message, **extra}


def check_limits(settings, plan: list[dict[str, Any]], models: dict[str, str]) -> list[dict[str, Any]]:
    """Reasons a configured run cannot finish, or is likely to fail after paid calls."""
    issues = []
    effective = settings.effective(models["investigator_model_id"])
    for key, minimum, label in (("max_rounds", MIN_ROUNDS, "rondas"), ("max_queries", 1, "consultas documentales"),
                                ("max_seconds", MIN_RUN_SECONDS, "segundos")):
        value = effective.get(key)
        if value is not None and value < minimum:
            issues.append(_issue("error", "LimitTooLow", (
                f"{label.capitalize()} efectivas: {value}. Evidence-First necesita al menos {minimum}.")))
    rounds = effective.get("max_rounds")
    if rounds is not None and MIN_ROUNDS <= rounds < RECOMMENDED_ROUNDS:
        issues.append(_issue("warning", "FewRounds", (
            f"Con {rounds} rondas (todas las etapas comparten el tope) es probable que la ejecución se detenga "
            f"antes de verificar. Se recomiendan {RECOMMENDED_ROUNDS} o más.")))
    read_timeout = effective.get("read_timeout_seconds")
    if read_timeout is not None and read_timeout < MIN_READ_TIMEOUT_SECONDS:
        issues.append(_issue("error", "ReadTimeoutTooLow", (
            f"Un tiempo de lectura de {read_timeout:g} s corta respuestas de miles de tokens y la llamada ya "
            f"enviada se cobra igual. Usa al menos {MIN_READ_TIMEOUT_SECONDS} s.")))
    if effective.get("max_estimated_cost_usd") is None:
        issues.append(_issue("warning", "NoCostCap", "No hay tope de costo estimado: nada detiene un gasto inesperado."))
    if effective.get("max_total_tokens") is None:
        issues.append(_issue("warning", "NoTokenCap", "No hay tope de tokens totales de la ejecución."))
    seen = set()
    for row in plan:
        stage, model_id = row["stage"], row["model_id"]
        if row["effective_max_output_tokens"] < row["minimum_output_tokens"]:
            issues.append(_issue("error", "OutputCeilingTooLow", (
                f"{stage}: {row['effective_max_output_tokens']} tokens de salida "
                f"({row['max_output_source']}) no alcanzan para una respuesta estructurada "
                f"(mínimo {row['minimum_output_tokens']})."), stage=stage))
        elif row["effective_max_output_tokens"] < STAGE_POLICY[stage]["output"]:
            issues.append(_issue("warning", "OutputCeilingBelowRecommended", (
                f"{stage}: {row['effective_max_output_tokens']} tokens de salida "
                f"({row['max_output_source']}); se recomiendan {STAGE_POLICY[stage]['output']}. "
                "Una respuesta truncada se descarta y se cobra."), stage=stage))
        if model_id in seen:
            continue
        seen.add(model_id)
        if effective.get("max_estimated_cost_usd") is not None and lookup_pricing_rate(
                model_id, models.get("region") or "us-east-1") is None:
            issues.append(_issue("error", "PricingUnavailable", (
                f"{model_id} no tiene tarifa en el catálogo para la región y el perfil indicados; "
                "el tope de costo no podría aplicarse."), model_id=model_id))
    if settings.prompt_caching:
        model_id = models["investigator_model_id"]
        support = prompt_cache_support(model_id)
        if support is None:
            issues.append(_issue("warning", "CachingUnverified", (
                f"{model_id} no figura como verificado para caché explícita; Bedrock puede rechazar la solicitud."),
                model_id=model_id))
        elif "tools" not in support["fields"]:
            issues.append(_issue("error", "CachingToolsUnsupported", (
                f"{model_id} no acepta puntos de caché en herramientas y la investigación los usa."),
                model_id=model_id))
        else:
            issues.append(_issue("info", "CachingScope", (
                f"La caché solo se aplica a la investigación (mínimo {support['min_tokens']} tokens por punto). "
                "Las etapas directas son llamadas únicas y no usan caché.")))
    return issues


def preflight_plan(settings, models: dict[str, str], *, region: str | None = None,
                   selector_model_id: str | None = None, selector_enabled: bool = False) -> dict[str, Any]:
    plan = stage_plan(settings, models, selector_model_id=selector_model_id, selector_enabled=selector_enabled)
    issues = check_limits(settings, plan, {**models, "region": region})
    return {"stages": plan, "issues": issues, "ok": not any(row["severity"] == "error" for row in issues)}


# --- MCP availability -------------------------------------------------------------------------------------

def _knowledge_client():
    """Anonymous Streamable HTTP client for the public AWS Knowledge MCP, outside any run."""
    import httpx2
    from mcp.client.streamable_http import streamable_http_client
    from strands.tools.mcp import MCPClient

    @asynccontextmanager
    async def transport():
        async with httpx2.AsyncClient(trust_env=False, timeout=25, follow_redirects=False) as http:
            async with streamable_http_client(ENDPOINT, http_client=http) as streams:
                yield streams

    return MCPClient(transport, tool_filters={"allowed": list(REMOTE.values())}, auto_reconnect=False,
                     startup_timeout=25)


def knowledge_client() -> Any:
    return _knowledge_client()


def _list_tools(factory: Callable[[], Any]) -> dict[str, dict]:
    client = factory()
    with client:
        return {tool.tool_name: tool.tool_spec["inputSchema"]["json"] for tool in client.list_tools_sync()}


def _run_with_timeout(work: Callable[[], Any], seconds: float) -> Any:
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mcp-preflight")
    future = pool.submit(work)
    try:
        return future.result(timeout=seconds)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def check_knowledge_server(*, client_factory: Callable[[], Any] | None = None,
                           timeout: float = MCP_CHECK_TIMEOUT_SECONDS) -> dict[str, Any]:
    started = monotonic()
    state = {"server": "knowledge", "status": "unavailable", "required_tools": sorted(REMOTE.values()),
             "tools": [], "missing_tools": []}
    try:
        tools = _run_with_timeout(lambda: _list_tools(client_factory or knowledge_client), timeout)
    except Exception as exc:
        state.update(error_type=type(exc).__name__ if not isinstance(exc, TimeoutError) else "Timeout")
    else:
        state["tools"] = sorted(name for name in tools if name in REMOTE.values())
        state["missing_tools"] = sorted(set(REMOTE.values()) - set(tools))
        search, read = tools.get(REMOTE["document_search"], {}), tools.get(REMOTE["document_read"], {})
        contract = ("search_phrase" in search.get("properties", {})
                    and "url" in read.get("properties", {}).get("requests", {}).get("items", {}).get("properties", {}))
        if state["missing_tools"]:
            state["status"] = "tools_missing"
        elif not contract:
            state.update(status="contract_mismatch")
        else:
            state["status"] = "available"
    state["latency_ms"] = round((monotonic() - started) * 1000)
    return state


def check_documentation_server(*, resolution: dict[str, Any] | None = None,
                               client_factory: Callable[[], Any] | None = None,
                               timeout: float = MCP_CHECK_TIMEOUT_SECONDS) -> dict[str, Any]:
    started = monotonic()
    resolution = resolution if resolution is not None else resolve_documentation_stdio()
    state = {"server": "documentation", "status": resolution["status"], "reason": resolution.get("reason"),
             "env_var": resolution.get("env_var"), "required_tools": list(REQUIRED_DOCUMENTATION_TOOLS),
             "tools": [], "missing_tools": [], "missing_optional_tools": []}
    factory = client_factory
    if factory is None:
        if resolution["status"] != "configured":
            state["latency_ms"] = 0
            return state
        factory = documentation_stdio_factory(resolution["config"], startup_timeout=timeout)
    state.update(status="unavailable", reason=None)
    try:
        tools = _run_with_timeout(lambda: _list_tools(factory), timeout)
    except Exception as exc:
        state.update(error_type=type(exc).__name__ if not isinstance(exc, TimeoutError) else "Timeout")
    else:
        state["tools"] = sorted(tools)
        state["missing_tools"] = sorted(set(REQUIRED_DOCUMENTATION_TOOLS) - set(tools))
        state["missing_optional_tools"] = sorted(set(OPTIONAL_DOCUMENTATION_TOOLS) - set(tools))
        contract = ("search_phrase" in tools.get("search_documentation", {}).get("properties", {})
                    and "url" in tools.get("read_documentation", {}).get("properties", {}))
        state["status"] = ("tools_missing" if state["missing_tools"]
                           else "available" if contract else "contract_mismatch")
    state["latency_ms"] = round((monotonic() - started) * 1000)
    return state


_CAUSES = {
    "env_var_missing": "la variable DATA_LENS_DOCUMENTATION_MCP_STDIO no existe en el proceso del backend "
                       "(expórtala en la misma terminal que inicia serve_local.sh, o usa el valor default)",
    "env_var_empty": "la variable DATA_LENS_DOCUMENTATION_MCP_STDIO está vacía",
    "invalid_json": "DATA_LENS_DOCUMENTATION_MCP_STDIO no es JSON válido",
    "config_rejected": "DATA_LENS_DOCUMENTATION_MCP_STDIO está fuera de la lista permitida (uvx, paquete fijado)",
    "command_not_found": "no se encontró el ejecutable indicado en PATH del backend",
}
_NAMES = {"knowledge": "AWS Knowledge MCP", "documentation": "AWS Documentation MCP"}


def describe_mcp_failure(state: dict[str, Any]) -> str:
    name = _NAMES[state["server"]]
    status = state["status"]
    if status in {"not_configured", "configuration_invalid"}:
        return f"{name}: {_CAUSES.get(state.get('reason'), 'configuración no válida')}."
    if status == "tools_missing":
        return f"{name}: faltan las herramientas {', '.join(state['missing_tools'])}."
    if status == "contract_mismatch":
        return f"{name}: el servidor cambió el esquema de sus herramientas."
    return f"{name}: no respondió ({state.get('error_type', 'error de conexión')})."


def check_mcp_servers(mode: str, *, resolution: dict[str, Any] | None = None,
                      knowledge_client_factory: Callable[[], Any] | None = None,
                      documentation_client_factory: Callable[[], Any] | None = None,
                      timeout: float = MCP_CHECK_TIMEOUT_SECONDS) -> dict[str, Any]:
    """Check every selected server concurrently. Never substitutes one server for another."""
    if mode not in {"knowledge", "documentation", "both"}:
        raise ValueError("documentation_mcp debe ser knowledge, documentation o both.")
    jobs = {}
    if mode in {"knowledge", "both"}:
        jobs["knowledge"] = lambda: check_knowledge_server(client_factory=knowledge_client_factory, timeout=timeout)
    if mode in {"documentation", "both"}:
        jobs["documentation"] = lambda: check_documentation_server(
            resolution=resolution, client_factory=documentation_client_factory, timeout=timeout)
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {name: pool.submit(job) for name, job in jobs.items()}
        servers = {name: future.result() for name, future in futures.items()}
    failures = [describe_mcp_failure(row) for row in servers.values() if row["status"] != "available"]
    return {"mode": mode, "ok": not failures, "servers": servers, "failures": failures}


def require_mcp_servers(mode: str, **kwargs) -> dict[str, Any]:
    """Raise before any paid call when a selected server is unavailable."""
    report = check_mcp_servers(mode, **kwargs)
    if not report["ok"]:
        raise OperationError(
            "MCPPreflightFailed",
            "No se inició la ejecución ni se consumió inferencia. " + " ".join(report["failures"]),
            409, telemetry={"mcp": report})
    return report


def require_plan(report: dict[str, Any]) -> dict[str, Any]:
    errors = [row["message"] for row in report["issues"] if row["severity"] == "error"]
    if errors:
        raise OperationError("EvidenceConfigurationBlocked",
                             "No se inició la ejecución ni se consumió inferencia. " + " ".join(errors), 422)
    return report

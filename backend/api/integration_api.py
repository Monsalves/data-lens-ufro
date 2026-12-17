"""Local and production API with live AWS state and archived scan evidence."""

import asyncio
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
import logging
from ipaddress import ip_address
from mimetypes import guess_type
from os import environ, getenv
from pathlib import Path
import re
import time
import inspect
from threading import Lock, RLock, Event
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect, Request

from backend.assessment.e6_model import safe
from backend.assessment.e6_public_aws import aws_regions
from backend.assessment.e6_sanitize import SanitizationError, sanitize_report
from backend.infrastructure.integration_aws import OperationError, Operations, TemporaryCredentials
import backend.api.integration_schemas as models
from backend.security.integration_security import (
    AccessForbidden, CognitoAccessTokens, InvalidAccessToken, ProductionSettings, SigningKeysUnavailable,
)
from backend.storage.integration_storage import (MemoryStore, MongoStore, RECOMMENDATION_ARCHIVE_MAX_BYTES,
                                 RecommendationArchiveLimit, StorageConflict, StorageError)
from backend.reporting.local_recommendation_export import export_execution
from backend.recommendations.production_inference import MANAGED_CONNECTION_ID, ManagedInference
from backend.reporting.recommendation_history import render_recommendation_history
from backend.recommendations.autonomous_settings import (
    DEFAULTS as AUTONOMOUS_DEFAULTS, ORIENTATION as AUTONOMOUS_ORIENTATION,
    configuration as autonomous_configuration, reasoning_capabilities,
)
from backend.recommendations.execution import DEFAULT_VERIFIER_MODEL_ID, ExecutionSettings
from backend.recommendations.presentation import present_recommendations, recommendation_display_map
from backend.recommendations.inference import (
    DiagnosticProvenance,
    InferenceConfig,
    check_model_availability,
    describe_model_capabilities,
    detect_inference_mode,
    is_pseudonymized_account_ref,
    list_available_models,
    verify_temporary_inference_session,
    verify_inference_connection,
    _connect_and_validate,
    _same_principal,
)
from backend.recommendations.telemetry import (
    export_experiments_csv,
    export_experiments_json,
    load_pricing_catalog,
    lookup_pricing_rate,
    sanitize_experiment_for_export,
)


LOGGER = logging.getLogger(__name__)

DIST = Path(__file__).resolve().parents[2] / "frontend-v4" / "dist"
_SCENARIOS_PATH = Path(__file__).resolve().parents[2] / "tests" / "scenarios" / "v2_controlled_scenarios.json"
_HEAVY_EXPERIMENT_FIELDS = frozenset({"execution_trace", "sanitization_audit", "sanitized_e6_report_json"})
_CURATED_LAB_MODELS = (
    {
        "model_id": "us.anthropic.claude-sonnet-4-20250514-v1:0",
        "label": "Anthropic Claude Sonnet 4 (US Inference Profile)",
        "provider": "Anthropic",
        "recommended_regions": ["us-east-1", "us-west-2"],
    },
    {
        "model_id": "eu.anthropic.claude-sonnet-4-20250514-v1:0",
        "label": "Anthropic Claude Sonnet 4 (EU Inference Profile)",
        "provider": "Anthropic",
        "recommended_regions": ["eu-west-1"],
    },
    {
        "model_id": "global.anthropic.claude-sonnet-4-20250514-v1:0",
        "label": "Anthropic Claude Sonnet 4 (Global Inference Profile)",
        "provider": "Anthropic",
        "recommended_regions": ["us-east-1", "us-west-2", "eu-west-1"],
    },
    {
        "model_id": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
        "label": "Anthropic Claude Haiku 4.5 (US Inference Profile)",
        "provider": "Anthropic",
        "recommended_regions": ["us-east-1", "us-west-2"],
    },
    {
        "model_id": "global.anthropic.claude-haiku-4-5-20251001-v1:0",
        "label": "Anthropic Claude Haiku 4.5 (Global Inference Profile)",
        "provider": "Anthropic",
        "recommended_regions": ["us-east-1", "us-west-2", "eu-west-1"],
    },
    {
        "model_id": "us.anthropic.claude-haiku-5-5",
        "label": "Anthropic Claude Haiku 5.5 (US Inference Profile)",
        "provider": "Anthropic",
        "recommended_regions": ["us-east-1", "us-west-2"],
    },
    {
        "model_id": "eu.anthropic.claude-haiku-5-5",
        "label": "Anthropic Claude Haiku 5.5 (EU Inference Profile)",
        "provider": "Anthropic",
        "recommended_regions": ["eu-west-1"],
    },
    {
        "model_id": "global.anthropic.claude-haiku-5-5",
        "label": "Anthropic Claude Haiku 5.5 (Global Inference Profile)",
        "provider": "Anthropic",
        "recommended_regions": ["us-east-1", "us-west-2", "eu-west-1"],
    },
    {
        "model_id": "us.anthropic.claude-sonnet-5-5",
        "label": "Anthropic Claude Sonnet 5.5 (US Inference Profile)",
        "provider": "Anthropic",
        "recommended_regions": ["us-east-1", "us-west-2"],
    },
    {
        "model_id": "global.anthropic.claude-sonnet-5-5",
        "label": "Anthropic Claude Sonnet 5.5 (Global Inference Profile)",
        "provider": "Anthropic",
        "recommended_regions": ["us-east-1", "us-west-2", "eu-west-1"],
    },
    {
        "model_id": "us.anthropic.claude-3-7-sonnet-20250219-v1:0",
        "label": "Anthropic Claude 3.7 Sonnet (US Inference Profile)",
        "provider": "Anthropic",
        "recommended_regions": ["us-east-1", "us-west-2"],
    },
    {
        "model_id": "us.anthropic.claude-3-5-haiku-20241022-v1:0",
        "label": "Anthropic Claude 3.5 Haiku (US Inference Profile)",
        "provider": "Anthropic",
        "recommended_regions": ["us-east-1", "us-west-2"],
    },
    {
        "model_id": "us.amazon.nova-pro-v1:0",
        "label": "Amazon Nova Pro (US Inference Profile)",
        "provider": "Amazon",
        "recommended_regions": ["us-east-1", "us-west-2"],
    },
    {
        "model_id": "us.amazon.nova-lite-v1:0",
        "label": "Amazon Nova Lite (US Inference Profile)",
        "provider": "Amazon",
        "recommended_regions": ["us-east-1", "us-west-2"],
    },
    {
        "model_id": "us.amazon.nova-micro-v1:0",
        "label": "Amazon Nova Micro (US Inference Profile)",
        "provider": "Amazon",
        "recommended_regions": ["us-east-1", "us-west-2"],
    },
)
ASSET = re.compile(r"[A-Za-z0-9_.-]+\.(?:js|css|woff2?|png|jpe?g|svg|webp|avif|ico)")
HOST = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::([1-9][0-9]{0,4}))?")
_UNSET = object()
_RECOMMENDATION_ERROR_STATUS = {
    "InferenceDiagnosticRoleForbidden": 403,
    "BedrockAccessDenied": 403,
    "LabDisabled": 403,
    "InferenceAccountConflict": 409,
    "InferenceIdentityConflict": 409,
    "DiagnosticProvenanceUnverified": 409,
    "DiagnosticProvenanceInconsistent": 409,
    "InferenceCredentialsUnavailable": 401,
    "BedrockCredentialsUnavailable": 401,
    "RecommendationsDisabled": 503,
    "InferenceIdentityUnavailable": 503,
    "BedrockThrottled": 503,
    "BedrockModelUnavailable": 503,
    "BedrockUnavailable": 503,
    "CorpusUnavailable": 503,
    "PromptArtifactUnavailable": 503,
    "RetrievalFailed": 503,
    "InvalidRecommendationOutput": 502,
    "InvalidEvidenceReport": 422,
    "ContextBudgetExceeded": 422,
    "SensitiveDataLeakBlocked": 422,
    "IncompatibleInferenceParameter": 422,
    "OutputTokenLimitExceeded": 422,
    "EstimatedBudgetExceeded": 422,
    "EstimatedBudgetPricingUnavailable": 422,
}
MAX_BODY_BYTES = 256 * 1024
MAX_EXPORT_BODY_BYTES = 16 * 1024 * 1024
MAX_ACTIVE_RUNS = 4
RUN_WORKERS = 2
RECOMMENDATION_EVENT_PAGE_SIZE = 100
RECOMMENDATION_EVENT_PAGE_MAX = 200
SAFE_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"cache-control", b"no-store"),
    (b"referrer-policy", b"no-referrer"),
    (b"content-security-policy",
     b"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
     b"object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"),
)


def _error(status, code, message, *, headers=None):
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}}, headers=headers)


def _invalid_request():
    return _error(422, "InvalidRequest", "La solicitud no coincide con el contrato de la API.")


def _operation_error():
    return OperationError("InternalError", "No se pudo completar la operación local.", status=500)


def _storage_error():
    return OperationError("StorageUnavailable", "No se pudo acceder al almacenamiento local.", status=503)


def _effective_recommendation_limits(settings, model_id, *, autonomous=False, max_active_runs=MAX_ACTIVE_RUNS):
    try:
        return {**settings.effective(model_id, autonomous=autonomous), "max_active_runs": max_active_runs,
                "shared_worker_count": RUN_WORKERS, "event_page_size": RECOMMENDATION_EVENT_PAGE_SIZE,
                "event_page_max": RECOMMENDATION_EVENT_PAGE_MAX,
                "max_archive_bytes": RECOMMENDATION_ARCHIVE_MAX_BYTES}
    except ValueError as exc:
        raise OperationError("OutputTokenLimitExceeded", str(exc), 422) from None


def _evidence_models(base_model_id, investigator_model_id, synthesizer_model_id, verifier_model_id):
    return {
        "investigator_model_id": investigator_model_id or base_model_id,
        "synthesizer_model_id": synthesizer_model_id or DEFAULT_VERIFIER_MODEL_ID,
        "verifier_model_id": verifier_model_id or DEFAULT_VERIFIER_MODEL_ID,
    }


def _evidence_documents(documentation_mcp, document_selector_enabled, document_selector_model_id):
    from backend.recommendations.evidence_first import DEFAULT_SELECTOR_MODEL_ID

    enabled = bool(document_selector_enabled)
    return {
        "documentation_mcp": documentation_mcp or "knowledge",
        "document_selector_enabled": enabled,
        "document_selector_model_id": (document_selector_model_id or DEFAULT_SELECTOR_MODEL_ID) if enabled else None,
    }


def _stale_revision():
    return OperationError("StaleRevision", "La revisión cambió. Actualiza el alcance antes de continuar.",
                          status=409)


class LoopbackGuard:
    def __init__(self, app, *, production=None):
        self.app = app
        self.production = production
        self.tokens = CognitoAccessTokens(production) if production else None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_headers(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                message["headers"] = [*message.get("headers", ()), *SAFE_HEADERS]
            await send(message)

        request = Request(scope, receive)
        hosts = request.headers.getlist("host")
        host = hosts[0].lower() if len(hosts) == 1 else ""
        if self.production:
            if host != self.production.origin_host:
                await _error(403, "ForbiddenHost", "Host no autorizado.")(scope, receive, send_headers)
                return
            expected_origin = self.production.public_origin
        else:
            match = HOST.fullmatch(host)
            server = scope.get("server")
            port = int(match[1] or 80) if match else None
            if port is None or port > 65535 or (server and server[1] is not None and port != server[1]):
                await _error(403, "ForbiddenHost", "Solo se admite acceso al servidor local.")(
                    scope, receive, send_headers)
                return
            expected_origin = f"http://{host}"

        origins = request.headers.getlist("origin")
        if origins and origins != [expected_origin]:
            message = "Origen no autorizado." if self.production else "El origen debe coincidir con el servidor local."
            await _error(403, "CrossOriginDenied", message)(
                scope, receive, send_headers)
            return

        path = scope["path"]
        if self.tokens:
            if not (path == "/api" or path.startswith("/api/")):
                await _error(404, "NotFound", "La ruta solicitada no existe.")(scope, receive, send_headers)
                return
            values = request.headers.getlist("authorization")
            try:
                request.state.subject = await self.tokens.subject(values[0] if len(values) == 1 else "")
            except InvalidAccessToken:
                await _error(401, "AuthenticationRequired", "Se requiere una sesión válida.",
                             headers={"WWW-Authenticate": "Bearer"})(scope, receive, send_headers)
                return
            except AccessForbidden:
                await _error(403, "AccessDenied", "La sesión no tiene acceso a Data Lens.")(scope, receive, send_headers)
                return
            except SigningKeysUnavailable:
                await _error(503, "AuthenticationUnavailable", "No se pudo verificar la sesión.")(
                    scope, receive, send_headers)
                return

        downstream_receive = receive
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            types = request.headers.getlist("content-type")
            if len(types) != 1 or types[0].split(";", 1)[0].strip().lower() != "application/json":
                await _error(415, "UnsupportedMediaType", "El cuerpo debe enviarse como application/json.")(
                    scope, receive, send_headers)
                return
            max_bytes = MAX_EXPORT_BODY_BYTES if (
                request.method == "POST"
                and (path == "/api/v1/scans/sanitize" or not self.production and path in {
                    "/api/v1/lab/preflight", "/api/v1/lab/dry-run", "/api/v1/lab/invoke",
                })
            ) else MAX_BODY_BYTES
            body = bytearray()
            try:
                async for chunk in request.stream():
                    if len(body) + len(chunk) > max_bytes:
                        await _error(413, "RequestTooLarge", "El cuerpo supera el límite de la API.")(
                            scope, receive, send_headers)
                        return
                    body.extend(chunk)
            except ClientDisconnect:
                return

            received = False

            async def receive_body():
                nonlocal received
                if not received:
                    received = True
                    return {"type": "http.request", "body": bytes(body), "more_body": False}
                return await receive()

            downstream_receive = receive_body

        try:
            await self.app(scope, downstream_receive, send_headers)
        except Exception:
            if response_started:
                raise
            failure = _operation_error()
            await _error(failure.status, failure.code, failure.message)(scope, receive, send_headers)


@dataclass(frozen=True, repr=False)
class ConnectionEntry:
    view: models.Connection
    source: str | TemporaryCredentials | None
    identity: dict
    owner_sub: str | None = None
    expires_at: float | None = None


@dataclass(frozen=True)
class DiscoveryEntry:
    connection_id: str
    view: models.Discovery
    snapshot: dict


@dataclass(frozen=True)
class TopologyEntry:
    discovery_id: str
    revision: int
    view: models.Topology
    snapshot: dict
    review_events: tuple[dict, ...]


@dataclass(frozen=True)
class RunEntry:
    connection_id: str
    view: models.Run
    owner_sub: str | None = None


@dataclass(frozen=True, repr=False)
class LabInferenceSessionEntry:
    """In-memory-only temporary Bedrock inference session (never persisted)."""

    view: models.LabTemporaryInferenceSession
    credentials: TemporaryCredentials


@dataclass(frozen=True, repr=False)
class InferenceConnectionEntry:
    view: models.InferenceConnection
    credential_source: str
    profile: str | None
    credentials: TemporaryCredentials | None


def _expiry(value):
    if value is None:
        return None
    try:
        if not isinstance(value, str) or len(value) > 40:
            raise ValueError()
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            raise ValueError()
        return timestamp.astimezone(timezone.utc)
    except ValueError:
        raise OperationError("InvalidInferenceExpiry", "Indica una expiración ISO 8601 con zona horaria.", 422) from None


class Workflow:
    def __init__(self, operations, store, inference_config, recommendation_runner=None, *, local_auto_export=False,
                 mcp_preflight=None, managed_inference=None):
        self.recommendation_runner = recommendation_runner
        # None: check the real MCP servers only when the real engine will run. A callable replaces the check.
        self.mcp_preflight = mcp_preflight
        self.local_auto_export = local_auto_export
        self.managed_inference = managed_inference
        self.managed_connection = None
        self.recommendation_capacity = managed_inference.max_active_runs if managed_inference else MAX_ACTIVE_RUNS
        self.recommendation_exports = {}
        self.operations = operations
        self.store = store
        self.lock = Lock()
        self.recommendation_lock = RLock()
        self.recommendation_executions = {}
        self.recommendation_cancellations = {}
        self.recommendation_started = {}
        self.recommendation_diagnostics = {}
        self.inference_config: InferenceConfig | None = (
            inference_config if isinstance(inference_config, InferenceConfig) else None
        )
        self.active_recommendation_scans: set[tuple[str, str]] = set()
        self.last_recommendation_errors: dict[tuple[str, str], models.ErrorDetail] = {}
        self.executor: ThreadPoolExecutor | None = None
        self.active_runs = 0
        self.connections: dict[str, ConnectionEntry] = {}
        self.discoveries: dict[str, DiscoveryEntry] = {}
        self.topologies: dict[str, TopologyEntry] = {}
        self.runs: dict[str, RunEntry] = {}
        self.lab_inference_sessions: dict[str, LabInferenceSessionEntry] = {}
        self.inference_connections: dict[str, InferenceConnectionEntry] = {}

    @staticmethod
    def storage_call(operation, *args):
        try:
            return operation(*args)
        except StorageError:
            raise _storage_error() from None

    def close(self):
        with self.recommendation_lock:
            for cancellation in self.recommendation_cancellations.values():
                cancellation.set()
        with self.lock:
            executor, self.executor = self.executor, None
        if executor is not None:
            executor.shutdown(wait=True)
        with self.lock:
            self.connections.clear()
            self.discoveries.clear()
            self.topologies.clear()
            self.runs.clear()
            self.lab_inference_sessions.clear()
            self.inference_connections.clear()
        with self.recommendation_lock:
            self.active_recommendation_scans.clear()
            self.last_recommendation_errors.clear()

    def connection(self, connection_id, owner_sub=None):
        entry = self.connections.get(connection_id)
        if owner_sub is not None:
            if entry is None or entry.owner_sub != owner_sub:
                raise OperationError("ConnectionNotFound", "La conexión solicitada no existe.", status=404)
            entry = self.expire_connection(entry, time.monotonic())
        elif entry is None and not any(row["id"] == connection_id
                                       for row in self.storage_call(self.store.list_connections)):
            raise OperationError("ConnectionNotFound", "La conexión solicitada no existe.", status=404)
        if entry is None or entry.source is None or entry.view.state != "verified":
            raise OperationError("AwsCredentialsUnavailable", "Vuelve a verificar la conexión con credenciales AWS.",
                                 status=401)
        return entry

    def expire_connection(self, entry, now):
        if entry.source is not None and entry.expires_at is not None and now >= entry.expires_at:
            entry = replace(entry, source=None, view=entry.view.model_copy(update={"state": "expired"}))
            self.connections[entry.view.id] = entry
        return entry

    def purge_expired_connections(self):
        with self.lock:
            now = time.monotonic()
            for entry in self.connections.values():
                self.expire_connection(entry, now)

    def inference_connection(self, connection_id):
        # Caller holds workflow.lock; expiry purges credential material but retains useful metadata.
        entry = self.inference_connections.get(connection_id)
        if entry is None:
            raise OperationError("InferenceConnectionNotFound", "La conexión de inferencia no existe. Regístrala de nuevo.", 404)
        expiration = _expiry(entry.view.expires_at)
        if entry.view.state == "expired" or (expiration and expiration <= datetime.now(timezone.utc)):
            self.expire_inference_connection(connection_id)
            raise OperationError("InferenceCredentialsUnavailable", "La conexión de inferencia expiró. Vuelve a verificarla.", 401)
        return entry

    def expire_inference_connection(self, connection_id):
        entry = self.inference_connections.get(connection_id)
        if entry is not None:
            self.inference_connections[connection_id] = replace(entry, credentials=None,
                view=entry.view.model_copy(update={"state": "expired"}))

    def discovery(self, connection_id, discovery_id, revision):
        entry = self.discoveries.get(discovery_id)
        if entry is None or entry.connection_id != connection_id:
            raise OperationError("DiscoveryNotFound", "El descubrimiento solicitado no existe.", status=404)
        if entry.view.revision != revision:
            raise _stale_revision()
        return entry

    def invalidate_connection(self, entry, state):
        with self.lock:
            current = self.connections.get(entry.view.id)
            if current is entry:
                self.connections[entry.view.id] = replace(
                    current, source=None, view=current.view.model_copy(update={"state": state}))

    def call_cloud(self, entry, operation, *args):
        with self.lock:
            self.connection(entry.view.id, entry.owner_sub)
        try:
            return operation(*args)
        except OperationError as exc:
            if exc.status == 401 or exc.code == "AwsScopeMismatch":
                self.invalidate_connection(entry, "expired" if exc.status == 401 else "unverified")
            raise

    def check_identity(self, connection, snapshot):
        observed = snapshot.get("identity") or {}
        expected = connection.view
        if observed.get("account_id") != expected.account_id or snapshot.get("region") != expected.region:
            self.invalidate_connection(connection, "unverified")
            raise OperationError("AwsScopeMismatch", "La cuenta o región difiere de la conexión verificada.",
                                 status=409)

    def scan(self, account_id, scan_id):
        content = self.storage_call(self.store.get_scan, account_id, scan_id)
        if content is None:
            raise OperationError("ScanNotFound", "La fotografía solicitada no existe en esta cuenta.", status=404)
        return content

    def scan_summary(self, account_id, scan_id):
        summary = self.storage_call(self.store.get_scan_summary, account_id, scan_id)
        if summary is None:
            raise OperationError("ScanNotFound", "La fotografía solicitada no existe en esta cuenta.", status=404)
        return summary

    def import_scan(self, payload: models.ImportScanRequest) -> models.ScanSummary:
        raw_report = deepcopy(payload.report)
        if not isinstance(raw_report, dict):
            raise OperationError("InvalidE6Report", "El archivo importado no es un objeto JSON E6 válido.", status=400)
        validation_report = deepcopy(raw_report)
        scope = validation_report.get("scope")
        if isinstance(scope, dict):
            scope.setdefault("account_ref", None)
            scope.setdefault("regions", [])
        try:
            report = models.E6Report.model_validate(validation_report)
        except ValidationError as exc:
            raise OperationError("InvalidE6Report", "El JSON importado no cumple el contrato E6 esperado.", status=400) from exc
        reported_account = report.scope.account_ref
        reported_regions = list(report.scope.regions)
        pseudonymized = is_pseudonymized_account_ref(reported_account, raw_report)
        account_id = reported_account if reported_account and not pseudonymized else "900000000000"
        region = report.scope.regions[0] if report.scope.regions else "us-east-1"
        provenance_source = "sanitized_import" if raw_report.get("sanitization") or pseudonymized else "historical_import"
        provenance = models.DiagnosticProvenanceInfo(
            source=provenance_source,
            verified=False,
            reported_account_ref=reported_account,
            reported_regions=reported_regions,
        )
        name = (payload.name or report.scan_id)[:128]
        started_at = report.started_at or _utc_now_iso()
        finished_at = report.finished_at or started_at
        summary = models.ScanSummary(
            id=report.scan_id,
            name=name,
            account_id=account_id,
            region=region,
            started_at=started_at,
            finished_at=finished_at,
            status=report.scan_status,
            provenance=provenance,
        )
        content = json.dumps({
            "name": name,
            "report": report.model_dump(mode="json"),
            "provenance": provenance.model_dump(mode="json"),
            "review_events": [],
            "diagnostic_identity_arn": None,
            "recommendations": [],
        }, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        try:
            self.store.save_scan(summary.model_dump(mode="json"), content)
        except StorageConflict:
            existing_summary = self.storage_call(self.store.get_scan_summary, account_id, report.scan_id)
            existing_content = self.storage_call(self.store.get_scan, account_id, report.scan_id)
            try:
                existing_snapshot = models.ScanSnapshot.model_validate_json(existing_content)
            except (ValidationError, ValueError, TypeError):
                existing_snapshot = None
            existing_provenance = existing_snapshot.provenance if existing_snapshot is not None else None
            identical_import = (
                existing_summary is not None
                and existing_snapshot is not None
                and existing_provenance is not None
                and existing_provenance.source == provenance.source
                and not existing_provenance.verified
                and existing_snapshot.report.model_dump(mode="json") == report.model_dump(mode="json")
            )
            if not identical_import:
                raise OperationError(
                    "ScanImportConflict",
                    "Ya existe una fotografía distinta con este identificador. No se modificó el diagnóstico guardado.",
                    status=409,
                ) from None
            summary = models.ScanSummary.model_validate(existing_summary)
        except StorageError:
            raise _storage_error() from None
        return summary

    def inference_enabled(self):
        with self.lock:
            for connection_id in list(self.inference_connections):
                try:
                    self.inference_connection(connection_id)
                except OperationError:
                    pass
            return self.inference_config is not None or any(
                entry.view.state == "verified" for entry in self.inference_connections.values())

    def recommendation_names(self, account_id, scan_id):
        try:
            report = models.ScanSnapshot.model_validate_json(self.scan(account_id, scan_id)).report
        except ValidationError:
            return {}
        if report.scan_id != scan_id:
            return {}
        return recommendation_display_map(report.model_dump(mode="json"))

    def recommendations(self, account_id, scan_id):
        enabled = self.inference_enabled()
        key = (account_id, scan_id)
        with self.recommendation_lock:
            if key in self.active_recommendation_scans:
                return models.Recommendations(enabled=enabled, status="in_progress")
            last_error = self.last_recommendation_errors.get(key)
        runs = self.storage_call(self.store.list_recommendation_runs, account_id, scan_id)
        if runs:
            result = models.Recommendations.model_validate({**runs[0], "enabled": enabled})
            return present_recommendations(result, self.recommendation_names(account_id, scan_id))
        stored = self.storage_call(self.store.get_recommendations, account_id, scan_id)
        if stored is not None:
            result = models.Recommendations(enabled=enabled, **stored)
            return present_recommendations(result, self.recommendation_names(account_id, scan_id))
        if last_error is not None:
            return models.Recommendations(enabled=enabled, status="failed", error=last_error)
        return models.Recommendations(enabled=enabled, status="not_generated")

    def evidence_preflight(self, settings, stage_models, documents, region):
        """Free checks before queueing: stage plan, limits, and availability of every selected MCP server.

        Raises before any Bedrock call. Nothing is substituted: if a selected server is down the run is blocked.
        """
        from backend.recommendations.evidence_preflight import preflight_plan, require_mcp_servers, require_plan

        report = require_plan(preflight_plan(
            settings, stage_models, region=region, selector_model_id=documents["document_selector_model_id"],
            selector_enabled=documents["document_selector_enabled"]))
        mode = documents["documentation_mcp"]
        if self.mcp_preflight is not None:
            mcp = self.mcp_preflight(mode)
        elif self.recommendation_runner is None:
            mcp = require_mcp_servers(mode)
        else:
            mcp = None
        return {"stages": report["stages"], "issues": report["issues"], "mcp": mcp}

    def managed_settings(self, settings, model_id, orientation, *, verifier_model_id=None, investigator_model_id=None,
                         synthesizer_model_id=None, document_selector_enabled=None, document_selector_model_id=None,
                         review_enabled=False):
        models_in_use = [model_id]
        if orientation == "evidence_first":
            models_in_use.extend(_evidence_models(model_id, investigator_model_id,
                                                  synthesizer_model_id, verifier_model_id).values())
            documents = _evidence_documents(None, document_selector_enabled, document_selector_model_id)
            if documents["document_selector_enabled"]:
                models_in_use.append(documents["document_selector_model_id"])
        elif orientation == "independent_verifier":
            models_in_use.append(verifier_model_id or DEFAULT_VERIFIER_MODEL_ID)
        elif orientation == AUTONOMOUS_ORIENTATION and review_enabled:
            models_in_use.append(verifier_model_id or AUTONOMOUS_DEFAULTS["verifier_model_id"])
        return self.managed_inference.bounded_settings(settings, models_in_use,
                                                       autonomous=orientation == AUTONOMOUS_ORIENTATION)

    def managed_payload_settings(self, payload):
        return self.managed_settings(payload.execution_settings, payload.model_id or self.inference_config.model_id,
            payload.orientation, verifier_model_id=payload.verifier_model_id,
            investigator_model_id=payload.investigator_model_id, synthesizer_model_id=payload.synthesizer_model_id,
            document_selector_enabled=payload.document_selector_enabled,
            document_selector_model_id=payload.document_selector_model_id, review_enabled=payload.review_enabled)

    def check_diagnostic_principal(self, arn):
        if self.managed_inference and _same_principal(arn, self.inference_config.instance_role.role_arn):
            raise OperationError("InferenceIdentityConflict",
                                 "La inferencia y el diagnóstico requieren principales AWS distintos.", 409)

    def check_recommendation_capacity(self, key):
        if key in self.active_recommendation_scans:
            raise OperationError("RecommendationsInProgress", "Ya hay una generación en curso.", 409)
        if len(self.active_recommendation_scans) >= self.recommendation_capacity:
            raise OperationError("RunCapacityReached", "Hay demasiadas ejecuciones en curso.", 503)

    def generate_recommendations(self, account_id, scan_id, connection_id=None, guidance_enabled=False,
                                 inference_connection_id=None, model_id=None, execution_settings=None, execution_id=None, orientation=None,
                                 verifier_model_id=None, investigator_model_id=None, synthesizer_model_id=None,
                                 documentation_mcp=None, document_selector_enabled=None, document_selector_model_id=None,
                                 reasoning_effort=None, review_enabled=False, verifier_effort=None):
        orientation = models.resolve_orientation(orientation, guidance_enabled)
        autonomous = orientation == AUTONOMOUS_ORIENTATION
        summary = self.scan_summary(account_id, scan_id)
        selected = None
        config = self.inference_config
        if self.managed_inference:
            self.managed_inference.check_connection(inference_connection_id)
            model_id = model_id or config.model_id
            config = replace(config, model_id=model_id)
        elif inference_connection_id is not None:
            with self.lock:
                selected = self.inference_connection(inference_connection_id)
            allow_same_principal = environ.get("DATA_LENS_BEDROCK_ALLOW_SAME_PRINCIPAL_LOCAL", "1").strip().lower() not in {"0", "false", "no", "off"}
            config = InferenceConfig(profile=selected.profile, region=selected.view.region, model_id=model_id,
                credential_source=selected.credential_source, allow_same_account_local=True,
                allow_same_principal_local=allow_same_principal)
        if config is None:
            raise OperationError("RecommendationsUnavailable", "Configura una identidad y modelo de inferencia.", 503)
        execution_settings = execution_settings or ExecutionSettings(
            prompt_caching=autonomous and AUTONOMOUS_DEFAULTS["prompt_caching"])
        requested_settings = execution_settings
        if self.managed_inference:
            execution_settings = self.managed_settings(execution_settings, config.model_id, orientation,
                verifier_model_id=verifier_model_id, investigator_model_id=investigator_model_id,
                synthesizer_model_id=synthesizer_model_id, document_selector_enabled=document_selector_enabled,
                document_selector_model_id=document_selector_model_id, review_enabled=review_enabled)
        selection = {}
        if autonomous:
            config = replace(config, model_id=model_id or AUTONOMOUS_DEFAULTS["model_id"])
            selection = autonomous_configuration(config.model_id, execution_settings,
                reasoning_effort=reasoning_effort, documentation_mcp=documentation_mcp,
                review_enabled=review_enabled, verifier_model_id=verifier_model_id, verifier_effort=verifier_effort)
        stage_models = {}
        if orientation == "evidence_first":
            stage_models = _evidence_models(config.model_id, investigator_model_id, synthesizer_model_id, verifier_model_id)
            config = replace(config, model_id=stage_models["investigator_model_id"])
        effective_limits = _effective_recommendation_limits(execution_settings, config.model_id, autonomous=autonomous,
                                                            max_active_runs=self.recommendation_capacity)
        if selection:
            effective_limits["prompt_caching"] = selection["effective_configuration"]["prompt_caching"]
        if stage_models:
            effective_limits["evidence_models"] = stage_models
            stage_documents = _evidence_documents(documentation_mcp, document_selector_enabled, document_selector_model_id)
            effective_limits["evidence_documents"] = stage_documents
            if execution_id is None:  # a queued run was already checked when it was accepted
                effective_limits["evidence_preflight"] = self.evidence_preflight(
                    execution_settings, stage_models, stage_documents, config.region)
        if orientation == "independent_verifier":
            verifier_model_id = verifier_model_id or DEFAULT_VERIFIER_MODEL_ID
            effective_limits["verifier"] = {
                "model_id": verifier_model_id,
                **_effective_recommendation_limits(execution_settings, verifier_model_id,
                                                   max_active_runs=self.recommendation_capacity),
            }
        try:
            snapshot = models.ScanSnapshot.model_validate_json(self.scan(account_id, scan_id))
            report = snapshot.report
        except ValidationError:
            raise _storage_error() from None
        provenance_info = snapshot.provenance or models.DiagnosticProvenanceInfo(
            source="aws_live" if snapshot.diagnostic_identity_arn else "legacy_unknown",
            verified=bool(snapshot.diagnostic_identity_arn),
            reported_account_ref=report.scope.account_ref,
            reported_regions=list(report.scope.regions),
        )
        is_imported = provenance_info.source in {"historical_import", "sanitized_import", "legacy_unknown"}
        if (report.scan_id != scan_id
                or (not is_imported and report.scope.account_ref != account_id)
                or (report.scope.regions and summary["region"] not in report.scope.regions)):
            raise _storage_error()
        # Identity belongs to this immutable snapshot, never to a caller-selected connection.
        diagnostic_arn = snapshot.diagnostic_identity_arn
        if not is_imported:
            self.check_diagnostic_principal(diagnostic_arn)
        report_dict = report.model_dump(mode="json")
        is_synthetic = is_pseudonymized_account_ref(account_id, report_dict)
        if is_imported:
            provenance_source = provenance_info.source
            provenance = DiagnosticProvenance(
                evaluated_account=None,
                diagnostic_identity_arn=None,
                provenance_source=provenance_source,
                verified=False,
                note="El origen AWS del diagnóstico importado o anterior no fue verificado.",
            )
        else:
            provenance_source = "operator_declared" if (is_synthetic and inference_connection_id is not None) else "stored_scan"
            provenance = DiagnosticProvenance(evaluated_account=account_id,
                diagnostic_identity_arn=diagnostic_arn, provenance_source=provenance_source, verified=True)
        key = (account_id, scan_id)
        with self.recommendation_lock:
            if execution_id is None:
                self.check_recommendation_capacity(key)
            self.active_recommendation_scans.add(key)
        try:
            runner = self.recommendation_runner
            if runner is None:
                from backend.recommendations.mcp_e6_adapter import run_mcp_recommendations
                runner = run_mcp_recommendations
            try:
                kwargs = {}
                if selected is not None:
                    kwargs = {"temporary_credentials": selected.credentials,
                              "expected_inference_principal": selected.view.identity_arn}
                parameters = inspect.signature(runner).parameters
                accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values())
                if "orientation" in parameters or accepts_kwargs:
                    kwargs["orientation"] = orientation
                elif orientation not in ("autonomous", "guides"):
                    raise ValueError("Runner does not support the selected orientation")
                if orientation == "independent_verifier":
                    if "verifier_model_id" not in parameters and not accepts_kwargs:
                        raise ValueError("Runner does not support an independent verifier model")
                    kwargs["verifier_model_id"] = verifier_model_id
                if selection:
                    kwargs["autonomous_selection"] = selection
                if stage_models:
                    kwargs.update(stage_models)
                    kwargs.update(stage_documents)
                if "execution_settings" in parameters or accepts_kwargs:
                    kwargs["execution_settings"] = execution_settings
                    if execution_id is not None:
                        kwargs["event_callback"] = lambda event: self.recommendation_event(execution_id, event)
                        kwargs["cancel_requested"] = self.recommendation_cancellations[execution_id].is_set
                if (execution_id is not None and orientation in {"grounded", "independent_verifier", "evidence_first", AUTONOMOUS_ORIENTATION}
                        and ("checkpoint_callback" in parameters or accepts_kwargs)):
                    def checkpoint(snapshot):
                        record = {**snapshot, "account_id": account_id, "scan_id": scan_id, "run_id": execution_id}
                        try:
                            self.store.save_recommendation_run(record)
                        except StorageError:
                            # The final archive and the existing event stream still have their own writes.
                            self.recommendation_event(execution_id, {
                                "kind": "checkpoint_failed", "label": "No se pudo guardar el avance intermedio"})
                    kwargs["checkpoint_callback"] = checkpoint
                if "allow_unverified_import" in parameters or accepts_kwargs:
                    kwargs["allow_unverified_import"] = is_imported
                raw = runner(report_dict, config,
                evaluated_account=None if is_imported or provenance_source == "operator_declared" else account_id,
                    provenance=provenance, guidance_enabled=guidance_enabled, **kwargs)
            except Exception:
                # Never leak provider text; still archive an independent failed run.
                raw = {"status": "failed", "items": [], "generated_at": _utc_now_iso(),
                       "error": {"code": "RecommendationExecutionFailed", "message": "La inferencia no pudo completarse."},
                       "usage_status": "unknown"}
            if selected is not None and (raw.get("error") or {}).get("code") in {
                    "InferenceCredentialsUnavailable", "BedrockCredentialsUnavailable", "InferenceIdentityChanged"}:
                with self.lock:
                    self.expire_inference_connection(inference_connection_id)
            raw["status"] = raw.get("execution_status", raw.get("status", "failed"))
            raw["orientation"] = orientation
            raw["requested_settings"] = requested_settings.model_dump()
            raw["effective_limits"] = {**effective_limits, **(raw.get("effective_limits") or {})}
            raw.update(stage_models)
            for field, value in selection.items():
                raw.setdefault(field, value)
            result = models.Recommendations.model_validate({**raw, "enabled": True,
                "run_id": execution_id or "rr_" + uuid4().hex, "guidance_enabled": guidance_enabled})
            with self.recommendation_lock:
                if execution_id is not None:
                    if self.recommendation_cancellations[execution_id].is_set():
                        raw = {**raw, "status": "cancelled", "items": [], "execution_status": "cancelled",
                               "error": {"code": "RecommendationCancelled", "message": "La generación fue cancelada. Una llamada ya enviada a Bedrock puede seguir generando costos."}}
                        if isinstance(raw.get("verification_trace"), dict):
                            raw["verification_trace"] = {
                                **raw["verification_trace"], "status": "failed", "final_recommendations": [],
                            }
                        result = models.Recommendations.model_validate({**raw, "enabled": True,
                            "run_id": execution_id, "guidance_enabled": guidance_enabled})
                    self.recommendation_event(execution_id, {"kind": "saving", "label": "Guardando ejecución"})
                scope = {"account_id": account_id, "scan_id": scan_id}
                try:
                    record = {**result.model_dump(mode="json", exclude={"enabled"}), **scope}
                    if "original_model_responses" in raw:
                        record["original_model_responses"] = raw["original_model_responses"]
                    self.store.save_recommendation_run(record)
                except RecommendationArchiveLimit:
                    status = "cancelled" if result.status == "cancelled" else "limit_reached"
                    compact_trace = None
                    if orientation == "independent_verifier":
                        compact_trace = {
                            "status": "failed", "agents": {}, "stages": [], "coverage": [],
                            "original_recommendations": [], "initial_review": None,
                            "revised_recommendations": [], "final_review": None,
                            "discarded_recommendations": [], "final_recommendations": [],
                        }
                    result = result.model_copy(update={"status": status, "execution_status": status,
                        "items": [], "attempts": [], "sources": [], "limitations": [],
                        "evidence_ledger": None,
                        "verification_trace": compact_trace,
                        "research_trace": {"grounding_recovery": {
                            "totals": ((result.research_trace or {}).get("grounding_recovery") or {}).get("totals", {})}}
                            if orientation in {"grounded", "independent_verifier"} else None,
                        "error": models.ErrorDetail(code="RecommendationArchiveLimit",
                            message="El resultado supera el tamaño admitido por el archivo local. Se conservan la actividad y el consumo conocido.")})
                    self.storage_call(self.store.save_recommendation_run,
                        {**result.model_dump(mode="json", exclude={"enabled"}), **scope})
                except StorageError:
                    raise _storage_error() from None
                if execution_id is not None:
                    row = self.recommendation_executions[execution_id]
                    status = result.status
                    usage = raw.get("usage_detail") or raw.get("usage") or {}
                    state = dict(status=status, error=result.error.model_dump() if result.error else None,
                        rounds=raw.get("rounds", row["rounds"]), queries=raw.get("queries", row["queries"]),
                        input_tokens=usage.get("input_tokens", row["input_tokens"]),
                        output_tokens=usage.get("output_tokens", row["output_tokens"]),
                        usage_status=raw.get("usage_status") or usage.get("usage_status") or row["usage_status"],
                        estimated_cost_usd=(raw.get("cost_estimate") or {}).get("estimated_cost_usd", row["estimated_cost_usd"]),
                        effective_limits=result.effective_limits,
                        effective_configuration=result.effective_configuration)
                    self.recommendation_event(execution_id, {"kind": status, "label": {
                        "cancelled": "Generación cancelada", "limit_reached": "Límite alcanzado", "failed": "Generación fallida",
                        "completed": "Generación completada", "partial": "Generación parcial",
                        "completed_empty": "Generación completada sin recomendaciones"}.get(status, "Generación finalizada")}, **state)
            if execution_id is None:
                self.export_recommendation(account_id, scan_id, result.run_id, model_id=config.model_id)
                return present_recommendations(result, recommendation_display_map(report_dict))
            return result
        finally:
            with self.recommendation_lock:
                if execution_id is None:
                    self.active_recommendation_scans.discard(key)


    def recommendation_event(self, run_id, event, **state):
        with self.recommendation_lock:
            row = self.recommendation_executions[run_id]
            # Project only fixed, safe technical fields. Never persist model/provider text.
            allowed = {
                "kind", "label", "elapsed_seconds", "rounds", "queries", "input_tokens", "output_tokens",
                "agent_role", "stage",
                "usage_status", "estimated_cost_usd", "measurement_id", "topic", "title", "url",
                "query", "finding_ref", "source_id", "search_params", "read_params",
                "duration_ms", "results_count", "round_input_tokens", "round_output_tokens",
            }
            projected = {key: value for key, value in event.items() if key in allowed}
            if projected.get("kind") in {"mcp_query_blocked", "mcp_tool_rejected"}:
                kind = projected["kind"]
                safe_rejection_fields = {
                    "kind", "elapsed_seconds", "rounds", "queries", "input_tokens", "output_tokens",
                    "usage_status", "estimated_cost_usd", "duration_ms",
                }
                projected = {key: value for key, value in projected.items() if key in safe_rejection_fields}
                projected["label"] = (
                    "Consulta documental rechazada" if kind == "mcp_query_blocked"
                    else "Parámetros documentales rechazados"
                )
            if "url" in projected:
                from backend.recommendations.document_policy import public_url
                if not public_url(projected["url"]) or safe(projected["url"]) != projected["url"]:
                    projected.pop("url")
                    projected.pop("title", None)
            if "title" in projected:
                title = projected["title"]
                if not isinstance(title, str) or not title.isprintable() or safe(title) != title:
                    projected.pop("title")
                else:
                    projected["title"] = title[:240]
            for text_key, max_len in (("query", 1000), ("finding_ref", 64), ("source_id", 64)):
                if text_key in projected:
                    val = projected[text_key]
                    if not isinstance(val, str) or not val.strip() or not val.isprintable() or safe(val) != val:
                        projected.pop(text_key)
                    else:
                        projected[text_key] = val.strip()[:max_len]
            for params_key in ("search_params", "read_params"):
                if params_key in projected:
                    raw_params = projected[params_key]
                    if isinstance(raw_params, dict):
                        clean_params = {}
                        for pkey, pval in raw_params.items():
                            if not isinstance(pkey, str) or not pkey.isprintable() or safe(pkey) != pkey or len(pkey) > 64:
                                continue
                            if pval is None or isinstance(pval, (bool, int, float)):
                                clean_params[pkey] = pval
                            elif isinstance(pval, str) and pval.isprintable() and safe(pval) == pval:
                                clean_params[pkey] = pval[:128]
                            elif isinstance(pval, list) and len(pval) <= 10:
                                safe_list = [
                                    item[:64] for item in pval
                                    if isinstance(item, str) and item.isprintable() and safe(item) == item
                                ]
                                if safe_list:
                                    clean_params[pkey] = safe_list
                        if clean_params:
                            projected[params_key] = clean_params
                        else:
                            projected.pop(params_key)
                    else:
                        projected.pop(params_key)
            for int_key in ("duration_ms", "results_count", "round_input_tokens", "round_output_tokens"):
                if int_key in projected:
                    val = projected[int_key]
                    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                        projected.pop(int_key)
            projected["elapsed_seconds"] = round(time.monotonic() - self.recommendation_started[run_id], 3)
            projected["sequence"] = row["last_sequence"] + 1
            validated = models.RecommendationEvent.model_validate(projected).model_dump(exclude_none=True)
            next_row = {**row, **state, "last_sequence": validated["sequence"],
                        "elapsed_seconds": validated["elapsed_seconds"], "events": [validated]}
            for key in ("rounds", "queries", "input_tokens", "output_tokens", "usage_status", "estimated_cost_usd"):
                if key in event:
                    next_row[key] = event[key]
            stored = self.storage_call(self.store.save_recommendation_execution, next_row)
            row.update(stored)

    def start_recommendation_run(self, account_id, scan_id, payload, diagnostic_run=None):
        self.scan_summary(account_id, scan_id)
        region = None
        settings = payload.execution_settings
        model_id = payload.model_id
        if self.managed_inference:
            self.managed_inference.check_connection(payload.inference_connection_id)
            settings = self.managed_payload_settings(payload)
            model_id = model_id or self.inference_config.model_id
            region = self.inference_config.region
        elif payload.inference_connection_id is not None:
            with self.lock:
                region = self.inference_connection(payload.inference_connection_id).view.region
        elif self.inference_config is None:
            raise OperationError("RecommendationsUnavailable", "Configura una identidad y modelo de inferencia.", 503)
        else:
            region = self.inference_config.region
        autonomous = payload.orientation == AUTONOMOUS_ORIENTATION
        selection = {}
        if autonomous:
            model_id = model_id or AUTONOMOUS_DEFAULTS["model_id"]
            selection = autonomous_configuration(model_id, settings,
                reasoning_effort=payload.reasoning_effort, documentation_mcp=payload.documentation_mcp,
                review_enabled=payload.review_enabled, verifier_model_id=payload.verifier_model_id,
                verifier_effort=payload.verifier_effort)
        else:
            model_id = model_id or self.inference_config.model_id
        stage_models = {}
        if payload.orientation == "evidence_first":
            stage_models = _evidence_models(model_id, payload.investigator_model_id, payload.synthesizer_model_id,
                                            payload.verifier_model_id)
            model_id = stage_models["investigator_model_id"]
        verifier_model_id = (payload.verifier_model_id or DEFAULT_VERIFIER_MODEL_ID) if payload.orientation == "independent_verifier" else None
        if selection:
            verifier_model_id = selection["effective_configuration"]["verifier_model_id"]
        effective_limits = _effective_recommendation_limits(settings, model_id, autonomous=autonomous,
                                                            max_active_runs=self.recommendation_capacity)
        if selection:
            effective_limits["prompt_caching"] = selection["effective_configuration"]["prompt_caching"]
        if stage_models:
            effective_limits["evidence_models"] = stage_models
            effective_limits["evidence_documents"] = _evidence_documents(
                payload.documentation_mcp, payload.document_selector_enabled, payload.document_selector_model_id)
            effective_limits["evidence_preflight"] = self.evidence_preflight(
                settings, stage_models, effective_limits["evidence_documents"], region)
        if verifier_model_id:
            effective_limits["verifier"] = {
                "model_id": verifier_model_id,
                **_effective_recommendation_limits(settings, verifier_model_id, autonomous=autonomous,
                                                    max_active_runs=self.recommendation_capacity),
            }
            if autonomous:
                effective_limits["verifier"]["prompt_caching"] = False
        with self.recommendation_lock:
            key = (account_id, scan_id)
            self.check_recommendation_capacity(key)
            run_id = "rr_" + uuid4().hex
            row = models.RecommendationRun(run_id=run_id, account_id=account_id, scan_id=scan_id,
                status="queued", generated_at=_utc_now_iso(), model_id=model_id,
                **(stage_models or {"verifier_model_id": verifier_model_id}), **selection,
                orientation=payload.orientation, guidance_enabled=payload.guidance_enabled, requested_settings=payload.execution_settings.model_dump(),
                effective_limits=effective_limits, last_sequence=1, events=[
                    models.RecommendationEvent(sequence=1, kind="queued", label="Generación en cola", elapsed_seconds=0)
                ]).model_dump(exclude={"result", "items", "has_more", "next_after", "local_export"})
            self.storage_call(self.store.save_recommendation_execution, row)
            self.active_recommendation_scans.add(key)
            self.recommendation_executions[run_id] = row
            self.recommendation_cancellations[run_id] = Event()
            self.recommendation_started[run_id] = time.monotonic()
            if self.local_auto_export:
                self.recommendation_exports[account_id, scan_id, run_id] = {"status": "pending"}
            if diagnostic_run is not None:
                self.recommendation_diagnostics[run_id] = diagnostic_run
                with self.lock:
                    self.update_run(diagnostic_run[0], recommendation_run_id=run_id)
            try:
                with self.lock:
                    if self.executor is None:
                        self.executor = ThreadPoolExecutor(max_workers=RUN_WORKERS, thread_name_prefix="data-lens")
                    self.executor.submit(self.execute_recommendation_run, account_id, scan_id, run_id, payload)
            except RuntimeError:
                try:
                    self.recommendation_event(run_id, {"kind": "failed", "label": "No se pudo iniciar la ejecución"},
                        status="failed", error={"code": "RecommendationExecutionFailed", "message": "No se pudo iniciar la ejecución."})
                finally:
                    self.finish_recommendation_run(account_id, scan_id, run_id)
            return models.RecommendationRun.model_validate({**row, "next_after": row["last_sequence"]})

    def execute_recommendation_run(self, account_id, scan_id, run_id, payload):
        try:
            with self.recommendation_lock:
                if self.recommendation_cancellations[run_id].is_set():
                    self.recommendation_event(run_id, {"kind": "cancelled", "label": "Generación cancelada antes de iniciar"}, status="cancelled")
                    return
                self.recommendation_event(run_id, {"kind": "running", "label": "Iniciando generación"}, status="running")
            self.generate_recommendations(account_id, scan_id, guidance_enabled=payload.guidance_enabled,
                inference_connection_id=payload.inference_connection_id, model_id=payload.model_id,
                execution_settings=payload.execution_settings, execution_id=run_id, orientation=payload.orientation,
                verifier_model_id=payload.verifier_model_id, investigator_model_id=payload.investigator_model_id,
                synthesizer_model_id=payload.synthesizer_model_id, documentation_mcp=payload.documentation_mcp,
                document_selector_enabled=payload.document_selector_enabled,
                document_selector_model_id=payload.document_selector_model_id,
                reasoning_effort=payload.reasoning_effort, review_enabled=payload.review_enabled,
                verifier_effort=payload.verifier_effort)
        except Exception:
            with self.recommendation_lock:
                row = self.recommendation_executions[run_id]
                if row["status"] in {"queued", "running", "cancelling"}:
                    cancelled = self.recommendation_cancellations[run_id].is_set()
                    status = "cancelled" if cancelled else "failed"
                    self.recommendation_event(run_id, {"kind": status, "label": "La ejecución terminó"}, status=status,
                        error={"code": "RecommendationCancelled" if cancelled else "RecommendationExecutionFailed",
                               "message": "La ejecución terminó. El diagnóstico E6 permanece guardado."})
        finally:
            self.finish_recommendation_run(account_id, scan_id, run_id)

    def finish_recommendation_run(self, account_id, scan_id, run_id):
        with self.recommendation_lock:
            self.active_recommendation_scans.discard((account_id, scan_id))
            diagnostic = self.recommendation_diagnostics.pop(run_id, None)
            row = self.recommendation_executions.pop(run_id)
            self.recommendation_cancellations.pop(run_id, None)
            self.recommendation_started.pop(run_id, None)
            if diagnostic is not None:
                error = row.get("error") if row["status"] != "partial" else None
                with self.lock:
                    self.update_run(diagnostic[0], state=diagnostic[1], stage="completed",
                        recommendation_error=models.ErrorDetail.model_validate(error) if error else None)
        self.export_recommendation(account_id, scan_id, run_id)

    def recommendation_history(self, account_id, scan_id, run_id):
        def get_page(after):
            return self.recommendation_run(account_id, scan_id, run_id, after,
                limit=RECOMMENDATION_EVENT_PAGE_MAX, include_result=False)

        first_page = self.recommendation_run(account_id, scan_id, run_id, limit=RECOMMENDATION_EVENT_PAGE_MAX)
        if first_page.status in {"queued", "running", "cancelling"}:
            raise OperationError("RecommendationInProgress", "El historial se puede descargar cuando termine la ejecución.", 409)
        return first_page, render_recommendation_history(first_page, get_page)

    def recommendation_payload(self, account_id, scan_id, run_id):
        from backend.recommendations.mcp_e6_adapter import prepare_e6_input
        from backend.recommendations.mcp_context import CONTEXT_VERSION, payload_text

        run = self.storage_call(self.store.get_recommendation_run, account_id, scan_id, run_id)
        if not run:
            raise OperationError("RecommendationRunNotFound", "La ejecución solicitada no existe.", 404)
        info = (run.get("context_breakdown") or {}).get("preparation") or {}
        if info.get("version") != CONTEXT_VERSION or not info.get("sha256"):
            raise OperationError("PayloadUnavailable", "La ejecución carece de una huella compatible.", 409)
        snapshot = models.ScanSnapshot.model_validate_json(self.scan(account_id, scan_id))
        try:
            case = prepare_e6_input(snapshot.report.model_dump(mode="json"),
                                    guidance_enabled=run["guidance_enabled"], origin=info["origin"])
        except (ValueError, KeyError, TypeError, SanitizationError):
            raise OperationError("PayloadUnavailable", "No se pudo verificar la entrada saneada.", 409) from None
        if case.context_preparation["sha256"] != info["sha256"]:
            raise OperationError("PayloadChanged", "La reconstrucción difiere de la entrada original.", 409)
        return payload_text(case.payload)

    def export_recommendation(self, account_id, scan_id, run_id, *, model_id=None):
        if not self.local_auto_export:
            return
        scope = (account_id, scan_id, run_id)
        with self.recommendation_lock:
            self.recommendation_exports[scope] = {"status": "pending"}
        try:
            execution, history = self.recommendation_history(*scope)
            if (execution.account_id, execution.scan_id, execution.run_id) != scope:
                raise ValueError("Unmatched recommendation scope")
            name = self.scan_summary(account_id, scan_id)["name"]
            status = export_execution(
                execution, name, history=lambda: history,
                snapshot=lambda: models.ScanSnapshot.model_validate_json(self.scan(account_id, scan_id)),
                payload=lambda: self.recommendation_payload(*scope), model_id=model_id,
            )
        except Exception as exc:
            LOGGER.warning("No se pudo exportar la ejecución %s (%s)", run_id, type(exc).__name__)
            status = {"status": "failed"}
        with self.recommendation_lock:
            self.recommendation_exports[scope] = status
            if len(self.recommendation_exports) > 256:
                oldest = next(key for key, export in self.recommendation_exports.items() if export["status"] != "pending")
                self.recommendation_exports.pop(oldest)

    def recommendation_run(self, account_id, scan_id, run_id, after=0, limit=RECOMMENDATION_EVENT_PAGE_SIZE,
                           recent=False, *, include_result=True):
        with self.recommendation_lock:
            row = self.storage_call(self.store.get_recommendation_execution, account_id, scan_id, run_id)
            if row is None:
                archived = self.storage_call(self.store.get_recommendation_run, account_id, scan_id, run_id)
                if archived is None:
                    raise OperationError("RecommendationRunNotFound", "La ejecución solicitada no existe.", 404)
                usage = archived.get("usage_detail") or archived.get("usage") or {}
                run = models.RecommendationRun.model_validate({**archived,
                    "rounds": archived.get("rounds") or 0, "queries": archived.get("queries") or 0,
                    "requested_settings": archived.get("requested_settings") or {},
                    "effective_limits": archived.get("effective_limits") or {},
                    "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                    "estimated_cost_usd": (archived.get("cost_estimate") or {}).get("estimated_cost_usd"),
                    "next_after": after, "result": {**archived, "enabled": self.inference_enabled()} if include_result else None})
                return self.present_recommendation_run(run)
            if row["status"] in {"queued", "running", "cancelling"} and run_id in self.recommendation_started:
                row["elapsed_seconds"] = round(time.monotonic()-self.recommendation_started[run_id], 3)
            if recent:
                after = max(0, row["last_sequence"] - limit)
            events = self.storage_call(self.store.recommendation_event_page, row, after, limit + 1)
            row["events"] = events[:limit]
            row["has_more"] = len(events) > limit
            row["next_after"] = row["events"][-1]["sequence"] if row["events"] else after
            if include_result and row["status"] not in {"queued", "running", "cancelling"}:
                stored = self.storage_call(self.store.get_recommendation_run, account_id, scan_id, run_id)
                if stored:
                    row["result"] = {**stored, "enabled": self.inference_enabled()}
                    if stored.get("checkpoint"):
                        row["result"].update(status=row["status"], error=row.get("error"), execution_status=row["status"])
                    row["items"] = stored["items"]
            return self.present_recommendation_run(models.RecommendationRun.model_validate(row))

    def present_recommendation_run(self, run):
        if run.result is None:
            return run
        result = present_recommendations(run.result, self.recommendation_names(run.account_id, run.scan_id))
        return run.model_copy(update={"result": result, "items": result.items})

    def cancel_recommendation_run(self, account_id, scan_id, run_id):
        with self.recommendation_lock:
            view = self.recommendation_run(account_id, scan_id, run_id)
            if view.status in {"queued", "running", "cancelling"}:
                cancellation = self.recommendation_cancellations.get(run_id)
                if cancellation is not None and view.status != "cancelling":
                    cancellation.set()
                    self.recommendation_event(run_id, {"kind": "cancelling", "label": "Cancelación solicitada. Esperando la llamada en curso"},
                        status="cancelling")
            return self.recommendation_run(account_id, scan_id, run_id)

    def save_review(self, connection, view, previous_event_count=0):
        events = [event.model_dump(mode="json", exclude_none=True)
                  for event in view.review_events[previous_event_count:]]
        try:
            self.store.save_review(connection.view.account_id, connection.view.id,
                                   view.id, view.revision, events)
        except StorageConflict:
            raise _stale_revision() from None
        except StorageError:
            raise _storage_error() from None

    def queue(self, connection, topology, payload):
        if self.active_runs >= MAX_ACTIVE_RUNS:
            raise OperationError("RunCapacityReached", "Hay demasiadas ejecuciones en curso. Intenta nuevamente.",
                                 status=503)
        if self.executor is None:
            self.executor = ThreadPoolExecutor(max_workers=RUN_WORKERS, thread_name_prefix="data-lens")
        view = models.Run(id=uuid4().hex, state="queued", stage="queued")
        self.runs[view.id] = RunEntry(connection.view.id, view, connection.owner_sub)
        self.active_runs += 1
        try:
            queued_connection = replace(connection, source=None) if connection.owner_sub is not None else connection
            self.executor.submit(self.evaluate, view.id, queued_connection, topology, payload)
        except RuntimeError:
            del self.runs[view.id]
            self.active_runs -= 1
            raise _operation_error() from None
        return view

    def update_run(self, run_id, **changes):
        entry = self.runs[run_id]
        self.runs[run_id] = replace(entry, view=entry.view.model_copy(update=changes))

    def evaluate(self, run_id, connection, topology, payload):
        def advance(stage):
            allowed = {"queued": "identity", "identity": "evaluation"}
            with self.lock:
                current = self.runs[run_id].view.stage
                if allowed.get(current) == stage:
                    self.update_run(run_id, state="running", stage=stage)

        try:
            if connection.owner_sub is not None:
                with self.lock:
                    connection = self.connection(connection.view.id, connection.owner_sub)
            report = self.call_cloud(
                connection, self.operations.evaluate, deepcopy(topology.snapshot),
                connection.source, connection.view.region, deepcopy(connection.identity),
                list(topology.view.knowledge_base_ids), list(topology.view.link_ids),
                payload.history_days, payload.opt_in, advance,
            )
            with self.lock:
                self.update_run(run_id, state="running", stage="snapshot")
            snapshot = models.E6Report.model_validate(report)
            if (snapshot.scope.account_ref != connection.view.account_id
                    or connection.view.region not in snapshot.scope.regions):
                self.invalidate_connection(connection, "unverified")
                raise OperationError("AwsScopeMismatch", "La fotografía difiere de la conexión verificada.",
                                     status=409)
            summary = models.ScanSummary(
                id=snapshot.scan_id, name=payload.name, account_id=connection.view.account_id,
                region=connection.view.region, started_at=snapshot.started_at,
                finished_at=snapshot.finished_at, status=snapshot.scan_status,
                provenance=models.DiagnosticProvenanceInfo(
                    source="aws_live", verified=True,
                    reported_account_ref=snapshot.scope.account_ref,
                    reported_regions=list(snapshot.scope.regions),
                ),
            )
            content = json.dumps({
                "name": payload.name, "report": report, "review_events": topology.review_events,
                "provenance": summary.provenance.model_dump(mode="json"),
                "diagnostic_identity_arn": connection.view.identity_arn,
                "recommendations": [],
            }, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
            self.storage_call(self.store.save_scan, summary.model_dump(mode="json"), content)
            recommendation_error = None
            if payload.recommendation is not None and summary.status != "failed":
                with self.lock:
                    self.update_run(run_id, state="running", stage="recommendations", scan_id=summary.id)
                try:
                    selected = payload.recommendation
                    self.start_recommendation_run(summary.account_id, summary.id, selected, (run_id, summary.status))
                    return
                except OperationError as exc:
                    recommendation_error = models.ErrorDetail(code=exc.code, message=exc.message)
                except Exception:
                    recommendation_error = models.ErrorDetail(code="RecommendationExecutionFailed",
                        message="La inferencia no pudo completarse; el diagnóstico permanece guardado.")
            diagnostic = models.ErrorDetail(code="EvaluationFailed", message="El escaneo E6 terminó con un fallo.")
            with self.lock:
                self.update_run(run_id, state=summary.status, scan_id=summary.id,
                                stage="failed" if summary.status == "failed" else "completed",
                                recommendation_error=recommendation_error,
                                error=diagnostic if summary.status == "failed" else None)
        except OperationError as exc:
            self.fail_run(run_id, exc)
        except Exception:
            self.fail_run(run_id, _operation_error())
        finally:
            with self.lock:
                self.active_runs -= 1

    def fail_run(self, run_id, error):
        with self.lock:
            self.update_run(run_id, state="failed", stage="failed",
                            error=models.ErrorDetail(code=error.code, message=error.message))


def _discovery_view(snapshot, discovery_id, revision):
    review = snapshot["review"]
    return models.Discovery.model_validate(safe({
        "id": discovery_id, "revision": revision, "status": snapshot["status"], "region": snapshot["region"],
        "knowledge_bases": review["knowledge_bases"], "agents": review["agents"], "links": review["links"],
        "independent_knowledge_base_ids": [item["id"] for item in review["C07"]],
        "review_events": review["events"], "evidence": snapshot["evidence"], "coverage": review["C08"],
        "limitations": snapshot["limitations"],
    }))


def _topology_view(snapshot, ids, links):
    result = snapshot["topology"]
    items = [{
        "knowledge_base_id": item["knowledge_base_id"], "name": item.get("name"),
        "resolution_status": item["resolution_status"], "data_sources": item.get("data_sources"),
        "storage": item.get("vector_store"),
    } for item in result["items"]]
    return models.Topology.model_validate(safe({
        "id": uuid4().hex, "status": result["status"], "items": items, "knowledge_base_ids": ids,
        "link_ids": links, "limitations": result["limitations"],
    }))


def _check_selection(discovery, payload):
    bases = {item.id for item in discovery.knowledge_bases}
    eligible_links = {item.id for item in discovery.links if item.eligibility_for_scan}
    if not set(payload.knowledge_base_ids) <= bases or not set(payload.link_ids) <= eligible_links:
        raise OperationError("InvalidSelection", "La selección incluye bases o vínculos fuera del alcance revisado.",
                             status=422)


def _serve_file(relative, *, head=False):
    target = DIST / relative
    if target.resolve() != target or not target.is_file():
        if relative == "index.html":
            return _error(503, "FrontendUnavailable", "Compila frontend-v4 para abrir Data Lens.")
        return _error(404, "NotFound", "El archivo solicitado no existe.")
    data = target.read_bytes()
    return Response(b"" if head else data, headers={"content-length": str(len(data))},
                    media_type=guess_type(target.name)[0] or "application/octet-stream")


def _env_override(env, key, value):
    if value is _UNSET:
        return
    if value is None:
        env[key] = ""
    elif isinstance(value, bool):
        env[key] = "true" if value else "false"
    else:
        env[key] = str(value)


def _resolve_inference_config(
    *,
    inference_config=_UNSET,
    recommendation_model_id=_UNSET,
    inference_profile=_UNSET,
    inference_region=_UNSET,
    allow_same_account_local=_UNSET,
    inference_effort=_UNSET,
    inference_max_tokens=_UNSET,
    inference_temperature=_UNSET,
    inference_credential_source=_UNSET,
):
    if inference_config is not _UNSET:
        return inference_config if isinstance(inference_config, InferenceConfig) else None
    env = dict(environ)
    _env_override(env, "DATA_LENS_BEDROCK_MODEL_ID", recommendation_model_id)
    _env_override(env, "DATA_LENS_BEDROCK_INFERENCE_PROFILE", inference_profile)
    _env_override(env, "DATA_LENS_BEDROCK_INFERENCE_REGION", inference_region)
    _env_override(env, "DATA_LENS_BEDROCK_ALLOW_SAME_ACCOUNT_LOCAL", allow_same_account_local)
    _env_override(env, "DATA_LENS_BEDROCK_EFFORT", inference_effort)
    _env_override(env, "DATA_LENS_BEDROCK_MAX_TOKENS", inference_max_tokens)
    _env_override(env, "DATA_LENS_BEDROCK_TEMPERATURE", inference_temperature)
    _env_override(env, "DATA_LENS_BEDROCK_CREDENTIAL_SOURCE", inference_credential_source)
    return InferenceConfig.from_env(env)


def _is_loopback_request(request: Request) -> bool:
    try:
        return request.client is not None and ip_address(request.client.host).is_loopback
    except ValueError:
        return False


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_load_json_file(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return raw if isinstance(raw, dict) else None


def _lab_scenarios_raw() -> list[dict]:
    raw = _safe_load_json_file(_SCENARIOS_PATH)
    if raw is None:
        return []
    scenarios = raw.get("scenarios")
    return [entry for entry in scenarios if isinstance(entry, dict)] if isinstance(scenarios, list) else []


def _lab_scenarios() -> list[dict]:
    items = []
    for entry in _lab_scenarios_raw():
        report = entry.get("e6_report") if isinstance(entry.get("e6_report"), dict) else {}
        scope = report.get("scope") if isinstance(report.get("scope"), dict) else {}
        items.append({
            "scenario_id": entry.get("scenario_id"),
            "protocol_ref": entry.get("protocol_ref"),
            "title": entry.get("title"),
            "family": entry.get("family"),
            "description": entry.get("description"),
            "relevant_practices": list(entry.get("relevant_practices") or []),
            "incompatible_practices": list(entry.get("incompatible_practices") or []),
            "expected_behavior": entry.get("expected_behavior"),
            "scan_id": report.get("scan_id"),
            "schema_version": report.get("schema_version"),
            "catalog_version": report.get("catalog_version"),
            "source_format": scope.get("source_format"),
        })
    return items


def _lab_models(pricing_catalog: dict | None, default_inference: InferenceConfig | None) -> list[dict]:
    entries = [dict(item) for item in _CURATED_LAB_MODELS]
    known_ids = {item["model_id"] for item in entries}
    if default_inference is not None and default_inference.model_id not in known_ids:
        entries.insert(0, {
            "model_id": default_inference.model_id,
            "label": f"{default_inference.model_id} (Configurado)",
            "provider": "Custom",
            "recommended_regions": [default_inference.region],
        })

    supported_regions = list((pricing_catalog or {}).get("supported_regions") or ["us-east-1", "us-west-2", "eu-west-1"])
    models_out = []
    for item in entries:
        model_id = item["model_id"]
        capabilities = describe_model_capabilities(model_id)
        pricing_by_region = {}
        if pricing_catalog is not None:
            for region in supported_regions:
                rate = lookup_pricing_rate(
                    model_id,
                    region,
                    capabilities["inference_mode"],
                    catalog=pricing_catalog,
                )
                if rate is not None:
                    pricing_by_region[region] = {
                        "input_per_1m": rate["input_per_1m"],
                        "output_per_1m": rate["output_per_1m"],
                        "cache_write_per_1m": rate.get("cache_write_per_1m"),
                        "cache_read_per_1m": rate.get("cache_read_per_1m"),
                        "currency": rate["currency"],
                    }
        models_out.append({
            **item,
            "capabilities": capabilities,
            "has_pricing": bool(pricing_by_region),
            "pricing_by_region": pricing_by_region,
        })
    return models_out


def _project_lightweight_experiment(row: Mapping[str, Any]) -> dict[str, Any]:
    has_trace = bool(row.get("has_execution_trace") or row.get("execution_trace"))
    capture_enabled = bool(row.get("experimental_capture_enabled"))
    cleaned = {k: v for k, v in row.items() if k not in _HEAVY_EXPERIMENT_FIELDS}
    cleaned["has_execution_trace"] = has_trace
    cleaned["experimental_capture_enabled"] = capture_enabled
    return sanitize_experiment_for_export(cleaned)


def _inference_from_lab_input(payload: models.LabInferenceInput) -> InferenceConfig:
    try:
        return InferenceConfig(
            profile=None if payload.credential_source == "temporary" else payload.profile,
            region=payload.region,
            model_id=payload.model_id,
            allow_same_account_local=payload.allow_same_account_local,
            max_tokens=payload.max_tokens,
            effort=payload.effort,
            temperature=payload.temperature,
            read_timeout=payload.read_timeout,
            credential_source=payload.credential_source,
        )
    except ValueError as exc:
        raise OperationError("IncompatibleInferenceParameter", str(exc), 422) from None


def _resolve_lab_temporary_credentials(
    workflow: Workflow,
    payload: models.LabInferenceInput,
) -> tuple[TemporaryCredentials | None, str | None]:
    if payload.credential_source != "temporary":
        return None, None
    if payload.temporary_session_id:
        with workflow.lock:
            entry = workflow.lab_inference_sessions.get(payload.temporary_session_id)
        if entry is None:
            raise OperationError(
                "InferenceCredentialsUnavailable",
                "La sesión temporal de inferencia no existe, fue desconectada o expiró.",
                401,
            )
        return entry.credentials, payload.temporary_session_id
    if payload.access_key_id and payload.secret_access_key and payload.session_token:
        return (
            TemporaryCredentials(
                payload.access_key_id.get_secret_value().strip(),
                payload.secret_access_key.get_secret_value().strip(),
                payload.session_token.get_secret_value().strip(),
            ),
            None,
        )
    raise OperationError(
        "InferenceCredentialsUnavailable",
        "Se requieren credenciales temporales activas para la sesión de inferencia.",
        401,
    )


def _purge_lab_temporary_session(workflow: Workflow, session_id: str | None) -> None:
    if not session_id:
        return
    with workflow.lock:
        workflow.lab_inference_sessions.pop(session_id, None)


def _resolve_lab_source(
    workflow: Workflow,
    *,
    source_type: Literal["stored_scan", "imported_e6", "synthetic_scenario"],
    account_id: str | None = None,
    scan_id: str | None = None,
    scenario_id: str | None = None,
    report: dict | None = None,
    evaluated_account_id: str | None = None,
    diagnostic_identity_arn: str | None = None,
    verified_test_config: bool = False,
) -> tuple[dict, dict, str | None, DiagnosticProvenance]:
    diag_arn = diagnostic_identity_arn.strip() if isinstance(diagnostic_identity_arn, str) and diagnostic_identity_arn.strip() else None

    if source_type == "stored_scan":
        if not account_id or not scan_id:
            raise OperationError("InvalidLabSource", "El origen 'stored_scan' requiere 'account_id' y 'scan_id'.", 422)
        if evaluated_account_id is not None and evaluated_account_id.strip() and evaluated_account_id.strip() != account_id:
            raise OperationError(
                "DiagnosticProvenanceInconsistent",
                "No se permite sustituir la cuenta AWS de un diagnóstico almacenado.",
                409,
            )
        try:
            snapshot = models.ScanSnapshot.model_validate_json(workflow.scan(account_id, scan_id))
            parsed = snapshot.report
        except ValidationError:
            raise _storage_error() from None
        stored_provenance = snapshot.provenance or models.DiagnosticProvenanceInfo(
            source="aws_live" if snapshot.diagnostic_identity_arn else "legacy_unknown",
            verified=bool(snapshot.diagnostic_identity_arn),
            reported_account_ref=parsed.scope.account_ref,
            reported_regions=list(parsed.scope.regions),
        )
        is_imported = stored_provenance.source in {"historical_import", "sanitized_import", "legacy_unknown"}
        if diag_arn is not None and diag_arn != snapshot.diagnostic_identity_arn:
            raise OperationError("DiagnosticProvenanceInconsistent", "La identidad original del diagnóstico no puede sustituirse.", 409)
        diag_arn = snapshot.diagnostic_identity_arn
        if parsed.scan_id != scan_id or (not is_imported and parsed.scope.account_ref != account_id):
            raise _storage_error()
        effective_account = None if is_imported else account_id
        provenance = DiagnosticProvenance(
            evaluated_account=effective_account,
            diagnostic_identity_arn=None if is_imported else diag_arn,
            provenance_source="unverified_historical" if is_imported else "stored_scan",
            verified=not is_imported,
            note="El origen AWS del diagnóstico almacenado como importación no fue verificado." if is_imported else None,
        )
        metadata = {"scan_id": scan_id, "account_id": account_id, "scenario_id": None}
        return parsed.model_dump(mode="json"), metadata, effective_account, provenance

    if source_type == "synthetic_scenario":
        if not scenario_id or not scenario_id.strip():
            raise OperationError("InvalidLabSource", "El origen 'synthetic_scenario' requiere 'scenario_id'.", 422)
        target_id = scenario_id.strip()
        entry = next((item for item in _lab_scenarios_raw() if item.get("scenario_id") == target_id), None)
        if entry is None or not isinstance(entry.get("e6_report"), dict):
            raise OperationError("ScenarioNotFound", f"No se encontró el escenario sintético '{target_id}'.", 404)
        report_dict = deepcopy(entry["e6_report"])
        provenance = DiagnosticProvenance(
            evaluated_account=None,
            diagnostic_identity_arn=None,
            provenance_source="synthetic_scenario",
            verified=True,
            note="El diagnóstico procede de un escenario sintético controlado, no de una cuenta AWS.",
        )
        metadata = {
            "scan_id": report_dict.get("scan_id") if isinstance(report_dict.get("scan_id"), str) else None,
            "account_id": None,
            "scenario_id": target_id,
        }
        return report_dict, metadata, evaluated_account_id, provenance

    # imported_e6
    if not isinstance(report, dict):
        raise OperationError("InvalidLabSource", "El origen 'imported_e6' requiere el campo 'report'.", 422)
    raw_report = report["report"] if ("report" in report and "measurements" not in report) else report
    if not isinstance(raw_report, dict):
        raise OperationError("InvalidEvidenceReport", "El reporte E6 importado debe ser un objeto JSON.", 422)
    try:
        validated_report = models.E6Report.model_validate(raw_report)
    except ValidationError:
        raise OperationError(
            "InvalidEvidenceReport",
            "El reporte E6 importado no cumple el contrato requerido (1.0 / 2026-11-28, 1.1 / 2026-12-03 o 1.1 / 2026-12-04).",
            422,
        ) from None

    report_dict = validated_report.model_dump(mode="json")
    scope_account = validated_report.scope.account_ref
    pseudonymized = is_pseudonymized_account_ref(scope_account, report_dict)
    verifiable_explicit = (
        evaluated_account_id is not None
        and not is_pseudonymized_account_ref(evaluated_account_id)
    )

    if verified_test_config:
        declared_account = evaluated_account_id if verifiable_explicit else scope_account
        effective_account = None if (pseudonymized or not declared_account) else declared_account
        provenance = DiagnosticProvenance(
            evaluated_account=effective_account,
            diagnostic_identity_arn=diag_arn,
            provenance_source="operator_declared",
            verified=True,
        )
    else:
        effective_account = None
        provenance = DiagnosticProvenance(
            evaluated_account=None,
            diagnostic_identity_arn=diag_arn,
            provenance_source="unverified_historical",
            verified=False,
            note="La importación E6 no verifica por sí sola el origen AWS ni la cuenta indicada.",
        )

    metadata = {
        "scan_id": validated_report.scan_id,
        "account_id": effective_account,
        "scenario_id": None,
    }
    return report_dict, metadata, effective_account, provenance


def create_app(operations=None, store=None, *, recommendation_model_id=_UNSET, inference_profile=_UNSET,
               inference_region=_UNSET, inference_config=_UNSET, allow_same_account_local=_UNSET,
               inference_effort=_UNSET, inference_max_tokens=_UNSET, inference_temperature=_UNSET,
               inference_credential_source=_UNSET, local_profiles=False, local_lab=False, recommendation_runner=None,
               inference_verifier=None, inference_model_lister=None, local_auto_export=False, mcp_preflight=None,
               production: ProductionSettings | None = None, managed_inference: ManagedInference | None = None):
    if production and not isinstance(store, MongoStore):
        raise ValueError("La API de producción requiere MongoDB.")
    if managed_inference and not production:
        raise ValueError("La inferencia administrada requiere el modo producción.")
    if production:
        resolved_inference = managed_inference.config if managed_inference else None
    else:
        resolved_inference = _resolve_inference_config(
            inference_config=inference_config,
            recommendation_model_id=recommendation_model_id,
            inference_profile=inference_profile,
            inference_region=inference_region,
            allow_same_account_local=allow_same_account_local,
            inference_effort=inference_effort,
            inference_max_tokens=inference_max_tokens,
            inference_temperature=inference_temperature,
            inference_credential_source=inference_credential_source,
        )
    workflow = Workflow(Operations() if operations is None else operations,
                        MemoryStore() if store is None else store, resolved_inference, recommendation_runner,
                        local_auto_export=local_auto_export and not production, mcp_preflight=mcp_preflight,
                        managed_inference=managed_inference)

    async def purge_expired_connections():
        while True:
            await asyncio.sleep(min(5, production.connection_ttl_seconds))
            await run_in_threadpool(workflow.purge_expired_connections)

    @asynccontextmanager
    async def lifespan(_app):
        purge_task = None
        try:
            await run_in_threadpool(workflow.storage_call, workflow.store.initialize)
            await run_in_threadpool(workflow.storage_call, workflow.store.recover_recommendation_executions)
            if managed_inference:
                identity, _ = await run_in_threadpool(_connect_and_validate, resolved_inference, None)
                workflow.managed_connection = models.InferenceConnection(
                    id=MANAGED_CONNECTION_ID, name="Bedrock administrado", account_id=identity["account_id"],
                    identity_arn=managed_inference.config.instance_role.role_arn, region=identity["region"],
                    verified_at=_utc_now_iso(), state="verified", expires_at=None,
                )
            if production:
                purge_task = asyncio.create_task(purge_expired_connections())
            yield
        finally:
            workflow.managed_connection = None
            if purge_task is not None:
                purge_task.cancel()
                with suppress(asyncio.CancelledError):
                    await purge_task
            try:
                await run_in_threadpool(workflow.close)
            finally:
                await run_in_threadpool(workflow.storage_call, workflow.store.close)

    app = FastAPI(title="Data Lens", version="1.0", docs_url=None, redoc_url=None,
                  openapi_url=None if production else "/openapi.json", redirect_slashes=False, lifespan=lifespan)
    app.add_middleware(LoopbackGuard, production=production)
    api = APIRouter(prefix="/api/v1", responses={
        status: {"model": models.ErrorEnvelope} for status in (401, 403, 404, 409, 413, 415, 422, 500, 502, 503)
    })

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _exc):
        return _invalid_request()

    @app.exception_handler(HTTPException)
    async def http_error(_request, exc):
        if exc.status_code == 404:
            return _error(404, "NotFound", "La ruta solicitada no existe.")
        if exc.status_code == 405:
            return _error(405, "MethodNotAllowed", "El método no está disponible en esta ruta.")
        return _error(exc.status_code, "HttpError", "No se pudo procesar la solicitud.")

    @app.exception_handler(OperationError)
    async def operation_error(_request, exc):
        return _error(exc.status, exc.code, exc.message)

    def require_local_profiles(request):
        if production or not local_profiles or not _is_loopback_request(request):
            raise OperationError("LocalProfilesDisabled",
                                 "Los perfiles AWS se habilitan desde el lanzador local de Data Lens.", 403)

    def require_local_lab(request):
        if production or not local_lab or not _is_loopback_request(request):
            raise OperationError(
                "LabDisabled",
                "El laboratorio experimental solo está habilitado en desarrollo local.",
                403,
            )

    def require_inference_access(request, inference_connection_id=None):
        if production:
            if not workflow.managed_connection:
                raise OperationError("RecommendationsUnavailable", "La inferencia administrada no está disponible.", 503)
            managed_inference.check_connection(inference_connection_id)
            return
        if not _is_loopback_request(request):
            raise OperationError("LocalInferenceOnly", "La inferencia solo está disponible desde el equipo local.", 403)
        if inference_connection_id is not None:
            with workflow.lock:
                source = workflow.inference_connection(inference_connection_id).credential_source
        else:
            source = workflow.inference_config.credential_source if workflow.inference_config else None
        if source in {"profile", "default_chain"}:
            require_local_profiles(request)

    @api.get("/inference/connections", response_model=list[models.InferenceConnection])
    def list_inference_connections(request: Request):
        if production:
            require_inference_access(request)
            return [workflow.managed_connection]
        if not _is_loopback_request(request):
            raise OperationError("LocalInferenceOnly", "Las conexiones de inferencia solo están disponibles localmente.", 403)
        with workflow.lock:
            for connection_id in list(workflow.inference_connections):
                try:
                    workflow.inference_connection(connection_id)
                except OperationError:
                    pass
            return [entry.view for entry in workflow.inference_connections.values()]

    @api.post("/inference/connections", response_model=models.InferenceConnection, status_code=201)
    def create_inference_connection(payload: models.InferenceConnectionRequest, request: Request):
        if production:
            raise OperationError("ManualInferenceDisabled", "El registro manual de inferencia está deshabilitado.", 403)
        if not _is_loopback_request(request):
            raise OperationError("LocalInferenceOnly", "Las conexiones de inferencia solo están disponibles localmente.", 403)
        if payload.credential_source in {"profile", "default_chain"}:
            require_local_profiles(request)
        expiration = _expiry(payload.expires_at)
        if expiration is not None and expiration <= datetime.now(timezone.utc):
            raise OperationError("InferenceCredentialsUnavailable", "Las credenciales ya expiraron.", 401)
        credentials = None
        if payload.credential_source == "temporary":
            credentials = TemporaryCredentials(payload.access_key_id.get_secret_value(),
                payload.secret_access_key.get_secret_value(), payload.session_token.get_secret_value())
        verifier = inference_verifier or verify_inference_connection
        identity = verifier(credential_source=payload.credential_source, profile=payload.profile,
                            region=payload.region, temporary_credentials=credentials)
        view = models.InferenceConnection(id="inf_" + uuid4().hex, account_id=identity["account_id"],
            name=payload.alias or identity["account_id"], region=payload.region, identity_arn=identity["arn"],
            verified_at=identity.get("verified_at") or _utc_now_iso(), state="verified",
            expires_at=expiration.isoformat().replace("+00:00", "Z") if expiration else None)
        with workflow.lock:
            workflow.inference_connections[view.id] = InferenceConnectionEntry(
                view, payload.credential_source, payload.profile, credentials)
        return view

    @api.delete("/inference/connections/{connection_id}")
    def delete_inference_connection(connection_id: models.Identifier, request: Request):
        if production:
            raise OperationError("ManualInferenceDisabled", "La eliminación manual de inferencia está deshabilitada.", 403)
        if not _is_loopback_request(request):
            raise OperationError("LocalInferenceOnly", "Las conexiones de inferencia solo están disponibles localmente.", 403)
        with workflow.lock:
            removed = workflow.inference_connections.pop(connection_id, None)
        return {"deleted": removed is not None, "id": connection_id}

    @api.get("/inference/model-capabilities")
    def inference_model_capabilities(request: Request, model_id: str = Query(min_length=1, max_length=512, pattern=r"^\S+$")):
        if production:
            require_inference_access(request)
            limits = managed_inference.bounded_settings(ExecutionSettings(mode="custom"), [model_id])
            return {**_effective_recommendation_limits(limits, model_id, max_active_runs=workflow.recommendation_capacity),
                    "reasoning": reasoning_capabilities(model_id)}
        if not _is_loopback_request(request):
            raise OperationError("LocalInferenceOnly", "Las capacidades de inferencia se consultan desde el equipo local.", 403)
        return {**_effective_recommendation_limits(ExecutionSettings(mode="unbounded"), model_id),
                "reasoning": reasoning_capabilities(model_id)}

    @api.get("/inference/connections/{connection_id}/models")
    def list_inference_connection_models(connection_id: models.Identifier, request: Request):
        require_inference_access(request, connection_id)
        if production:
            return managed_inference.models_view(workflow.managed_connection.identity_arn)
        with workflow.lock:
            entry = workflow.inference_connection(connection_id)
        try:
            listing_kwargs = {"credential_source": entry.credential_source, "profile": entry.profile,
                              "region": entry.view.region, "temporary_credentials": entry.credentials}
            if inference_model_lister is None:
                listing_kwargs["credential_errors_as_unauthorized"] = True
            listing = (inference_model_lister or list_available_models)(**listing_kwargs)
            if not _same_principal(listing.get("identity_arn"), entry.view.identity_arn):
                raise OperationError("InferenceIdentityChanged", "La identidad cambió. Registra de nuevo la conexión.", 409)
            return listing
        except OperationError as exc:
            if exc.status == 401 or exc.code == "InferenceIdentityChanged":
                with workflow.lock:
                    workflow.expire_inference_connection(connection_id)
            raise

    @api.get("/connections/profiles", response_model=list[models.Label])
    def list_local_profiles(request: Request):
        require_local_profiles(request)
        profiles = workflow.operations.local_profiles()
        return [name for name in profiles if 0 < len(name) <= 128 and name == name.strip()
                and name.isprintable() and safe(name) == name]

    def connection_owner(request):
        return request.state.subject if production else None

    @api.get("/connections", response_model=list[models.Connection])
    def list_connections(request: Request):
        owner = connection_owner(request)
        with workflow.lock:
            if production:
                now = time.monotonic()
                return [workflow.expire_connection(entry, now).view
                        for entry in reversed(workflow.connections.values()) if entry.owner_sub == owner]
            metadata = workflow.storage_call(workflow.store.list_connections)
            return [workflow.connections[row["id"]].view if row["id"] in workflow.connections
                    else models.Connection.model_validate({**row, "state": "unverified"}) for row in metadata]

    def register_connection(source, region, alias, owner_sub=None):
        report = workflow.operations.connect(source, region)
        if report["status"] != "connected" or report["region"] != region:
            raise _operation_error()
        identity = report["identity"]
        workflow.check_diagnostic_principal(identity["arn"])
        view = models.Connection(
            id=uuid4().hex, account_id=identity["account_id"], name=alias or identity["account_id"],
            region=region, identity_arn=identity["arn"], verified_at=report["timestamp_utc"], state="verified",
        )
        metadata = view.model_copy(update={"state": "unverified"}).model_dump(mode="json")
        expires = time.monotonic() + production.connection_ttl_seconds if production else None
        with workflow.lock:
            if not production:
                workflow.storage_call(workflow.store.save_connection, metadata)
            workflow.connections[view.id] = ConnectionEntry(view, source, deepcopy(report), owner_sub, expires)
        return view

    @api.post("/connections", response_model=models.Connection, status_code=201)
    def create_connection(payload: models.ConnectionRequest, request: Request):
        require_local_profiles(request)
        return register_connection(payload.profile, payload.region, payload.alias)

    @api.post("/connections/temporary", response_model=models.Connection, status_code=201)
    def create_temporary_connection(payload: models.TemporaryConnectionRequest, request: Request):
        source = TemporaryCredentials(payload.access_key_id.get_secret_value(),
                                      payload.secret_access_key.get_secret_value(),
                                      payload.session_token.get_secret_value())
        return register_connection(source, payload.region, payload.alias, connection_owner(request))

    @api.post("/connections/{connection_id}/discoveries", response_model=models.Discovery, status_code=201)
    def create_discovery(connection_id: models.Identifier, _payload: models.DiscoveryRequest, request: Request):
        with workflow.lock:
            connection = workflow.connection(connection_id, connection_owner(request))
        raw = workflow.call_cloud(connection, workflow.operations.discover, connection.source,
                                  connection.view.region, deepcopy(connection.identity))
        workflow.check_identity(connection, raw)
        reviewed = workflow.operations.review(raw, [])
        workflow.check_identity(connection, reviewed)
        view = _discovery_view(reviewed, uuid4().hex, 1)
        with workflow.lock:
            workflow.save_review(connection, view)
            workflow.discoveries[view.id] = DiscoveryEntry(connection_id, view, deepcopy(reviewed))
        return view

    @api.post("/connections/{connection_id}/discoveries/{discovery_id}/review", response_model=models.Discovery)
    def review_discovery(connection_id: models.Identifier, discovery_id: models.Identifier,
                         payload: models.ReviewRequest, request: Request):
        with workflow.lock:
            connection = workflow.connection(connection_id, connection_owner(request))
            entry = workflow.discovery(connection_id, discovery_id, payload.revision)
        decisions = [decision.model_dump(exclude_none=True) for decision in payload.decisions]
        reviewed = workflow.operations.review(deepcopy(entry.snapshot), decisions)
        workflow.check_identity(connection, reviewed)
        view = _discovery_view(reviewed, discovery_id, payload.revision + 1)
        with workflow.lock:
            workflow.discovery(connection_id, discovery_id, payload.revision)
            workflow.save_review(connection, view, len(entry.view.review_events))
            workflow.discoveries[discovery_id] = replace(entry, view=view, snapshot=deepcopy(reviewed))
        return view

    @api.post("/connections/{connection_id}/discoveries/{discovery_id}/topologies",
              response_model=models.Topology, status_code=201)
    def create_topology(connection_id: models.Identifier, discovery_id: models.Identifier,
                        payload: models.TopologyRequest, request: Request):
        with workflow.lock:
            connection = workflow.connection(connection_id, connection_owner(request))
            entry = workflow.discovery(connection_id, discovery_id, payload.revision)
        _check_selection(entry.view, payload)
        raw = workflow.call_cloud(
            connection, workflow.operations.resolve, deepcopy(entry.snapshot), connection.source,
            connection.view.region, deepcopy(connection.identity), payload.knowledge_base_ids.copy(),
            payload.link_ids.copy(),
        )
        workflow.check_identity(connection, raw)
        view = _topology_view(raw, payload.knowledge_base_ids, payload.link_ids)
        events = tuple(event.model_dump(mode="json", exclude_none=True) for event in entry.view.review_events)
        with workflow.lock:
            workflow.discovery(connection_id, discovery_id, payload.revision)
            workflow.topologies[view.id] = TopologyEntry(discovery_id, payload.revision, view, deepcopy(raw), events)
        return view

    @api.post("/connections/{connection_id}/runs", response_model=models.Run, status_code=202)
    def create_run(connection_id: models.Identifier, payload: models.RunRequest, request: Request):
        owner = connection_owner(request)
        if payload.recommendation is not None:
            if production:
                with workflow.lock:
                    workflow.connection(connection_id, owner)
            require_inference_access(request, payload.recommendation.inference_connection_id)
            if managed_inference:
                workflow.managed_payload_settings(payload.recommendation)
        with workflow.lock:
            connection = workflow.connection(connection_id, owner)
            topology = workflow.topologies.get(payload.topology_id)
            if topology is None or workflow.discoveries[topology.discovery_id].connection_id != connection_id:
                raise OperationError("TopologyNotFound", "La topología solicitada no existe.", status=404)
            workflow.discovery(connection_id, topology.discovery_id, topology.revision)
            return workflow.queue(connection, topology, payload)

    @api.get("/connections/{connection_id}/runs/{run_id}", response_model=models.Run)
    def get_run(connection_id: models.Identifier, run_id: models.Identifier, request: Request):
        with workflow.lock:
            entry = workflow.runs.get(run_id)
            if entry is None or entry.connection_id != connection_id or entry.owner_sub != connection_owner(request):
                raise OperationError("RunNotFound", "La ejecución solicitada no existe.", status=404)
            return entry.view

    @api.get("/scans", response_model=list[models.ScanSummary])
    def list_all_scans():
        return workflow.storage_call(workflow.store.list_all_scans)

    @api.post("/scans/import", response_model=models.ScanSummary, status_code=201)
    def import_scan(payload: models.ImportScanRequest):
        return workflow.import_scan(payload)

    @api.get("/accounts/{account_id}/scans", response_model=list[models.ScanSummary])
    def list_scans(account_id: models.AccountId):
        return workflow.storage_call(workflow.store.list_scans, account_id)

    @api.get("/accounts/{account_id}/scans/{scan_id}", response_model=models.ScanSnapshot)
    def get_scan(account_id: models.AccountId, scan_id: models.Identifier):
        content = workflow.scan(account_id, scan_id)
        try:
            envelope = json.loads(content)
        except (ValueError, TypeError):
            raise _storage_error() from None
        if "diagnostic_identity_arn" in envelope:
            # Provenance stays server-side; the original persisted snapshot is never rewritten.
            envelope.pop("diagnostic_identity_arn")
            return JSONResponse(envelope)
        return Response(content, media_type="application/json")

    def sanitized_export(report):
        try:
            projected = sanitize_report(report)
            models.E6Report.model_validate(projected)
        except SanitizationError as exc:
            raise OperationError("InvalidScanExport", str(exc), 422) from None
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            raise OperationError("InvalidScanExport",
                                 "No se pudo sanear la fotografía. Usa un reporte E6 compatible.", 422) from None
        return JSONResponse(projected, headers={
            "Content-Disposition": f'attachment; filename="{projected["scan_id"]}-saneado.json"'
        })

    @api.get("/accounts/{account_id}/scans/{scan_id}/sanitized", response_model=models.E6Report)
    def get_sanitized_scan(account_id: models.AccountId, scan_id: models.Identifier):
        try:
            snapshot = json.loads(workflow.scan(account_id, scan_id))
            report = models.ScanSnapshot.model_validate(snapshot).report
        except (ValueError, TypeError, RecursionError):
            raise OperationError("InvalidScanExport",
                                 "No se pudo leer la fotografía archivada para sanearla.", 422) from None
        return sanitized_export(report.model_dump(mode="json"))

    @api.post("/scans/sanitize", response_model=models.E6Report)
    def sanitize_imported_scan(report: models.E6Report):
        return sanitized_export(report.model_dump(mode="json"))

    @api.get("/accounts/{account_id}/scans/{scan_id}/recommendations", response_model=models.Recommendations)
    def get_recommendations(account_id: models.AccountId, scan_id: models.Identifier):
        workflow.scan_summary(account_id, scan_id)
        return workflow.recommendations(account_id, scan_id)

    @api.post("/accounts/{account_id}/scans/{scan_id}/recommendations", response_model=models.Recommendations)
    def generate_recommendations(account_id: models.AccountId, scan_id: models.Identifier,
                                 payload: models.RecommendationRequest, request: Request):
        require_inference_access(request, payload.inference_connection_id)
        return workflow.generate_recommendations(account_id, scan_id, payload.connection_id, payload.guidance_enabled,
            payload.inference_connection_id, payload.model_id, payload.execution_settings, orientation=payload.orientation,
            verifier_model_id=payload.verifier_model_id, investigator_model_id=payload.investigator_model_id,
            synthesizer_model_id=payload.synthesizer_model_id, documentation_mcp=payload.documentation_mcp,
            document_selector_enabled=payload.document_selector_enabled,
            document_selector_model_id=payload.document_selector_model_id,
                reasoning_effort=payload.reasoning_effort, review_enabled=payload.review_enabled,
                verifier_effort=payload.verifier_effort)

    @api.get("/accounts/{account_id}/scans/{scan_id}/recommendation-runs", response_model=list[models.Recommendations])
    def list_recommendation_runs(account_id: models.AccountId, scan_id: models.Identifier):
        workflow.scan_summary(account_id, scan_id)
        historical = workflow.storage_call(workflow.store.list_recommendation_runs, account_id, scan_id)
        known = {row["run_id"] for row in historical}
        for row in workflow.storage_call(workflow.store.list_recommendation_executions, account_id, scan_id):
            if row["run_id"] not in known and row["status"] not in {"queued", "running", "cancelling"}:
                historical.append({**row, "items": []})
        historical.sort(key=lambda row: (row["generated_at"], row["run_id"]), reverse=True)
        names = workflow.recommendation_names(account_id, scan_id) if historical else {}
        enabled = workflow.inference_enabled()
        return [present_recommendations(models.Recommendations.model_validate({**row, "enabled": enabled}), names)
                for row in historical]

    @api.post("/accounts/{account_id}/scans/{scan_id}/recommendation-runs", response_model=models.RecommendationRun, status_code=202)
    def start_recommendation_run(account_id: models.AccountId, scan_id: models.Identifier,
                                 payload: models.RecommendationRequest, request: Request):
        require_inference_access(request, payload.inference_connection_id)
        return workflow.start_recommendation_run(account_id, scan_id, payload)

    @api.get("/accounts/{account_id}/scans/{scan_id}/recommendation-runs/active", response_model=models.RecommendationRun | None)
    def active_recommendation_run(account_id: models.AccountId, scan_id: models.Identifier):
        workflow.scan_summary(account_id, scan_id)
        rows = workflow.storage_call(workflow.store.list_recommendation_executions, account_id, scan_id)
        active = next((row for row in rows if row["status"] in {"queued", "running", "cancelling"}), None)
        return workflow.recommendation_run(account_id, scan_id, active["run_id"]) if active else None

    @api.get("/accounts/{account_id}/scans/{scan_id}/recommendation-runs/{run_id}", response_model=models.RecommendationRun)
    def poll_recommendation_run(account_id: models.AccountId, scan_id: models.Identifier, run_id: models.Identifier,
                                after: int = Query(default=0, ge=0, le=2**53 - 1),
                                limit: int = Query(default=RECOMMENDATION_EVENT_PAGE_SIZE, ge=1, le=RECOMMENDATION_EVENT_PAGE_MAX),
                                recent: bool = False):
        execution = workflow.recommendation_run(account_id, scan_id, run_id, after, limit, recent)
        status = workflow.recommendation_exports.get((account_id, scan_id, run_id))
        if status is not None:
            execution.local_export = models.LocalRecommendationExport.model_validate(status)
        return execution

    @api.get("/accounts/{account_id}/scans/{scan_id}/recommendation-runs/{run_id}/initial-payload")
    def download_initial_payload(account_id: models.AccountId, scan_id: models.Identifier, run_id: models.Identifier):
        return Response(workflow.recommendation_payload(account_id, scan_id, run_id), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="entrada-{run_id}.json"'})

    @api.get("/accounts/{account_id}/scans/{scan_id}/recommendation-runs/{run_id}/technical-history")
    def download_recommendation_history(account_id: models.AccountId, scan_id: models.Identifier, run_id: models.Identifier):
        _, history = workflow.recommendation_history(account_id, scan_id, run_id)
        return StreamingResponse(history, media_type="text/html",
            headers={"Content-Disposition": f'attachment; filename="historial-tecnico-{run_id}.html"'})

    @api.post("/accounts/{account_id}/scans/{scan_id}/recommendation-runs/{run_id}/cancel", response_model=models.RecommendationRun)
    def cancel_recommendation_run(account_id: models.AccountId, scan_id: models.Identifier, run_id: models.Identifier, request: Request):
        if production:
            require_inference_access(request)
        elif not _is_loopback_request(request):
            raise OperationError("LocalInferenceOnly", "La cancelación solo está disponible desde el equipo local.", 403)
        return workflow.cancel_recommendation_run(account_id, scan_id, run_id)

    @api.get("/lab/status")
    def get_lab_status(request: Request):
        if production:
            require_local_lab(request)
        is_loopback = _is_loopback_request(request)
        default_cfg = None
        if workflow.inference_config is not None:
            default_cfg = {
                **workflow.inference_config.safe_summary(),
                "inference_mode": detect_inference_mode(workflow.inference_config.model_id),
            }
        try:
            pricing_version = load_pricing_catalog().get("pricing_version")
        except (OSError, ValueError):
            pricing_version = None
        return {
            "enabled": bool(local_lab and is_loopback),
            "generation_available": workflow.inference_enabled(),
            "local_profiles": bool(local_profiles and is_loopback),
            "default_inference_config": default_cfg,
            "pricing_version": pricing_version,
        }

    @api.get("/lab/catalog")
    def get_lab_catalog(request: Request):
        require_local_lab(request)
        try:
            pricing_catalog = load_pricing_catalog()
            pricing_metadata = {
                "pricing_version": pricing_catalog["pricing_version"],
                "currency": pricing_catalog["currency"],
                "effective_date": pricing_catalog["effective_date"],
                "source_url": pricing_catalog["source_url"],
                "disclaimer": pricing_catalog["disclaimer"],
                "supported_regions": pricing_catalog.get("supported_regions") or [],
                "supported_modalities": pricing_catalog.get("supported_modalities") or [],
            }
        except (OSError, ValueError):
            pricing_catalog = None
            pricing_metadata = None

        profiles = []
        if local_profiles and _is_loopback_request(request):
            try:
                raw_profiles = workflow.operations.local_profiles()
                profiles = [
                    name for name in raw_profiles
                    if 0 < len(name) <= 128 and name == name.strip() and name.isprintable() and safe(name) == name
                ]
            except OperationError:
                profiles = []

        default_cfg = None
        if workflow.inference_config is not None:
            default_cfg = {
                **workflow.inference_config.safe_summary(),
                "inference_mode": detect_inference_mode(workflow.inference_config.model_id),
            }

        with workflow.lock:
            temp_sessions = [entry.view.model_dump(mode="json") for entry in workflow.lab_inference_sessions.values()]

        return {
            "corpora": [],
            "prompts": [],
            "schemas": [],
            "scenarios": _lab_scenarios(),
            "stored_scans": workflow.storage_call(workflow.store.list_all_scans),
            "models": _lab_models(pricing_catalog, workflow.inference_config),
            "profiles": profiles,
            "temporary_sessions": temp_sessions,
            "regions": sorted(aws_regions()),
            "default_inference_config": default_cfg,
            "pricing_metadata": pricing_metadata,
        }

    @api.get("/lab/inference-sessions/temporary", response_model=list[models.LabTemporaryInferenceSession])
    def list_lab_temporary_sessions(request: Request):
        require_local_lab(request)
        with workflow.lock:
            return [entry.view for entry in workflow.lab_inference_sessions.values()]

    @api.post("/lab/inference-sessions/temporary", response_model=models.LabTemporaryInferenceSession, status_code=201)
    def create_lab_temporary_session(payload: models.LabTemporaryInferenceSessionRequest, request: Request):
        require_local_lab(request)
        creds = TemporaryCredentials(
            payload.access_key_id.get_secret_value().strip(),
            payload.secret_access_key.get_secret_value().strip(),
            payload.session_token.get_secret_value().strip(),
        )
        identity = verify_temporary_inference_session(creds, payload.region)
        session_id = f"tmpinf_{uuid4().hex[:12]}"
        view = models.LabTemporaryInferenceSession(
            id=session_id,
            account_id=identity["account_id"],
            name=payload.alias or f"Sesión temporal · {identity['account_id']}",
            region=payload.region,
            identity_arn=identity["arn"],
            principal=identity["principal"],
            verified_at=identity.get("verified_at") or _utc_now_iso(),
            state="verified",
        )
        with workflow.lock:
            workflow.lab_inference_sessions[session_id] = LabInferenceSessionEntry(view=view, credentials=creds)
        return view

    @api.delete("/lab/inference-sessions/temporary/{session_id}")
    def delete_lab_temporary_session(session_id: models.Identifier, request: Request):
        require_local_lab(request)
        with workflow.lock:
            removed = workflow.lab_inference_sessions.pop(session_id, None)
        return {"deleted": removed is not None, "id": session_id}

    @api.post("/lab/models/discover")
    def lab_discover_models(payload: models.LabDiscoverModelsRequest, request: Request):
        require_local_lab(request)
        temp_creds = None
        temp_session_id = None
        if payload.credential_source == "temporary":
            temp_session_id = payload.temporary_session_id
            with workflow.lock:
                entry = workflow.lab_inference_sessions.get(temp_session_id) if temp_session_id else None
            if entry is None:
                raise OperationError(
                    "InferenceCredentialsUnavailable",
                    "La sesión temporal de inferencia no existe, fue desconectada o expiró.",
                    401,
                )
            temp_creds = entry.credentials

        try:
            result = list_available_models(
                credential_source=payload.credential_source,
                region=payload.region,
                profile=payload.profile,
                temporary_credentials=temp_creds,
            )
        except OperationError as exc:
            if exc.code in {"InferenceCredentialsUnavailable", "BedrockCredentialsUnavailable"}:
                _purge_lab_temporary_session(workflow, temp_session_id)
            raise

        try:
            pricing_catalog = load_pricing_catalog()
        except (OSError, ValueError):
            pricing_catalog = None

        enriched_models = []
        for item in result["models"]:
            caps = item["capabilities"]
            pricing_by_region = {}
            if pricing_catalog is not None:
                rate = lookup_pricing_rate(
                    item["model_id"],
                    payload.region,
                    caps["inference_mode"],
                    catalog=pricing_catalog,
                )
                if rate is not None:
                    pricing_by_region[payload.region] = {
                        "input_per_1m": rate["input_per_1m"],
                        "output_per_1m": rate["output_per_1m"],
                        "cache_write_per_1m": rate.get("cache_write_per_1m"),
                        "cache_read_per_1m": rate.get("cache_read_per_1m"),
                        "currency": rate["currency"],
                    }
            enriched_models.append({
                **item,
                "has_pricing": bool(pricing_by_region),
                "pricing_by_region": pricing_by_region,
            })

        return {
            **result,
            "models": enriched_models,
        }

    @api.post("/lab/preflight")
    def lab_preflight(payload: models.LabPreflightRequest, request: Request):
        require_local_lab(request)
        config = _inference_from_lab_input(payload.inference)
        temp_creds, temp_session_id = _resolve_lab_temporary_credentials(workflow, payload.inference)
        if payload.source_type is not None:
            _, _, evaluated_account, provenance = _resolve_lab_source(
                workflow,
                source_type=payload.source_type,
                account_id=payload.account_id,
                scan_id=payload.scan_id,
                scenario_id=payload.scenario_id,
                report=payload.report,
                evaluated_account_id=payload.evaluated_account_id,
                diagnostic_identity_arn=payload.diagnostic_identity_arn,
                verified_test_config=payload.verified_test_config,
            )
        else:
            diag_arn = payload.diagnostic_identity_arn.strip() if isinstance(payload.diagnostic_identity_arn, str) and payload.diagnostic_identity_arn.strip() else None
            if payload.evaluated_account_id is not None and is_pseudonymized_account_ref(payload.evaluated_account_id):
                evaluated_account = None
                provenance = DiagnosticProvenance(
                    evaluated_account=None,
                    diagnostic_identity_arn=diag_arn,
                    provenance_source="operator_declared" if payload.verified_test_config else "unverified_historical",
                    verified=bool(payload.verified_test_config),
                )
            elif payload.verified_test_config or payload.evaluated_account_id is not None:
                evaluated_account = payload.evaluated_account_id
                provenance = DiagnosticProvenance(
                    evaluated_account=evaluated_account,
                    diagnostic_identity_arn=diag_arn,
                    provenance_source="operator_declared" if payload.verified_test_config else "verified_test_config",
                    verified=True,
                )
            else:
                evaluated_account = None
                provenance = None

        status = check_model_availability(
            config,
            evaluated_account=evaluated_account,
            diagnostic_identity_arn=provenance.diagnostic_identity_arn if provenance is not None else None,
            provenance=provenance,
            temporary_credentials=temp_creds,
        )
        if status.get("error_code") in {"InferenceCredentialsUnavailable", "BedrockCredentialsUnavailable"}:
            _purge_lab_temporary_session(workflow, temp_session_id)
        return {
            **status,
            "provenance": provenance.to_dict() if provenance is not None else None,
        }


    @api.get("/lab/experiments")
    def list_lab_experiments(
        request: Request,
        scan_id: models.Identifier | None = None,
        account_id: models.AccountId | None = None,
        limit: int = Query(default=200, ge=1, le=500),
    ):
        require_local_lab(request)
        rows = workflow.storage_call(
            lambda: workflow.store.list_experiments(scan_id=scan_id, account_id=account_id, limit=limit)
        )
        return [_project_lightweight_experiment(row) for row in rows]

    @api.get("/lab/experiments/export")
    def export_lab_experiments(
        request: Request,
        format: Literal["json", "csv"] = "json",
        scan_id: models.Identifier | None = None,
        account_id: models.AccountId | None = None,
    ):
        require_local_lab(request)
        rows = workflow.storage_call(
            lambda: workflow.store.list_experiments(scan_id=scan_id, account_id=account_id, limit=500)
        )
        lightweight = [_project_lightweight_experiment(row) for row in rows]
        if format == "csv":
            return Response(
                export_experiments_csv(lightweight),
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": 'attachment; filename="data-lens-lab-experiments.csv"'},
            )
        return Response(
            export_experiments_json(lightweight),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="data-lens-lab-experiments.json"'},
        )

    @api.get("/lab/experiments/{experiment_id}")
    def get_lab_experiment(experiment_id: models.Identifier, request: Request):
        require_local_lab(request)
        row = workflow.storage_call(workflow.store.get_experiment, experiment_id)
        if row is None:
            raise OperationError("ExperimentNotFound", "El experimento solicitado no existe.", 404)
        return _project_lightweight_experiment(row)

    @api.get("/lab/experiments/{experiment_id}/analysis-export")
    def export_lab_experiment_analysis(experiment_id: models.Identifier, request: Request):
        require_local_lab(request)
        row = workflow.storage_call(workflow.store.get_experiment, experiment_id)
        if row is None:
            raise OperationError("ExperimentNotFound", "El experimento solicitado no existe.", 404)
        # Export only the persisted record; never reconstruct legacy engine artifacts.
        bundle = {
            "export_version": "archived-experiment-v1",
            "historical": True,
            "experiment": sanitize_experiment_for_export(row),
        }
        return Response(
            json.dumps(bundle, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="data-lens-archivo-{experiment_id}.json"'},
        )

    app.include_router(api)

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
    def index(request: Request):
        return _serve_file("index.html", head=request.method == "HEAD")

    @app.api_route("/assets/{filename}", methods=["GET", "HEAD"], include_in_schema=False)
    def asset(filename: str, request: Request):
        if not ASSET.fullmatch(filename):
            return _error(404, "NotFound", "El archivo solicitado no existe.")
        return _serve_file(f"assets/{filename}", head=request.method == "HEAD")

    return app


def _configured_store(production=None):
    uri = getenv("DATA_LENS_MONGO_URI")
    if production and not (uri and uri.strip()):
        raise ValueError("DATA_LENS_MONGO_URI es obligatoria en producción.")
    if uri is not None:
        return MongoStore(uri, getenv("DATA_LENS_MONGO_DATABASE", "data_lens"))
    return MemoryStore()


_production = ProductionSettings.from_environment()
app = create_app(
    store=_configured_store(_production), production=_production,
    managed_inference=ManagedInference.from_environment() if _production else None,
    local_profiles=getenv("DATA_LENS_LOCAL_PROFILES") == "1",
    local_lab=getenv("DATA_LENS_LOCAL_LAB") == "1",
    local_auto_export=getenv("DATA_LENS_LOCAL_PROFILES") == "1" and getenv("DATA_LENS_LOCAL_AUTO_EXPORT") == "1",
)

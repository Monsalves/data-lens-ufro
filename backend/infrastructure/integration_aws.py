"""In-memory bridge from the integration API to the E0–E6 AWS workflow."""

from dataclasses import dataclass, replace
from functools import partial
import re

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from botocore.session import get_session

from backend.diagnostics.diagnostic_aws import DiagnosticSession

import backend.main as main
from backend.assessment import e6
from backend.assessment.e6_html import validate
from backend.assessment.e6_public_aws import aws_regions
from backend.assessment.engine import scan_scope
from backend.recommendations.inference import InferenceConfig, OperationError, invoke_converse
from backend.discovery.review import Review, ReviewError, apply_batch
from backend.discovery.topology import ACCOUNT_ID, _arn, resolve_topology, select_bases


RECOMMENDATION_MAX_TOKENS = 512
RECOMMENDATION_MAX_BYTES = 2048
RECOMMENDATION_CLIENT_CONFIG = main.CLIENT_CONFIG.merge(Config(
    # Keep the STS-verified session as the caller even if a Bedrock API key is configured.
    signature_version="v4", auth_scheme_preference="sigv4",
    read_timeout=30, retries={"mode": "standard", "total_max_attempts": 1},
))


@dataclass(frozen=True, repr=False)
class TemporaryCredentials:
    access_key_id: str
    secret_access_key: str
    session_token: str

    def create_session(self, settings):
        return main.temporary_session(settings.region, self.access_key_id, self.secret_access_key, self.session_token)


def _connection_error(error):
    category, code = error.get("category"), error.get("code")
    if category == "credentials":
        message = "No se obtuvieron credenciales AWS válidas. Vuelve a verificar la conexión."
        if code in {"ExpiredToken", "ExpiredTokenException"}:
            message = "La sesión AWS expiró. Renueva las credenciales del perfil o de la conexión temporal."
        elif code in {"UnauthorizedSSOTokenError", "SSOTokenLoadError", "TokenRefreshRequired", "LoginRefreshRequired", "TokenRetrievalError"}:
            message = "La sesión de inicio de sesión AWS no está disponible o expiró. Renuévala para el perfil seleccionado."
        return OperationError("AwsCredentialsUnavailable", message, 401)
    if code == "ProfileNotFound":
        return OperationError("AwsProfileNotFound", "El perfil AWS indicado no existe.", 422)
    if code == "UnsupportedIdentity":
        return OperationError("AwsScopeMismatch", "La cuenta, región o partición AWS difiere de la conexión verificada.", 409)
    if category == "configuration":
        return OperationError("AwsRegionInvalid", "Indica una región AWS reconocida por el SDK.", 422)
    if category == "access":
        return OperationError("AwsIdentityAccessDenied", "AWS rechazó la consulta de identidad.", 403)
    if category == "network":
        return OperationError("AwsUnavailable", "No se completó la conexión segura con AWS.", 503)
    return OperationError("AwsIdentityUnavailable", "No se pudo verificar la identidad de AWS.", 502)


def _scope(report):
    identity = report.get("identity") or {}
    account, region = identity.get("account_id"), report.get("region")
    arn = _arn(identity.get("arn"))
    if not (isinstance(account, str) and ACCOUNT_ID.fullmatch(account) and arn and arn[3] == account and region):
        return None
    return account, region, arn[0]


def _require_scope(report, expected):
    scope = _scope(report)
    if scope is None or scope != _scope(expected):
        raise OperationError("AwsScopeMismatch", "La cuenta, región o partición AWS difiere de la conexión verificada.", 409)


def _call_with_credentials(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except (ClientError, BotoCoreError) as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", type(exc).__name__)
        error = main.failure(code)
        if error["category"] == "credentials":
            raise _connection_error(error) from None
        raise


class _CredentialCheckedClient:
    def __init__(self, client):
        self._client = client

    def __getattr__(self, name):
        method = getattr(self._client, name)
        return partial(_call_with_credentials, method) if callable(method) else method


class _CredentialCheckedSession:
    """Stop on credential failure while normal AWS errors reach canonical readers."""

    def __init__(self, session):
        self._session = session
        self.region_name = session.region_name

    def client(self, *args, **kwargs):
        return _CredentialCheckedClient(_call_with_credentials(self._session.client, *args, **kwargs))


def _connect(source, region, expected=None):
    if isinstance(source, TemporaryCredentials):
        report, session = main.connect_session(main.Settings(region=region), session_factory=source.create_session)
    elif isinstance(source, str) and source.strip():
        settings = main.Settings(profile=source, region=region, credential_source="profile")
        report, session = main.connect_session(settings)
    elif source is None:
        raise OperationError("AwsCredentialsUnavailable", "Registra un nuevo juego de credenciales temporales.", 401)
    else:
        raise OperationError("AwsProfileRequired", "Indica un perfil AWS local.", 422)
    if report.get("status") != "connected" or session is None:
        raise _connection_error(report.get("error") or {})
    if _scope(report) is None or report["region"] != session.region_name or (region and report["region"] != region):
        raise _connection_error({})
    if expected is not None:
        _require_scope(report, expected)
    account, _, partition = _scope(report)
    if partition != "aws":
        raise OperationError("AwsScopeMismatch", "El diagnóstico requiere una cuenta de AWS comercial.", 409)
    return report, DiagnosticSession(_CredentialCheckedSession(session), account, partition)


@dataclass(frozen=True)
class InferenceSettings:
    profile: str | None
    region: str
    model_id: str | None = None
    allow_same_account_local: bool = False
    effort: str | None = None
    max_tokens: int = RECOMMENDATION_MAX_TOKENS
    temperature: float | None = None
    credential_source: str = "profile"

    @classmethod
    def configured(
        cls,
        profile,
        region,
        *,
        model_id=None,
        allow_same_account_local=False,
        effort=None,
        max_tokens=RECOMMENDATION_MAX_TOKENS,
        temperature=None,
        credential_source="profile",
    ):
        cleaned_profile = (profile or "").strip() if profile is not None else ""
        cleaned_region = (region or "").strip() if region is not None else ""
        cleaned_model = (model_id or "").strip() or None
        if cleaned_region not in aws_regions():
            return None
        if credential_source == "profile":
            if not re.fullmatch(r"[A-Za-z0-9_.@+-]{1,128}", cleaned_profile):
                return None
            resolved_profile = cleaned_profile
        elif credential_source == "default_chain":
            if cleaned_profile and not re.fullmatch(r"[A-Za-z0-9_.@+-]{1,128}", cleaned_profile):
                return None
            resolved_profile = cleaned_profile or None
        else:
            return None
        candidate = cls(
            profile=resolved_profile,
            region=cleaned_region,
            model_id=cleaned_model,
            allow_same_account_local=bool(allow_same_account_local),
            effort=effort,
            max_tokens=max_tokens,
            temperature=temperature,
            credential_source=credential_source,
        )
        if cleaned_model is not None:
            try:
                candidate.to_config(cleaned_model)
            except (OperationError, ValueError):
                return None
        return candidate

    @classmethod
    def from_env(cls, env=None):
        return InferenceConfig.from_env(env=env)

    def to_config(self, model_id=None):
        resolved_model = (model_id or self.model_id or "").strip()
        if not resolved_model:
            raise OperationError("RecommendationsDisabled", "La generación de recomendaciones con Bedrock está desactivada.", 503)
        try:
            return InferenceConfig(
                profile=self.profile,
                region=self.region,
                model_id=resolved_model,
                allow_same_account_local=self.allow_same_account_local,
                max_tokens=self.max_tokens,
                effort=self.effort,
                temperature=self.temperature,
                read_timeout=30,
                credential_source=self.credential_source,
            )
        except ValueError:
            raise OperationError("InferenceIdentityUnavailable", "No se pudo verificar la identidad AWS de inferencia.", 503) from None


def _selection_error():
    return OperationError("InvalidSelection", "Selecciona Knowledge Bases del inventario o vínculos RAG confirmados y habilitados.", 422)


def _selected_bases(snapshot, knowledge_base_ids, link_ids):
    if not knowledge_base_ids and not link_ids:
        raise _selection_error()
    report = Review(snapshot).result()
    requested_links = set(link_ids)
    links = {row["id"]: row for row in report["review"]["links"] if row["eligibility_for_scan"]}
    if requested_links - links.keys():
        raise _selection_error()
    explicit = set(knowledge_base_ids)
    all_bases = list(dict.fromkeys([*knowledge_base_ids, *(links[link_id]["knowledge_base_id"] for link_id in link_ids)]))
    report, selected = select_bases(report, all_bases)
    for row in selected:
        row["confirmed_link_ids"] = [link_id for link_id in row["confirmed_link_ids"] if link_id in requested_links]
        if row["knowledge_base_id"] not in explicit:
            row["selection"] = "confirmed_links"
    return report, selected


def _evaluation_scope(topology, knowledge_base_ids, link_ids):
    if not knowledge_base_ids and not link_ids:
        raise _selection_error()
    if not knowledge_base_ids:
        return scan_scope(topology, link_ids=link_ids)
    review, subjects = scan_scope(topology, base_ids=knowledge_base_ids)
    if any(link is not None for _, link, _ in subjects) or {
        item["knowledge_base_id"] for item, _, _ in subjects
    } != set(knowledge_base_ids):
        raise _selection_error()
    if link_ids:
        _, linked = scan_scope(topology, link_ids=link_ids)
        subjects.extend(linked)
    return review, subjects


class Operations:
    """AWS implementation of the API's synchronous operations."""

    def local_profiles(self):
        # Load only profile names from SDK configuration. Credential providers are used by STS.
        try:
            return sorted(set(get_session().available_profiles), key=lambda name: (name != "default", name))
        except (BotoCoreError, OSError, ValueError):
            raise OperationError("AwsProfilesUnavailable", "No se pudo leer la lista local de perfiles AWS.", 503) from None

    def connect(self, source, region):
        report, _ = _connect(source, region)
        return report

    def recommend_converse(
        self,
        inference,
        evaluated_account,
        model_id,
        system_prompt,
        user_prompt,
        *,
        diagnostic_identity_arn=None,
        output_schema=None,
        provenance=None,
        temporary_credentials=None,
    ):
        if isinstance(inference, InferenceConfig):
            config = (
                inference
                if (not model_id or inference.model_id == model_id)
                else replace(inference, model_id=model_id)
            )
        elif isinstance(inference, InferenceSettings):
            config = inference.to_config(model_id)
        else:
            raise OperationError(
                "RecommendationsDisabled",
                "La generación de recomendaciones con Bedrock está desactivada.",
                503,
            )
        return invoke_converse(
            config,
            evaluated_account,
            system_prompt,
            user_prompt,
            diagnostic_identity_arn=diagnostic_identity_arn,
            output_schema=output_schema,
            provenance=provenance,
            temporary_credentials=temporary_credentials,
        )

    def recommend(
        self,
        inference,
        evaluated_account,
        model_id,
        system_prompt,
        user_prompt,
        *,
        diagnostic_identity_arn=None,
        output_schema=None,
        provenance=None,
        temporary_credentials=None,
    ):
        result = self.recommend_converse(
            inference,
            evaluated_account,
            model_id,
            system_prompt,
            user_prompt,
            diagnostic_identity_arn=diagnostic_identity_arn,
            output_schema=output_schema,
            provenance=provenance,
            temporary_credentials=temporary_credentials,
        )
        return result.text, result.usage

    def discover(self, source, region, expected):
        connection, session = _connect(source, region, expected)
        report = main.inventory_report(connection)
        inventory = main.collect_inventory(session, connection["region"], main.CLIENT_CONFIG)
        report.update(inventory, evidence=connection["evidence"] + inventory["evidence"])
        return main.discovery_report(report, False, session=session)

    def review(self, snapshot, decisions):
        try:
            review = Review(snapshot)
            apply_batch(review, {"scan_id": review.scan_id, "decisions": decisions}, "Operador local")
            return review.result()
        except ReviewError:
            raise OperationError("InvalidReview", "La revisión contiene decisiones incompatibles con este descubrimiento.", 422) from None

    def resolve(self, snapshot, source, region, expected, knowledge_base_ids, link_ids):
        _require_scope(snapshot, expected)
        try:
            report, selected = _selected_bases(snapshot, knowledge_base_ids, link_ids)
        except ReviewError:
            raise _selection_error() from None
        connection, session = _connect(source, region, expected)
        return resolve_topology(report, selected, session, connection, main.CLIENT_CONFIG)

    def evaluate(self, topology, source, region, expected, knowledge_base_ids, link_ids, history_days, opt_in, advance):
        _require_scope(topology, expected)
        if type(history_days) is not int or not 1 <= history_days <= 365:
            raise OperationError("InvalidHistoryDays", "Indica un historial de 1 a 365 días.", 422)
        if type(opt_in) is not bool:
            raise OperationError("InvalidEnrichmentOptIn", "Indica si autorizas las ampliaciones de la evaluación.", 422)
        try:
            scope = _evaluation_scope(topology, knowledge_base_ids, link_ids)
        except ReviewError:
            raise _selection_error() from None
        advance("identity")
        connection, session = _connect(source, region, expected)
        advance("evaluation")
        report = e6.run(topology, scope, e6.select([], []), connection, session, main.CLIENT_CONFIG,
                        opt_in=opt_in, days=history_days)
        validate(report)
        return report

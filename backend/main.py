"""Data Lens: conexión STS, inventario y relaciones desde terminal."""
import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from botocore.session import Session as BotocoreSession
from dotenv import dotenv_values
import yaml


# Allow direct execution of this CLI as well as python -m backend.main.
if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.assessment.engine import evaluation_report, execute, scan_parameters, scan_scope, select_measurements
from backend.discovery.candidates import candidate_report
from backend.diagnostics.diagnostic_aws import DiagnosticSession
from backend.discovery.inventory import collect_inventory
from backend.discovery.relations import RelationshipReader, relationship_report
from backend.discovery.review import Review, ReviewError, apply_batch, interactive, read_json
from backend.discovery.topology import resolve_topology, select_bases, topology_report

ROOT = Path(__file__).resolve().parents[1]


class ConfigError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Settings:
    profile: str | None = None
    region: str | None = None
    credential_source: str = "profile"
    env_file: Path = ROOT / ".env"


def load_settings(*, config_path=None, env_file=None, profile=None, region=None, credential_source=None):
    """Lee solo configuración pública. Las claves se cargan al ejecutar modo env."""
    try:
        path = Path(config_path) if config_path else ROOT / "config.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ConfigError("InvalidConfig", "No se pudo leer la configuración local.") from None
    if not isinstance(data, dict) or set(data) != {"aws"}:
        raise ConfigError("InvalidConfig", "El YAML debe contener únicamente la sección aws.")
    aws = data["aws"]
    if not isinstance(aws, dict) or set(aws) - {"profile", "region", "credential_source"}:
        raise ConfigError("InvalidConfig", "aws solo admite credential_source, profile y region; no admite secretos.")
    if any(v is not None and (not isinstance(v, str) or not v.strip()) for v in aws.values()):
        raise ConfigError("InvalidConfig", "Usa texto no vacío o null en la configuración AWS.")
    source = credential_source or ("profile" if profile else aws.get("credential_source", "profile"))
    if source not in {"profile", "env"}:
        raise ConfigError("InvalidCredentialSource", "credential_source debe ser profile o env.")
    if source == "env" and profile:
        raise ConfigError("ConflictingCredentialSource", "No combines --profile con --credential-source env.")
    selected_profile = (profile or aws.get("profile") or os.getenv("AWS_PROFILE") or os.getenv("AWS_DEFAULT_PROFILE") or "default") if source == "profile" else None
    selected_region = region or aws.get("region") or os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
    if selected_region:
        validate_region(selected_region)
    return Settings(selected_profile, selected_region, source, Path(env_file) if env_file else ROOT / ".env")


def validate_region(region):
    if not isinstance(region, str) or not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d+", region):
        raise ConfigError("InvalidRegion", "La región AWS tiene un formato inválido.")


def create_session(settings):
    if settings.credential_source == "profile":
        # Un perfil explícito evita usar credenciales del entorno por accidente.
        # En este modo no se abre, analiza ni comprueba la existencia del .env.
        profile = settings.profile or "default"
        core = BotocoreSession(profile=profile)
        provider = core.get_component("credential_provider")
        # Explicit role credential_source providers remain available to AssumeRole.
        # A profile with no credentials must not fall through to machine credentials.
        for method in ("env", "container-role", "iam-role", "ec2-credentials-file",
                       "boto-config", "original-ec2-provider"):
            provider.remove(method)
        return boto3.Session(botocore_session=core, profile_name=profile, region_name=settings.region)
    if settings.credential_source != "env":
        raise ConfigError("InvalidCredentialSource", "credential_source debe ser profile o env.")
    try:
        if not settings.env_file.is_file():
            raise ConfigError("EnvFileNotFound", "Crea el .env privado desde .env.example y completa sus tres valores.")
        values = dotenv_values(settings.env_file, interpolate=False, encoding="utf-8")
    except (OSError, UnicodeError):
        raise ConfigError("EnvFileUnreadable", "No se pudo leer el archivo privado de credenciales.") from None
    keys = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
    if not all(isinstance(values.get(key), str) and values[key].strip() for key in keys):
        raise ConfigError("IncompleteTemporaryCredentials", "Completa Access Key ID, Secret Access Key y Session Token en el .env privado.")
    return temporary_session(settings.region, *(values[key] for key in keys))


def temporary_session(region, access_key_id, secret_access_key, session_token):
    # Aísla perfiles/configuración del equipo sin cambiar os.environ ni archivos.
    core = BotocoreSession(session_vars={"profile": (None, None, None, None)})
    core.set_config_variable("profile", None)
    core.set_config_variable("config_file", os.devnull)
    core.set_config_variable("credentials_file", os.devnull)
    core.set_config_variable("region", region)
    core.set_config_variable("sts_regional_endpoints", "regional")
    core.set_credentials(access_key_id, secret_access_key, session_token)
    return boto3.Session(botocore_session=core, region_name=region)


CLIENT_CONFIG = Config(
    connect_timeout=5, read_timeout=20,
    retries={"mode": "standard", "total_max_attempts": 3},
    ignore_configured_endpoint_urls=True,
    use_fips_endpoint=False, use_dualstack_endpoint=False,
)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def failure(code):
    # Mensajes propios: nunca serializar str(exc), archivos o respuestas AWS crudas.
    if code in {"NoCredentialsError", "PartialCredentialsError", "InvalidClientTokenId",
                "ExpiredToken", "ExpiredTokenException", "UnrecognizedClientException", "InvalidToken", "InvalidAccessKeyId",
                "SignatureDoesNotMatch", "TokenRefreshRequired", "UnauthorizedSSOTokenError",
                "SSOTokenLoadError", "CredentialRetrievalError", "LoginRefreshRequired", "TokenRetrievalError"}:
        return {"category": "credentials", "code": code,
                "message": "Revisa el perfil, renueva SSO o exporta credenciales temporales completas."}
    if code == "ProfileNotFound":
        return {"category": "configuration", "code": code, "message": "El perfil AWS indicado no existe."}
    if code in {"AccessDenied", "AccessDeniedException"}:
        return {"category": "access", "code": code, "message": "AWS rechazó la consulta de identidad."}
    if code in {"EndpointConnectionError", "ConnectTimeoutError", "ReadTimeoutError",
                "SSLError", "ProxyConnectionError", "ConnectionClosedError", "HTTPClientError"}:
        return {"category": "network", "code": code, "message": "No se completó la conexión segura con AWS."}
    return {"category": "aws", "code": "AwsConnectionError",
            "message": "No se pudo comprobar la identidad. Revisa la configuración AWS y el SDK."}


def connection_report():
    return {"schema_version": "1.0", "stage": "E0", "mode": "real",
              "scan_id": uuid4().hex, "timestamp_utc": utc_now(), "status": "error",
              "region": None, "identity": None, "evidence": [], "error": None,
              "limitations": ["STS confirma identidad; no valida permisos Bedrock, recursos ni relaciones RAG."]}


def connect(settings):
    report, _ = connect_session(settings)
    return report


def connect_session(settings, *, session_factory=None):
    report = connection_report()
    session = None
    event = None
    try:
        session = (create_session if session_factory is None else session_factory)(settings)
        region = session.region_name
        if not region:
            raise ConfigError("MissingRegion", "Indica --region o configura la región AWS local.")
        validate_region(region)
        known_regions = session.get_available_regions("sts", partition_name="aws")
        if region not in known_regions:
            raise ConfigError("UnsupportedRegion", "Selecciona una región de la partición comercial de AWS.")
        report["region"] = region
        event = {"service": "sts", "operation": "get_caller_identity", "region": region,
                 "parameters": {}, "timestamp_utc": utc_now()}
        client = session.client("sts", region_name=region, config=CLIENT_CONFIG, verify=True)
        result = client.get_caller_identity()
        metadata = result.get("ResponseMetadata", {})
        event.update(ok=True, http_status=metadata.get("HTTPStatusCode"), request_id=metadata.get("RequestId"))
        account, arn = result.get("Account"), result.get("Arn")
        if (not isinstance(account, str) or not re.fullmatch(r"[0-9]{12}", account)
                or not isinstance(arn, str)
                or not re.fullmatch(rf"arn:aws:(?:iam|sts)::{account}:.+", arn)):
            raise ConfigError("UnsupportedIdentity", "La identidad STS no corresponde a una cuenta comercial verificable.")
        report["identity"] = {"account_id": result["Account"], "arn": result["Arn"]}
        report["status"] = "connected"
    except ConfigError as exc:
        report["error"] = {"category": "configuration", "code": exc.code, "message": str(exc)}
    except (BotoCoreError, ClientError) as exc:
        response = getattr(exc, "response", {})
        metadata = response.get("ResponseMetadata", {})
        code = response.get("Error", {}).get("Code", type(exc).__name__)
        report["error"] = failure(code)
        if event is not None:
            event.update(ok=False, code=report["error"]["code"], http_status=metadata.get("HTTPStatusCode"),
                         request_id=metadata.get("RequestId"))
    if event is not None:
        report["evidence"] = [event]
    return report, session


def inventory_report(connection):
    return {
        **connection,
        "stage": "E1",
        "status": "unavailable",
        "agents_classic": {"status": "unavailable", "items": []},
        "harnesses": {"status": "unavailable", "items": []},
        "runtimes": {"status": "unavailable", "items": []},
        "gateways": {"status": "unavailable", "items": []},
        "knowledge_bases": {"status": "unavailable", "items": []},
        "limitations": ["Inventario de la región consultada, sin resolver relaciones agente–KB."],
    }


def discovery_report(report, inventory_only, *, explicit_only=False, session=None):
    if inventory_only:
        return report
    connected_report = report if session is not None else None
    reader = RelationshipReader(session, report, CLIENT_CONFIG) if connected_report else None
    relations = relationship_report(connected_report, reader=reader)
    statuses = [relations["status"]]
    limitations = ["Inventario y relaciones explícitas de la región consultada.",
                   "La evidencia de configuración no acredita uso real ni permisos de ejecución."]
    stage = "E2"
    if not explicit_only:
        candidates = candidate_report(connected_report, reader, relations)
        statuses.append(candidates["status"])
        relations.update({case: candidates[case] for case in ("C03", "C04", "C05")})
        relations["status"] = statuses[0] if len(set(statuses)) == 1 else "partial"
        limitations.append("Las sugerencias de E3 requieren revisión. IAM se observa de forma parcial y declarativa.")
        stage = "E3"
    status = "partial" if report["status"] == "complete" and relations["status"] != "complete" else report["status"]
    return {**report, "stage": stage, "relations": relations, "status": status, "limitations": limitations}


def discover(settings, *, inventory_only=False, explicit_only=False):
    connection, session = connect_session(settings)
    report = inventory_report(connection)
    if connection["status"] == "connected":
        session = DiagnosticSession(session, (connection.get("identity") or {}).get("account_id"))
        inventory = collect_inventory(session, report["region"], CLIENT_CONFIG)
        report.update(inventory, evidence=connection["evidence"] + inventory["evidence"])
        return discovery_report(report, inventory_only, explicit_only=explicit_only, session=session)
    return discovery_report(report, inventory_only, explicit_only=explicit_only)


def command_settings(args, default_region=None):
    return load_settings(config_path=args.config, env_file=args.env_file,
                         profile=args.profile, region=args.region or default_region,
                         credential_source=args.credential_source)


def resolve_dependencies(args):
    return _resolve_plan(read_json(args.report), args.knowledge_base, args.region,
                         lambda region: command_settings(args, region))


def resolve_snapshot(snapshot, settings, knowledge_base=None, *, region=None):
    return _resolve_plan(snapshot, knowledge_base, region, lambda _: settings)


def _resolve_plan(snapshot, knowledge_base, region, settings_for_region):
    snapshot, selected = select_bases(snapshot, knowledge_base)
    if region and region != snapshot["region"]:
        return topology_report(snapshot, selected, "unavailable", error={
            "category": "configuration", "code": "ReviewScopeMismatch",
            "message": "Usa la región del reporte E4 para resolver sus dependencias.",
        })
    if not selected:
        return topology_report(snapshot, selected, "empty")
    try:
        settings = settings_for_region(snapshot["region"])
    except ConfigError as exc:
        return topology_report(snapshot, selected, "unavailable", error={
            "category": "configuration", "code": exc.code, "message": str(exc),
        })
    connection, session = connect_session(settings)
    if connection["status"] != "connected":
        return topology_report(snapshot, selected, "unavailable", connection=connection, error=connection["error"])
    return resolve_topology(snapshot, selected, DiagnosticSession(session, connection["identity"]["account_id"]),
                            connection, CLIENT_CONFIG)


def assess_dependencies(args):
    snapshot = read_json(args.report)
    parameters = read_json(args.parameters) if args.parameters else {}
    selectors = {key: getattr(args, key) or [] for key in ("knowledge_base", "link", "control", "pillar")}
    return _assessment_plan(snapshot, selectors, parameters, args.opt_in, args.region,
                            lambda region: command_settings(args, region))


def evidence_scan(args):
    from backend.assessment.e6 import run, select
    from backend.assessment.e6_html import write

    output = Path(args.output_dir).resolve() if args.output_dir else None
    if output and output.exists():
        raise FileExistsError(f"El directorio de salida ya existe: {output}")
    snapshot = read_json(args.report)
    scope = scan_scope(snapshot, args.knowledge_base, args.link)
    selected = select(args.control or [], args.pillar or [])
    if args.parameters:
        raise ReviewError("Usa --history-days para E6. --parameters corresponde al catálogo anterior.")
    if not 1 <= args.history_days <= 365:
        raise ReviewError("--history-days debe estar entre 1 y 365.")
    connection = session = None
    problem = None
    if args.region and args.region != snapshot["region"]:
        problem = "ASSESSMENT_SCOPE_MISMATCH"
    elif not scope[1]:
        problem = "NO_SELECTED_KNOWLEDGE_BASE"
    else:
        try:
            settings = command_settings(args, snapshot["region"])
        except ConfigError as exc:
            problem = exc.code
        else:
            connection, session = connect_session(settings)
            if connection["status"] != "connected":
                problem = connection["error"]["code"]
            else:
                session = DiagnosticSession(session, connection["identity"]["account_id"])
    report = run(snapshot, scope, selected, connection, session, CLIENT_CONFIG,
                 opt_in=args.opt_in, days=args.history_days, failure=problem)
    destination = output or (Path("scan-output") / report["scan_id"]).resolve()
    payload = write(report, destination)
    print(payload)
    print(f"E6 · {destination / 'scan.json'} · {destination / 'scan-report.html'}", file=sys.stderr)
    return 1 if report["scan_status"] == "failed" else 0


def assess_snapshot(snapshot, settings, *, knowledge_base=None, link=None, control=None, pillar=None,
                    opt_in=False, parameters=None, region=None):
    selectors = {"knowledge_base": knowledge_base or [], "link": link or [],
                 "control": control or [], "pillar": pillar or []}
    return _assessment_plan(snapshot, selectors, {} if parameters is None else parameters, opt_in, region,
                            lambda _: settings)


def _assessment_plan(snapshot, selectors, raw_parameters, opt_in, region, settings_for_region):
    scope = scan_scope(snapshot, selectors["knowledge_base"], selectors["link"])
    parameters = scan_parameters(raw_parameters, opt_in)
    selected = select_measurements(selectors["control"], selectors["pillar"], opt_in)
    if region and region != snapshot["region"]:
        return evaluation_report(snapshot, selected, parameters, "unavailable", selectors=selectors, error={
            "category": "configuration", "code": "AssessmentScopeMismatch",
            "message": "Usa la región del reporte E5 para evaluar sus dependencias.",
        })
    if not scope[1]:
        return evaluation_report(snapshot, selected, parameters, "empty", selectors=selectors)
    try:
        settings = settings_for_region(snapshot["region"])
    except ConfigError as exc:
        return evaluation_report(snapshot, selected, parameters, "unavailable", selectors=selectors,
                                 error={"category": "configuration", "code": exc.code, "message": str(exc)})
    connection, session = connect_session(settings)
    if connection["status"] != "connected":
        return evaluation_report(snapshot, selected, parameters, "unavailable", selectors=selectors,
                                 connection=connection, error=connection["error"])
    return execute(snapshot, scope, selected, parameters,
                   DiagnosticSession(session, connection["identity"]["account_id"]), connection, CLIENT_CONFIG, selectors)


def json_metadata(value):
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError("El reporte contiene un valor que no se puede representar como JSON.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Data Lens · backend incremental")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--profile", help="Perfil local AWS CLI/SSO")
    common.add_argument("--credential-source", choices=("profile", "env"), help="Fuente de credenciales; por defecto config.yaml")
    common.add_argument("--region", help="Región AWS explícita")
    common.add_argument("--config", help="YAML alternativo; por defecto config.yaml junto a main.py")
    common.add_argument("--env-file", help="Archivo .env alternativo; por defecto .env junto a main.py")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("connect", parents=[common], help="Comprobar identidad con STS")
    discovery = sub.add_parser("discover", parents=[common],
                               help="Inventariar recursos y descubrir relaciones agente–KB")
    scope = discovery.add_mutually_exclusive_group()
    scope.add_argument("--inventory-only", action="store_true", help="Ejecutar solo el inventario E1")
    scope.add_argument("--explicit-only", action="store_true", help="Ejecutar hasta las relaciones explícitas E2")
    review = sub.add_parser("review", help="Revisar vínculos de un JSON local sin conexión AWS")
    review.add_argument("report", help="JSON generado por discover o por una revisión anterior")
    review.add_argument("--actor", default="operador", help="Nombre para acreditar las decisiones")
    decisions = review.add_mutually_exclusive_group()
    decisions.add_argument("--interactive", action="store_true", help="Registrar decisiones desde la consola")
    decisions.add_argument("--decisions", help="Aplicar un archivo JSON de decisiones vinculado al scan_id")
    resolve = sub.add_parser("resolve", parents=[common], help="Resolver las fuentes y el almacenamiento de un reporte E4")
    resolve.add_argument("report", help="JSON generado por review (E4)")
    resolve.add_argument("--knowledge-base", action="append", metavar="ID",
                         help="Seleccionar una KB del reporte directamente. Repetible")
    scan = sub.add_parser("scan", parents=[common], help="Evaluar las dependencias seleccionadas de un reporte E5")
    scan.add_argument("report", help="JSON generado por resolve (E5)")
    scan.add_argument("--knowledge-base", action="append", metavar="ID", help="Limitar a una KB del reporte. Repetible")
    scan.add_argument("--link", action="append", metavar="ID", help="Limitar a un vínculo confirmado en E4. Repetible")
    scan.add_argument("--control", action="append", metavar="CÓDIGO", help="Seleccionar un control o medición. Repetible")
    scan.add_argument("--pillar", action="append", metavar="PILAR", help="Seleccionar un pilar. Repetible")
    scan.add_argument("--opt-in", action="store_true", help="Habilitar lecturas complementarias previamente autorizadas")
    scan.add_argument("--parameters", metavar="JSON", help="Criterios del catálogo anterior con --legacy")
    scan.add_argument("--legacy", action="store_true", help="Ejecutar la salida histórica de E6 v6.1")
    scan.add_argument("--history-days", type=int, default=30, help="Ventana de ingestas en días (por defecto 30)")
    scan.add_argument("--output-dir", help="Directorio nuevo para scan.json y scan-report.html")
    args = parser.parse_args(argv)
    if args.command == "review":
        try:
            session = Review(read_json(args.report))
            if args.interactive:
                interactive(session, args.actor)
            elif args.decisions:
                apply_batch(session, read_json(args.decisions), args.actor)
            result = session.result()
        except ReviewError as exc:
            print(f"E4 · {exc}", file=sys.stderr)
            return 2
        except KeyboardInterrupt:
            print("\nRevisión interrumpida.", file=sys.stderr)
            return 130
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "scan" and not args.legacy:
        try:
            return evidence_scan(args)
        except (ReviewError, OSError, ValueError) as exc:
            print(f"E6 · {exc}", file=sys.stderr)
            return 2
    if args.command in {"resolve", "scan"}:
        try:
            result = resolve_dependencies(args) if args.command == "resolve" else assess_dependencies(args)
        except ReviewError as exc:
            print(f"{'E5' if args.command == 'resolve' else 'E6'} · {exc}", file=sys.stderr)
            return 2
    else:
        result = run_discovery_command(args)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=json_metadata))
    if result["status"] in {"connected", "complete", "empty"}:
        return 0
    return 2 if (result["error"] or {}).get("category") == "configuration" else 1


def run_discovery_command(args):
    try:
        settings = command_settings(args)
        if args.command == "discover":
            result = discover(settings, inventory_only=args.inventory_only, explicit_only=args.explicit_only)
        else:
            result = connect(settings)
    except ConfigError as exc:
        result = connection_report()
        result["error"] = {"category": "configuration", "code": exc.code, "message": str(exc)}
        if args.command == "discover":
            result = discovery_report(inventory_report(result), args.inventory_only,
                                      explicit_only=args.explicit_only)
    return result


if __name__ == "__main__":
    raise SystemExit(main())

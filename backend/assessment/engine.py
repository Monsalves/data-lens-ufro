"""E6 orchestration for the frozen v6.1 rules and approved E5 scopes."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlsplit
from uuid import uuid4

from backend.discovery.review import Review, ReviewError
from backend.discovery.relations import KB_ID, _object
from backend.discovery.topology import (MANAGED_CONNECTOR, SOURCE_CHANGED, SOURCE_INCOMPLETE, SOURCE_INVALID,
                      _arn, _identity_partition, _project_kb, _source_projection, select_bases)

from .account_rules import evaluate_account
from .aws_reader import Reader
from .observations import collect_observations
from .origin_rules import evaluate_origin
from .vector_store import collect_vector

CATALOG = json.loads(Path(__file__).with_name("catalog.json").read_text(encoding="utf-8"))
CONTROLS = {row["control_id"]: row for row in CATALOG["controls"]}
MEASUREMENTS = {row["measurement_id"]: row for row in CATALOG["measurements"]
                if row["measurement_id"] != "SEG-01-M02"}
MEASUREMENTS["VIS-02-M02"] = {
    **MEASUREMENTS["VIS-02-M02"], "mode": "base",
    "name": "Cobertura de archivos de metadatos RAG",
    "criterion": "Coincidencias exactas de nombres PDF y .metadata.json en los prefijos observados.",
    "unit": "porcentaje",
}
STATUSES = ("Cumple", "No cumple", "Por revisar", "No medido", "No aplica")
VECTOR_INSPECTION = {"SEG-01-M01", "SEG-03-M02", "SEG-06-M01", "SEG-06-M02"}
S3_ONLY = {
    "VIS-02-M02", "CAL-02-M02", "CAL-04-M01", "CAL-04-M02",
    "SEG-02-M01", "SEG-03-M01", "CUM-01-M02", "CUM-02-M02", "CUM-06-M01",
}
SOURCE_REQUIRED = S3_ONLY | {"VIS-04-M01", "VIS-05-M01", "VIS-05-M02",
                            "CAL-02-M01", "CAL-07-M01", "CAL-07-M02"}

TEXT = {"owner_tag", "classification_tag"}
FLAGS = {"include_stopped", "require_versioning", "require_object_lock", "require_audit",
         "require_alarm"}
LISTS = {"classification_values", "allowed_regions", "trust_accounts", "trusted_principals",
         "audit_event_classes", "document_metadata_keys", "document_metadata_tags"}
INTEGERS = {"observation_window_days": (1, 365), "sample_cap": (1, 100),
            "tolerable_document_errors": (0, None), "retention_min_days": (0, None),
            "retention_max_days": (0, None)}
NUMBERS = {"indexing_target", "job_success_target", "sync_interval_hours"}


def _text(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= 256


def _strings(value):
    return isinstance(value, list) and all(_text(item) for item in value)


def scan_parameters(model, opt_in=False):
    if not isinstance(model, dict):
        raise ReviewError("Los criterios de evaluación deben ser un objeto JSON.")
    result = {"observation_window_days": 30, "sample_cap": 10, "opt_in_enabled": opt_in, "read_content": False}
    for key, value in model.items():
        if key in TEXT:
            valid = _text(value)
        elif key in FLAGS:
            valid = type(value) is bool
        elif key in LISTS:
            valid = _strings(value)
        elif key in INTEGERS:
            low, high = INTEGERS[key]
            valid = type(value) is int and low <= value and (high is None or value <= high)
        elif key in NUMBERS:
            valid = type(value) in {int, float} and (type(value) is int or math.isfinite(value)) and value >= 0
            if valid and key.endswith("_target"):
                valid = value <= 1
            if valid and key == "sync_interval_hours":
                valid = value > 0
        elif key == "crypto_policy":
            valid = isinstance(value, str) and value in {"any", "cmk"}
        elif key == "metadata_profile":
            valid = (isinstance(value, dict) and not value.keys() - {"knowledge_base", "data_source"}
                     and all(_strings(values) and set(values) <= {"name", "description", "status", "type"}
                             for values in value.values()))
        else:
            valid = False
        if not valid:
            raise ReviewError("El archivo de criterios contiene un campo desconocido o un valor inválido.")
        result[key] = value
    if result.get("retention_min_days", 0) > result.get("retention_max_days", math.inf):
        raise ReviewError("La retención mínima no puede superar la retención máxima.")
    return result


def _fold(value):
    return "".join(c for c in unicodedata.normalize("NFD", value.casefold()) if not unicodedata.combining(c))


def select_measurements(controls, pillars, opt_in):
    known = CONTROLS.keys() | MEASUREMENTS.keys()
    ids = {key.upper() for key in controls or []}
    if not ids <= known:
        raise ReviewError("Indica un código válido de control o medición del catálogo v6.1.")
    requested_pillars = {_fold(pillar.strip()) for pillar in pillars or []}
    if requested_pillars - {_fold(control["pillar"]) for control in CONTROLS.values()}:
        raise ReviewError("Indica un pilar válido del catálogo v6.1.")
    selected = {
        mid for mid, row in MEASUREMENTS.items()
        if (not ids or mid in ids or row["control_id"] in ids)
        and (not requested_pillars or _fold(CONTROLS[row["control_id"]]["pillar"]) in requested_pillars)
        and (opt_in or row["mode"] == "base")
    }
    if not selected or (not opt_in and any(MEASUREMENTS[mid]["mode"] == "opt_in" for mid in ids & MEASUREMENTS.keys())):
        raise ReviewError("La selección no contiene mediciones activas. Usa --opt-in para las ampliaciones.")
    return selected


def scan_scope(snapshot, base_ids=None, link_ids=None):
    if not isinstance(snapshot, dict) or snapshot.get("stage") != "E5":
        raise ReviewError("Para evaluar, usa un reporte generado por resolve (E5).")
    topology = snapshot.get("topology")
    if not isinstance(topology, dict) or topology.get("source_scan_id") != snapshot.get("scan_id"):
        raise ReviewError("El reporte E5 no identifica el descubrimiento de origen.")
    e4 = {**snapshot, "stage": "E4"}
    review = Review(e4).result()["review"]
    links = {row["id"]: row for row in review["links"] if row["eligibility_for_scan"]}
    requested_links = set(link_ids or [])
    if not requested_links <= links.keys():
        raise ReviewError("Selecciona vínculos confirmados y habilitados en E4.")
    items = topology.get("items")
    selected = topology.get("selected")
    if not isinstance(items, list) or not isinstance(selected, list) or not all(
        isinstance(row, dict) and _text(row.get("knowledge_base_id")) for row in items + selected
    ):
        raise ReviewError("Las dependencias del reporte E5 no tienen un formato válido.")
    items_by_id = {row["knowledge_base_id"]: row for row in items}
    if len(items_by_id) != len(items):
        raise ReviewError("El reporte E5 contiene Knowledge Bases duplicadas.")
    selection = {row["knowledge_base_id"]: row for row in selected}
    requested_bases = set(base_ids or [])
    if not requested_bases <= items_by_id.keys():
        raise ReviewError("Selecciona KB que estén en la topología E5.")
    if any(links[key]["knowledge_base_id"] not in items_by_id for key in requested_links):
        raise ReviewError("Falta resolver en E5 una KB de los vínculos seleccionados.")
    if requested_links and requested_bases and any(
        links[key]["knowledge_base_id"] not in requested_bases for key in requested_links
    ):
        raise ReviewError("La selección de vínculos y KB no coincide.")
    _, verified_selection = select_bases(e4, list(items_by_id)) if items_by_id else (e4, [])
    canonical = {row["knowledge_base_id"]: row for row in verified_selection}
    scopes = []
    for kb_id, item in items_by_id.items():
        if requested_bases and kb_id not in requested_bases:
            continue
        original = selection.get(kb_id)
        if not original or original.get("selection") not in ("confirmed_links", "explicit_knowledge_base"):
            raise ReviewError("Una KB de la topología carece de selección E5 válida.")
        available = canonical[kb_id]["confirmed_link_ids"]
        # Fail closed if the actual E4 decisions do not authorize a frozen agent route.
        frozen = original.get("confirmed_link_ids")
        if not isinstance(frozen, list) or not all(isinstance(key, str) for key in frozen):
            raise ReviewError("El reporte E5 contiene una selección de vínculos inválida.")
        if not set(frozen) <= set(available):
            raise ReviewError("La selección E5 contiene vínculos sin aprobación vigente en E4.")
        data_sources = item.get("data_sources")
        source_items = data_sources.get("items") if isinstance(data_sources, dict) else None
        if not isinstance(source_items, list) or not all(isinstance(source, dict)
            and isinstance(source.get("id"), str) and KB_ID.fullmatch(source["id"]) for source in source_items
        ):
            raise ReviewError("Una KB contiene fuentes de datos con un formato inválido.")
        chosen = [links[key] for key in dict.fromkeys(frozen) if key in requested_links or (
            not requested_links and original["selection"] == "confirmed_links"
        )]
        if chosen:
            scopes.extend((item, link, canonical[kb_id]) for link in chosen)
        elif not requested_links and original["selection"] == "explicit_knowledge_base":
            scopes.append((item, None, canonical[kb_id]))
    if requested_links - {link["id"] for _, link, _ in scopes if link}:
        raise ReviewError("Falta resolver en E5 una de las rutas de evaluación elegidas.")
    return review, scopes


def evaluation_report(snapshot, selected, parameters, status, *, connection=None, error=None, selectors=None):
    evidence = list(snapshot["evidence"])
    if connection:
        evidence.extend(connection["evidence"])
    return {
        **snapshot, "stage": "E6", "status": status, "evidence": evidence, "error": error,
        "assessment": {
            "id": "SCAN-" + uuid4().hex[:16], "template_version": CATALOG["version"],
            "status": status, "source_scan_id": snapshot["scan_id"],
            "topology_timestamp_utc": snapshot["topology"].get("timestamp_utc"),
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "connection_identity": connection.get("identity") if connection else None,
            "parameters": parameters, "selected_measurements": [mid for mid in MEASUREMENTS if mid in selected],
            "selectors": selectors or {}, "rows": [], "status_counts": {}, "coverage": [], "observations": [],
            "limitations": [
                "La población de fuentes se limita a las registradas en el JSON E5.",
                "Solo se usan metadatos, configuración y estados publicados por AWS.",
                "La cobertura y el cumplimiento se informan por separado.",
                "Las observaciones complementarias describen configuración. GuardDuty y la política de recurso de la KB "
                "agregan consultas únicamente en una evaluación completa.",
            ],
        },
    }


def _description(row):
    value = row.get("description")
    return "presente" if isinstance(value, str) and value.strip() else None


def _kb_data(reader, item, canonical):
    kb_id = item["knowledge_base_id"]
    raw = reader.call("bedrock-agent", "get_knowledge_base", knowledgeBaseId=kb_id)
    if not raw:
        return None, "No se pudo consultar la Knowledge Base."
    current = _project_kb(raw)
    expected = item.get("knowledge_base") or {}
    arn = current["arn"]
    parts = _arn(arn)
    if (not parts or parts != (reader.partition, "bedrock", reader.session.region_name, reader.account_id, f"knowledge-base/{kb_id}")
            or current["id"] != kb_id or (canonical.get("reviewed_arn") and arn != canonical["reviewed_arn"])):
        return None, "La KB devuelta está fuera de la selección revisada."
    if expected and (expected.get("type") != current["type"] or expected.get("arn") != arn):
        return None, "Cambió la KB respecto de E5. Vuelve a ejecutar resolve."
    data = raw["knowledgeBase"]
    config = data.get("knowledgeBaseConfiguration", {})
    mode = current["type"]
    options = {}
    for name in ("vectorKnowledgeBaseConfiguration", "managedKnowledgeBaseConfiguration"):
        if name in config:
            block = config[name]
            options[name] = {key: block[key] for key in ("embeddingModelArn", "embeddingModelType",
                             "embeddingModelConfiguration", "serverSideEncryptionConfiguration") if key in block}
    role = data.get("roleArn")
    detail = {
        "name": current["name"], "description": _description(data), "status": current["status"],
        "knowledgeBaseArn": arn, "roleArn": role, "type": mode,
        "knowledgeBaseConfiguration": {"type": mode, **options},
        "storageConfiguration": data.get("storageConfiguration", {}),
    }
    return {**current, "detail": detail}, None


def _safe_ingestion(raw):
    reducing = {}
    chunking = raw.get("chunkingConfiguration")
    if isinstance(chunking, dict):
        reducing["chunkingConfiguration"] = {
            key: chunking[key] for key in ("chunkingStrategy", "fixedSizeChunkingConfiguration",
                                           "hierarchicalChunkingConfiguration", "semanticChunkingConfiguration")
            if key in chunking
        }
    parsing = raw.get("parsingConfiguration")
    if isinstance(parsing, dict):
        reducing["parsingConfiguration"] = {"parsingStrategy": parsing.get("parsingStrategy")}
        for key in ("bedrockFoundationModelConfiguration", "bedrockDataAutomationConfiguration"):
            if key in parsing:
                reducing["parsingConfiguration"][key] = {name: parsing[key][name] for name in (
                    "modelArn", "parsingModality") if name in parsing[key]}
    custom = raw.get("customTransformationConfiguration")
    if isinstance(custom, dict):
        reducing["customTransformationConfiguration"] = {
            "transformation_count": len(custom.get("transformations", [])),
            "intermediate_storage_configured": bool(custom.get("intermediateStorage")),
        }
    return reducing


def _safe_managed_processing(source):
    configuration = _object((source.get("dataSourceConfiguration") or {}).get(
        "managedKnowledgeBaseConnectorConfiguration"))
    media = _object(configuration.get("mediaExtractionConfiguration"))
    result = {}
    for modality, field in (("image", "visual"), ("audio", "audio"), ("video", "video")):
        status = _object(media.get(f"{modality}ExtractionConfiguration")).get(f"{modality}ExtractionStatus")
        result[f"{field}_content_indexing_enabled"] = (
            True if status == "ENABLED" else False if status == "DISABLED" else None)
    parameters = _object(configuration.get("connectorParameters"))
    filters = _object(parameters.get("filterConfiguration"))
    raw_size_limit = filters.get("maxFileSizeInMegaBytes")
    if "maxFileSizeInMegaBytes" in filters:
        # AWS documents a decimal string. Accept an equivalent JSON number too.
        size_text = str(raw_size_limit)
        size_limit = float(size_text) if (type(raw_size_limit) in {int, float} or
                  re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", size_text)) else 0
        if math.isfinite(size_limit) and size_limit > 0:
            result["max_file_size_mb"] = size_limit
        else:
            result["managed_file_size_limit_unresolved"] = True
    result["inclusion_patterns"] = _strings(filters.get("inclusionPatterns"))
    result["exclusion_patterns"] = _strings(filters.get("exclusionPatterns"))
    result["metadata_files_prefix"] = parameters.get("metadataFilesPrefix")
    recognized = {"inclusionPrefixes", "exclusionPrefixes", "inclusionPatterns", "exclusionPatterns",
                  "maxFileSizeInMegaBytes"}
    result["managed_filters_unresolved"] = bool(
        result["inclusion_patterns"] or result["exclusion_patterns"]
        or any(key not in recognized for key in filters)
        or result.get("managed_file_size_limit_unresolved"))
    acl_uri = (_object(parameters.get("aclConfiguration")).get("globalAccessControlListS3Uri")
               if parameters.get("aclEnabled") is True else None)
    if isinstance(acl_uri, str) and acl_uri.startswith("s3://"):
        try:
            parsed = urlsplit(acl_uri)
        except ValueError:
            parsed = None
        bucket_name = _object(parameters.get("connectionConfiguration")).get("bucketName")
        if parsed and parsed.netloc == bucket_name and parsed.path.lstrip("/"):
            result["global_acl_document_key"] = parsed.path.lstrip("/")
    result["managed_source_config_observed"] = bool(configuration)
    return result


def _source_data(reader, kb_id, observed):
    if observed is None:
        return None, None
    raw = reader.call("bedrock-agent", "get_data_source", knowledgeBaseId=kb_id, dataSourceId=observed["id"])
    if not raw:
        return None, "ASSOCIATION_UNRESOLVED"
    current = _source_projection(raw, reader.partition)
    if current["knowledge_base_id"] and current["knowledge_base_id"] != kb_id:
        return None, "OUT_OF_SCOPE"
    if not current["id"] or not current["knowledge_base_id"]:
        return None, SOURCE_INCOMPLETE
    if current["resolution_status"] == "partial":
        return None, current["reason"]
    if (current["id"] != observed["id"] or current["type"] != observed.get("type")
            or current["s3"] != observed.get("s3")
            or any(current.get(key) != observed[key] for key in ("connector_type", "managed_scope") if key in observed)):
        return None, SOURCE_CHANGED
    source = raw["dataSource"]
    s3 = current["s3"] or {}
    bucket_arn = s3.get("bucket_arn")
    if bucket_arn and s3.get("bucket_owner_account_id") in {None, reader.account_id}:
        reader.bucket_owners[bucket_arn.split(":::")[-1]] = reader.account_id
    mode = current["connector_type"] or current["type"]
    managed_processing = _safe_managed_processing(source)
    return {
        "id": current["id"], "name": current["name"], "type": mode, "bucket_arn": bucket_arn,
        "prefixes": s3.get("inclusion_prefixes", []),
        "exclusions": s3.get("exclusion_prefixes", []),
        "metadata_files_prefix": managed_processing.get("metadata_files_prefix"),
        "bucket_owner_account_id": s3.get("bucket_owner_account_id"),
        "inventory_filter_unverified": (bool(managed_processing.get("managed_filters_unresolved"))
            if current.get("connector_type") == "S3" and current.get("type") == MANAGED_CONNECTOR
            else bool(s3.get("additional_filters"))),
        "server_side_encryption_kms_key_arn": (source.get("serverSideEncryptionConfiguration") or {}).get("kmsKeyArn"),
        "data_deletion_policy": source.get("dataDeletionPolicy"),
        "detail": {
            "name": current["name"], "status": current["status"], "type": mode, "description": _description(source),
            "dataSourceConfiguration": {"type": mode,
                                         "managedProcessing": managed_processing},
            "vectorIngestionConfiguration": _safe_ingestion(source.get("vectorIngestionConfiguration") or {}),
        },
    }, None


def _vector(reader, kb, observed, selected, parameters):
    storage = kb["storage"]
    kind = storage["type"]
    if kb["type"] == "MANAGED" and not kind:
        if observed.get("type") != "MANAGED":
            return {}, "El almacén declarado no coincide con el alcance de E5."
        config = kb["detail"]["knowledgeBaseConfiguration"].get("managedKnowledgeBaseConfiguration", {})
        kms = (config.get("serverSideEncryptionConfiguration") or {}).get("kmsKeyArn")
        return {"type": "MANAGED", "arn": kb["arn"], "confirmed": True, "region": reader.session.region_name,
                "encryption": {"sseType": "SSE-KMS", "kmsKeyArn": kms} if kms else {"sseType": "AWS_OWNED"}}, None
    if kind not in {"S3_VECTORS", "OPENSEARCH_SERVERLESS"}:
        return {}, "La tecnología de almacenamiento queda fuera del alcance de la plantilla."
    if kind == "S3_VECTORS":
        arn = storage["index_arn"]
        if not arn and storage["bucket_arn"] and storage["index_name"]:
            arn = f"{storage['bucket_arn']}/index/{storage['index_name']}"
        if arn and (
            (storage["bucket_arn"] and storage["bucket_arn"] != arn.partition("/index/")[0])
            or (storage["index_name"] and storage["index_name"] != arn.partition("/index/")[2])
        ):
            return {}, "El índice o el bucket vectorial declara referencias incompatibles."
        expected_arn, service = observed.get("index_arn"), "s3vectors"
    else:
        arn = storage["collection_arn"]
        expected_arn, service = observed.get("collection_arn"), "aoss"
        if storage["index_name"] != observed.get("index_name") or storage["field_mapping"] != observed.get("field_mapping"):
            return {}, "Cambió el índice o los campos vectoriales respecto de E5."
    parts = _arn(arn)
    if (not parts or arn != expected_arn or kind != observed.get("type")
            or parts[:4] != (reader.partition, service, reader.session.region_name, reader.account_id)
            or observed.get("reason") in {"storage_configuration_conflict", "storage_configuration_unresolved"}):
        return {}, "El almacén declarado no coincide con el alcance de E5."
    if selected & VECTOR_INSPECTION:
        return collect_vector(reader, kb, {**parameters, "_selected": selected}), None
    return {"type": kind, "arn": arn, "region": parts[2], "confirmed": observed.get("status") == "resolved"}, None


def _agent(scope, link):
    if not link:
        return {"kind": "knowledge_base"}, {}
    family = scope["family"].lower()
    verified = link["discovery_status"] == "VERIFIED_CONFIG"
    agent = {"kind": family, "id": scope["agent_id"], "arn": scope.get("agent_arn"),
             "association_status": "aws_configuration" if verified else "operator_confirmed"}
    alias = {"version": scope.get("version"), "id": scope.get("alias_id") or scope.get("endpoint")}
    agent["suggested_role_arns"] = list(dict.fromkeys(
        arn for row in link["findings"] for arn in row.get("suggested_role_arns", [])
    ))
    for row in link["findings"]:
        if not alias.get("gateway_arn") and row.get("gateway_arn"):
            alias["gateway_arn"] = row["gateway_arn"]
        if not alias.get("gateway_role_arn") and row.get("gateway_role_arn"):
            alias["gateway_role_arn"] = row["gateway_role_arn"]
        if verified and not agent.get("role_arn") and not row.get("lambda_arn") and row.get("role_arn"):
            agent["role_arn"] = row["role_arn"]
    return agent, alias


def _missing(mid, arn, reason, status="No medido"):
    return {"measurement_id": mid, "resource_arn": arn, "resource_type": "scope", "status": status,
            "reason": reason, "raw_evidence": {}, "limitations": [reason], "error": None, "evidence_refs": []}


def _scan_one(reader, item, canonical, link, scope, observed_source, parameters, selected, full_scope=False):
    begin = reader.mark()
    kb, problem = _kb_data(reader, item, canonical)
    source_id = observed_source.get("id") if observed_source else None
    arn = (kb or {}).get("arn") or canonical.get("reviewed_arn")
    agent, alias = _agent(scope, link)
    if not kb or kb["type"] not in {"MANAGED", "VECTOR"}:
        state = "No aplica" if kb and kb["type"] else "No medido"
        reason = problem or "Tipo de Knowledge Base fuera de la cobertura de la plantilla v6.1."
        return [_missing(mid, arn, reason, state) for mid in selected], reader.refs(begin), source_id, []

    storage_kind = kb["storage"]["type"]
    if kb["type"] == "VECTOR" and storage_kind and storage_kind not in {"S3_VECTORS", "OPENSEARCH_SERVERLESS"}:
        reason = "Tecnología vectorial fuera de la cobertura de la plantilla v6.1."
        return [_missing(mid, arn, reason, "No aplica") for mid in selected], reader.refs(begin), source_id, []

    source, source_issue = _source_data(reader, kb["id"], observed_source)
    source_problem = {
        "ASSOCIATION_UNRESOLVED": "No se pudo verificar la fuente seleccionada.",
        "OUT_OF_SCOPE": "La fuente pertenece a una Knowledge Base fuera del alcance.",
        SOURCE_CHANGED: "Cambió la fuente o sus filtros respecto de E5. Vuelve a ejecutar resolve.",
        SOURCE_INCOMPLETE: "Falta configuración para identificar la fuente.",
        SOURCE_INVALID: "La configuración de la fuente no se pudo interpretar.",
    }.get(source_issue)
    if source and source.get("bucket_owner_account_id") not in {None, reader.account_id}:
        source, source_problem = None, "La fuente S3 pertenece a una cuenta fuera del alcance."
    if link and kb["type"] != "MANAGED" and source and source["type"] != "S3":
        reason = "La plantilla v6.1 requiere una fuente S3 para esta ruta de agente con KB VECTOR."
        return [_missing(mid, arn, reason, "No aplica") for mid in selected], reader.refs(begin), source_id, []
    if source is None and not source_problem:
        source_problem = "La topología E5 no identificó una fuente disponible."
    freshness = reader.refs(begin)
    excluded = {}
    if source_problem:
        excluded.update({mid: (source_problem, "No medido") for mid in SOURCE_REQUIRED})
    elif source["type"] != "S3":
        excluded.update({mid: ("Esta medición requiere una fuente S3 de origen.", "No aplica") for mid in S3_ONLY})
    if link and link["discovery_status"] != "VERIFIED_CONFIG":
        excluded["VIS-03-M01"] = ("El operador confirmó la relación. Falta una ruta completa verificada por configuración AWS.", "Por revisar")

    active = selected - excluded.keys()
    vector, vector_problem = _vector(reader, kb, item.get("vector_store") or {}, active, parameters)
    if vector.get("type") == "MANAGED":
        excluded["SEG-03-M02"] = ("El perfil de red de almacenes autogestionados no aplica a Managed KB.", "No aplica")
    if vector_problem:
        excluded["SEG-03-M02"] = (vector_problem, "No medido")
    active = selected - excluded.keys()
    rows = evaluate_origin(reader, agent, alias, kb, source, vector, parameters, selected=active)
    rows.extend(evaluate_account(reader, agent, alias, kb, source, vector, parameters, selected=active))
    for mid in selected & excluded.keys():
        reason, state = excluded[mid]
        rows.append(_missing(mid, arn, reason, state))
    present = {row["measurement_id"] for row in rows}
    for mid in selected - present:
        rows.append(_missing(mid, arn, "No se identificó el recurso necesario para esta medición."))
    observations = collect_observations(reader, kb, None if source_problem else source, vector,
                                        full_scope=full_scope)
    return rows, freshness, source_id, observations


def execute(snapshot, scope, selected, parameters, session, connection, config, selectors):
    review, subjects = scope
    result = evaluation_report(snapshot, selected, parameters, "complete", connection=connection, selectors=selectors)
    actual, expected = connection["identity"], snapshot["identity"]
    actual_partition, expected_partition = _identity_partition(actual), _identity_partition(expected)
    if (actual_partition != "aws" or actual.get("account_id") != expected["account_id"] or connection["region"] != snapshot["region"]
            or (expected_partition and expected_partition != actual_partition)):
        result["status"] = result["assessment"]["status"] = "unavailable"
        result["error"] = {"category": "configuration", "code": "AssessmentScopeMismatch",
                           "message": "La sesión AWS no corresponde a la cuenta y región del reporte E5."}
        return result
    reader = Reader(session, config)
    reader.account_id = actual["account_id"]
    reader.partition = _identity_partition(actual)
    reader.opt_in = parameters["opt_in_enabled"]
    agents = {item["id"]: item for item in review["agents"]}
    rows, observations = [], {}
    # Observations with their own AWS calls run only when every measurement is selected.
    full_scope = selected == select_measurements(None, None, parameters["opt_in_enabled"])
    for item, link, canonical in subjects:
        scope = agents[link["agent_scope_id"]] if link else None
        sources = (item.get("data_sources") or {}).get("items") or [None]
        for source in sources:
            rows_in_scope, refs, source_id, found = _scan_one(reader, item, canonical, link, scope, source,
                                                               parameters, selected, full_scope)
            for entry in found:
                # The same KB and source can appear in several agent routes; keep one copy.
                key = (item["knowledge_base_id"], source_id, entry["observation_id"], entry["resource_arn"])
                if key not in observations:
                    observations[key] = {"knowledge_base_id": item["knowledge_base_id"],
                                         "data_source_id": source_id, **entry}
            snapshots = [*item.get("evidence_indices", []), *((source or {}).get("evidence_indices", [])),
                         *((item.get("vector_store") or {}).get("evidence_indices", []))]
            if link:
                snapshots.extend(link["evidence_indices"])
            for row in rows_in_scope:
                mid = row["measurement_id"]
                metric = MEASUREMENTS[mid]
                control = CONTROLS[metric["control_id"]]
                row.update(control_id=control["control_id"], pillar=control["pillar"], measurement_name=metric["name"],
                           criterion=metric["criterion"], measurement_unit=metric["unit"], mode=metric["mode"],
                           link_id=link["id"] if link else None, agent_scope_id=scope["id"] if scope else None,
                           knowledge_base_id=item["knowledge_base_id"], data_source_id=source_id,
                           source_prefixes=((source or {}).get("s3") or {}).get("inclusion_prefixes", []),
                           evidence_refs=list(dict.fromkeys(refs + row["evidence_refs"])),
                           snapshot_evidence_indices=[idx for idx in dict.fromkeys(snapshots)
                                                      if type(idx) is int and 0 <= idx < len(snapshot["evidence"])])
                if row["status"] not in STATUSES:
                    raise RuntimeError("La plantilla devolvió un estado de medición desconocido.")
                if row["resource_arn"] and not row["resource_arn"].startswith("arn:"):
                    row["resource_id"], row["resource_arn"] = row["resource_arn"], None
                rows.append(row)
    indices = {event["id"]: index for index, event in enumerate(reader.evidence, start=len(result["evidence"]))}
    result["evidence"].extend(reader.evidence)
    order = {mid: position for position, mid in enumerate(MEASUREMENTS)}
    rows.sort(key=lambda row: (row["knowledge_base_id"], row["link_id"] or "", row["data_source_id"] or "",
                               order[row["measurement_id"]], row["resource_arn"] or ""))
    for row in rows:
        indices_for_row = [indices[ref] for ref in row["evidence_refs"]]
        row["evidence_indices"] = list(dict.fromkeys(row["snapshot_evidence_indices"] + indices_for_row))
    observations = sorted(observations.values(), key=lambda row: (row["knowledge_base_id"], row["data_source_id"] or "",
                                                                  row["observation_id"], row["resource_arn"] or ""))
    for entry in observations:
        entry["evidence_indices"] = list(dict.fromkeys(indices[ref] for ref in entry["evidence_refs"]))
    if any(row["status"] == "No medido" for row in rows):
        result["status"] = result["assessment"]["status"] = "partial"
    counts = Counter(row["status"] for row in rows)
    result["assessment"].update(rows=rows, status_counts={state: counts[state] for state in STATUSES},
                                coverage=_coverage(rows), observations=observations)
    return result


def _coverage(rows):
    groups = defaultdict(lambda: defaultdict(set))
    prefix_metrics = {"RES-01-M01", "VIS-02-M02", "CUM-01-M01", "CUM-02-M02", "CUM-06-M01"}
    relation_metrics = {"VIS-02-M01", "VIS-04-M01", "VIS-05-M01", "VIS-05-M02",
                        "CAL-02-M01", "CAL-02-M02", "CAL-04-M01", "CAL-04-M02", "CAL-07-M01", "CAL-07-M02"}
    for row in rows:
        group = (row["knowledge_base_id"], row["link_id"], row["measurement_id"], row["resource_type"])
        units = groups[group]
        if row["status"] == "No aplica":
            continue
        resource = (row["resource_arn"] or row.get("resource_id") or row["data_source_id"] or row["knowledge_base_id"],)
        if row["measurement_id"] in relation_metrics or row["measurement_id"] == "VIS-03-M01":
            resource += (row["data_source_id"],)
        elif row["measurement_id"] in prefix_metrics:
            resource += (tuple(sorted(row["source_prefixes"])),)
        units[resource].add(row["status"])
    result = []
    for (base, link, mid, resource_type), units in groups.items():
        conclusive = sum(states in ({"Cumple"}, {"No cumple"}) for states in units.values())
        compliant = sum(states == {"Cumple"} for states in units.values())
        result.append({
            "knowledge_base_id": base, "link_id": link, "measurement_id": mid, "resource_type": resource_type,
            "eligible": len(units), "conclusive": conclusive, "compliant": compliant,
            "coverage_percent": round(100 * conclusive / len(units), 2) if units else None,
            "compliance_percent": round(100 * compliant / conclusive, 2) if conclusive else None,
        })
    return result

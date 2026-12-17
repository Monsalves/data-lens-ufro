"""E5 read-only resolution of KB sources and declared vector storage."""

from collections import defaultdict
from datetime import datetime, timezone
import re

from backend.discovery.relations import CLASSIC, KB_ID, RelationshipReader, _object
from backend.discovery.review import Review, ReviewError
from backend.assessment.aws_projection import project_data_source

S3_NAME = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
ARN = re.compile(r"arn:([a-z0-9-]+):([a-z0-9-]+):([a-z0-9-]*):([0-9]*):(.+)")
AOSS_ID = re.compile(r"[a-z0-9]{3,40}")
ACCOUNT_ID = re.compile(r"[0-9]{12}")
MANAGED_CONNECTOR = "MANAGED_KNOWLEDGE_BASE_CONNECTOR"
SOURCE_INVALID = "SOURCE_CONFIGURATION_UNINTERPRETABLE"
SOURCE_INCOMPLETE = "REQUIRED_CONFIGURATION_FIELD_MISSING"
SOURCE_CHANGED = "SOURCE_CHANGED_SINCE_E5"


def select_bases(snapshot, base_ids):
    if not isinstance(snapshot, dict) or snapshot.get("stage") != "E4":
        raise ReviewError("Para resolver dependencias, usa un reporte generado por review (E4).")
    report = Review(snapshot).result()
    catalog = {row["id"]: row for row in report["review"]["knowledge_bases"]}
    confirmed = defaultdict(list)
    for link in report["review"]["links"]:
        if link["eligibility_for_scan"]:
            confirmed[link["knowledge_base_id"]].append(link["id"])
    provenance = defaultdict(list)
    for link in report["review"]["links"]:
        if link["eligibility_for_scan"]:
            provenance[link["knowledge_base_id"]].append({
                "link_id": link["id"], "discovery_status": link["discovery_status"],
                "paths": [finding["segments"] for finding in link["findings"] if "segments" in finding],
                "suggested_role_arns": sorted({arn for finding in link["findings"]
                                               for arn in finding.get("suggested_role_arns", [])}),
            })
    ids = list(dict.fromkeys(base_ids)) if base_ids else list(confirmed)
    for kb_id in ids:
        if not isinstance(kb_id, str) or not KB_ID.fullmatch(kb_id) or kb_id not in catalog:
            raise ReviewError("Selecciona una Knowledge Base con un ID válido del reporte E4.")
    return report, [
        {"knowledge_base_id": kb_id, "name": catalog[kb_id].get("name"),
         "reviewed_arn": catalog[kb_id].get("arn"), "confirmed_link_ids": confirmed[kb_id],
         "link_provenance": provenance[kb_id],
         "suggested_role_arns": sorted({arn for row in provenance[kb_id] for arn in row["suggested_role_arns"]}),
         "selection": "explicit_knowledge_base" if base_ids else "confirmed_links"}
        for kb_id in ids
    ]


def _arn(value):
    match = ARN.fullmatch(value) if isinstance(value, str) else None
    return match.groups() if match else None


def _identity_partition(identity):
    parsed = _arn(identity.get("arn"))
    return parsed[0] if parsed else None


def _scope_matches(reader, parts, service, partition):
    return bool(parts and parts[:4] == (partition, service, reader.region, reader.account))


def topology_report(snapshot, selected, status, *, connection=None, error=None, items=None):
    evidence = list(snapshot["evidence"])
    if connection:
        evidence.extend(connection["evidence"])
    return {**snapshot, "stage": "E5", "status": status, "evidence": evidence, "error": error, "topology": {
        "status": status, "source_scan_id": snapshot["scan_id"],
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "connection_identity": connection.get("identity") if connection else None,
        "selected": selected, "items": items if items is not None else [],
        "limitations": [
            "La topología describe configuración y metadatos de AWS.",
            "Una fuente S3 indica el bucket configurado. Su contenido y acceso no se comprobaron.",
            "La resolución no ejecuta ingestas, consultas vectoriales ni evaluaciones.",
        ],
    }}


def resolve_topology(snapshot, selected, session, connection, client_config):
    actual = connection["identity"]
    expected = snapshot["identity"]
    actual_partition = _identity_partition(actual)
    expected_partition = _identity_partition(expected)
    if (actual_partition != "aws" or actual["account_id"] != expected["account_id"] or connection["region"] != snapshot["region"]
            or (expected_partition and expected_partition != actual_partition)):
        return topology_report(snapshot, selected, "unavailable", connection=connection, error={
            "category": "configuration", "code": "ReviewScopeMismatch",
            "message": "La cuenta o región de la conexión difiere del reporte E4.",
        })
    result = topology_report(snapshot, selected, "unavailable", connection=connection)
    reader = RelationshipReader(session, result, client_config)
    items = [_resolve_base(reader, selection, actual_partition) for selection in selected]
    statuses = {item["resolution_status"] for item in items}
    if statuses <= {"complete", "not_supported"}:
        status = "complete"
    elif statuses == {"unavailable"}:
        status = "unavailable"
    else:
        status = "partial"
    result["status"] = result["topology"]["status"] = status
    result["topology"]["items"] = items
    return result


def _project_kb(response):
    kb = response.get("knowledgeBase", {})
    settings = kb.get("knowledgeBaseConfiguration", {})
    mode = settings.get("type")
    storage = kb.get("storageConfiguration", {})
    kind = storage.get("type")
    vector = storage.get("s3VectorsConfiguration", {})
    aoss = storage.get("opensearchServerlessConfiguration", {})
    model = settings.get("vectorKnowledgeBaseConfiguration", {}) if mode == "VECTOR" else settings.get(
        "managedKnowledgeBaseConfiguration", {})
    mapping = aoss.get("fieldMapping", {})
    return {
        "id": kb.get("knowledgeBaseId"), "name": kb.get("name"), "arn": kb.get("knowledgeBaseArn"),
        "status": kb.get("status"), "type": mode, "role_arn": kb.get("roleArn"),
        "embedding": {"model_arn": model.get("embeddingModelArn"), "model_type": model.get("embeddingModelType")},
        "storage": {
            "type": kind, "bucket_arn": vector.get("vectorBucketArn"), "index_arn": vector.get("indexArn"),
            "index_name": vector.get("indexName") if kind == "S3_VECTORS" else aoss.get("vectorIndexName"),
            "collection_arn": aoss.get("collectionArn"),
            "field_mapping": {key: mapping[key] for key in ("vectorField", "textField", "metadataField") if key in mapping},
        },
    }


def _resolve_base(reader, selection, partition):
    kb_id = selection["knowledge_base_id"]
    node = {**selection, "resolution_status": "unavailable", "evidence_indices": [],
            "knowledge_base": None, "data_sources": {"status": "unavailable", "items": [], "evidence_indices": []},
            "vector_store": {"status": "unavailable", "type": None, "evidence_indices": []}}
    kb, refs = reader.get(CLASSIC, "get_knowledge_base", _project_kb, knowledgeBaseId=kb_id)
    node["evidence_indices"] = refs
    if (not kb or kb["id"] != kb_id
            or not _scope_matches(reader, _arn(kb["arn"]), "bedrock", partition)
            or reader.scoped_id(kb["arn"], "bedrock", "knowledge-base") != kb_id
            or (selection["reviewed_arn"] and selection["reviewed_arn"] != kb["arn"])):
        node["reason"] = "knowledge_base_unresolved"
        return node

    role = kb.get("role_arn")
    if not isinstance(role, str) or not re.fullmatch(
            rf"arn:aws:iam::{reader.account}:role/(?:[A-Za-z0-9_+=,.@-]+/)*[A-Za-z0-9_+=,.@-]+", role):
        kb = {**kb, "role_arn": None}
    storage = kb["storage"]
    node["knowledge_base"] = {key: value for key, value in kb.items() if key != "storage"}
    if kb["type"] not in {"VECTOR", "MANAGED"}:
        if kb["type"]:
            node["resolution_status"] = "not_supported"
            node["reason"] = "knowledge_base_type_not_supported"
            node["data_sources"]["status"] = "not_supported"
            node["vector_store"].update(type=storage["type"], status="not_applicable" if not storage["type"] else "detected")
        else:
            node["resolution_status"] = "partial"
            node["reason"] = "knowledge_base_type_unresolved"
        return node

    node["data_sources"] = _sources(reader, kb_id, partition)
    node["vector_store"] = _storage(reader, kb["type"], storage, partition, refs)
    source_ok = node["data_sources"]["status"] == "complete"
    storage_ok = node["vector_store"]["status"] in {"resolved", "managed", "detected"}
    node["resolution_status"] = "complete" if source_ok and storage_ok else "partial"
    return node


def _source_summaries(rows):
    return [{k: row.get(k) for k in ("knowledgeBaseId", "dataSourceId", "name", "status")} for row in rows]


def _strings(value):
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _source_projection(response, partition):
    """Resolve topology from the shared, already minimized GetDataSource payload."""
    source = response.get("dataSource", {})
    config = source.get("dataSourceConfiguration", {})
    mode = config.get("type")
    result = {
        "id": source.get("dataSourceId"), "knowledge_base_id": source.get("knowledgeBaseId"),
        "name": source.get("name"), "status": source.get("status"), "type": mode,
        "connector_type": None, "s3": None, "resolution_status": "detected" if mode else "partial",
    }
    if mode == MANAGED_CONNECTOR:
        managed = config.get("managedKnowledgeBaseConnectorConfiguration", {})
        connector = managed.get("connectorParameters", {}) if isinstance(managed, dict) else None
        if connector is None:
            return {**result, "resolution_status": "partial", "reason": SOURCE_INVALID}
        connector_name = connector.get("type")
        if isinstance(connector_name, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", connector_name):
            result["connector_type"] = connector_name
        else:
            return {**result, "resolution_status": "partial", "reason": SOURCE_INCOMPLETE}
        if result["connector_type"] == "S3":
            connection = connector.get("connectionConfiguration", {})
            filters = connector.get("filterConfiguration", {})
            if connection is None or filters is None:
                return {**result, "resolution_status": "partial", "reason": SOURCE_INVALID}
            result["resolution_status"] = "configured"
            name = connection.get("bucketName")
            result["s3"] = {
                "bucket_arn": f"arn:{partition}:s3:::{name}" if isinstance(name, str) and S3_NAME.fullmatch(name) else None,
                "bucket_owner_account_id": connection.get("bucketOwnerAccountId"),
                "inclusion_prefixes": _strings(filters.get("inclusionPrefixes")),
                "exclusion_prefixes": _strings(filters.get("exclusionPrefixes")),
                "additional_filters": bool(
                    any(value for key, value in filters.items() if key not in {"inclusionPrefixes", "exclusionPrefixes"})
                ),
            }
            result["managed_scope"] = {
                "metadata_files_prefix": connector.get("metadataFilesPrefix"),
                "acl_enabled": connector.get("aclEnabled"),
                "global_acl_configured": bool(connector.get("aclConfiguration", {}).get("globalAccessControlListS3Uri")),
                "filter_configuration": {key: filters[key] for key in (
                    "maxFileSizeInMegaBytes", "inclusionPatterns", "exclusionPatterns", "additional_filter_present")
                    if key in filters},
                "media_extraction": managed.get("mediaExtractionConfiguration", {}),
            }
        else:
            result["reason"] = "UNSUPPORTED_CAPABILITY"
    elif mode == "S3":
        result["resolution_status"] = "configured"
        s3 = config.get("s3Configuration", {})
        parts = _arn(s3.get("bucketArn"))
        expected = (partition, "s3", "", "")
        result["s3"] = {
            "bucket_arn": s3["bucketArn"] if parts and parts[:4] == expected and S3_NAME.fullmatch(parts[4]) else None,
            "bucket_owner_account_id": s3.get("bucketOwnerAccountId"),
            "inclusion_prefixes": _strings(s3.get("inclusionPrefixes")), "exclusion_prefixes": [], "additional_filters": False,
        }
    if not mode or (result["s3"] is not None and not result["s3"]["bucket_arn"]):
        result.update(resolution_status="partial", reason=SOURCE_INCOMPLETE)
    if result["s3"] and not ACCOUNT_ID.fullmatch(str(result["s3"]["bucket_owner_account_id"] or "")):
        result["s3"]["bucket_owner_account_id"] = None
    return result


def _sources(reader, kb_id, partition):
    summaries, status, refs = reader.pages(CLASSIC, "list_data_sources", "dataSourceSummaries",
                                           _source_summaries, knowledgeBaseId=kb_id)
    items = []
    seen = set()
    for summary in summaries:
        source_id = summary["dataSourceId"]
        if summary["knowledgeBaseId"] != kb_id or not isinstance(source_id, str) or not KB_ID.fullmatch(source_id):
            status = "partial"
            continue
        if source_id in seen:
            continue
        seen.add(source_id)
        source, evidence = reader.get(CLASSIC, "get_data_source",
                                      lambda row: _source_projection(project_data_source(row), partition),
                                      knowledgeBaseId=kb_id, dataSourceId=source_id)
        if not source or source["id"] != source_id or source["knowledge_base_id"] != kb_id:
            event = reader.evidence[evidence[-1]] if evidence else {}
            if source:
                issue = "OUT_OF_SCOPE" if source["id"] and source["knowledge_base_id"] else SOURCE_INCOMPLETE
            elif event.get("code") == "DiagnosticResourceOutOfScope":
                issue = "OUT_OF_SCOPE"
            elif event.get("category") == "access":
                issue = "ACCESS_DENIED"
            elif "notfound" in (event.get("code") or "").lower():
                issue = "RESOURCE_NOT_FOUND"
            else:
                issue = "API_ERROR"
            source = {"id": source_id, "name": summary["name"], "status": summary["status"],
                      "type": None, "resolution_status": "unavailable", "s3": None, "reason": issue}
        if source.get("s3") and source["s3"]["bucket_owner_account_id"] not in {None, reader.account}:
            source["reason"] = "OUT_OF_SCOPE"
        if source["resolution_status"] not in {"configured", "detected"}:
            status = "partial"
        items.append({**source, "evidence_indices": evidence})
    return {"status": status, "items": items, "evidence_indices": refs}


def _storage(reader, kb_type, storage, partition, refs):
    kind = storage["type"]
    node = {"type": kind, "status": "partial", "configuration_evidence_indices": refs, "evidence_indices": []}
    if not kind:
        if kb_type == "MANAGED":
            return {**node, "type": "MANAGED", "status": "managed", "reason": "managed_storage_not_exposed"}
        return {**node, "reason": "storage_configuration_unresolved"}
    if kind == "S3_VECTORS":
        return _s3_vectors(reader, node, storage, partition)
    if kind == "OPENSEARCH_SERVERLESS":
        return _aoss(reader, node, storage, partition)
    return {**node, "status": "detected", "reason": "storage_type_not_inspected"}


def _s3_vectors(reader, node, storage, partition):
    arn, bucket_arn, name = (storage[key] for key in ("index_arn", "bucket_arn", "index_name"))
    node = {**node, "index_arn": arn, "bucket_arn": bucket_arn, "index_name": name}
    if arn:
        parts = _arn(arn)
        if not _scope_matches(reader, parts, "s3vectors", partition):
            return {**node, "reason": "storage_reference_outside_scope"}
        bucket, sep, index = parts[4].removeprefix("bucket/").partition("/index/")
        if not parts[4].startswith("bucket/") or not sep or not S3_NAME.fullmatch(bucket) or not S3_NAME.fullmatch(index):
            return {**node, "reason": "storage_configuration_unresolved"}
        expected_bucket = "arn:" + ":".join((*parts[:4], f"bucket/{bucket}"))
        if (bucket_arn and expected_bucket != bucket_arn) or (name and name != index):
            return {**node, "reason": "storage_configuration_conflict"}
        bucket_arn, name = expected_bucket, index
    else:
        parts = _arn(bucket_arn)
        if parts and not _scope_matches(reader, parts, "s3vectors", partition):
            return {**node, "reason": "storage_reference_outside_scope"}
        if (not parts or not parts[4].startswith("bucket/") or not S3_NAME.fullmatch(parts[4].removeprefix("bucket/"))
                or not isinstance(name, str) or not S3_NAME.fullmatch(name)):
            return {**node, "reason": "storage_configuration_unresolved"}
        arn = f"{bucket_arn}/index/{name}"

    detail, evidence = reader.get("s3vectors", "get_index", _s3_index, indexArn=arn)
    node.update(index_arn=arn, bucket_arn=bucket_arn, index_name=name, evidence_indices=evidence)
    if not detail or detail["arn"] != arn:
        return {**node, "reason": "vector_index_unresolved"}
    return {**node, "status": "resolved", "index": detail}


def _s3_index(response):
    index = response.get("index", {})
    return {"arn": index.get("indexArn"), "dimension": index.get("dimension"),
            "distance_metric": index.get("distanceMetric"), "data_type": index.get("dataType"),
            "mode": index.get("indexMode")}


def _aoss(reader, node, storage, partition):
    arn, name = storage["collection_arn"], storage["index_name"]
    node = {**node, "collection_arn": arn, "index_name": name, "field_mapping": storage["field_mapping"]}
    parts = _arn(arn)
    if parts and not _scope_matches(reader, parts, "aoss", partition):
        return {**node, "reason": "storage_reference_outside_scope"}
    collection_id = reader.scoped_id(arn, "aoss", "collection")
    if not collection_id or not AOSS_ID.fullmatch(collection_id) or not isinstance(name, str) or not name.strip():
        return {**node, "reason": "storage_configuration_unresolved"}
    reply, collection_refs = reader.get("opensearchserverless", "batch_get_collection",
                                         lambda row: _collection(row, arn, collection_id), ids=[collection_id])
    index, index_refs = reader.get("opensearchserverless", "get_index", _aoss_index,
                                   id=collection_id, indexName=name)
    collection, error_code = reply or (None, None)
    complete = collection is not None and index is not None
    return {**node, "collection_id": collection_id, "collection": collection, "index": index,
            "status": "resolved" if complete else "partial", "evidence_indices": collection_refs + index_refs,
            "collection_evidence_indices": collection_refs, "index_evidence_indices": index_refs,
            "collection_error_code": error_code,
            "reason": None if complete else "collection_or_index_unresolved"}


def _collection(response, arn, collection_id):
    for row in response.get("collectionDetails", []):
        if row.get("arn") == arn and row.get("id") == collection_id:
            return {k: row.get(k) for k in ("id", "name", "status", "type")}, None
    for row in response.get("collectionErrorDetails", []):
        code = row.get("errorCode")
        if row.get("id") == collection_id and isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", code):
            return None, code
    return None, None


def _aoss_index(response):
    data = response.get("indexSchema")
    schema = _object(data)
    if not schema and not isinstance(data, dict):
        return None
    properties = _object(_object(schema.get("mappings")).get("properties"))
    vector_fields = {
        name: {"type": field["type"], "dimension": field.get("dimension")}
        for name, field in properties.items() if isinstance(field, dict) and field.get("type") == "knn_vector"
    }
    return {"schema_visible": True, "vector_fields": vector_fields}

"""Supplementary observations for the recommendation LLM.

Each observation describes configuration and assigns no status. Most reuse
responses already cached during E6. GuardDuty Malware Protection plans and the
KB resource policy need their own reads, made when the scan covers every
measurement. The MP-xxx
identifiers come from docs/data-lens/Matriz_Practicas_AWS_Data_Lens_v0_1.xlsx.
"""
from __future__ import annotations

from fnmatch import fnmatchcase
import re

from .account_rules import _list_value, _policy_document

_WA = "https://docs.aws.amazon.com/wellarchitected/latest"
_SRA = ("https://docs.aws.amazon.com/prescriptive-guidance/latest/"
        "security-reference-architecture-generative-ai/data-and-retrieval.html")
PRACTICES = {
    "MP-013": ("Externalizar dependencias de región y servicio, usar formatos abiertos y validar la exportación.",
               "Digital Sovereignty Lens", "DSREL03-BP01", f"{_WA}/digital-sovereignty-lens/dsrel03.html"),
    "MP-020": ("Elegir la dimensión de los vectores según el equilibrio entre precisión y latencia.",
               "Generative AI Lens", "GENPERF04-BP02", f"{_WA}/generative-ai-lens/genperf04-bp02.html"),
    "MP-023": ("Cifrar con clave KMS los datos transitorios de la ingesta.",
               "Amazon Bedrock User Guide", "Encryption of knowledge base resources",
               "https://docs.aws.amazon.com/bedrock/latest/userguide/encryption-kb.html"),
    "MP-025": ("Mantener las claves bajo la jurisdicción exigida y separar administración y uso.",
               "Digital Sovereignty Lens", "DSSEC08-BP02", f"{_WA}/digital-sovereignty-lens/dssec08.html"),
    "MP-028": ("Compartir recursos con otras cuentas o terceros solo mediante mecanismos acotados.",
               "Well-Architected, pilar de seguridad", "SEC03-BP04; SEC03-BP05", f"{_WA}/framework/sec03.html"),
    "MP-029": ("Dar al rol de servicio de la KB solo los permisos que necesita.",
               "Generative AI Lens; Well-Architected", "GENSEC01-BP03; SEC03-BP01",
               f"{_WA}/generative-ai-lens/gensec01-bp03.html"),
    "MP-030": ("Restringir las escrituras al índice a las identidades de ingesta y las lecturas al servicio de recuperación.",
               "AWS SRA – AI security", "Data and retrieval", _SRA),
    "MP-032": ("Limitar quién puede escribir en la fuente de ingesta.",
               "AWS SRA – AI security", "Data and retrieval", _SRA),
    "MP-035": ("Proteger los datos con controles en capas dentro de los límites soberanos (perímetro de datos).",
               "Digital Sovereignty Lens", "DSSEC02-BP01", f"{_WA}/digital-sovereignty-lens/dssec02.html"),
    "MP-036": ("Proteger el almacén vectorial y la integridad de los embeddings.",
               "AWS AI Security Maturity Model", "c3.7", "https://ai.smm.security.aws.dev/es/matrix/"),
    "MP-048": ("Mantener el procesamiento de parsing y embeddings en las regiones permitidas.",
               "Amazon Bedrock User Guide", "Geographic cross-Region inference",
               "https://docs.aws.amazon.com/bedrock/latest/userguide/geographic-cross-region-inference.html"),
    "MP-051": ("Definir el ciclo de vida (conservación y destrucción) según la clasificación.",
               "Well-Architected, pilar de seguridad", "SEC07-BP04", f"{_WA}/framework/sec07-bp04.html"),
    "MP-053": ("Retirar del índice lo eliminado o revocado en la fuente.",
               "AWS SRA – AI security", "Data and retrieval", _SRA),
    "MP-001": ("Definir y asignar dueños, administradores y custodios de los datos.",
               "AWS CAF, perspectiva de gobierno", "Data governance",
               "https://docs.aws.amazon.com/whitepapers/latest/aws-caf-governance-perspective/data-governance.html"),
    "MP-004": ("Validar tipo, origen y uso permitido de cada documento antes de promoverlo a la fuente de ingesta.",
               "AWS SRA – AI security", "Data and retrieval", _SRA),
    "MP-012": ("Asociar a cada documento un archivo .metadata.json con atributos para filtrar la recuperación.",
               "Amazon Bedrock User Guide", "Document metadata fields",
               "https://docs.aws.amazon.com/bedrock/latest/userguide/s3-data-source-connector.html"),
    "MP-033": ("Escanear los documentos antes de la ingesta y promover solo los limpios.",
               "AWS SRA – AI security; AI Security Maturity Model", "Data and retrieval; c3.4", _SRA),
    "MP-038": ("Registrar el acceso directo a los datos del almacén vectorial.",
               "Generative AI Lens", "GENSEC03-BP01", f"{_WA}/generative-ai-lens/gensec03.html"),
    "MP-039": ("Reutilizar los controles automatizados de AWS cuando el cliente los tenga activos.",
               "AWS Security Hub CSPM", "FSBP",
               "https://docs.aws.amazon.com/securityhub/latest/userguide/fsbp-standard.html"),
    "MP-042": ("Contar con un esquema de clasificación y aplicar controles según la sensibilidad.",
               "Well-Architected, pilar de seguridad", "SEC07-BP01; SEC07-BP02", f"{_WA}/framework/sec07.html"),
    "MP-045": ("Clasificar los datos con atributos de soberanía (residencia exigida, restricciones de transferencia).",
               "Digital Sovereignty Lens", "DSSEC06-BP01", f"{_WA}/digital-sovereignty-lens/dssec06.html"),
    "MP-031": ("Controlar quién puede recuperar de la KB y aplicar filtros de metadatos construidos por el backend.",
               "Amazon Bedrock User Guide; AI Security Maturity Model", "Resource policies for managed KB; c3.3",
               "https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-cross-account.html"),
}
ACCESS, LOCALITY, PORTABILITY = "Control de acceso", "Localidad", "Portabilidad e interoperabilidad"
TRANSPARENCY = "Transparencia y auditabilidad"
KINDS = {
    "OBS-INGESTION-KMS": (["MP-023", "MP-025"], [ACCESS]),
    "OBS-SOURCE-DELETION-POLICY": (["MP-053", "MP-051"], []),
    "OBS-PROCESSING-MODELS": (["MP-048", "MP-020", "MP-013"], [LOCALITY, PORTABILITY]),
    "OBS-SOURCE-OWNER": (["MP-028"], [ACCESS]),
    "OBS-SOURCE-WRITE-ACCESS": (["MP-032", "MP-035"], [ACCESS]),
    "OBS-KB-ROLE-TRUST": (["MP-029"], [ACCESS]),
    "OBS-VECTOR-DATA-ACCESS": (["MP-030", "MP-036"], [ACCESS]),
    "OBS-DOCUMENT-METADATA-FILES": (["MP-012", "MP-004"], []),
    "OBS-RESOURCE-TAG-KEYS": (["MP-045", "MP-001", "MP-042"], [LOCALITY, TRANSPARENCY]),
    "OBS-VECTOR-DATA-EVENTS": (["MP-038"], [TRANSPARENCY]),
    "OBS-MALWARE-PROTECTION": (["MP-033"], []),
    "OBS-KB-RESOURCE-POLICY": (["MP-031", "MP-028"], [ACCESS]),
}
# Actions that read indexed data. Resource policies accept the last two instead of RetrieveAndGenerate.
POLICY_KB_ACTIONS = ("bedrock:retrieve", "bedrock:getdocumentcontent", "bedrock:checkingesteddocumentacl")
IDENTITY_SOURCE_KEYS = {"aws:identitystorearn", "aws:federatedprovider", "aws:principalarn"}
METADATA_SUFFIX = ".metadata.json"
VECTOR_EVENT_TYPES = {"OPENSEARCH_SERVERLESS": ("AWS::AOSS::Collection",),
                      "S3_VECTORS": ("AWS::S3Vectors::Index", "AWS::S3Vectors::VectorBucket")}
PLAN_LIMIT = 50
LIST_LIMIT = 20
MODEL_ARN = re.compile(r"^arn:[^:]+:bedrock:(?P<region>[^:]*):[^:]*:(?P<kind>[^/]+)/(?P<id>.+)$")
PROFILE_PREFIX = re.compile(r"^([a-z]{2,6}(?:-[a-z]+)?)\.")
S3_WRITE = ("s3:putobject", "s3:deleteobject", "s3:deleteobjectversion")
S3V_WRITE = ("s3vectors:putvectors", "s3vectors:deletevectors")
S3V_READ = ("s3vectors:queryvectors", "s3vectors:getvectors", "s3vectors:listvectors")
AOSS_WRITE = ("aoss:writedocument", "aoss:createindex", "aoss:updateindex", "aoss:deleteindex")
AOSS_READ = ("aoss:readdocument", "aoss:describeindex")
PERIMETER_KEYS = {
    "aws:sourcevpce", "aws:sourcevpc", "aws:vpcsourceip", "aws:sourceip", "aws:principalorgid",
    "aws:principalorgpaths", "aws:resourceorgid", "aws:principalaccount", "aws:resourceaccount",
    "aws:sourceaccount", "aws:sourcearn", "aws:sourceorgid",
}


def _observation(reader, mark, kind, arn, resource_type, facts, limitations, reason=None):
    practices, sovereignty = KINDS[kind]
    return {
        "observation_id": kind, "resource_arn": arn, "resource_type": resource_type,
        "available": reason is None, "reason": reason, "facts": facts,
        "aws_practices": [{"id": key, "practice": PRACTICES[key][0], "framework": PRACTICES[key][1],
                           "code": PRACTICES[key][2], "url": PRACTICES[key][3]} for key in practices],
        "sovereignty": sovereignty, "limitations": limitations, "evidence_refs": reader.refs(mark),
    }


def _read(reader, service, operation, hint, absent=(), **params):
    """Cached response and a reason when it cannot be used."""
    result, event = reader.cached(service, operation, **params)
    if event is None:
        return None, f"La consulta no se ejecutó en esta evaluación. {hint}"
    if not event.get("ok") and event.get("code") not in absent:
        return None, f"La consulta necesaria falló ({event.get('code') or 'Error'})."
    return result, None


def _limited(values):
    values = list(values)
    return values[:LIST_LIMIT], len(values) > LIST_LIMIT


def _statements(document):
    statements = document.get("Statement") or []
    statements = [statements] if isinstance(statements, dict) else statements
    return [entry for entry in statements if isinstance(entry, dict)]


def _principals(value):
    if value == "*":
        return ["*"]
    output = []
    if isinstance(value, dict):
        for kind, items in value.items():
            output.extend(f"{kind}:{item}" for item in _list_value(items) if isinstance(item, str))
    return output


def _condition_keys(condition):
    keys = set()
    for block in (condition or {}).values() if isinstance(condition, dict) else ():
        if isinstance(block, dict):
            keys.update(key.lower() for key in block if isinstance(key, str))
    return sorted(keys)


def _grants(statement, targets):
    if "NotAction" in statement:
        return True
    actions = [action.lower() for action in _list_value(statement.get("Action")) if isinstance(action, str)]
    return any(fnmatchcase(target, pattern) for target in targets for pattern in actions)


def _policy_access(document, write_targets, read_targets=(), probes=()):
    """Summary of Allow statements that grant write (and read) actions."""
    statements = _statements(document)
    grants = []
    for statement in statements:
        if statement.get("Effect") != "Allow":
            continue
        write = _grants(statement, write_targets)
        read = bool(read_targets) and _grants(statement, read_targets)
        if not (write or read):
            continue
        resources = [item for item in _list_value(statement.get("Resource")) if isinstance(item, str)]
        principals, principals_cut = _limited(_principals(statement.get("Principal")))
        actions, actions_cut = _limited(a for a in _list_value(statement.get("Action")) if isinstance(a, str))
        grant = {
            "sid": statement.get("Sid"), "principals": principals, "principals_truncated": principals_cut,
            "actions": actions, "actions_truncated": actions_cut, "not_action": "NotAction" in statement,
            "grants_write": write, "grants_read": read,
            "condition_keys": _condition_keys(statement.get("Condition")),
        }
        if probes:
            grant["covers_source_prefix"] = (None if "NotResource" in statement else
                                             any(fnmatchcase(p, r) for p in probes for r in resources))
        grants.append(grant)
    all_keys = {key for statement in statements for key in _condition_keys(statement.get("Condition"))}
    listed, cut = _limited(grants)
    return {
        "policy_present": bool(document), "statement_count": len(statements),
        "allow_write_statement_count": sum(g["grants_write"] for g in grants),
        "grants": listed, "grants_truncated": cut,
        "unconditioned_wildcard_write": any(g["grants_write"] and "*" in g["principals"] and not g["condition_keys"]
                                            for g in grants),
        "deny_condition_keys": sorted({key for s in statements if s.get("Effect") == "Deny"
                                       for key in _condition_keys(s.get("Condition"))}),
        "perimeter_condition_keys": sorted(all_keys & PERIMETER_KEYS),
    }


def _model(role, arn):
    if not isinstance(arn, str) or not arn:
        return None
    match = MODEL_ARN.match(arn)
    if not match:
        return {"role": role, "identifier": arn, "resource_kind": None, "arn_region": None}
    entry = {"role": role, "arn": arn, "resource_kind": match["kind"], "arn_region": match["region"] or None}
    if match["kind"] in {"inference-profile", "application-inference-profile"}:
        prefix = PROFILE_PREFIX.match(match["id"]) if match["kind"] == "inference-profile" else None
        entry.update(profile_id=match["id"], profile_prefix=prefix.group(1) if prefix else None)
    return entry


def _kb_block(kb):
    config = ((kb.get("detail") or {}).get("knowledgeBaseConfiguration") or {})
    return (config.get("vectorKnowledgeBaseConfiguration")
            or config.get("managedKnowledgeBaseConfiguration") or {})


def _ingestion_kms(reader, kb, source):
    mark = reader.mark()
    reader.cached("bedrock-agent", "get_knowledge_base", knowledgeBaseId=kb["id"])
    if source:
        reader.cached("bedrock-agent", "get_data_source", knowledgeBaseId=kb["id"], dataSourceId=source["id"])
    kb_key = (_kb_block(kb).get("serverSideEncryptionConfiguration") or {}).get("kmsKeyArn")
    source_key = (source or {}).get("server_side_encryption_kms_key_arn")
    facts = {"knowledge_base_type": kb["type"], "data_source_kms_key_arn": source_key,
             "knowledge_base_kms_key_arn": kb_key, "customer_key_declared": bool(source_key or kb_key)}
    return _observation(reader, mark, "OBS-INGESTION-KMS", kb["arn"], "ingestion-transient-data", facts, [
                            "Sin clave declarada, Bedrock cifra estos datos con una clave propiedad de AWS.",
                            "En una KB administrada, la clave de la KB cubre la ingesta y el almacenamiento.",
                            "No se consulta el estado de la clave. SEG-06 lo hace para las claves del almacenamiento.",
                        ])


def _deletion_policy(reader, kb, source):
    mark = reader.mark()
    reader.cached("bedrock-agent", "get_data_source", knowledgeBaseId=kb["id"], dataSourceId=source["id"])
    return _observation(reader, mark, "OBS-SOURCE-DELETION-POLICY", kb["arn"], "data-source",
                        {"data_source_id": source["id"], "data_deletion_policy": source.get("data_deletion_policy")}, [
                            "Indica qué ocurre con los vectores al eliminar la fuente de datos.",
                            "No muestra cómo se tratan los documentos borrados en S3; eso depende de la sincronización.",
                        ])


def _processing_models(reader, kb, source):
    mark = reader.mark()
    reader.cached("bedrock-agent", "get_knowledge_base", knowledgeBaseId=kb["id"])
    block = _kb_block(kb)
    embedding = ((block.get("embeddingModelConfiguration") or {}).get("bedrockEmbeddingModelConfiguration") or {})
    parsing = (((source or {}).get("detail") or {}).get("vectorIngestionConfiguration") or {}).get("parsingConfiguration") or {}
    if source:
        reader.cached("bedrock-agent", "get_data_source", knowledgeBaseId=kb["id"], dataSourceId=source["id"])
    models = [entry for entry in (
        _model("embedding", block.get("embeddingModelArn")),
        _model("parsing", (parsing.get("bedrockFoundationModelConfiguration") or {}).get("modelArn")),
    ) if entry]
    region = reader.session.region_name
    facts = {
        "evaluated_region": region, "models": models,
        "embedding_dimensions": embedding.get("dimensions"), "embedding_data_type": embedding.get("embeddingDataType"),
        "parsing_strategy": parsing.get("parsingStrategy"),
        "uses_inference_profile": any(m.get("profile_id") for m in models),
        "model_arn_regions_outside_evaluated_region": sorted({m["arn_region"] for m in models
                                                              if m.get("arn_region") and m["arn_region"] != region}),
    }
    return _observation(reader, mark, "OBS-PROCESSING-MODELS", kb["arn"], "knowledge-base", facts, [
        "No se consultan las regiones de destino de los perfiles de inferencia; el prefijo del perfil solo orienta.",
        "Reconstruir el índice en otro entorno requiere el mismo modelo de embeddings disponible allí.",
    ])


def _source_owner(reader, kb, source):
    mark = reader.mark()
    reader.cached("bedrock-agent", "get_data_source", knowledgeBaseId=kb["id"], dataSourceId=source["id"])
    declared = source.get("bucket_owner_account_id")
    facts = {"bucket_owner_account_id_declared": declared, "evaluated_account_id": reader.account_id,
             "cross_account": bool(declared) and declared != reader.account_id}
    return _observation(reader, mark, "OBS-SOURCE-OWNER", source["bucket_arn"], "s3-bucket", facts, [
        "Si la fuente no declara cuenta dueña, Bedrock asume la cuenta de la KB.",
    ])


def _source_write_access(reader, source):
    mark = reader.mark()
    bucket_arn = source["bucket_arn"]
    response, reason = _read(reader, "s3", "get_bucket_policy",
                             "Incluye SEG-02 o SEG-03 en la selección para obtener la política del bucket.",
                             absent={"NoSuchBucketPolicy"}, Bucket=bucket_arn.rsplit(":", 1)[-1])
    probes = [f"{bucket_arn}/{prefix}__probe__" for prefix in (source.get("prefixes") or [""])]
    facts = {} if reason else _policy_access(_policy_document((response or {}).get("Policy")), S3_WRITE, probes=probes)
    return _observation(reader, mark, "OBS-SOURCE-WRITE-ACCESS", bucket_arn, "s3-bucket", facts, [
        "Resume solo la política del bucket. Los permisos de identidades IAM de la cuenta no se revisan aquí.",
        "El alcance de recursos se compara por patrón con los prefijos de la fuente.",
    ], reason)


def _kb_role_trust(reader, kb):
    mark = reader.mark()
    role_arn = (kb.get("detail") or {}).get("roleArn")
    parts = role_arn.split(":", 5) if isinstance(role_arn, str) else []
    if len(parts) != 6 or parts[2:5] != ["iam", "", reader.account_id] or not parts[5].startswith("role/"):
        return _observation(reader, mark, "OBS-KB-ROLE-TRUST", role_arn, "iam-role", {}, [],
                            "El rol de la KB no se identificó en la cuenta evaluada.")
    response, reason = _read(reader, "iam", "get_role", "Incluye SEG-04 en la selección para obtener el rol.",
                             region=reader.session.region_name, RoleName=role_arn.rsplit("/", 1)[-1])
    facts = {}
    if not reason:
        statements = _statements(_policy_document(((response or {}).get("Role") or {}).get("AssumeRolePolicyDocument")))
        allows = [s for s in statements if s.get("Effect") == "Allow"]
        keys = sorted({key for s in allows for key in _condition_keys(s.get("Condition"))})
        principals = [p for s in allows for p in _principals(s.get("Principal"))]
        facts = {
            "statement_count": len(statements),
            "trusted_services": sorted({p.split(":", 1)[1] for p in principals if p.startswith("Service:")}),
            "trusted_aws_principal_count": sum(p.startswith("AWS:") or p == "*" for p in principals),
            "condition_keys": keys,
            "has_source_account_condition": "aws:sourceaccount" in keys,
            "has_source_arn_condition": "aws:sourcearn" in keys,
            "unconditioned_allow_statements": sum(not s.get("Condition") for s in allows),
        }
    return _observation(reader, mark, "OBS-KB-ROLE-TRUST", role_arn, "iam-role", facts, [
        "Describe la política de confianza declarada. No evalúa permisos efectivos.",
    ], reason)


def _vector_data_access(reader, kb, vector):
    mark = reader.mark()
    kind, arn, region = vector.get("type"), vector.get("arn"), vector.get("region")
    kb_role = (kb.get("detail") or {}).get("roleArn")
    if kind == "OPENSEARCH_SERVERLESS":
        _, reason = _read(reader, "opensearchserverless", "list_access_policies",
                          "Incluye SEG-03-M02 en la selección para obtener las políticas de datos.",
                          region=region, type="data")
        facts = {}
        if not reason:
            principals = {}
            for policy in vector.get("data_policies") or []:
                for principal in policy.get("principals") or []:
                    if isinstance(principal, str):
                        principals.setdefault(principal, set()).update(policy.get("matched_permissions") or [])
            rows = []
            for principal, permissions in sorted(principals.items()):
                patterns = [p.lower() for p in permissions]
                rows.append({
                    "principal": principal, "knowledge_base_role": principal == kb_role,
                    "write": any(fnmatchcase(t, p) for t in AOSS_WRITE for p in patterns),
                    "read": any(fnmatchcase(t, p) for t in AOSS_READ for p in patterns),
                    "permissions": sorted(permissions),
                })
            listed, cut = _limited(rows)
            facts = {"store_type": kind, "data_policy_count": len(vector.get("data_policies") or []),
                     "principal_count": len(rows), "principals": listed, "principals_truncated": cut,
                     "writers_other_than_kb_role": sum(r["write"] and not r["knowledge_base_role"] for r in rows)}
        limits = ["Las políticas de datos no bastan sin permisos IAM; no se calculan permisos efectivos."]
    elif kind == "S3_VECTORS":
        policy = vector.get("bucket_policy")
        bucket_arn = (vector.get("bucket") or {}).get("vectorBucketArn") or (
            arn.partition("/index/")[0] if isinstance(arn, str) and arn.startswith("arn:") and ":bucket/" in arn else None
        )
        match = re.search(r":bucket/([^/]+)", arn or "")
        target = {"vectorBucketArn": bucket_arn} if bucket_arn else {"vectorBucketName": match.group(1) if match else None}
        reason = None
        if policy is None:
            policy, reason = _read(reader, "s3vectors", "get_vector_bucket_policy",
                                   "Incluye SEG-03-M02 en la selección para obtener la política del bucket vectorial.",
                                   absent={"NotFoundException", "NoSuchVectorBucketPolicy"},
                                   region=region, **target)
        payload = policy.get("policy", policy.get("Policy")) if isinstance(policy, dict) else policy
        facts = {} if reason else {"store_type": kind, **_policy_access(_policy_document(payload), S3V_WRITE, S3V_READ)}
        limits = ["Resume solo la política del bucket vectorial. Los permisos de identidades IAM no se revisan aquí."]
    else:
        return None
    return _observation(reader, mark, "OBS-VECTOR-DATA-ACCESS", arn, "vector-store", facts, limits, reason)


def _metadata_files(reader, source):
    """Count PDF documents with their .metadata.json sidecar in the cached source listing."""
    mark = reader.mark()
    bucket = source["bucket_arn"].split(":::")[-1]
    keys, reason, truncated = set(), None, False
    for prefix in source.get("prefixes") or [""]:
        params, tokens, first = {"Bucket": bucket, "Prefix": prefix}, set(), True
        while True:
            page, problem = _read(reader, "s3", "list_objects_v2",
                                  "Incluye CAL-02-M02 o CAL-04 en la selección para obtener el listado de la fuente.",
                                  **params)
            if problem:
                if first:
                    reason = problem
                else:
                    truncated = True
                break
            first = False
            keys.update(item["Key"] for item in (page or {}).get("Contents", []) if item.get("Key"))
            token = (page or {}).get("NextContinuationToken")
            if not (page or {}).get("IsTruncated"):
                break
            if not token or token in tokens:
                truncated = True
                break
            tokens.add(token)
            params = {"Bucket": bucket, "Prefix": prefix, "ContinuationToken": token}
        if reason:
            break
    facts = {}
    if not reason:
        keys = {key for key in keys if not reader.object_key_startswith(key, source.get("exclusions", []))}
        pdfs = {key for key in keys if key.lower().endswith(".pdf") and not key.endswith("/")}
        sidecars = {key for key in keys if key.endswith(METADATA_SUFFIX)}
        with_file = sum(f"{key}{METADATA_SUFFIX}" in sidecars for key in pdfs)
        facts = {
            "prefixes": source.get("prefixes") or [""], "pdf_count": len(pdfs), "pdf_with_metadata_file": with_file,
            "metadata_file_percent": round(100 * with_file / len(pdfs), 2) if pdfs else None,
            "orphan_metadata_files": sum(key[:-len(METADATA_SUFFIX)] not in keys for key in sidecars),
            "listing_truncated": truncated,
            "additional_filters_unverified": bool(source.get("inventory_filter_unverified")),
        }
    return _observation(reader, mark, "OBS-DOCUMENT-METADATA-FILES", source["bucket_arn"], "s3-prefix", facts, [
        "Solo cuenta la presencia de los archivos. No lee qué atributos declaran.",
        "El uso permitido por documento solo puede declararse en esos archivos o en etiquetas de objeto.",
    ], reason)


def _tag_keys(reader, kb, source, vector):
    from .account_rules import _tag_map, _tags
    mark = reader.mark()
    targets = [(kb["arn"], "knowledge-base", "bedrock-agent", None)]
    if (source or {}).get("bucket_arn"):
        targets.append((source["bucket_arn"], "s3-bucket", "s3", None))
    if vector.get("type") in {"OPENSEARCH_SERVERLESS", "S3_VECTORS"} and vector.get("arn"):
        service = "s3vectors" if vector["type"] == "S3_VECTORS" else "opensearchserverless"
        targets.append((vector["arn"], "vector-store", service, vector.get("region")))
    rows = []
    for arn, kind, service, region in targets:
        if service == "s3":
            payload, reason = _read(reader, "s3", "get_bucket_tagging", "Incluye RES-01 o CUM-01 en la selección.",
                                    absent={"NoSuchTagSet", "NoSuchTagSetError"}, Bucket=arn.split(":::")[-1])
        else:
            payload, reason = _read(reader, service, "list_tags_for_resource", "Incluye RES-01 o CUM-01 en la selección.",
                                    region=region, resourceArn=arn)
        keys = sorted(key for key in _tag_map(_tags(payload)) if isinstance(key, str)) if not reason else []
        listed, cut = _limited(keys)
        rows.append({"resource_arn": arn, "resource_type": kind, "available": reason is None, "reason": reason,
                     "tag_count": len(keys) if not reason else None, "tag_keys": listed, "tag_keys_truncated": cut})
    reason = None if any(row["available"] for row in rows) else "No se leyeron etiquetas de ningún recurso."
    return _observation(reader, mark, "OBS-RESOURCE-TAG-KEYS", kb["arn"], "rag-resources", {"resources": rows}, [
        "Informa solo las claves, sin valores.",
        "La etiqueta acordada de responsable y la de clasificación se evalúan en RES-01 y CUM-01.",
    ], reason)


def _selector_matches(selector, types, scopes):
    fields = {item.get("Field"): item for item in selector.get("FieldSelectors") or [] if isinstance(item, dict)}
    if "Data" not in (fields.get("eventCategory", {}).get("Equals") or []):
        return None
    matched = set(fields.get("resources.type", {}).get("Equals") or []) & set(types)
    if not matched:
        return None
    arn = fields.get("resources.ARN") or {}
    if any(arn.get(key) for key in ("Equals", "StartsWith")) and not any(
        scope in (arn.get("Equals") or []) or any(scope.startswith(p) for p in arn.get("StartsWith") or [] if p)
        for scope in scopes
    ):
        return None
    return {"resource_types": sorted(matched), "read_only_filter": (fields.get("readOnly") or {}).get("Equals"),
            "arn_exclusions_present": any(arn.get(key) for key in ("NotEquals", "NotStartsWith")),
            "other_fields": sorted(set(fields) - {"eventCategory", "resources.type", "resources.ARN", "readOnly"})}


def _vector_data_events(reader, vector):
    types = VECTOR_EVENT_TYPES.get(vector.get("type"))
    if not types:
        return None
    mark = reader.mark()
    arn = vector.get("arn") or ""
    scopes = [arn]
    if vector["type"] == "S3_VECTORS":
        scopes = [vector.get("index_arn") or arn, ((vector.get("bucket") or {}).get("vectorBucketArn")
                                                   or arn.partition("/index/")[0])]
    region = reader.session.region_name
    hint = "Incluye SEG-07-M01 en la selección para obtener los trails y sus selectores."
    response, reason = _read(reader, "cloudtrail", "describe_trails", hint, region=region, includeShadowTrails=True)
    facts = {}
    if not reason:
        logging_trails, checked = [], 0
        for trail in (response or {}).get("trailList") or []:
            trail_arn, home = trail.get("TrailARN"), trail.get("HomeRegion") or region
            if not trail_arn or (home != region and not trail.get("IsMultiRegionTrail")):
                continue
            selectors, problem = _read(reader, "cloudtrail", "get_event_selectors", hint, region=home, TrailName=trail_arn)
            status, _ = _read(reader, "cloudtrail", "get_trail_status", hint, region=home, Name=trail_arn)
            if problem:
                reason = problem
                break
            checked += 1
            for selector in (selectors or {}).get("AdvancedEventSelectors") or []:
                match = _selector_matches(selector, types, [s for s in scopes if s])
                if match:
                    logging_trails.append({"trail_arn": trail_arn, "is_logging": (status or {}).get("IsLogging"), **match})
        if not reason:
            facts = {"store_type": vector["type"], "resource_types": list(types), "trails_checked": checked,
                     "trails_with_vector_data_events": logging_trails,
                     "configured_on_active_trail": any(t["is_logging"] is True for t in logging_trails)}
    return _observation(reader, mark, "OBS-VECTOR-DATA-EVENTS", arn, "vector-store", facts, [
        "Describe la configuración de los trails. No prueba que se hayan registrado eventos.",
        "No revisa almacenes de eventos de CloudTrail Lake.",
    ], reason)


def _error_code(reader, mark):
    errors = reader.errors(mark)
    return errors[-1].get("code") if errors else None


def _pick(data, *names):
    for name in names:
        if isinstance(data, dict) and name in data:
            return data[name]
    return None


def _malware_protection(reader, source):
    mark = reader.mark()
    bucket = source["bucket_arn"].split(":::")[-1]
    plans = reader.pages("guardduty", "list_malware_protection_plans", "MalwareProtectionPlans",
                         input_token="NextToken", output_token="NextToken")
    reason, facts = None, {}
    if plans is None:
        reason = f"La consulta a GuardDuty falló ({_error_code(reader, mark) or 'Error'})."
    else:
        details, buckets = [], set()
        for summary in plans[:PLAN_LIMIT]:
            plan_id = _pick(summary, "MalwareProtectionPlanId", "malwareProtectionPlanId")
            plan = reader.call("guardduty", "get_malware_protection_plan", MalwareProtectionPlanId=plan_id) if plan_id else None
            target = _pick(_pick(plan, "ProtectedResource", "protectedResource"), "S3Bucket", "s3Bucket") or {}
            name = _pick(target, "BucketName", "bucketName")
            if name:
                buckets.add(name)
            if name != bucket:
                continue
            prefixes = _pick(target, "ObjectPrefixes", "objectPrefixes") or []
            details.append({
                "plan_arn": _pick(plan, "Arn", "arn"), "status": _pick(plan, "Status", "status"),
                "object_prefixes": prefixes,
                "covers_source_prefixes": not prefixes or all(
                    any(p.startswith(q) for q in prefixes) for p in source.get("prefixes") or [""]),
                "tagging_status": _pick(_pick(_pick(plan, "Actions", "actions"), "Tagging", "tagging"), "Status", "status"),
            })
        listed, cut = _limited(sorted(buckets))
        facts = {"plans_in_region": len(plans), "plans_inspected": min(len(plans), PLAN_LIMIT),
                 "source_bucket_protected": bool(details), "source_bucket_plans": details,
                 "protected_buckets": listed, "protected_buckets_truncated": cut}
    return _observation(reader, mark, "OBS-MALWARE-PROTECTION", source["bucket_arn"], "s3-bucket", facts, [
        "No consulta resultados de escaneo ni verifica que solo se promuevan objetos limpios.",
        "La SRA recomienda escanear en un bucket de preparación separado del bucket de ingesta.",
    ], reason)


def _accounts(principals):
    return sorted({match for p in principals for match in re.findall(r"(?<!\d)(\d{12})(?!\d)", p)})


def _kb_resource_policy(reader, kb):
    """Part A of MP-031: resource policy of a MANAGED knowledge base."""
    mark = reader.mark()
    limits = ["Describe la política declarada. El acceso entre cuentas requiere además permisos de identidad en la cuenta que llama."]
    if kb["type"] != "MANAGED":
        return _observation(reader, mark, "OBS-KB-RESOURCE-POLICY", kb["arn"], "knowledge-base",
                            {"knowledge_base_type": kb["type"], "resource_policy_supported": False},
                            ["Las KB de tipo VECTOR no admiten política de recurso. El acceso depende de las políticas de identidad."])
    response = reader.call("bedrock-agent", "get_resource_policy", resourceArn=kb["arn"])
    reason, facts = None, {}
    if response is None:
        code = _error_code(reader, mark)
        if code == "ResourceNotFoundException":
            facts = {"knowledge_base_type": kb["type"], "resource_policy_supported": True, "policy_present": False}
        else:
            reason = f"La consulta de la política de la KB falló ({code or 'Error'})."
    else:
        statements = _statements(_policy_document(response.get("policy")))

        def summary(effect):
            rows = []
            for statement in statements:
                if statement.get("Effect") != effect:
                    continue
                principals = _principals(statement.get("Principal"))
                rows.append({"sid": statement.get("Sid"), "principals": principals[:LIST_LIMIT],
                             "actions": [a for a in _list_value(statement.get("Action")) if isinstance(a, str)],
                             "condition_keys": _condition_keys(statement.get("Condition"))})
            return rows

        allows, denies = summary("Allow"), summary("Deny")
        keys = {key for row in allows + denies for key in row["condition_keys"]}
        facts = {
            "knowledge_base_type": kb["type"], "resource_policy_supported": True, "policy_present": True,
            "statement_count": len(statements), "allow_statements": allows[:LIST_LIMIT], "deny_statements": denies[:LIST_LIMIT],
            "external_accounts": [a for a in _accounts(p for row in allows for p in row["principals"]) if a != reader.account_id],
            "identity_source_conditions": sorted(keys & IDENTITY_SOURCE_KEYS),
        }
    return _observation(reader, mark, "OBS-KB-RESOURCE-POLICY", kb["arn"], "knowledge-base", facts, limits, reason)


def _not_in_full_scope(reader, kind, arn, resource_type):
    return _observation(reader, reader.mark(), kind, arn, resource_type, {}, [],
                        "Esta consulta solo se ejecuta en una evaluación completa, sin filtros de control o pilar.")


def collect_observations(reader, kb, source, vector, *, full_scope=False):
    """Observations for one KB and data source.

    GuardDuty and the KB resource policy make their own reads in a full scan.
    """
    vector = vector or {}
    output = [_ingestion_kms(reader, kb, source), _processing_models(reader, kb, source)]
    if source:
        output.append(_deletion_policy(reader, kb, source))
        if source.get("bucket_arn"):
            output.extend([_source_owner(reader, kb, source), _source_write_access(reader, source),
                           _metadata_files(reader, source)])
    output.append(_kb_role_trust(reader, kb))
    output.append(_tag_keys(reader, kb, source, vector))
    for row in (_vector_data_access(reader, kb, vector), _vector_data_events(reader, vector)):
        if row:
            output.append(row)
    if full_scope:
        output.append(_kb_resource_policy(reader, kb))
        if (source or {}).get("bucket_arn"):
            output.append(_malware_protection(reader, source))
    else:
        output.append(_not_in_full_scope(reader, "OBS-KB-RESOURCE-POLICY", kb["arn"], "knowledge-base"))
        if (source or {}).get("bucket_arn"):
            output.append(_not_in_full_scope(reader, "OBS-MALWARE-PROTECTION", source["bucket_arn"], "s3-bucket"))
    return output

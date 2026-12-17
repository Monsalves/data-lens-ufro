"""Deterministic account, identity and vector security measurements."""
from __future__ import annotations

import json
from urllib.parse import unquote

from .account_audit import evaluate_audit
from .account_crypto import evaluate_crypto
from .account_retention import evaluate_related_retention


def _result(measurement_id, arn, resource_type, status, reason, reader, mark,
            raw=None, limitations=None, error=None, absence_codes=(), extra_evidence=()):
    observed_errors = [event for event in [*reader.errors(mark), *extra_evidence]
                       if not event.get("ok") and event.get("code") not in absence_codes]
    if observed_errors:
        status = "No medido"
        reason = "Falló una consulta necesaria. Se conserva la evidencia que sí se pudo obtener."
        error = observed_errors
    return {"measurement_id": measurement_id, "resource_arn": arn,
            "resource_type": resource_type, "status": status, "reason": reason,
            "raw_evidence": raw or {}, "limitations": limitations or [],
            "error": error or None, "evidence_refs": list(dict.fromkeys(reader.refs(mark) +
            [event["id"] for event in extra_evidence if "id" in event]))}


def _tags(value):
    if isinstance(value, dict):
        rows = value.get("tags", value.get("TagSet", []))
        if isinstance(rows, dict):
            return [{"Key": k, "Value": v} for k, v in rows.items()]
        return rows
    return value if isinstance(value, list) else []


def _tag_map(rows):
    return {x.get("Key", x.get("key")): x.get("Value", x.get("value")) for x in rows if isinstance(x, dict)}


def _list(reader, service, operation, key, region=None, **params):
    return reader.pages(service, operation, key, region=region, **params)


def _policy_document(value):
    if isinstance(value, str):
        try:
            value = json.loads(unquote(value))
        except (TypeError, ValueError):
            return {}
    return value if isinstance(value, dict) else {}


def _public_block(value):
    return (value or {}).get("PublicAccessBlockConfiguration") or {}


def _list_value(value):
    return [value] if isinstance(value, str) else value or []


def _secure_transport(policy, bucket_arn):
    statements = policy.get("Statement") or []
    statements = [statements] if isinstance(statements, dict) else statements
    covered = set()
    for statement in statements:
        if not isinstance(statement, dict) or statement.get("Effect") != "Deny":
            continue
        principal = statement.get("Principal")
        if principal != "*" and not (isinstance(principal, dict) and principal.get("AWS") == "*"):
            continue
        condition = statement.get("Condition") or {}
        test = condition.get("Bool") or {}
        if set(condition) != {"Bool"} or set(test) != {"aws:SecureTransport"}:
            continue
        if str(test["aws:SecureTransport"]).lower() != "false":
            continue
        actions = set(_list_value(statement.get("Action")))
        resources = set(_list_value(statement.get("Resource")))
        if ("s3:*" in actions or "*" in actions or "s3:ListBucket" in actions) and resources.intersection({bucket_arn, "*"}):
            covered.add("bucket")
        if ("s3:*" in actions or "*" in actions or "s3:GetObject" in actions) and resources.intersection({f"{bucket_arn}/*", "*"}):
            covered.add("objects")
    return sorted(covered)


def _resource_tags(reader, kb_arn, bucket_arn, vector, parameters):
    vector = vector or {}
    results = []
    resources = [(kb_arn, "knowledge-base", "bedrock-agent"), (bucket_arn, "s3-bucket", "s3")]
    service = "s3vectors" if vector.get("type") == "S3_VECTORS" else "opensearchserverless"
    if vector.get("type") in {"S3_VECTORS", "OPENSEARCH_SERVERLESS"}:
        resources.append((vector.get("arn"), "vector-store", service))
    for arn, kind, service in resources:
        if not arn:
            continue
        mark = reader.mark()
        if service == "s3":
            payload = reader.call(service, "get_bucket_tagging", Bucket=arn.split(":::")[-1])
        else:
            region = vector.get("region") if kind == "vector-store" else None
            payload = reader.call(service, "list_tags_for_resource", region=region, resourceArn=arn)
        tags = _tag_map(_tags(payload))
        owner_key, class_key = parameters.get("owner_tag"), parameters.get("classification_tag")
        accepted = set(parameters.get("classification_values") or [])
        for mid, key, values in (("RES-01-M01", owner_key, None), ("CUM-01-M01", class_key, accepted)):
            value = tags.get(key)
            status, reason = "Por revisar", "Falta definir el esquema para interpretar esta etiqueta."
            if key and (values is None or values):
                applies = value in values if values is not None else isinstance(value, str) and bool(value.strip())
                status = "Cumple" if applies else "No cumple"
                reason = ("La etiqueta del recurso satisface el criterio." if applies else
                          "La etiqueta exigida está ausente o su valor está fuera del esquema.")
            results.append(_result(mid, arn, kind, status, reason, reader, mark,
                                   {"tag_key": key, "value_present": bool(value), "value_accepted": status == "Cumple",
                                    "tag_set_absence_confirmed": any(e.get("code") == "NoSuchTagSet" for e in reader.errors(mark))},
                                   ["No se da por válida una herencia entre recursos sin evidencia de ella."],
                                   absence_codes={"NoSuchTagSet", "NoSuchTagSetError"}))
    if not results:
        for mid in ("RES-01-M01", "CUM-01-M01"):
            results.append(_result(mid, None, "rag-asset", "No medido", "Falta un recurso identificable.",
                                   reader, reader.mark()))
    return results


WILDCARD_LIMIT = 20


def _wildcard_statements(sourced):
    """Allow statements with wildcards or negated elements, for recommendation detail."""
    output = []
    for policy, entry in sourced:
        actions = [a for a in _list_value(entry.get("Action")) if isinstance(a, str) and "*" in a]
        resources = [r for r in _list_value(entry.get("Resource")) if isinstance(r, str) and "*" in r]
        not_action, not_resource = "NotAction" in entry, "NotResource" in entry
        if actions or resources or not_action or not_resource:
            output.append({"policy": policy, "sid": entry.get("Sid"), "wildcard_actions": actions[:20],
                           "wildcard_resources": resources[:20], "not_action": not_action,
                           "not_resource": not_resource, "has_condition": bool(entry.get("Condition"))})
    return output


def _role_policies(reader, region, role_arn):
    arn = role_arn.split(":", 5)
    if len(arn) != 6 or arn[2:5] != ["iam", "", reader.account_id] or not arn[5].startswith("role/"):
        return None
    role_name = role_arn.rsplit("/", 1)[-1]
    role = reader.call("iam", "get_role", region=region, RoleName=role_name)
    if role is None or ((role.get("Role") or {}).get("Arn") != role_arn):
        return None
    page_tokens = {"input_token": "Marker", "output_token": "Marker"}
    inline = _list(reader, "iam", "list_role_policies", "PolicyNames", region=region, RoleName=role_name, **page_tokens)
    attached = _list(reader, "iam", "list_attached_role_policies", "AttachedPolicies", region=region, RoleName=role_name, **page_tokens)
    documents = []
    for policy_name in inline or []:
        response = reader.call("iam", "get_role_policy", region=region, RoleName=role_name, PolicyName=policy_name)
        documents.append((f"inline:{policy_name}", _policy_document((response or {}).get("PolicyDocument"))))
    for attachment in attached or []:
        arn = attachment.get("PolicyArn")
        if not arn:
            continue
        response = reader.call("iam", "get_policy", region=region, PolicyArn=arn)
        version = ((response or {}).get("Policy") or {}).get("DefaultVersionId")
        if version:
            response = reader.call("iam", "get_policy_version", region=region, PolicyArn=arn, VersionId=version)
            documents.append((arn, _policy_document(((response or {}).get("PolicyVersion") or {}).get("Document"))))
    allows, sourced = [], []
    for policy_name, document in documents:
        statements = document.get("Statement") or []
        statements = [statements] if isinstance(statements, dict) else statements
        for entry in statements:
            if isinstance(entry, dict) and entry.get("Effect") == "Allow":
                allows.append(entry)
                sourced.append((policy_name, entry))
    wildcard = _wildcard_statements(sourced)
    action_count = len({action for entry in allows for action in _list_value(entry.get("Action")) if isinstance(action, str)})
    return {
        "inline_policy_count": len(inline) if inline is not None else None,
        "managed_policy_count": len(attached) if attached is not None else None,
        "readable_policy_count": sum(bool(doc) for _, doc in documents),
        "wildcard_statements": wildcard[:WILDCARD_LIMIT],
        "wildcard_statements_truncated": len(wildcard) > WILDCARD_LIMIT,
        "declared_allow_action_count": action_count,
        "allow_wildcard_actions": any("*" in str(action) for entry in allows for action in _list_value(entry.get("Action"))),
        "allow_wildcard_resources": any("*" in str(resource) for entry in allows for resource in _list_value(entry.get("Resource"))),
        "allow_conditions_count": sum(bool(entry.get("Condition")) for entry in allows),
        "has_permissions_boundary": bool(((role or {}).get("Role") or {}).get("PermissionsBoundary")),
    }


def _identity_permissions(reader, agent, alias, kb, region):
    agent_role = agent.get("role_arn")
    gateway_role = alias.get("gateway_role_arn")
    kb_role = (kb.get("detail") or {}).get("roleArn")
    output = []
    suggested = agent.get("suggested_role_arns", [])
    roles = list(dict.fromkeys(role for role in (kb_role, agent_role, gateway_role, *suggested) if role))
    for role in roles:
        mark = reader.mark()
        data = _role_policies(reader, region, role)
        status = "Por revisar" if data is not None else "No medido"
        output.append(_result(
            "SEG-04-M01", role, "iam-role", status,
            "Se observaron permisos declarados. Hace falta una matriz aprobada de acciones y recursos para juzgarlos."
            if data is not None else "No se pudieron consultar el rol y sus políticas.",
            reader, mark, {**(data or {}), "kb_role": role == kb_role, "agent_role": role == agent_role,
                           "gateway_role": role == gateway_role, "suggested_role": role in suggested},
            ["Las políticas declaradas no acreditan permisos efectivos de la sesión ni el resultado de condiciones."],
        ))
    if not kb_role or (agent.get("kind") not in {"knowledge_base", "gateway"} and not agent_role):
        output.append(_result(
            "SEG-04-M01", kb.get("arn"), "iam-role", "No medido",
            "No se resolvió el rol de una parte de la cadena.", reader, reader.mark(),
        ))
    return output


def evaluate_account(reader, agent, alias, kb, source, vector, parameters, *, selected=None):
    output = []
    kb_detail = kb.get("detail") or {}
    kb_arn = kb.get("arn") or kb_detail.get("knowledgeBaseArn")
    source_arn = (source or {}).get("arn")
    bucket_arn = (source or {}).get("bucket_arn")
    vector_arn = (vector or {}).get("arn")
    store_type = (vector or {}).get("type")
    region = reader.session.region_name

    def wants(*ids):
        return selected is None or not selected.isdisjoint(ids)

    if wants("RES-01-M01", "CUM-01-M01"):
        output.extend(_resource_tags(reader, kb_arn, bucket_arn, vector, parameters))
    if wants("SEG-01-M01", "SEG-06-M01", "SEG-06-M02"):
        output.extend(evaluate_crypto(reader, source, vector, parameters, selected=selected))

    if wants("SEG-02-M01"):
        # TLS policy evidence is S3 source policy. No conclusion from HTTPS availability alone.
        mark = reader.mark()
        policy = reader.call("s3", "get_bucket_policy", region=region, Bucket=bucket_arn.rsplit(":", 1)[-1]) if bucket_arn else None
        policy_doc = _policy_document((policy or {}).get("Policy"))
        coverage = _secure_transport(policy_doc, bucket_arn) if bucket_arn else []
        state = "Cumple" if len(coverage) == 2 else "Por revisar" if bucket_arn else "No medido"
        output.append(_result("SEG-02-M01", bucket_arn or vector_arn, "source-transport", state,
                              "La política exige transporte seguro para bucket y objetos." if state == "Cumple" else
                              "No se acreditó una política general de transporte para la fuente.",
                              reader, mark, {"policy_present": bool(policy_doc), "deny_non_tls_scopes": coverage},
                              ["Describe la configuración de la fuente. No prueba una transferencia ni la ruta de red."],
                              absence_codes={"NoSuchBucketPolicy"}))

    if wants("SEG-03-M01"):
        # Public access evidence on the source bucket.
        mark = reader.mark()
        bucket_name = bucket_arn.rsplit(":", 1)[-1] if bucket_arn else None
        public = reader.call("s3", "get_public_access_block", region=region, Bucket=bucket_name) if bucket_name else None
        public_status = reader.call("s3", "get_bucket_policy_status", region=region, Bucket=bucket_arn.rsplit(":", 1)[-1]) if bucket_arn else None
        acl = reader.call("s3", "get_bucket_acl", region=region, Bucket=bucket_arn.rsplit(":", 1)[-1]) if bucket_arn else None
        ownership = reader.call("s3", "get_bucket_ownership_controls", region=region, Bucket=bucket_arn.rsplit(":", 1)[-1]) if bucket_arn else None
        bucket_owner = (source or {}).get("bucket_owner_account_id") or reader.account_id
        account_block = reader.call("s3control", "get_public_access_block", region=region,
                                    AccountId=bucket_owner) if bucket_arn and bucket_owner else None
        bpab = _public_block(public)
        abpab = _public_block(account_block)
        effective_block = {k: bpab.get(k) is True or abpab.get(k) is True for k in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")}
        owner_enforced = any(x.get("ObjectOwnership") == "BucketOwnerEnforced" for x in (ownership or {}).get("OwnershipControls", {}).get("Rules", []))
        policy_public = (public_status or {}).get("PolicyStatus", {}).get("IsPublic") is True
        acl_grants = (acl or {}).get("Grants", [])
        public_acl = any(str((g.get("Grantee") or {}).get("URI", "")).endswith(("/AllUsers", "/AuthenticatedUsers")) for g in acl_grants)
        # Only call an exposure conclusive when AWS explicitly reports it or a public ACL grants it.
        if not bucket_arn or acl is None:
            status = "No medido"
        elif (policy_public and not effective_block["RestrictPublicBuckets"]) or (
            public_acl and not owner_enforced and not effective_block["IgnorePublicAcls"]
        ):
            status = "No cumple"
        elif all(effective_block.values()) and owner_enforced:
            status = "Cumple"
        else:
            status = "Por revisar"
        output.append(_result("SEG-03-M01", bucket_arn, "S3_BUCKET", status,
                              "Se contrastaron ACL, política y bloqueo público de cuenta y bucket.", reader, mark,
                              {"public_access_block": bpab, "account_public_access_block": abpab, "effective_block": effective_block,
                               "policy_public": policy_public, "acl_public_grant": public_acl, "acl_owner_enforced": owner_enforced,
                               "acl_grants_observed": len(acl_grants)}, ["La configuración no verifica acceso desde un cliente externo."],
                              absence_codes={"NoSuchBucketPolicy", "NoSuchPublicAccessBlockConfiguration",
                                             "PublicAccessBlockConfigurationNotFoundError", "OwnershipControlsNotFoundError"}))

    if wants("SEG-03-M02"):
        # Network/data access for AOSS or resource policy for S3 Vectors.
        mark = reader.mark()
        policy_ops = {"get_vector_bucket_policy", "list_security_policies", "get_security_policy",
                      "list_access_policies", "get_access_policy", "get_index"}
        vector_refs = set((vector or {}).get("evidence_refs") or [])
        network_calls = [event for event in reader.evidence if event.get("id") in vector_refs
                         and event.get("operation") in policy_ops and event.get("parameters", {}).get("type") != "encryption"]
        if store_type == "OPENSEARCH_SERVERLESS":
            net = (vector or {}).get("network_policies") or []
            data = (vector or {}).get("data_policies") or []
            principals = {p for policy in data for p in policy.get("principals", []) if isinstance(p, str)}
            public = any(policy.get("public_network") is True for policy in net)
            trusted_principals = set(parameters.get("trusted_principals") or [])
            trusted_accounts = set(parameters.get("trust_accounts") or [])
            outside = [p for p in principals if p not in trusted_principals and
                       (not p.startswith("arn:") or len(p.split(":")) < 6 or p.split(":")[4] not in trusted_accounts)]
            evidence = {"network_policy_count": len(net), "data_policy_count": len(data),
                        "public_network_configured": public, "private_endpoint_count": sum(p.get("private_endpoint_count", 0) for p in net),
                        "principal_count": len(principals), "principals_outside_configured_boundary": len(outside)}
            status = "Por revisar" if (vector or {}).get("confirmed") else "No medido"
            if status == "Por revisar" and net and principals and (trusted_accounts or trusted_principals) and not outside and (
                all(item.get("public_network") is False for item in net)
            ):
                status = "Cumple"
        elif store_type == "S3_VECTORS":
            policy = (vector or {}).get("bucket_policy")
            policy_payload = policy.get("policy", policy.get("Policy")) if isinstance(policy, dict) else policy
            policy_doc = _policy_document(policy_payload)
            statements = policy_doc.get("Statement", [])
            statements = statements if isinstance(statements, list) else [statements] if statements else []
            principals = [s.get("Principal") for s in statements]
            wildcard = any(p == "*" or (isinstance(p, dict) and any(v == "*" or (isinstance(v, list) and "*" in v) for v in p.values())) for p in principals)
            evidence = {"bucket_policy_present": bool(policy), "policy_version": policy_doc.get("Version"), "statement_count": len(statements), "wildcard_principal": wildcard, "effect_counts": {e: sum(s.get("Effect") == e for s in statements) for e in ("Allow", "Deny")}}
            status = "Por revisar" if (vector or {}).get("confirmed") else "No medido"
        else:
            evidence, status = {}, "No medido"
        output.append(_result("SEG-03-M02", vector_arn, "VECTOR_STORE", status,
                              "Se observó la configuración de acceso del almacén." if status != "No medido" else "Almacén no resuelto.",
                              reader, mark, evidence, ["La política de recurso no acredita por sí sola aislamiento de red."],
                              extra_evidence=network_calls,
                              absence_codes={"NotFoundException", "NoSuchVectorBucketPolicy"}))

    if wants("SEG-04-M01"):
        output.extend(_identity_permissions(reader, agent, alias, kb, region))

    if wants("SEG-07-M01", "SEG-07-M02"):
        output.extend(evaluate_audit(reader, bucket_arn, kb_arn, region, parameters,
                                     prefixes=(source or {}).get("prefixes"), selected=selected))

    if wants("CUM-01-M02"):
        # Existing Macie session and findings are opt-in only.
        mark = reader.mark()
        finding_count = None
        if parameters.get("opt_in_enabled"):
            macie = reader.call("macie2", "get_macie_session", region=region)
            if (macie or {}).get("status") == "ENABLED" and bucket_arn and not (source or {}).get("inventory_filter_unverified"):
                bucket = bucket_arn.split(":::")[-1]
                filters = {"resourcesAffected.s3Bucket.name": {"eq": [bucket]}, "category": {"eq": ["CLASSIFICATION"]}}
                ids = reader.pages("macie2", "list_findings", "findingIds", region=region,
                                   findingCriteria={"criterion": filters}, maxResults=100)
                if ids is not None:
                    finding_count = 0
                    prefixes = tuple((source or {}).get("prefixes") or [""])
                    for offset in range(0, len(ids), 50):
                        details = reader.call("macie2", "get_findings", region=region, findingIds=ids[offset:offset + 50])
                        for item in (details or {}).get("findings") or []:
                            key = (((item.get("resourcesAffected") or {}).get("s3Object") or {}).get("key"))
                            if isinstance(key, str) and key.startswith(prefixes):
                                finding_count += 1
        state = "Por revisar" if finding_count is not None else "No medido"
        output.append(_result("CUM-01-M02", bucket_arn, "MACIE_FINDINGS", state,
                              "Hallazgos existentes de Macie consultados." if finding_count is not None else "Ampliación desactivada o recurso/cobertura Macie no disponible.", reader, mark,
                              {"finding_count": finding_count}, ["Ausencia de hallazgos no prueba ausencia de datos sensibles."]))

    src_region = None
    if wants("CUM-02-M01", "CUM-02-M03", "CUM-06-M02"):
        # Main residency of source and vector resources.
        mark = reader.mark()
        if bucket_arn:
            bucket = bucket_arn.rsplit(":", 1)[-1]
            location = reader.call("s3", "get_bucket_location", region=region, Bucket=bucket)
            src_region = (location or {}).get("LocationConstraint") or "us-east-1" if location is not None else None
            if src_region == "EU":
                src_region = "eu-west-1"
        else:
            src_region = None
        locations = {x for x in (src_region, (vector or {}).get("region"), region) if x}
        allowed = parameters.get("allowed_regions") or []
        if not allowed or not src_region or not (vector or {}).get("region"):
            status = "Por revisar"
        else:
            status = "Cumple" if locations.issubset(set(allowed)) else "No cumple"
        output.append(_result("CUM-02-M01", bucket_arn or vector_arn, "RAG_STORAGE_LOCATIONS", status,
                              "Regiones de recursos identificados." if locations else "No se pudo identificar ubicación.", reader, mark,
                              {"source_region": src_region, "vector_region": (vector or {}).get("region"), "allowed_regions": allowed},
                              ["La región del agente no determina la ubicación física de los datos."]))

    if wants("CUM-02-M03", "CUM-06-M02"):
        output.extend(evaluate_related_retention(reader, kb_arn, source_arn, bucket_arn, region,
                                                 src_region, parameters))

    return output if selected is None else [row for row in output if row["measurement_id"] in selected]

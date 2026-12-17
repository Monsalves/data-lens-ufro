"""Configured encryption and key metadata."""


def _row(reader, mark, mid, arn, kind, status, reason, raw, extra_events=()):
    events = [*extra_events, *reader.errors(mark)]
    errors = [event for event in events if not event["ok"]]
    if errors:
        status, reason = "No medido", "No se pudo verificar toda la configuración necesaria."
    return {
        "measurement_id": mid, "resource_arn": arn, "resource_type": kind,
        "status": status, "reason": reason, "raw_evidence": raw,
        "limitations": ["La configuración predeterminada no acredita el cifrado histórico de cada objeto."],
        "error": errors or None,
        "evidence_refs": list(dict.fromkeys([event["id"] for event in extra_events if "id" in event] + reader.refs(mark))),
    }


def _key_region(key, fallback):
    return key.split(":")[3] if key.startswith("arn:") and len(key.split(":")) > 4 else fallback


def _kms(reader, key, region):
    response = reader.call("kms", "describe_key", region=_key_region(key, region), KeyId=key) if key else None
    return (response or {}).get("KeyMetadata") or {}


def _evaluate_algorithm(algorithm, key_id, metadata, policy):
    if not algorithm:
        return "Por revisar", "La configuración de cifrado observada es insuficiente."
    if key_id and (metadata.get("Enabled") is False or metadata.get("KeyState") not in {None, "Enabled"}):
        return "No cumple", "La clave asociada no está habilitada para uso."
    if policy is None:
        return "Por revisar", "Se observó cifrado. Falta un criterio criptográfico acordado."
    if policy == "any":
        return "Cumple", "Se observó cifrado en la configuración del recurso."
    if algorithm in {"AES256", "SSE-S3", "AWS_OWNED"} or metadata.get("KeyManager") == "AWS":
        return "No cumple", "El recurso usa una clave administrada por AWS y se requiere una clave del cliente."
    if metadata.get("KeyManager") == "CUSTOMER" and metadata.get("Enabled") is True and metadata.get("KeyState") == "Enabled":
        return "Cumple", "La clave asociada está habilitada y se comprobó que la administra el cliente."
    return "Por revisar", "El identificador de una clave KMS no basta para acreditar que la administra el cliente."


def evaluate_crypto(reader, source, vector, parameters, *, selected=None):
    source = source or {}
    vector = vector or {}
    bucket_arn = source.get("bucket_arn")
    bucket = bucket_arn.split(":::")[-1] if bucket_arn else None
    region = reader.session.region_name
    policy = parameters.get("crypto_policy")
    output, keys = [], {}
    inspect_storage = selected is None or not selected.isdisjoint({"SEG-01-M01", "SEG-06-M01", "SEG-06-M02"})

    if bucket and inspect_storage:
        mark = reader.mark()
        result = reader.call("s3", "get_bucket_encryption", Bucket=bucket)
        configuration = (result or {}).get("ServerSideEncryptionConfiguration") or {}
        rules = configuration.get("Rules") or []
        default = next((rule["ApplyServerSideEncryptionByDefault"] for rule in rules
                        if rule.get("ApplyServerSideEncryptionByDefault")), {})
        algorithm, key = default.get("SSEAlgorithm"), default.get("KMSMasterKeyID")
        meta = _kms(reader, key, region)
        if key:
            keys[key] = meta
        status, reason = _evaluate_algorithm(algorithm, key, meta, policy)
        output.append(_row(reader, mark, "SEG-01-M01", bucket_arn, "s3-bucket", status, reason,
                           {"algorithm": algorithm, "key_manager": meta.get("KeyManager"), "criterion": policy}))

    if vector.get("arn") and inspect_storage:
        mark = reader.mark()
        vector_config = vector.get("encryption") or {}
        policies = vector.get("encryption_policies") or []
        if vector.get("type") == "OPENSEARCH_SERVERLESS":
            key = vector.get("kms_key_arn") or next((p["kms_key_arn"] for p in policies if p.get("kms_key_arn")), None)
            algorithm = "SSE-KMS" if key else (
                "AWS_OWNED" if any(p.get("aws_owned_key") is True for p in policies) else None
            )
            relevant = {"batch_get_collection", "list_security_policies", "get_security_policy"}
        else:
            algorithm, key = vector_config.get("sseType"), vector_config.get("kmsKeyArn")
            relevant = {"get_index", "get_vector_bucket"}
        meta = _kms(reader, key, region)
        if key:
            keys[key] = meta
        status, reason = _evaluate_algorithm(algorithm, key, meta, policy)
        if not vector.get("confirmed") and status == "Cumple":
            status, reason = "Por revisar", "No se confirmó el almacén completo."
        vector_refs = set(vector.get("evidence_refs") or [])
        evidence = [
            item for item in reader.evidence if item.get("id") in vector_refs and item.get("operation") in relevant
            and item.get("parameters", {}).get("type", "encryption") == "encryption"
        ]
        kind = "bedrock-managed-storage" if vector.get("type") == "MANAGED" else "vector-store"
        output.append(_row(reader, mark, "SEG-01-M01", vector["arn"], kind, status, reason,
                           {"algorithm": algorithm, "key_manager": meta.get("KeyManager"), "criterion": policy}, evidence))

    if not output:
        output.append(_row(reader, reader.mark(), "SEG-01-M01", None, "storage", "No medido",
                           "No se resolvieron recursos de almacenamiento.", {}))

    if not keys:
        missing = any(row["status"] == "No medido" or not row["raw_evidence"].get("algorithm")
                      for row in output if row["measurement_id"] == "SEG-01-M01")
        state = "No medido" if missing else "No aplica"
        for mid in ["SEG-06-M01", *(["SEG-06-M02"] if parameters.get("opt_in_enabled") else [])]:
            output.append(_row(reader, reader.mark(), mid, None, "kms-key", state,
                               "No se identificó una clave KMS asociada en la evidencia disponible.", {}))

    for key, metadata in keys.items():
        mark = reader.mark()
        _kms(reader, key, region)
        arn = metadata.get("Arn") or key
        state, reason = _evaluate_algorithm("SSE-KMS", key, metadata, policy)
        if not metadata or not metadata.get("KeyState") or metadata.get("Enabled") is None:
            state, reason = "Por revisar", "Falta comprobar el estado de la clave asociada."
        output.append(_row(reader, mark, "SEG-06-M01", arn, "kms-key", state, reason,
                           {k: metadata[k] for k in ("KeyManager", "KeyState", "Enabled", "Origin", "MultiRegion") if k in metadata}))
        if not parameters.get("opt_in_enabled") or (selected is not None and "SEG-06-M02" not in selected):
            continue
        mark = reader.mark()
        key_region = _key_region(key, region)
        if metadata.get("KeyManager") == "AWS":
            output.append(_row(reader, mark, "SEG-06-M02", arn, "kms-key", "No aplica",
                               "AWS administra esta clave. La configuración de rotación y permisos del cliente no aplica.", {}))
            continue
        rotation = None
        supports_rotation = metadata.get("KeySpec") in {None, "SYMMETRIC_DEFAULT"} and metadata.get("Origin") in {None, "AWS_KMS"}
        if supports_rotation:
            rotation = reader.call("kms", "get_key_rotation_status", region=key_region, KeyId=key)
        key_policy = reader.call("kms", "get_key_policy", region=key_region, KeyId=key, PolicyName="default")
        grants = reader.pages("kms", "list_grants", "Grants", region=key_region, KeyId=key,
                              input_token="Marker", output_token="NextMarker")
        output.append(_row(reader, mark, "SEG-06-M02", arn, "kms-key", "Por revisar",
                           "Se observó rotación y autorización declarada. Hace falta un criterio de rotación y permisos.",
                           {"rotation_supported": supports_rotation, "rotation": (rotation or {}).get("KeyRotationEnabled"),
                            "policy_observed": key_policy is not None, "grant_count": len(grants) if grants is not None else None}))
    return output

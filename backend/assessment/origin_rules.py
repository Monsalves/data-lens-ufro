"""Reglas de medición Bedrock y S3 de origen. Solo recopila metadatos."""
from datetime import datetime, timezone
from urllib.parse import unquote, urlparse


BASE_IDS = (
    "VIS-02-M01", "VIS-03-M01", "VIS-04-M01", "VIS-05-M01",
    "CAL-02-M01", "CAL-02-M02", "CAL-04-M01", "CAL-04-M02",
    "CAL-07-M01", "CAL-07-M02", "CUM-02-M02", "CUM-06-M01",
)
OPT_IN_IDS = ("VIS-02-M02", "VIS-05-M02")
PDF_TYPES = {"application/pdf"}
PDF_SUFFIX = ".pdf"
IGNORED_STATES = {"IGNORED"}
TERMINAL_JOBS = {"COMPLETE", "FAILED"}
UNKNOWN = {"UNKNOWN"}


def _now():
    return datetime.now(timezone.utc)


def _parse_time(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _hours_since(value):
    instant = _parse_time(value)
    return round((_now() - instant).total_seconds() / 3600, 2) if instant else None


def _ref_mark(reader):
    return reader.mark() if hasattr(reader, "mark") else None


def _refs(reader, mark):
    return reader.refs(mark) if mark is not None and hasattr(reader, "refs") else []


def _errors(reader, mark):
    return reader.errors(mark) if mark is not None and hasattr(reader, "errors") else []


def _call(reader, service, operation, **params):
    return reader.call(service, operation, **params)


def _pages(reader, service, operation, key, **params):
    return reader.pages(service, operation, key, **params)


def _resource(arn, kind, source, kb):
    if arn:
        return arn, kind
    if source and source.get("id"):
        return source["id"], "bedrock-data-source"
    if kb and kb.get("id"):
        return kb["id"], "bedrock-knowledge-base"
    return None, kind


def _row(reader, mark, measurement_id, resource_arn, resource_type, status,
         reason, raw_evidence=None, limitations=None):
    errors = _errors(reader, mark)
    return {
        "measurement_id": measurement_id,
        "resource_arn": resource_arn,
        "resource_type": resource_type,
        "status": status,
        "reason": reason,
        "raw_evidence": raw_evidence or {},
        "limitations": limitations or [],
        "error": errors or None,
        "evidence_refs": _refs(reader, mark),
    }


def _bedrock_scope(reader, kb, source):
    kb_detail = (kb or {}).get("detail") or {}
    ds_detail = (source or {}).get("detail") or {}
    kb_arn = (kb or {}).get("arn") or kb_detail.get("knowledgeBaseArn")
    source_arn = (source or {}).get("arn") or ds_detail.get("dataSourceArn")
    kb_arn, _ = _resource(kb_arn, "bedrock-knowledge-base", source, kb)
    source_arn, _ = _resource(source_arn, "bedrock-data-source", source, kb)
    return kb_detail, ds_detail, kb_arn, source_arn


def _source_s3(source):
    cfg = ((source or {}).get("detail") or {}).get("dataSourceConfiguration") or {}
    s3cfg = cfg.get("s3Configuration") or {}
    arn = (source or {}).get("bucket_arn") or s3cfg.get("bucketArn")
    prefixes = (source or {}).get("prefixes") or s3cfg.get("inclusionPrefixes") or []
    bucket = arn.split(":::")[-1].split("/", 1)[0] if arn and arn.startswith("arn:") else None
    return bucket, arn, prefixes


def _jobs(reader, kb, source):
    if not kb or not source or not kb.get("id") or not source.get("id"):
        return None
    return _pages(reader, "bedrock-agent", "list_ingestion_jobs", "ingestionJobSummaries",
                  knowledgeBaseId=kb["id"], dataSourceId=source["id"], maxResults=100)


def _job_details(reader, kb, source, jobs):
    result = []
    for job in jobs or []:
        job_id = job.get("ingestionJobId")
        if not job_id:
            continue
        detail = _call(reader, "bedrock-agent", "get_ingestion_job",
                       knowledgeBaseId=kb["id"], dataSourceId=source["id"],
                       ingestionJobId=job_id)
        if detail:
            result.append(detail.get("ingestionJob") or detail)
    return result


def _object_inventory(reader, bucket, prefixes, cap=None, *, pdf_only=False):
    """List only key, size, modification time and ETag. Never fetch object bodies."""
    if not bucket:
        return None
    objects, truncated, seen = [], False, set()
    for prefix in prefixes or [""]:
        token = None
        tokens = set()
        while True:
            params = {"Bucket": bucket, "Prefix": prefix}
            if token:
                params["ContinuationToken"] = token
            page = _call(reader, "s3", "list_objects_v2", **params)
            if page is None:
                return None
            for item in page.get("Contents", []):
                key = item.get("Key", "")
                if not key or key.endswith("/") or key in seen:
                    continue
                if pdf_only and not key.lower().endswith(PDF_SUFFIX):
                    continue
                seen.add(key)
                if cap is not None and len(objects) == cap:
                    return objects, True
                objects.append({k: item[k] for k in ("Key", "Size", "LastModified", "ETag") if k in item})
            if not page.get("IsTruncated"):
                break
            token = page.get("NextContinuationToken")
            if not token or token in tokens:
                truncated = True
                break
            tokens.add(token)
    return objects, truncated


def _pdf_objects(objects):
    return [x for x in objects if x.get("Key", "").lower().endswith(PDF_SUFFIX)]


def _doc_uri(detail):
    identifier = detail.get("identifier") or {}
    s3 = identifier.get("s3") or identifier.get("s3Location") or {}
    uri = s3.get("uri") or identifier.get("uri")
    if not uri:
        return None
    parsed = urlparse(uri)
    return (parsed.netloc, unquote(parsed.path[1:])) if parsed.scheme == "s3" else (None, None)


def _doc_records(reader, kb, source):
    if not kb or not source or not kb.get("id") or not source.get("id"):
        return None
    return _pages(reader, "bedrock-agent", "list_knowledge_base_documents", "documentDetails",
                  knowledgeBaseId=kb["id"], dataSourceId=source["id"], maxResults=100)


def _window_jobs(jobs, days):
    if not days:
        return list(jobs or [])
    cutoff = _now().timestamp() - days * 86400
    selected = []
    for job in jobs or []:
        instant = _parse_time(job.get("updatedAt") or job.get("startedAt"))
        if instant and instant.timestamp() >= cutoff:
            selected.append(job)
    return selected


def _metadata_profile(parameters, kind):
    profile = parameters.get("metadata_profile") or {}
    if isinstance(profile, list):
        return profile
    values = profile.get(kind, [])
    return values if isinstance(values, list) else []


def _v02_metadata(reader, mark, kb, source, kb_detail, ds_detail, kb_arn, source_arn, params):
    profile_kb = _metadata_profile(params, "knowledge_base")
    profile_ds = _metadata_profile(params, "data_source")
    profile = {"knowledge_base": profile_kb, "data_source": profile_ds}
    if not profile_kb and not profile_ds:
        status, reason = "Por revisar", "Falta definir el perfil de metadatos exigido para KB y fuentes."
    elif not kb_detail or (source and not ds_detail):
        status, reason = ("No medido" if _errors(reader, mark) else "Por revisar"), "No se obtuvo detalle suficiente de todos los activos del alcance."
    else:
        assets = []
        for kind, obj, required in (("knowledge_base", kb_detail, profile_kb),
                                    ("data_source", ds_detail, profile_ds)):
            if obj is None:
                continue
            values = {key: obj.get(key) for key in required}
            assets.append({"type": kind, "name": obj.get("name"),
                           "attributes": values,
                           "complete": bool(required) and all(isinstance(v, str) and v.strip() for v in values.values())})
        if not assets or not all(a["complete"] for a in assets):
            status, reason = "No cumple", "Falta uno o más atributos descriptivos exigidos en el perfil configurado."
        else:
            status, reason = "Cumple", "Los atributos descriptivos exigidos están presentes en los activos consultados."
    return _row(reader, mark, "VIS-02-M01", kb_arn or source_arn,
                "bedrock-assets", status, reason,
                {"profile": profile, "assets": [
                    {"type": "knowledge_base", "id": (kb or {}).get("id"), "name": kb_detail.get("name"),
                     "description": kb_detail.get("description")} if kb_detail else {},
                    {"type": "data_source", "id": (source or {}).get("id"), "name": ds_detail.get("name"),
                     "description": ds_detail.get("description")} if ds_detail else {},
                ]}, ["La presencia de texto no verifica la veracidad ni la calidad semántica de las descripciones."])


def _v03(reader, mark, agent, alias, kb, source, vector):
    if agent.get("kind") == "knowledge_base":
        return _row(reader, mark, "VIS-03-M01", kb.get("arn"), "rag-route", "No aplica",
                    "La selección directa evalúa la base y sus fuentes. La ruta requiere un agente seleccionado.")
    if agent.get("kind") in {"harness", "runtime"}:
        verified = agent.get("association_status") == "aws_configuration"
        resolved = bool(source and source.get("detail"))
        status = "Cumple" if verified and resolved else "Por revisar"
        reason = (
            "La configuración de AWS liga el Harness al Gateway, al conector y a la base administrada."
            if verified and resolved else
            "El vínculo del Runtime con el Gateway fue declarado por el operador." if not verified else
            "Se verificó el vínculo con la base administrada. Falta resolver una fuente de datos."
        )
        return _row(reader, mark, "VIS-03-M01", kb.get("arn"), "agentcore-rag-route", status, reason, {
            "association_status": agent.get("association_status"),
            "agent_arn": agent.get("arn"), "gateway_arn": alias.get("gateway_arn"),
            "connector_tools": kb.get("connector_tools"), "knowledge_base_id": kb.get("id"),
            "source_id": (source or {}).get("id"), "source_type": (source or {}).get("type"),
            "source_bucket_arn": (source or {}).get("bucket_arn"),
        }, ["La topología describe configuración disponible. No prueba que el agente haya usado la base."])
    path = [
        {"edge": "agent-alias", "verified": bool(agent and alias and alias.get("id"))},
        {"edge": "alias-knowledge-base", "verified": bool(alias and kb and kb.get("id"))},
        {"edge": "knowledge-base-data-source", "verified": bool(kb and source and source.get("id"))},
        {"edge": "knowledge-base-vector-store", "verified": bool(kb and vector and vector.get("confirmed"))},
        {"edge": "data-source-s3", "verified": bool(source and source.get("bucket_arn"))},
    ]
    if all(item["verified"] for item in path):
        status, reason = "Cumple", "Las asociaciones configuradas de la ruta consultada se resolvieron."
    elif _errors(reader, mark):
        status, reason = "No medido", "Una o más asociaciones no se pudieron consultar."
    elif not agent or not alias or not kb:
        status, reason = "Por revisar", "La topología recibida no contiene la ruta agente, alias y KB completa."
    else:
        status, reason = "Por revisar", "La ruta presenta vínculos o recursos sin resolver."
    return _row(reader, mark, "VIS-03-M01", (kb or {}).get("arn"),
                "rag-route", status, reason,
                {"path": path, "vector_type": (vector or {}).get("type"),
                 "vector_arn": (vector or {}).get("arn"),
                 "source_bucket_arn": (source or {}).get("bucket_arn")},
                ["La ruta refleja asociaciones configuradas. No prueba que se haya ejecutado una ingesta o transferencia."])


def _v04(reader, mark, kb, source, kb_detail, ds_detail, kb_arn, source_arn):
    kb_cfg = kb_detail.get("knowledgeBaseConfiguration") or {}
    vec_cfg = kb_cfg.get("vectorKnowledgeBaseConfiguration") or kb_cfg.get("managedKnowledgeBaseConfiguration") or {}
    ingestion = ds_detail.get("vectorIngestionConfiguration") or {}
    chunking = ingestion.get("chunkingConfiguration")
    parsing = ingestion.get("parsingConfiguration")
    if parsing:
        foundation = parsing.get("bedrockFoundationModelConfiguration") or {}
        automation = parsing.get("bedrockDataAutomationConfiguration") or {}
        parsing = {
            "strategy": parsing.get("parsingStrategy"),
            "model_arn": foundation.get("modelArn"),
            "modality": foundation.get("parsingModality") or automation.get("parsingModality"),
        }
    custom = ingestion.get("customTransformationConfiguration")
    emb = vec_cfg.get("embeddingModelArn") or vec_cfg.get("embeddingModelType")
    stages = {
        "embedding_model": {"configured": bool(emb), "value": emb},
        "chunking": {"configured": chunking is not None, "value": chunking},
        "parsing": {"configured": parsing is not None, "value": parsing},
        "custom_transformation": {"configured": custom is not None, "value": custom},
    }
    applicable = ["embedding_model", "chunking", "parsing", "custom_transformation"]
    missing = [name for name in applicable if not stages[name]["configured"]]
    if _errors(reader, mark):
        status, reason = "No medido", "No se pudo obtener toda la configuración de transformación."
    elif not kb_detail or not ds_detail:
        status, reason = "No medido", "Falta el detalle de la KB o de la fuente."
    elif missing:
        status, reason = "Por revisar", "La respuesta no informa una o más etapas o valores predeterminados aplicables."
    else:
        status, reason = "Cumple", "Se identificaron las etapas configuradas que informa Bedrock."
    return _row(reader, mark, "VIS-04-M01", source_arn or kb_arn,
                "bedrock-ingestion-configuration", status, reason,
                {"stages": stages, "observed": len(applicable) - len(missing), "applicable": len(applicable)},
                ["No evalúa calidad del modelo de embeddings ni código ejecutado por transformaciones personalizadas."])


def _jobs_metrics(reader, kb, source, parameters, *, read_details=True):
    jobs_mark = _ref_mark(reader)
    jobs = _jobs(reader, kb, source)
    if jobs is None:
        return None, None, None, jobs_mark, _ref_mark(reader)
    window = _window_jobs(jobs, parameters.get("observation_window_days"))
    details_mark = _ref_mark(reader)
    details = _job_details(reader, kb, source, window) if read_details else []
    return jobs, window, details, jobs_mark, details_mark


def _job_measurements(reader, mark, details_mark, source_arn, source, kb, all_jobs, jobs, details, parameters, *, read_documents=True):
    error = _errors(reader, mark)
    if jobs is None:
        status = "No medido" if error else "Por revisar"
        reason = "El historial de ingestas no se obtuvo para la fuente."
        rows = [
            _row(reader, mark, "VIS-05-M01", source_arn, "bedrock-data-source", status, reason),
            _row(reader, mark, "CAL-02-M01", source_arn, "bedrock-data-source", status, reason),
            _row(reader, mark, "CAL-07-M01", source_arn, "bedrock-data-source", status, reason),
            _row(reader, mark, "CAL-07-M02", source_arn, "bedrock-data-source", status, reason),
        ]
        if read_documents:
            rows.extend(_document_metrics(reader, mark, source_arn, source, kb, None, None, parameters))
        return rows

    rows = []
    jobs = jobs or []
    if not jobs and not parameters.get("require_audit"):
        hist_status, hist_reason = "Por revisar", "No se observan jobs y no se indicó si la fuente debe actualizarse periódicamente."
    elif parameters.get("require_audit") and not error:
        hist_status, hist_reason = ("Cumple" if jobs else "No cumple"), "Se revisó el historial de ingesta requerido."
    else:
        hist_status, hist_reason = "Cumple", "El historial de jobs de ingesta está disponible."
    rows.append(_row(reader, mark, "VIS-05-M01", source_arn, "bedrock-data-source",
                     hist_status, hist_reason,
                     {"jobs_in_window": len(jobs), "observation_window_days": parameters.get("observation_window_days"),
                      "jobs": [{"id": j.get("ingestionJobId"), "status": j.get("status"),
                                "started_at": j.get("startedAt"), "updated_at": j.get("updatedAt")} for j in jobs]}))

    complete = [j for j in jobs if j.get("status") == "COMPLETE"]
    latest = max(complete, key=lambda j: _parse_time(j.get("updatedAt")).timestamp()
                 if _parse_time(j.get("updatedAt")) else 0, default=None)
    age = _hours_since(latest.get("updatedAt")) if latest else None
    target = parameters.get("sync_interval_hours")
    if latest is None:
        age_status, age_reason = ("No medido" if error else "Por revisar"), "No hay una última ingesta COMPLETE observada en la ventana."
    elif target is None:
        age_status, age_reason = "Por revisar", "Se obtuvo la antigüedad, pero falta la cadencia acordada para interpretarla."
    elif age is None:
        age_status, age_reason = "Por revisar", "La API no informó una fecha de actualización para la última ingesta completa."
    else:
        age_status = "No cumple" if age > target else "Cumple"
        age_reason = "La última ingesta completa supera la cadencia acordada." if age > target else "La última ingesta completa está dentro de la cadencia acordada."
    rows.append(_row(reader, mark, "CAL-02-M01", source_arn, "bedrock-data-source",
                     age_status, age_reason,
                     {"last_complete_updated_at": latest.get("updatedAt") if latest else None,
                      "age_hours": age, "sync_interval_hours": target,
                      "documents_failed": ((latest or {}).get("statistics") or {}).get("numberOfDocumentsFailed")},
                     ["updatedAt aproxima el fin del job. No determina cuándo cambió el documento."]))

    if read_documents:
        rows.extend(_document_metrics(reader, mark, source_arn, source, kb, jobs, latest, parameters))

    terminal_states = TERMINAL_JOBS | ({"STOPPED"} if parameters.get("include_stopped") else set())
    terminal = [j for j in jobs if j.get("status") in terminal_states]
    succeeded = sum(j.get("status") == "COMPLETE" for j in terminal)
    failed = sum(j.get("status") == "FAILED" for j in terminal)
    stopped = sum(j.get("status") == "STOPPED" for j in jobs)
    if not terminal:
        rate, rate_status, rate_reason = None, "Por revisar", "No hay ejecuciones COMPLETE o FAILED en la ventana."
    else:
        rate = round(100 * succeeded / len(terminal), 2)
        goal = parameters.get("job_success_target")
        rate_status = ("Por revisar" if goal is None else
                       ("No cumple" if succeeded / len(terminal) < goal else "Cumple"))
        rate_reason = ("Se informa la tasa sin un objetivo de éxito acordado." if goal is None else
                       ("La tasa observada está bajo el objetivo acordado." if succeeded / len(terminal) < goal else
                        "La tasa observada alcanza el objetivo acordado."))
    rows.append(_row(reader, mark, "CAL-07-M01", source_arn, "bedrock-data-source",
                     rate_status, rate_reason,
                     {"complete": succeeded, "failed": failed, "stopped": stopped,
                      "active_or_other": len(jobs) - succeeded - failed - stopped,
                      "terminal_denominator": len(terminal), "success_rate_percent": rate,
                      "target": parameters.get("job_success_target")}))
    rows.append(_job_error_metrics(reader, details_mark, source_arn, jobs, details, parameters))
    return rows


def _document_metrics(reader, mark, source_arn, source, kb, jobs, latest, parameters):
    bucket, bucket_arn, prefixes = _source_s3(source)
    if (source or {}).get("inventory_filter_unverified"):
        reason = "La fuente administrada tiene filtros adicionales. Falta un inventario que respete el alcance completo."
        return [_row(reader, mark, mid, bucket_arn or source_arn, "s3-prefix", "No medido", reason)
                for mid in ("CAL-02-M02", "CAL-04-M01", "CAL-04-M02")]
    inventory_mark = _ref_mark(reader)
    inventory = _object_inventory(reader, bucket, prefixes) if bucket else None
    inventory_errors = _errors(reader, inventory_mark)
    objects, truncated = inventory if inventory is not None else (None, False)
    candidates = _pdf_objects(objects or [])
    docs_mark = _ref_mark(reader)
    doc_rows = _doc_records(reader, kb, source)
    docs_errors = _errors(reader, docs_mark)
    docs = doc_rows or []
    prefix_set = tuple(prefixes or [""])
    docs_by_key = {}
    for item in docs:
        parsed_bucket, key = _doc_uri(item) or (None, None)
        if parsed_bucket == bucket and key and reader.object_key_startswith(key, prefix_set):
            docs_by_key[key] = item
    latest_time = _parse_time((latest or {}).get("updatedAt"))
    changed = [item for item in candidates
               if _parse_time(item.get("LastModified")) and latest_time and
               _parse_time(item["LastModified"]) > latest_time]
    unknown_docs = [item for item in candidates if item["Key"] not in docs_by_key]

    if objects is None or doc_rows is None:
        status = "No medido" if inventory_errors or docs_errors else "Por revisar"
        reason = "No se pudo completar el inventario de origen y los estados por URI."
        raw = {"inventory_count": None, "document_state_count": None,
               "truncated": truncated}
    else:
        status = "Por revisar"
        reason = "Los cambios recientes son candidatos a revisar; la fecha de modificación no prueba desincronización."
        raw = {"eligible_pdf_count": len(candidates), "listed_object_count": len(objects),
               "changes_after_last_complete": len(changed),
               "unknown_state_count": len(unknown_docs), "truncated": truncated}
    rows = [_row(reader, mark, "CAL-02-M02", bucket_arn or source_arn,
                  "s3-prefix", status, reason, raw,
                  ["Solo se listan claves y metadatos. LastModified no prueba la versión incorporada."])]

    expected = {x["Key"] for x in candidates}
    observed = {}
    for key, item in docs_by_key.items():
        if key in expected:
            observed[key] = item
    conclusive = sum(item.get("status") in {"INDEXED", "PARTIALLY_INDEXED", "FAILED", "NOT_FOUND"} for item in observed.values())
    indexed = sum(item.get("status") == "INDEXED" for item in observed.values())
    if objects is None or doc_rows is None:
        cstatus, creason = ("No medido" if inventory_errors or docs_errors else "Por revisar"), "No se pudo reconciliar el universo de documentos con los estados Bedrock."
    elif not candidates:
        cstatus, creason = "Por revisar", "El prefijo no produjo PDFs elegibles en la muestra consultada."
    elif conclusive == 0:
        cstatus, creason = "Por revisar", "No hay estados concluyentes para los PDFs elegibles."
    else:
        target = parameters.get("indexing_target")
        ratio = indexed / conclusive
        complete_universe = not truncated and conclusive == len(candidates)
        cstatus = ("Por revisar" if target is None or not complete_universe else
                   ("No cumple" if ratio < target else "Cumple"))
        creason = ("Se informa la cobertura sin el objetivo acordado." if target is None else
                   ("La cobertura observada está bajo el objetivo acordado." if ratio < target else
                    "La cobertura observada alcanza el objetivo acordado."))
        if not complete_universe:
            creason = "El inventario o los estados están incompletos; no se compara la cobertura con el objetivo."
    rows.append(_row(reader, mark, "CAL-04-M01", bucket_arn or source_arn,
                     "s3-prefix", cstatus, creason,
                     {"eligible_documents": len(candidates) if objects is not None else None,
                      "conclusive_documents": conclusive if doc_rows is not None else None,
                      "indexed_documents": indexed if doc_rows is not None else None,
                      "coverage_percent": round(100 * conclusive / len(candidates), 2) if candidates else None,
                      "indexing_percent": round(100 * indexed / conclusive, 2) if conclusive else None,
                      "unknown_state_documents": len(unknown_docs),
                      "document_states": {state: sum(item.get("status") == state for item in observed.values())
                                          for state in {item.get("status") or "UNKNOWN" for item in observed.values()}},
                      "truncated": truncated},
                     ["La ausencia de una fila no prueba que el documento no esté indexado.",
                      "INDEXED no mide fidelidad del contenido recuperado."]))

    state_counts = {}
    for item in observed.values():
        state = item.get("status") or "UNKNOWN"
        state_counts[state] = state_counts.get(state, 0) + 1
    if doc_rows is None:
        dstatus, dreason = ("No medido" if docs_errors else "Por revisar"), "No se obtuvo distribución de estados documentales."
    elif state_counts:
        dstatus, dreason = "Cumple", "Se reporta la distribución de estados observados sin puntuarla otra vez."
    else:
        dstatus, dreason = "Por revisar", "No se observan estados documentales para los PDFs de la muestra."
    rows.append(_row(reader, mark, "CAL-04-M02", bucket_arn or source_arn,
                     "s3-prefix", dstatus, dreason,
                     {"state_counts": state_counts, "ignored": state_counts.get("IGNORED", 0),
                      "sampled_pdf_count": len(candidates), "truncated": truncated},
                     ["Los estados son diagnósticos de CAL-04 y no se agregan como otra tasa."]))
    return rows


def _job_error_metrics(reader, mark, source_arn, jobs, details, parameters):
    stats = []
    for job in details or []:
        state = job.get("status")
        stat = job.get("statistics") or {}
        failed = stat.get("numberOfDocumentsFailed")
        scanned = stat.get("numberOfDocumentsScanned")
        stats.append({"id": job.get("ingestionJobId"), "status": state,
                      "failed": failed, "scanned": scanned,
                      "failure_reason_count": len(job.get("failureReasons") or [])})
    with_stats = [x for x in stats if x["failed"] is not None]
    total_failed = sum(x["failed"] for x in with_stats)
    tolerance = parameters.get("tolerable_document_errors")
    if not stats or not with_stats:
        status = "No medido" if _errors(reader, mark) else "Por revisar"
        reason = "No hay estadísticas de fallos disponibles; la ausencia no equivale a cero."
    elif tolerance is not None and total_failed > tolerance:
        status, reason = "No cumple", "Los fallos documentales superan la tolerancia acordada."
    else:
        status = "Por revisar" if tolerance is None else "Cumple"
        reason = "Se muestran fallos documentales sin imponer tolerancia." if tolerance is None else "Los fallos documentales están dentro de la tolerancia acordada."
    return _row(reader, mark, "CAL-07-M02", source_arn, "bedrock-data-source",
                status, reason,
                {"jobs_with_statistics": len(with_stats), "jobs_observed": len(stats),
                 "failed_documents_total": total_failed if with_stats else None,
                 "tolerable_document_errors": tolerance, "jobs": stats},
                ["Fallo del documento se conserva separado del estado terminal del job."])


def _replication(reader, mark, source_arn, bucket, prefixes, parameters):
    if not bucket:
        return _row(reader, mark, "CUM-02-M02", source_arn, "s3-source",
                    "Por revisar", "La topología no identifica el bucket de origen.")
    response = _call(reader, "s3", "get_bucket_replication", Bucket=bucket)
    if response is None:
        return _row(reader, mark, "CUM-02-M02", source_arn, "s3-bucket",
                    "No medido", "No se obtuvo la configuración de replicación.")
    rules = (response.get("ReplicationConfiguration") or {}).get("Rules") or []
    prefix_set = prefixes or [""]
    applicable = []
    for rule in rules:
        filt = rule.get("Filter") or {}
        prefix = filt.get("Prefix", "")
        tag = filt.get("Tag")
        if any(prefix.startswith(p) or p.startswith(prefix) for p in prefix_set) or tag:
            applicable.append(rule)
    allowed = parameters.get("allowed_regions") or []
    observed, errors = [], []
    for rule in applicable:
        destination = (rule.get("Destination") or {}).get("Bucket")
        region = None
        if destination:
            dest_bucket = destination.split(":::")[-1].split("/", 1)[0]
            loc = _call(reader, "s3", "get_bucket_location", Bucket=dest_bucket)
            if loc is None:
                errors.append({"code": reader.last_error() if hasattr(reader, "last_error") else "lookup_failed",
                               "destination": destination})
            else:
                region = loc.get("LocationConstraint") or "us-east-1"
                if region == "EU":
                    region = "eu-west-1"
        observed.append({"id": rule.get("ID"), "status": rule.get("Status"),
                         "destination": destination, "destination_region": region,
                         "filter_prefix": (rule.get("Filter") or {}).get("Prefix")})
    if errors:
        status, reason = "No medido", "No se pudo resolver la región de uno o más destinos."
    elif not applicable:
        status, reason = "Por revisar", "No hay reglas aplicables observadas. La ausencia de replicación no es por sí sola un fallo de residencia."
    elif not allowed:
        status, reason = "Por revisar", "Se encontraron destinos configurados, pero falta la lista de regiones permitidas."
    elif any(x["status"] == "Enabled" and x["destination_region"] and x["destination_region"] not in allowed for x in observed):
        status, reason = "No cumple", "Una regla habilitada apunta a una región fuera de la lista configurada."
    else:
        status, reason = "Cumple", "Los destinos habilitados con región resuelta están dentro de la lista configurada."
    return _row(reader, mark, "CUM-02-M02", source_arn, "s3-replication",
                status, reason,
                {"applicable_rule_count": len(applicable), "rules": observed,
                 "allowed_regions": allowed},
                ["La configuración no prueba que los objetos se hayan replicado."])


def _retention(reader, mark, source_arn, bucket, prefixes, parameters):
    if not bucket:
        return _row(reader, mark, "CUM-06-M01", source_arn, "s3-source",
                    "Por revisar", "La topología no identifica el bucket de origen.")
    lifecycle = _call(reader, "s3", "get_bucket_lifecycle_configuration", Bucket=bucket)
    versioning = _call(reader, "s3", "get_bucket_versioning", Bucket=bucket)
    lock = _call(reader, "s3", "get_object_lock_configuration", Bucket=bucket)
    errors = _errors(reader, mark)
    error_codes = {e.get("code") for e in errors}
    lifecycle_missing = "NoSuchLifecycleConfiguration" in error_codes
    lock_missing = "ObjectLockConfigurationNotFoundError" in error_codes
    unexpected_errors = [e for e in errors if e.get("code") not in {
        "NoSuchLifecycleConfiguration", "ObjectLockConfigurationNotFoundError"}]
    if lifecycle is None and versioning is None and lock is None and not errors:
        return _row(reader, mark, "CUM-06-M01", source_arn, "s3-bucket",
                    "No medido", "No se obtuvo información de conservación o versionado.")
    rules = (lifecycle or {}).get("Rules") or []
    prefix_set = prefixes or [""]
    applicable = []
    for rule in rules:
        filt = rule.get("Filter") or {}
        rule_prefix = filt.get("Prefix", "")
        and_filter = filt.get("And") or {}
        has_nonprefix_filter = bool(filt.get("Tag") or and_filter.get("Tags"))
        effective_prefix = and_filter.get("Prefix", rule_prefix)
        if any(p.startswith(effective_prefix) or effective_prefix.startswith(p) for p in prefix_set):
            applicable.append({"rule": rule, "effective_prefix": effective_prefix,
                               "nonprefix_filter": has_nonprefix_filter})
    minimum = parameters.get("retention_min_days")
    maximum = parameters.get("retention_max_days")
    expirations = []
    covering_prefixes = set()
    for entry in applicable:
        rule = entry["rule"]
        exp = rule.get("Expiration") or {}
        noncurrent = rule.get("NoncurrentVersionExpiration") or {}
        expirations.append({"id": rule.get("ID"), "status": rule.get("Status"),
                            "prefix": entry["effective_prefix"],
                            "tag_filtered": entry["nonprefix_filter"],
                            "expiration_days": exp.get("Days"),
                            "expiration_date_configured": bool(exp.get("Date")),
                            "noncurrent_version_days": noncurrent.get("NoncurrentDays"),
                            "expired_object_delete_marker": exp.get("ExpiredObjectDeleteMarker")})
        if rule.get("Status") == "Enabled" and not entry["nonprefix_filter"] and (
                exp.get("Days") is not None or exp.get("Date")):
            for requested in prefix_set:
                if requested.startswith(entry["effective_prefix"]):
                    covering_prefixes.add(requested)
    bad_min = [x for x in expirations if x["status"] == "Enabled" and x["expiration_days"] is not None and minimum is not None and x["expiration_days"] < minimum]
    bad_max = [x for x in expirations if x["status"] == "Enabled" and x["expiration_days"] is not None and maximum is not None and x["expiration_days"] > maximum]
    version_status = (versioning or {}).get("Status")
    if bad_min or bad_max:
        status, reason = "No cumple", "Una regla de expiración activa está fuera del plazo configurado."
    elif unexpected_errors:
        status, reason = "No medido", "Faltan respuestas de una o más consultas de conservación."
    elif maximum is not None and (lifecycle is None or any(p not in covering_prefixes for p in prefix_set)):
        status, reason = "Por revisar", "No hay una regla activa de expiración con plazo comprobable que cubra todos los prefijos configurados."
    elif lifecycle_missing and minimum is not None:
        status, reason = "Por revisar", "El bucket no informa configuración lifecycle; no puede comprobarse el plazo mínimo de conservación."
    elif lock_missing and parameters.get("require_object_lock"):
        status, reason = "Por revisar", "No se informa configuración Object Lock para comprobar la retención requerida."
    elif minimum is None and maximum is None:
        status, reason = "Por revisar", "Se consultó lifecycle y versionado, pero faltan plazos de conservación acordados."
    elif parameters.get("require_versioning") and version_status != "Enabled":
        status, reason = "No cumple", "El versionado exigido no está habilitado."
    else:
        status, reason = "Cumple", "La configuración observada satisface los plazos y requisitos especificados."
    lock_cfg = (lock or {}).get("ObjectLockConfiguration") or {}
    return _row(reader, mark, "CUM-06-M01", source_arn, "s3-bucket",
                status, reason,
                {"lifecycle_rules": expirations, "versioning_status": version_status,
                 "object_lock_enabled": lock_cfg.get("ObjectLockEnabled"),
                 "default_retention": ((lock_cfg.get("Rule") or {}).get("DefaultRetention")),
                 "retention_min_days": minimum, "retention_max_days": maximum,
                 "require_versioning": parameters.get("require_versioning")},
                ["Las reglas describen configuración. No prueban su ejecución ni retención objeto por objeto."])


def _v02_documents(reader, mark, source_arn, source):
    bucket, bucket_arn, prefixes = _source_s3(source)
    scope = bucket_arn or source_arn
    if (source or {}).get("inventory_filter_unverified"):
        return _row(reader, mark, "VIS-02-M02", scope, "s3-prefix", "No medido",
                    "Quedan filtros de la fuente sin resolver.")
    inventory = _object_inventory(reader, bucket, prefixes)
    if inventory is None:
        return _row(reader, mark, "VIS-02-M02", scope, "s3-prefix", "No medido",
                    "No se obtuvo el inventario de objetos elegibles.")
    objects, truncated = inventory
    exclusions = source.get("exclusions", [])
    keys = {row["Key"] for row in objects if not reader.object_key_startswith(row["Key"], exclusions)}
    candidates = {key for key in keys if key.lower().endswith(PDF_SUFFIX)}
    matched = sum(f"{key}.metadata.json" in keys for key in candidates)
    complete = not truncated and not source.get("metadata_files_prefix")
    return _row(reader, mark, "VIS-02-M02", scope, "s3-prefix", "Por revisar" if complete else "No medido",
                "Se observó la coincidencia de nombres de archivos." if complete else
                "El inventario o la ubicación de archivos de metadatos está incompleto.",
                {"eligible_pdfs": len(candidates) if complete else None, "matched_documents": matched,
                 "coverage_pct": 100 * matched / len(candidates) if complete and candidates else None,
                 "truncated": truncated},
                ["La coincidencia corresponde al nombre exacto y no acredita el contenido del archivo."])


def _v05_logs(reader, mark, source_arn, source, kb, parameters):
    if not parameters.get("opt_in_enabled"):
        return _row(reader, mark, "VIS-05-M02", source_arn, "bedrock-data-source",
                    "No medido", "Ampliación opt-in desactivada.", {"opt_in_enabled": False})
    if not parameters.get("require_audit"):
        return _row(reader, mark, "VIS-05-M02", source_arn, "bedrock-data-source",
                    "Por revisar", "Falta indicar qué entregas y alertas se requieren para esta fuente.")
    sources = _pages(reader, "logs", "describe_delivery_sources", "deliverySources")
    deliveries = _pages(reader, "logs", "describe_deliveries", "deliveries")
    groups = _pages(reader, "logs", "describe_log_groups", "logGroups")
    alarms = _pages(reader, "cloudwatch", "describe_alarms", "MetricAlarms",
                    input_token="NextToken", output_token="NextToken")
    errors = _errors(reader, mark)
    source_arn = (source or {}).get("arn") or source_arn
    kb_arn = (kb or {}).get("arn") or ((kb or {}).get("detail") or {}).get("knowledgeBaseArn")
    target_arns = {x for x in (source_arn, kb_arn) if x}
    target_ids = {(source or {}).get("id"), (kb or {}).get("id")}
    target_ids.discard(None)
    linked_sources = [x for x in (sources or []) if target_arns.intersection(x.get("resourceArns") or [])]
    linked_names = {x.get("name") or x.get("deliverySourceName") for x in linked_sources}
    linked_deliveries = [x for x in (deliveries or [])
                         if x.get("deliverySourceName") in linked_names and x.get("deliveryDestinationArn")]
    destination_arns = {x.get("deliveryDestinationArn") for x in linked_deliveries}
    linked_groups = [x for x in (groups or [])
                     if x.get("arn") in destination_arns or x.get("logGroupArn") in destination_arns
                     or any(x.get("logGroupName") and d and x["logGroupName"] in d for d in destination_arns)]
    alarm_dimensions = []
    for alarm in alarms or []:
        dimensions = alarm.get("Dimensions") or []
        if any(d.get("Value") in target_arns | target_ids for d in dimensions):
            alarm_dimensions.append({"name": alarm.get("AlarmName"), "enabled": alarm.get("ActionsEnabled"),
                                     "has_actions": bool(alarm.get("AlarmActions"))})
    if errors:
        status, reason = "No medido", "Una o más consultas de logs o alarmas no se pudieron completar."
    elif not linked_sources or not linked_deliveries:
        status, reason = "Por revisar", "No se encontró una fuente de entrega con destino configurado vinculada al recurso."
    elif parameters.get("require_alarm") and not any(a["enabled"] and a["has_actions"] for a in alarm_dimensions):
        status, reason = "No cumple", "La alarma requerida debe vincularse al recurso, estar habilitada y tener acciones configuradas."
    else:
        status, reason = "Cumple", "Se observan entregas vinculadas; las alertas se muestran solo si están asociadas al recurso."
    return _row(reader, mark, "VIS-05-M02", source_arn, "bedrock-data-source",
                status, reason,
                {"linked_delivery_sources": [{"name": x.get("name"), "log_type": x.get("logType")} for x in linked_sources],
                 "association_scope": "data_source" if source else "knowledge_base",
                 "linked_deliveries": [{"source": x.get("deliverySourceName"),
                                        "destination": x.get("deliveryDestinationArn")} for x in linked_deliveries],
                 "linked_log_groups": [{"name": x.get("logGroupName"), "retention_days": x.get("retentionInDays")} for x in linked_groups],
                 "linked_alarms": alarm_dimensions},
                ["No se leen mensajes ni se prueba entrega real de logs o notificaciones."])


def evaluate_origin(reader, agent, alias, kb, source, vector, parameters, *, selected=None):
    """Evalúa únicamente los grupos de mediciones elegidos."""
    params = parameters or {}
    rows = []
    def wants(*ids):
        return selected is None or not selected.isdisjoint(ids)

    kb_detail, ds_detail, kb_arn, source_arn = _bedrock_scope(reader, kb, source)
    if wants("VIS-02-M01"):
        rows.append(_v02_metadata(reader, _ref_mark(reader), kb, source, kb_detail, ds_detail,
                                  kb_arn, source_arn, params))
    if wants("VIS-03-M01"):
        rows.append(_v03(reader, _ref_mark(reader), agent, alias, kb, source, vector or {}))
    if wants("VIS-04-M01"):
        rows.append(_v04(reader, _ref_mark(reader), kb, source, kb_detail, ds_detail, kb_arn, source_arn))

    read_documents = wants("CAL-02-M02", "CAL-04-M01", "CAL-04-M02")
    if wants("VIS-05-M01", "CAL-02-M01", "CAL-02-M02", "CAL-07-M01", "CAL-07-M02"):
        jobs, window_jobs, details, jobs_mark, details_mark = _jobs_metrics(
            reader, kb, source, params, read_details=wants("CAL-07-M02"),
        )
        rows.extend(_job_measurements(reader, jobs_mark, details_mark, source_arn, source, kb,
                                      jobs, window_jobs, details, params, read_documents=read_documents))
    elif read_documents:
        rows.extend(_document_metrics(reader, _ref_mark(reader), source_arn, source, kb, None, None, params))
    bucket, bucket_arn, prefixes = _source_s3(source)
    if wants("CUM-02-M02"):
        rows.append(_replication(reader, _ref_mark(reader), source_arn, bucket, prefixes, params))
    if wants("CUM-06-M01"):
        rows.append(_retention(reader, _ref_mark(reader), source_arn, bucket, prefixes, params))
    if wants("VIS-02-M02"):
        rows.append(_v02_documents(reader, _ref_mark(reader), source_arn, source))
    if wants("VIS-05-M02"):
        rows.append(_v05_logs(reader, _ref_mark(reader), source_arn, source, kb, params))
    return rows if selected is None else [row for row in rows if row["measurement_id"] in selected]

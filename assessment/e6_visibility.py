"""Responsibility and visibility of the resources and PDF sources in E5."""
from .account_rules import _tag_map, _tags
from .e6_model import NA, PARTIAL, SAMPLE_LIMIT, Probe, unique
from .e6_documents import classify_inventory, document_ref

OWNER_KEYS = {"owner", "dataowner", "team", "responsable", "propietario", "equipo", "steward"}


def tag_keys(p, resource):
    arn, kind, region = resource["arn"], resource["type"], resource["region"]
    service = resource["service"]
    if kind == "s3_bucket":
        payload, issue = p.api("s3", "get_bucket_tagging", region=region, Bucket=resource["name"],
                               absent=("NoSuchTagSet", "NoSuchTagSetError"))
    else:
        payload, issue = p.api(service, "list_tags_for_resource", region=region, resourceArn=arn)
    return (sorted(k for k in _tag_map(_tags(payload)) if isinstance(k, str))
            if payload is not None or issue == "ABSENT_CONFIRMED" else None), issue


def responsibility(scan, ref):
    p = Probe(scan, [ref])
    resource = scan.resources[ref]
    keys, issue = tag_keys(p, resource)
    custom = [k for k in keys if not k.lower().startswith("aws:")] if keys is not None else None
    hints = [{"key": k, "value": None, "match_reason": "nombre de clave indicativo"}
             for k in custom or [] if "".join(c for c in k.lower() if c.isalnum()) in OWNER_KEYS]
    count = p.add("custom_tag_count", len(custom) if custom is not None else None, issue=issue)
    p.unit("RES-01-M01", {"resource_ref": ref, "tags": None,
                         "aws_generated_tag_keys": [k for k in keys if k.lower().startswith("aws:")] if keys is not None else None,
                         "custom_tag_keys": custom, "custom_tag_count": count,
                         "ownership_candidates": hints if custom is not None else None,
                         "tag_support": True, "tags_read": custom is not None},
           identity=ref, limitations=["La clave de etiqueta es un indicio y requiere confirmar la responsabilidad.",
                                       "Valores de tags omitidos por privacidad."])


def metadata(scan, ref, description, *, supported=True, observed=True, refs=()):
    p = Probe(scan, [ref], *refs)
    present = bool(description) if observed and supported else None
    p.add("additional_present_count", int(present) if present is not None else None,
          status=NA if not supported else None, issue="UNSUPPORTED_CAPABILITY" if not supported else None)
    p.unit("VIS-02-M01", {"resource_ref": ref, "field_support": ["description"] if supported else [],
                         "basic_fields": ["name", "type", "status"] if supported else ["name", "type"],
                         "optional_fields": [{"key": "description", "present": present, "value_preview": None,
                                              "origin": "unknown"}] if supported else [],
                         "additional_present_count": int(present) if present is not None else None, "sample": None},
           identity=ref, limitations=["El texto descriptivo se omite. Su presencia solo indica contexto adicional."])


def inventory(p, source):
    if not source or not source.get("bucket_arn"):
        return None, None, "OUT_OF_SCOPE"
    cache_key = ("inventory", source["bucket_arn"], source["region"], source.get("bucket_owner_account_id"),
                 tuple(source["prefixes"]), tuple(source["exclusions"]), source["unknown_filters"])
    if cache_key in p.scan.cache:
        result, refs = p.scan.cache[cache_key]
        p.reader.replay(refs)
        return result
    mark = p.reader.mark()
    bucket = source["bucket_arn"].split(":::")[-1]
    region = source["region"]
    found, issues = {}, []
    for prefix in source["prefixes"] or [""]:
        data, issue = p.api("s3", "list_objects_v2", key="Contents", region=region, Bucket=bucket, Prefix=prefix,
                            input_token="ContinuationToken", output_token="NextContinuationToken")
        if issue:
            issues.append(issue)
        for item in data or []:
            key = item.get("Key")
            if key and not key.endswith("/"):
                found[key] = item
    filters_resolved = not source["unknown_filters"]
    if issues and not found and any(i != "PAGINATION_INCOMPLETE" for i in issues):
        result = None, filters_resolved, issues[0]
    else:
        result = found, filters_resolved, "PAGINATION_INCOMPLETE" if issues else None
    p.scan.cache[cache_key] = result, p.reader.refs(mark)
    return result


def sidecars(scan, source, scope, kb_type="VECTOR"):
    p = Probe(scan, scope)
    objects, resolved, issue = inventory(p, source)
    complete = objects is not None and not issue
    rows, summary, ref_to_key = classify_inventory(scan, source, objects, kb_type=kb_type,
        source_config=source.get("processing_config"), ingestion=source.get("ingestion_config"),
        listing_complete=complete, filters_resolved=resolved)
    eligible_refs = {row["document_ref"] for row in rows or [] if row["eligibility"] == "eligible"}
    eligible_keys = sorted(ref_to_key[ref] for ref in eligible_refs)
    pairs = {key: key + ".metadata.json" for key in eligible_keys}
    included_keys = {ref_to_key[row["document_ref"]] for row in rows or [] if row["object_role"] != "excluded"}
    matches = sum(sidecar in included_keys for sidecar in pairs.values()) if objects is not None else None
    metadata_prefix_unresolved = bool(source.get("metadata_files_prefix"))
    orphan = (sorted(key for key in included_keys if key.lower().endswith(".metadata.json")
                     and key[:-len(".metadata.json")] not in included_keys)
             if complete and resolved and not metadata_prefix_unresolved else None)
    problem = issue or ("FILTER_UNRESOLVED" if resolved is False else
                        "METADATA_PREFIX_UNRESOLVED" if metadata_prefix_unresolved else None)
    p.add("matched_document_count", matches, issue=problem, status=PARTIAL if matches is not None and problem else None,
          coverage={"listing_complete": complete, "filters_resolved": resolved,
                    "eligibility_complete": summary["eligibility_complete"],
                    "metadata_prefix_resolved": not metadata_prefix_unresolved})
    denominator = summary["eligible_document_count"] if summary["eligibility_complete"] else None
    p.ratio("sidecar_coverage_pct", matches, denominator,
            issue=problem or (None if summary["eligibility_complete"] else "ELIGIBILITY_INCOMPLETE"))
    p.unit("VIS-02-M02", {"source_ref": scope[1], **summary,
        "matched_document_count": matches,
        "unmatched_document_count": denominator - matches if (
            denominator is not None and matches is not None and not metadata_prefix_unresolved) else None,
        "metadata_files_prefix_observed": metadata_prefix_unresolved,
        "orphan_sidecar_count": len(orphan) if orphan is not None else None,
        "listing_complete": complete if objects is not None else None, "filter_resolution": "resolved" if resolved else "unknown",
        "pairs_sample": [{"document_ref": document_ref(scan, source, key), "present": True if pairs[key] in included_keys else
                          False if complete and resolved and not metadata_prefix_unresolved else None,
                          "sidecar_ref": document_ref(scan, source, pairs[key]) if pairs[key] in included_keys else None}
                         for key in list(pairs)[:SAMPLE_LIMIT]] if complete else None,
        "possible_orphans_sample": [document_ref(scan, source, key) for key in orphan[:SAMPLE_LIMIT]] if orphan is not None else None},
        limitations=["La presencia corresponde solo al nombre exacto. El contenido y la ingesta requieren otras pruebas."])


def _processing_observation(name, origin, *, applicable, required, observed, reason=None):
    if applicable is False:
        status = NA
        missing = []
    elif applicable is None:
        status = "NOT_MEASURED"
        missing = required
        reason = reason or "UNKNOWN_APPLICABILITY"
    else:
        missing = [field for field in required if field not in observed]
        if not missing and origin in {"explicit", "managed", "default"}:
            status = "MEASURED"
        elif observed:
            status = PARTIAL
        else:
            status = "NOT_MEASURED"
    return {"parameter": name, "applicability": ("applicable" if applicable is True else
                                                     "not_applicable" if applicable is False else "unknown"),
            "origin": origin if applicable is not False else "not_applicable", "status": status,
            "required_fields": required, "observed_fields": observed, "missing_fields": missing,
            "reason_code": reason or ("REQUIRED_CONFIGURATION_FIELD_MISSING" if missing else
                                       "UNKNOWN_CONFIGURATION" if status == "NOT_MEASURED" else None)}


def processing(scan, kb, raw_source, scope, refs, source=None, source_applicability=None):
    p = Probe(scan, scope, *refs)
    detail = kb["detail"]
    mode = kb["type"]
    cfg = detail["knowledgeBaseConfiguration"]
    vector = cfg.get("vectorKnowledgeBaseConfiguration") or {}
    managed = cfg.get("managedKnowledgeBaseConfiguration") or {}
    embedding = ((vector.get("embeddingModelConfiguration") or managed.get("embeddingModelConfiguration") or {})
                 .get("bedrockEmbeddingModelConfiguration") or {})
    ing = (raw_source or {}).get("vectorIngestionConfiguration") or {}
    parsing = ing.get("parsingConfiguration")
    chunk = ing.get("chunkingConfiguration")
    custom = ing.get("customTransformationConfiguration")
    models = [("embedding", vector.get("embeddingModelArn") or managed.get("embeddingModelArn")),
              ("parsing", ((parsing or {}).get("bedrockFoundationModelConfiguration") or {}).get("modelArn"))]
    documented_defaults = raw_source is not None and mode in {"VECTOR", "MANAGED"}
    parsing_origin = "explicit" if parsing else "default" if documented_defaults else "unknown"
    chunk_origin = "explicit" if chunk else "default" if documented_defaults else "unknown"
    embedding_type = ((managed.get("embeddingModelType") if mode == "MANAGED" else None)
                      or (vector.get("embeddingModelType") if mode == "VECTOR" else None))
    embedding_origin = ("managed" if mode == "MANAGED" and embedding_type == "MANAGED" else
                        "explicit" if models[0][1] else "unknown")
    source_is_applicable = True if raw_source is not None else source_applicability
    parsing_fact = {"strategy": parsing.get("parsingStrategy"), "model_arn": models[1][1],
                    "parameters": {k: {"parsing_modality": v.get("parsingModality")} for k, v in parsing.items()
                                   if isinstance(v, dict)}, "origin": parsing_origin} if parsing else {
                        "strategy": ("MANAGED_PARSER" if mode == "MANAGED" else "BEDROCK_DEFAULT")
                                    if parsing_origin == "default" else None,
                        "parameters": None, "origin": parsing_origin}
    translations = {k: v for k, v in (chunk or {}).items() if k in {"fixedSizeChunkingConfiguration",
                    "hierarchicalChunkingConfiguration", "semanticChunkingConfiguration"}}
    if chunk_origin == "default" and mode == "VECTOR":
        translations = {"documented_default": {"approximate_max_tokens": 300}}
    known_parsers = {"BEDROCK_FOUNDATION_MODEL", "BEDROCK_DATA_AUTOMATION", "SMART_PARSING", "MULTI_MODAL_EMBEDDINGS"}
    parser_strategy = parsing.get("parsingStrategy") if parsing else parsing_fact.get("strategy")
    parsing_required = ["strategy"]
    if parsing and parser_strategy == "BEDROCK_FOUNDATION_MODEL":
        parsing_required.append("model_arn")
    elif parsing and parser_strategy not in known_parsers:
        parsing_required.append("supported_strategy")
    parsing_observed = (["strategy"] if parsing_fact.get("strategy") else [])
    if parsing_fact.get("model_arn"):
        parsing_observed.append("model_arn")
    if parsing_origin == "default":
        parsing_observed = ["strategy"]
    chunk_strategy = (chunk or {}).get("chunkingStrategy") or ("DEFAULT" if chunk_origin == "default" else None)
    required_chunk_fields = {
        "NONE": (), "DEFAULT": (),
        "FIXED_SIZE": ("maxTokens", "overlapPercentage"),
        "HIERARCHICAL": ("levelConfigurations", "overlapTokens"),
        "SEMANTIC": ("maxTokens", "bufferSize", "breakpointPercentileThreshold"),
    }
    chunk_config_key = {"FIXED_SIZE": "fixedSizeChunkingConfiguration",
                        "HIERARCHICAL": "hierarchicalChunkingConfiguration",
                        "SEMANTIC": "semanticChunkingConfiguration"}.get(chunk_strategy)
    chunk_parameters = translations.get(chunk_config_key) or {} if chunk_config_key else {}
    chunk_required = ["strategy", *required_chunk_fields.get(chunk_strategy, ())]
    if chunk_strategy and chunk_strategy not in required_chunk_fields:
        chunk_required.append("supported_strategy")
    chunk_observed = (["strategy"] if chunk_strategy else []) + [key for key in required_chunk_fields.get(chunk_strategy, ())
                       if key in chunk_parameters]
    if chunk_origin == "default":
        chunk_observed = list(chunk_required)
    embeddings_observed = ["model_type"] if embedding_type else []
    if models[0][1]:
        embeddings_observed.append("model_arn")
    observations = [
        _processing_observation("parsing", parsing_origin, applicable=source_is_applicable,
            required=parsing_required, observed=parsing_observed,
            reason="AWS_DOCUMENTED_DEFAULT" if parsing_origin == "default" else
                   "UNSUPPORTED_PARSING_STRATEGY" if parsing and parser_strategy not in known_parsers else
                   "CONFIGURATION_API_LIMITATION" if parsing_origin == "unknown" and source_is_applicable is True else
                   "UNKNOWN_APPLICABILITY" if source_is_applicable is None else None),
        _processing_observation("chunking", chunk_origin, applicable=source_is_applicable,
            required=chunk_required, observed=chunk_observed,
            reason="AWS_DOCUMENTED_DEFAULT" if chunk_origin == "default" else
                   "UNSUPPORTED_CHUNKING_STRATEGY" if chunk_strategy and chunk_strategy not in required_chunk_fields else
                   "CONFIGURATION_API_LIMITATION" if chunk_origin == "unknown" and source_is_applicable is True else
                   "UNKNOWN_APPLICABILITY" if source_is_applicable is None else None),
        _processing_observation("embeddings", embedding_origin, applicable=True,
            required=(["model_type", "model_arn"] if mode == "MANAGED" and embedding_type == "CUSTOM"
                      else ["model_type"] if mode == "MANAGED" else ["model_arn"]),
            observed=embeddings_observed),
    ]
    observations[-1]["configuration_ref"] = scope[0]
    measured = sum(row["status"] == "MEASURED" for row in observations)
    applicable = sum(row["applicability"] in {"applicable", "unknown"} for row in observations)
    processing_issue = None if measured == applicable else next(
        (row["reason_code"] for row in observations
         if row["status"] not in {"MEASURED", NA} and row["reason_code"]), "CONFIGURATION_INCOMPLETE")
    status = NA if applicable == 0 else PARTIAL if (
        0 < measured < applicable or any(row["status"] == PARTIAL for row in observations)) else None
    p.add("processing_configuration_observed", True if measured == applicable and applicable else None,
          issue=processing_issue, status=status,
          coverage={"required_observations": applicable, "measured_observations": measured})
    formats = None
    eligibility_facts = {}
    if source and source.get("bucket_arn"):
        objects, resolved, issue = inventory(p, source)
        if objects is not None:
            classified, summary, _ = classify_inventory(scan, source, objects, kb_type=mode,
                source_config=source.get("processing_config"), ingestion=ing,
                listing_complete=not issue, filters_resolved=resolved)
            formats = sorted({row["format"] for row in classified or []
                              if row["format"] and row["eligibility"] == "eligible"})
            eligibility_facts = {key: value for key, value in summary.items()
                                 if key in {"eligible_document_count", "unknown_eligibility_count",
                                            "unsupported_format_count", "auxiliary_object_count",
                                            "excluded_object_count", "objects_discovered_count",
                                            "eligibility_complete", "documents"}}
            formats_issue = issue or ("FILTER_UNRESOLVED" if not resolved else
                                      "ELIGIBILITY_INCOMPLETE" if not summary["eligibility_complete"] else None)
        else:
            formats_issue = issue or "INVENTORY_UNAVAILABLE"
        p.add("formats_observed", formats, issue=formats_issue,
              status=PARTIAL if formats is not None and formats_issue else None)
    if raw_source is None:
        p.add("source_configuration_observed", None,
              status=NA if source_applicability is False else None,
              issue=None if source_applicability is False else "UNKNOWN_APPLICABILITY")
    transformations = []
    for row in (custom or {}).get("transformations", []):
        arn = (row.get("transformationLambdaConfiguration") or {}).get("lambdaArn")
        parts = (arn or "").split(":", 5)
        ref = None
        if len(parts) == 6 and parts[2] == "lambda":
            ref = scan.resource("lambda", "lambda", arn, arn=arn, region=parts[3], account=parts[4], refs=refs)
            scan.edge(scope[1], ref, "transforms_documents_with", refs)
        transformations.append({"type": "LAMBDA" if arn else None, "stage": row.get("stepToApply"),
                                "resource_ref": ref, "configuration": None})
    p.unit("VIS-04-M01", {"kb_ref": scope[0], "source_ref": scope[1] if len(scope) > 1 else None, "kb_type": mode,
         "source_type": ((raw_source or {}).get("dataSourceConfiguration") or {}).get("type"),
         **eligibility_facts, "formats": formats, "observations": observations, "parsing": parsing_fact,
         "chunking": {"strategy": chunk_strategy, "parameters": translations if translations else None,
                      "origin": chunk_origin},
         "embeddings": {"configuration_ref": scope[0], "shared_by_kb": True,
                        "model_arn": models[0][1], "dimensions": embedding.get("dimensions"),
                        "data_type": embedding.get("embeddingDataType"), "model_type": embedding_type,
                        "origin": embedding_origin},
         "transformations": transformations if raw_source is not None else None,
         "model_refs": [{"role": role, "arn": arn, "region": arn.split(":")[3] or None,
                         "inference_profile_ref": arn if "inference-profile/" in arn else None}
                        for role, arn in models if arn and len(arn.split(":")) > 5],
         "managed_configuration": mode == "MANAGED"},
         limitations=["Los formatos listados no prueban extracción ni indexación. Los defaults dependen de modalidad y configuración documentada.",
                      "La configuración describe el procesamiento sin evaluar su calidad."])


def deliveries(p, kb_arn):
    sources, issue = p.api("logs", "describe_delivery_sources", key="deliverySources", resourceArns=[kb_arn])
    names = sorted({x["name"] for x in sources or [] if kb_arn in (x.get("resourceArns") or []) and x.get("name") and x.get("logType") == "APPLICATION_LOGS"})
    if sources is None:
        return None, issue
    results = []
    for name in names:
        items, problem = p.api("logs", "describe_deliveries", key="deliveries", deliverySourceNames=[name])
        issue = issue or problem
        for item in items or []:
            arn = item.get("deliveryDestinationArn")
            raw, problem = p.api("logs", "get_delivery_destination", name=arn.rsplit(":", 1)[-1],
                                 region=arn.split(":")[3]) if arn else (None, "ASSOCIATION_UNRESOLVED")
            issue = issue or problem
            target = ((raw or {}).get("deliveryDestination") or {}).get("deliveryDestinationConfiguration") or {}
            results.append({"delivery_ref": item.get("arn"), "resource_ref": target.get("destinationResourceArn"),
                            "type": item.get("deliveryDestinationType"), "association_evidence": name,
                            "configuration_status": "configured" if target.get("destinationResourceArn") else "unresolved"})
    return results, issue


def log_group(p, arn):
    arn = arn.removesuffix(":*")
    region = arn.split(":")[3]
    groups, problem = p.api("logs", "describe_log_groups", region=region, key="logGroups", logGroupIdentifiers=[arn])
    group = next((row for row in groups or [] if
                  (row.get("logGroupArn") or row.get("arn") or "").removesuffix(":*") == arn), None)
    return arn, region, group, problem or ("ASSOCIATION_UNRESOLVED" if group is None else None)


def observability(scan, kb, kb_ref):
    p = Probe(scan, [kb_ref])
    deliveries_found, logging_issue = deliveries(p, kb["arn"])
    count = len(deliveries_found) if deliveries_found is not None else None
    p.add("logging_destination_count", count,
          issue=logging_issue, status=PARTIAL if deliveries_found is not None and logging_issue else None)
    for target in deliveries_found or []:
        arn = target.get("resource_ref")
        if arn and ":log-group:" in arn:
            arn, region, group, issue = log_group(p, arn)
            target.update(region=region, log_group_observed=group is not None, retention_days=(group or {}).get("retentionInDays"))
            p.add("log_group_observed", group is not None if not issue else None, issue=issue)
        if arn:
            parts = arn.split(":", 5)
            if len(parts) == 6:
                kind = "log_group" if ":log-group:" in arn else "s3_bucket" if parts[2] == "s3" else "log_destination"
                ref = scan.resource(kind, parts[2], arn, arn=arn, region=parts[3] or None,
                                    account=parts[4] or None, refs=p.reader.refs(p.mark))
                scan.edge(kb_ref, ref, "delivers_logs_to", p.reader.refs(p.mark))
                target.update(resource_ref=ref, destination_arn=arn, region=parts[3] or None)
    alarms, issue = p.api("cloudwatch", "describe_alarms", key="MetricAlarms",
                          input_token="NextToken", output_token="NextToken", AlarmTypes=["MetricAlarm"])
    rows = []
    names = {"KnowledgeBaseId", "KnowledgeBaseArn", "KnowledgeBaseID"}
    for alarm in alarms or []:
        candidates = [alarm, *((row.get("MetricStat") or {}).get("Metric") or {} for row in alarm.get("Metrics") or [])]
        if not any(d.get("Name") in names and d.get("Value") in {kb["id"], kb["arn"], f"knowledge-base/{kb['id']}"}
                   for entry in candidates for d in entry.get("Dimensions") or []):
            continue
        rows.append({"alarm_ref": alarm.get("AlarmArn"), "namespace": alarm.get("Namespace"),
                     "metric_name": alarm.get("MetricName"), "dimensions": alarm.get("Dimensions"),
                     "state": alarm.get("StateValue"), "comparison_operator": alarm.get("ComparisonOperator"),
                     "threshold": alarm.get("Threshold"), "period_seconds": alarm.get("Period"),
                     "evaluation_periods": alarm.get("EvaluationPeriods"), "actions_enabled": alarm.get("ActionsEnabled"),
                     "action_refs": unique((alarm.get("AlarmActions") or []) + (alarm.get("OKActions") or []) +
                                           (alarm.get("InsufficientDataActions") or []))})
    p.add("associated_alarm_count", len(rows) if alarms is not None else None, issue=issue,
          status=PARTIAL if alarms is not None and issue else None)
    p.unit("VIS-05-M02", {"logging_destinations": deliveries_found, "alarms": rows if alarms is not None else None,
                         "linked_ingestion_window_ref": {"measurement_id": "CAL-07", "window": scan.window},
                         "association_complete": False if issue or logging_issue else True},
           limitations=["Alarmas atribuibles por dimensión explícita de KB. Alarmas compuestas, dimensiones externas y otros sistemas quedan fuera.",
                        "Se consulta configuración y destinos de entrega."])

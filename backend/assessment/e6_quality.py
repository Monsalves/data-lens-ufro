"""Quality measures based on source inventory, Bedrock jobs and vector metadata."""

from collections import Counter
from datetime import timedelta
import re
from urllib.parse import quote

from .e6_model import NA, PARTIAL, SAMPLE_LIMIT, Probe
from .e6_visibility import document_ref, inventory
from .e6_documents import classify_inventory
from .origin_rules import _doc_uri, _parse_time

TERMINAL = {"COMPLETE", "FAILED", "STOPPED"}
ACTIVE = {"STARTING", "IN_PROGRESS", "STOPPING"}


def history(p, kb, source):
    jobs, issue = p.api("bedrock-agent", "list_ingestion_jobs", key="ingestionJobSummaries", maxResults=100,
                        knowledgeBaseId=kb["id"], dataSourceId=source["id"])
    if jobs is not None:
        jobs = list({job.get("ingestionJobId"): job for job in jobs if job.get("ingestionJobId")}.values())
    return jobs, issue


def within(scan, jobs):
    start = _parse_time(scan.window["from"])
    return [job for job in jobs or [] if (date := _parse_time(job.get("startedAt"))) and start <= date <= scan.start]


def completed(job):
    return _parse_time(job.get("updatedAt")) if job.get("status") in TERMINAL else None


def freshness(scan, kb, source, scope):
    p = Probe(scan, scope)
    jobs, j_issue = history(p, kb, source)
    complete = [(completed(j), j) for j in jobs or [] if j.get("status") == "COMPLETE"]
    latest = max((entry for entry in complete if entry[0]), default=(None, None), key=lambda entry: entry[0])
    finish, job = latest
    start = _parse_time(job.get("startedAt")) if job else None
    objects, resolved, o_issue = inventory(p, source)
    rows, summary, ref_to_key = classify_inventory(scan, source, objects, kb_type=kb["type"],
        source_config=source.get("processing_config"), ingestion=source.get("ingestion_config"),
        listing_complete=objects is not None and not o_issue, filters_resolved=resolved)
    eligible_refs = {row["document_ref"] for row in rows or [] if row["eligibility"] == "eligible"}
    eligible_keys = {ref_to_key[ref] for ref in eligible_refs}
    changes = {key: date for key in eligible_keys if (date := _parse_time(objects[key].get("LastModified")))}
    unknown_dates = bool(objects is not None and summary["eligible_document_count"] is not None
                         and len(changes) != summary["eligible_document_count"])
    problem = o_issue or ("FILTER_UNRESOLVED" if resolved is False else None)
    after = sorted(((date, k) for k, date in changes.items() if date > finish)) if (
        finish and summary["eligibility_complete"] and not unknown_dates) else None
    during = (sum(start <= d <= finish for d in changes.values())
              if start and finish and summary["eligibility_complete"] and not unknown_dates else None)
    job_issue = j_issue or ("INVALID_SOURCE_FIELDS" if len(complete) != sum(bool(t) for t, _ in complete) else
                           "NO_HISTORY" if finish is None else None)
    if finish and finish > scan.start:
        job_issue = "INCONSISTENT_TIMESTAMPS"
    hours = (scan.start - finish).total_seconds() / 3600 if finish and finish <= scan.start else None
    p.add("hours_since_complete", hours, issue=job_issue, unit="hours",
          status=PARTIAL if hours is not None and job_issue else None)
    p.add("eligible_document_count", summary["eligible_document_count"], issue=problem,
          status=PARTIAL if summary["eligible_document_count"] is not None and problem else None,
          coverage={"eligibility_complete": summary["eligibility_complete"]})
    n, d = len(after) if after is not None else None, summary["eligible_document_count"] if summary["eligibility_complete"] else None
    p.ratio("modified_after_finish_pct", n, d, issue=problem or job_issue or (
        "ELIGIBILITY_INCOMPLETE" if not summary["eligibility_complete"] else "FIELD_NOT_EXPOSED" if unknown_dates else None))
    in_window = within(scan, jobs)
    dates = sorted(t for t in (completed(j) for j in in_window if j.get("status") == "COMPLETE") if t)
    gaps = [(b - a).total_seconds() / 3600 for a, b in zip(dates, dates[1:])] if jobs is not None else None
    p.unit("CAL-02", {"source_ref": scope[1], "window": scan.window, **summary,
        "eligible_document_count": summary["eligible_document_count"],
        "listing_complete": not o_issue if objects is not None else None, "filters_resolved": resolved,
        "latest_complete_job": {"job_id": job.get("ingestionJobId"), "started_at": start, "finished_at": finish,
                                "finished_at_basis": "updatedAt"} if job else None,
        "latest_source_change_at": max(changes.values(), default=None) if not unknown_dates else None,
        "hours_since_complete": hours,
        "modified_after_finish_count": n, "modified_during_job_count": during,
        "oldest_candidate_change_at": after[0][0] if after else None, "newest_candidate_change_at": after[-1][0] if after else None,
        "candidate_sample": [{"document_ref": document_ref(scan, source, key), "last_modified": date}
                             for date, key in after[:SAMPLE_LIMIT]] if after is not None else None,
        "history_complete": not j_issue if jobs is not None else None, "completed_job_intervals_hours": gaps,
        "active_job_count": sum(j.get("status") in ACTIVE for j in jobs) if jobs is not None else None,
        "complete_job_count": len(dates) if jobs is not None else None},
        limitations=["updatedAt aproxima el fin de la ingesta. Las fechas S3 no confirman versiones indexadas ni eliminaciones."])


def indexing(scan, kb, source, scope):
    p = Probe(scan, scope)
    objects, resolved, o_issue = inventory(p, source)
    records, b_issue = p.api("bedrock-agent", "list_knowledge_base_documents", key="documentDetails", maxResults=100,
                            knowledgeBaseId=kb["id"], dataSourceId=source["id"])
    bucket = source["bucket_arn"].split(":::")[-1]
    rows, summary, ref_to_key = classify_inventory(scan, source, objects, kb_type=kb["type"],
        source_config=source.get("processing_config"), ingestion=source.get("ingestion_config"),
        listing_complete=objects is not None and not o_issue, filters_resolved=resolved)
    eligible_refs = {row["document_ref"] for row in rows or [] if row["eligibility"] == "eligible"}
    eligible_keys = {ref_to_key[ref] for ref in eligible_refs}
    listing_observed = records is not None
    fallback_size, fallback_issue = None, None
    if b_issue and eligible_keys and resolved and not o_issue and summary["eligibility_complete"]:
        previously_seen = {uri[1] for row in records or [] if (uri := _doc_uri(row)) and uri[0] == bucket}
        keys = sorted(eligible_keys - previously_seen)[:SAMPLE_LIMIT]
        if keys:
            response, fallback_issue = p.api("bedrock-agent", "get_knowledge_base_documents",
                knowledgeBaseId=kb["id"], dataSourceId=source["id"], documentIdentifiers=[
                    {"dataSourceType": "S3", "s3": {"uri": f"s3://{bucket}/{quote(name, safe='/')}"}}
                    for name in keys])
            fallback_size = len(keys)
            if response is not None and "documentDetails" in response:
                records = (records or []) + response["documentDetails"]
    bedrock_matched, unmatched = {}, set()
    uncertain = False
    for row in records or []:
        if row.get("knowledgeBaseId", kb["id"]) != kb["id"] or row.get("dataSourceId", source["id"]) != source["id"]:
            uncertain = True
            continue
        uri = _doc_uri(row)
        if not uri or not uri[1]:
            uncertain = True
            continue
        if uri[0] != bucket:
            unmatched.add(uri)
            continue
        key = uri[1]
        if objects is not None and key not in objects:
            unmatched.add(uri)
        if key not in bedrock_matched:
            bedrock_matched[key] = row
            continue
        previous = bedrock_matched[key]
        old_date = _parse_time(previous.get("updatedAt"))
        new_date = _parse_time(row.get("updatedAt"))
        if old_date and new_date and old_date != new_date:
            if new_date > old_date:
                bedrock_matched[key] = row
        elif previous.get("status") != row.get("status"):
            bedrock_matched[key] = {"updatedAt": old_date or new_date}
            uncertain = True
    matched = {key: row for key, row in bedrock_matched.items() if key in eligible_keys}
    can_match = objects is not None and records is not None
    distribution = Counter(row["status"] for row in matched.values() if row.get("status")) if can_match else None
    verified = sum(distribution.values()) if distribution is not None else None
    indexed = distribution["INDEXED"] if distribution is not None else None
    total = summary["eligible_document_count"] if summary["eligibility_complete"] else None
    problem = o_issue or ("FILTER_UNRESOLVED" if resolved is False else None) or b_issue or (
        "ASSOCIATION_UNRESOLVED" if uncertain else None)
    p.add("status_verified_count", verified, issue=problem, status=PARTIAL if verified is not None and problem else None,
          coverage={"bedrock_listing_complete": listing_observed and not b_issue, "fallback_sample_size": fallback_size})
    p.ratio("verified_pct", verified, total,
            issue=problem or (None if summary["eligibility_complete"] else "ELIGIBILITY_INCOMPLETE"))
    p.ratio("indexed_pct_of_verified", indexed, verified, issue=problem)
    source_complete = summary["eligibility_complete"]
    p.ratio("indexed_minimum_pct_of_eligible", indexed, total,
            issue=None if source_complete and indexed is not None else problem,
            coverage={"lower_bound": True, "bedrock_listing_complete": records is not None and not b_issue})
    known_total = len(eligible_keys) if can_match else None
    bedrock_source_statuses = Counter(row["status"] for row in bedrock_matched.values()
                                      if row.get("status"))
    if distribution is not None:
        distribution["UNKNOWN"] = known_total - verified
    if total and not verified:
        p.add("document_status_available", None, issue=problem or "INSUFFICIENT_EVIDENCE")
    p.unit("CAL-04", {**summary, "eligible_document_count": summary["eligible_document_count"],
         "status_verified_count": verified,
         "status_unknown_count": known_total - verified if can_match else None, "indexed_count": indexed,
         "bedrock_status_counts": dict(bedrock_source_statuses) if records is not None else None,
         "bedrock_indexed_count_observed": (bedrock_source_statuses["INDEXED"] if bedrock_source_statuses["INDEXED"] or
                                           (listing_observed and not b_issue and not uncertain) else None),
         "status_counts": dict(distribution) if distribution is not None else None,
         "source_listing_complete": not o_issue if objects is not None else None,
         "bedrock_listing_complete": not b_issue if listing_observed or b_issue else None, "filters_resolved": resolved,
         "identifier_fallback_sample_size": fallback_size, "identifier_fallback_reason": fallback_issue,
         "document_status_sample": [{"document_ref": document_ref(scan, source, key), "status": (matched.get(key) or {}).get("status"),
                                     "status_reason": None, "updated_at": _parse_time((matched.get(key) or {}).get("updatedAt"))}
                                    for key in sorted(eligible_keys)[:SAMPLE_LIMIT]] if can_match else None,
         "unmatched_bedrock_count": len(unmatched) if can_match else None},
         limitations=["Un documento sin estado verificable permanece UNKNOWN. No hay prueba de extracción o recuperación.",
                      "Los motivos libres de AWS se omiten porque pueden contener rutas o nombres de documentos."])


def reliability(scan, kb, source, scope):
    p = Probe(scan, scope)
    jobs, issue = history(p, kb, source)
    window_jobs = within(scan, jobs)
    rows, categories = [], Counter()
    counters = Counter()
    detail_issue = None
    scanned = failed = comparable = unknown = with_failures = without_failures = 0
    for index, job in enumerate(window_jobs):
        detail = None
        if job.get("status") in TERMINAL and index < 100:
            detail, error = p.api("bedrock-agent", "get_ingestion_job", knowledgeBaseId=kb["id"],
                                  dataSourceId=source["id"], ingestionJobId=job["ingestionJobId"])
            detail_issue = detail_issue or error
        elif job.get("status") in TERMINAL:
            detail_issue = detail_issue or "DETAIL_LIMIT"
        job = {**job, **((detail or {}).get("ingestionJob") or {})}
        start, finish = _parse_time(job.get("startedAt")), completed(job)
        state = job.get("status")
        stats = job.get("statistics")
        stats = {k: v for k, v in stats.items() if k.startswith("numberOf") and type(v) is int} if stats is not None else None
        n, d = (stats or {}).get("numberOfDocumentsFailed"), (stats or {}).get("numberOfDocumentsScanned")
        counters[state or "UNKNOWN"] += 1
        if state == "COMPLETE":
            unknown += n is None
            with_failures += n is not None and n > 0
            without_failures += n == 0
        if state in TERMINAL and n is not None and d is not None and 0 <= n <= d:
            comparable += 1
            scanned += d
            failed += n
        raw_reasons = job.get("failureReasons")
        reasons = None if raw_reasons is None else [
            re.match(r"^([A-Z][A-Z0-9_]{2,79})(?=[:\s]|$)", message)[1]
            if isinstance(message, str) and re.match(r"^([A-Z][A-Z0-9_]{2,79})(?=[:\s]|$)", message)
            else "MOTIVO_LIBRE_OMITIDO" for message in raw_reasons]
        categories.update(set(reasons or []))
        rows.append({"job_id": job["ingestionJobId"], "status": state, "started_at": start, "finished_at": finish,
                     "duration_seconds": (finish - start).total_seconds() if start and finish and finish >= start else None,
                     "statistics": stats, "failure_reasons": reasons})
    cutoff_issue = "FIELD_NOT_EXPOSED" if any(not _parse_time(j.get("startedAt")) for j in jobs or []) else None
    history_issue = issue or cutoff_issue
    p.add("jobs_in_window", len(rows) if jobs is not None else None, issue=history_issue or (issue if jobs is None else None),
          status=PARTIAL if jobs is not None and history_issue else None)
    p.ratio("complete_execution_pct", counters["COMPLETE"] if jobs is not None else None,
            counters["COMPLETE"] + counters["FAILED"] if jobs is not None else None,
            issue=history_issue or (issue if jobs is None else None))
    if not rows and jobs is not None and not history_issue:
        p.add("document_errors_pct_in_comparable_executions", None, status=NA, issue="ZERO_DENOMINATOR", unit="percent",
              coverage={"comparable_jobs_count": 0})
    else:
        p.ratio("document_errors_pct_in_comparable_executions", failed if comparable else None, scanned if comparable else None,
                issue="STATISTICS_UNAVAILABLE" if rows and not comparable else issue, coverage={"comparable_jobs_count": comparable})
    if rows and (detail_issue or unknown):
        p.add("job_details_complete", None, issue=detail_issue or "STATISTICS_UNAVAILABLE")
    p.unit("CAL-07", {"window": scan.window, "history_complete": not history_issue if jobs is not None else None,
         "jobs": rows if jobs is not None else None, "status_counts": dict(counters) if jobs is not None else None,
         "complete_with_doc_errors": with_failures if jobs is not None else None,
         "complete_without_doc_errors": without_failures if jobs is not None else None,
         "complete_stats_unknown": unknown if jobs is not None else None, "comparable_jobs_count": comparable if jobs is not None else None,
         "scanned_sum": scanned if comparable else None, "failed_sum": failed if comparable else None,
         "recurring_reasons": [{"reason": reason, "count": count} for reason, count in categories.most_common()] if jobs is not None else None,
         "active_count": sum(counters[s] for s in ACTIVE) if jobs is not None else None,
         "stopped_count": counters["STOPPED"] if jobs is not None else None},
         limitations=["La ventana usa el inicio de la ejecución. Las estadísticas se suman por ejecución, no por documentos únicos.",
                      "Las descripciones libres de errores se agrupan sin exportar contenido."])


AOSS_STATS = {"SearchableDocuments": "Sum", "SearchRequestErrors": "Sum", "SearchRequestLatency": "Average",
              "SearchRequestRate": "Sum", "IngestionRequestErrors": "Sum", "IngestionRequestLatency": "Average",
              "StorageUsedInS3": "Sum", "StorageUsedInHot": "Sum"}
AOSS_GAUGES = {"SearchableDocuments", "StorageUsedInS3", "StorageUsedInHot"}


def metric_series(p, kb, vector):
    scan = p.scan
    region = vector.get("region") or scan.region
    if vector["type"] == "MANAGED":
        namespace = "AWS/Bedrock/KnowledgeBases"
        dimensions = [{"Name": "KnowledgeBaseId", "Value": f"knowledge-base/{kb['id']}"},
                      {"Name": "Operation", "Value": "Retrieve"}]
        specs = [(key, "Sum", dimensions, "Count", "knowledge_base") for key in
                 ("Invocations", "ClientErrors", "ServerErrors", "Throttles")]
    else:
        namespace = "AWS/AOSS"
        arn = vector["arn"]
        metrics, issue = p.api("cloudwatch", "list_metrics", key="Metrics", input_token="NextToken", output_token="NextToken",
                               region=region, Namespace=namespace,
                               Dimensions=[{"Name": "CollectionId", "Value": arn.rsplit("/", 1)[-1]}])
        if metrics is None:
            return None, issue
        specs = []
        for metric in metrics:
            dimensions = metric.get("Dimensions") or []
            index_names = [d["Value"] for d in dimensions if d.get("Name") == "IndexName"]
            key = metric.get("MetricName")
            if key in AOSS_STATS and (not index_names or index_names == [vector.get("index_name")]):
                unit = "Count" if key == "SearchableDocuments" else "Bytes" if key in AOSS_GAUGES else (
                    "Milliseconds" if key.endswith("Latency") else "Count")
                specs.append((key, AOSS_STATS[key], dimensions, unit, "index" if index_names else "collection"))
        if not specs:
            return [], issue or "NO_DATAPOINTS"
        if issue:
            p.add("metric_enumeration_complete", None, issue=issue)
    rows, issue, has_response = [], None, False
    recent = scan.start - timedelta(hours=3)
    for period, start, short_window in ((86400, _parse_time(scan.window["from"]), False), (60, recent, True)):
        subset = [(key, stat, dims, unit, granularity) for key, stat, dims, unit, granularity in specs[:100]
                  if (key in AOSS_GAUGES) == short_window]
        if not subset:
            continue
        queries = [{"Id": f"m{i}", "MetricStat": {"Metric": {"Namespace": namespace, "MetricName": key, "Dimensions": dims},
                                                "Period": period, "Stat": stat}, "ReturnData": True}
                   for i, (key, stat, dims, unit, granularity) in enumerate(subset)]
        results, problem = p.api("cloudwatch", "get_metric_data", key="MetricDataResults", region=region,
                                 input_token="NextToken", output_token="NextToken", MetricDataQueries=queries,
                                 StartTime=start, EndTime=scan.start)
        issue = issue or problem
        has_response |= results is not None
        for i, (key, stat, dims, unit, granularity) in enumerate(subset):
            chunks = [x for x in results or [] if x.get("Id") == f"m{i}"]
            data = {instant: v for chunk in chunks for t, v in zip(chunk.get("Timestamps", []), chunk.get("Values", []))
                    if (instant := _parse_time(t)) and start <= instant <= scan.start}
            incomplete = bool(problem) or any(chunk.get("StatusCode") not in {None, "Complete"} for chunk in chunks)
            rows.append({"namespace": namespace, "name": key, "dimensions": dims, "statistic": stat, "unit": unit,
                         "period_seconds": period, "from": start, "to": scan.start,
                         "datapoints": [{"timestamp": t, "value": data[t]} for t in sorted(data)],
                         "granularity": granularity, "coverage": "partial" if incomplete else "observed" if data else "no_datapoints"})
    return (rows if has_response else None), issue or ("DETAIL_LIMIT" if len(specs) > 100 else None) or (
        "NO_DATAPOINTS" if not any(r["datapoints"] for r in rows) else None)


def vector_health(scan, kb, vector, scope, refs):
    p = Probe(scan, scope, *refs)
    kind = vector["type"]
    schema = vector.get("index_schema")
    cfg = (kb["detail"]["knowledgeBaseConfiguration"].get("vectorKnowledgeBaseConfiguration") or
           kb["detail"]["knowledgeBaseConfiguration"].get("managedKnowledgeBaseConfiguration") or {})
    expected = (cfg.get("embeddingModelConfiguration") or {}).get("bedrockEmbeddingModelConfiguration") or {}
    dims = schema.get("dimension") if isinstance(schema, dict) else None
    dtype = schema.get("dataType") if isinstance(schema, dict) else None
    if kind == "OPENSEARCH_SERVERLESS" and isinstance(schema, dict):
        field = (kb.get("storage") or {}).get("field_mapping", {}).get("vectorField")
        mapping = ((schema.get("mappings") or {}).get("properties") or {}).get(field) or {}
        dims, dtype = mapping.get("dimension"), mapping.get("data_type")
    pairs = [(expected.get("dimensions"), dims), (expected.get("embeddingDataType"), dtype)]
    aliases = {"float": "float32"}
    comparisons = [aliases.get(str(a).casefold(), str(a).casefold()) == aliases.get(str(b).casefold(), str(b).casefold())
                   for a, b in pairs if a is not None and b is not None]
    compatibility = "mismatch" if False in comparisons else "match" if len(comparisons) == 2 else "unknown"
    if kind == "MANAGED":
        compatibility = "not_applicable"
    p.add("index_configuration_observed", bool(schema) if schema is not None else None,
          status=NA if kind == "MANAGED" else None, issue="UNSUPPORTED_CAPABILITY" if kind == "MANAGED" else None)
    p.add("compatibility", compatibility if compatibility != "unknown" else None,
          status=NA if kind == "MANAGED" else None, issue="FIELD_NOT_EXPOSED" if compatibility == "unknown" else None)
    if kind == "OPENSEARCH_SERVERLESS":
        p.add("collection_reported_state", vector.get("status"))
    presence, series, count = "unknown", None, None
    if kind == "S3_VECTORS":
        raw, issue = p.api("s3vectors", "list_vectors", region=vector.get("region"), indexArn=vector["index_arn"],
                           maxResults=1, returnData=False, returnMetadata=False)
        if raw is not None:
            presence = ("nonempty" if raw.get("vectors") else "empty"
                        if raw.get("vectors") == [] and not raw.get("nextToken") else "unknown")
        p.add("presence", presence if presence != "unknown" else None,
              issue=issue or ("PAGINATION_INCOMPLETE" if (raw or {}).get("nextToken") and presence == "unknown"
                              else "INVALID_RESPONSE" if raw is not None and presence == "unknown" else None))
    else:
        series, issue = metric_series(p, kb, vector)
        has_points = any(r["datapoints"] for r in series or [])
        issue = issue or ("PAGINATION_INCOMPLETE" if any(r["coverage"] == "partial" for r in series or []) else None)
        p.add("historical_metric_series", sum(bool(r["datapoints"]) for r in series or []) if has_points else None,
              issue=issue, status=PARTIAL if issue and has_points else None)
        presence = "not_exposed" if kind == "MANAGED" else "unknown"
        searchable = [r for r in series or [] if r["name"] == "SearchableDocuments" and
                      r["coverage"] == "observed" and r["datapoints"]]
        candidates = [r for r in searchable if r["granularity"] == "index"] or searchable
        if len(candidates) == 1:
            selected = candidates[0]
            datapoint = selected["datapoints"][-1]
            value = datapoint["value"]
            if isinstance(value, (int, float)) and value >= 0 and int(value) == value:
                count = {"value": int(value), "meaning": "AOSS SearchableDocuments (Sum de 60 segundos)",
                         "granularity": selected["granularity"], "observed_at": datapoint["timestamp"]}
                p.add("searchable_documents_observed", count["value"], unit="documents",
                      coverage={"granularity": count["granularity"], "observed_at": count["observed_at"]})
    p.unit("CAL-08", {"storage_type": "AOSS" if kind == "OPENSEARCH_SERVERLESS" else kind,
        "storage_ref": scope[-2] if len(scope) >= 3 else scope[-1], "index_ref": scope[-1] if len(scope) >= 3 else None,
        "shared_resource": None, "reported_state": vector.get("status") or (kb["detail"].get("status") if kind == "MANAGED" else None),
        "configuration": {"dimension": dims, "data_type": dtype, "distance_metric": schema.get("distanceMetric")}
        if isinstance(schema, dict) else None,
        "expected_dimensions": expected.get("dimensions"), "observed_dimensions": dims,
        "expected_data_type": expected.get("embeddingDataType"), "observed_data_type": dtype,
        "compatibility": compatibility, "presence": presence, "count": count,
        "metrics": series, "direct_visibility": kind != "MANAGED" and schema is not None},
        identity=(scope[-1], expected.get("dimensions"), expected.get("embeddingDataType")),
        limitations=["S3 Vectors comprueba presencia sobre una respuesta de hasta una clave. Managed KB expone métricas indirectas.",
                     "Las series de AOSS conservan la dimensión original. Su volumen no se convierte en un conteo de vectores."])

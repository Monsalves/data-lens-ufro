"""Inspect configured CloudTrail audit and delivery without reading event contents."""

from datetime import datetime, timezone


CLASS_NAMES = {
    "management": "management", "administracion": "management", "administración": "management",
    "s3": "s3_data", "s3_data": "s3_data", "kb": "kb_data", "kb_data": "kb_data",
    "bedrock_data": "kb_data",
}


def _row(reader, mark, mid, arn, status, reason, evidence):
    errors = reader.errors(mark)
    if errors:
        status = "No medido"
        reason = "Una consulta de auditoría falló. Se conserva la evidencia que pudo obtenerse."
    return {
        "measurement_id": mid, "resource_arn": arn, "resource_type": "cloudtrail",
        "status": status, "reason": reason, "raw_evidence": evidence, "error": errors or None,
        "limitations": ["Solo se observa configuración y estado de entrega. No se consultan eventos."],
        "evidence_refs": reader.refs(mark),
    }


def _advanced_covers(selector, event_category, resource_type=None, scope=None):
    fields = selector.get("FieldSelectors") or []
    by_field = {item.get("Field"): item for item in fields}
    if len(by_field) != len(fields):
        return False
    if event_category not in (by_field.get("eventCategory", {}).get("Equals") or []):
        return False
    if event_category == "Management":
        return set(by_field) == {"eventCategory"}
    if resource_type not in (by_field.get("resources.type", {}).get("Equals") or []):
        return False
    if set(by_field) - {"eventCategory", "resources.type", "resources.ARN"}:
        return False
    arn_filter = by_field.get("resources.ARN", {})
    if not arn_filter:
        return True
    if set(arn_filter) - {"Field", "Equals", "StartsWith"}:
        return False
    return (
        (resource_type != "AWS::S3::Object" and scope in arn_filter.get("Equals", []))
        or any(scope.startswith(prefix) for prefix in arn_filter.get("StartsWith", []) if prefix)
    )


def _observed_classes(selectors, s3_scopes, kb_arn):
    basic = selectors.get("EventSelectors") or []
    advanced = selectors.get("AdvancedEventSelectors") or []
    full = [s for s in basic if s.get("ReadWriteType", "All") == "All"]
    data = [item for s in full for item in s.get("DataResources", [])]
    management = any(s.get("IncludeManagementEvents") and not s.get("ExcludeManagementEventSources") for s in full)
    management |= any(_advanced_covers(s, "Management") for s in advanced)
    matched_s3 = []
    for scope in s3_scopes:
        basic_match = any(
            scope.startswith(prefix) for item in data if item.get("Type") == "AWS::S3::Object"
            for prefix in item.get("Values", []) if prefix
        )
        advanced_match = any(_advanced_covers(s, "Data", "AWS::S3::Object", scope) for s in advanced)
        if basic_match or advanced_match:
            matched_s3.append(scope)
    kb_data = bool(kb_arn) and any(_advanced_covers(s, "Data", "AWS::Bedrock::KnowledgeBase", kb_arn) for s in advanced)
    return management, matched_s3, kb_data


def _recent(value, days):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return False
    if not isinstance(value, datetime):
        return False
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return 0 <= (datetime.now(timezone.utc) - value).total_seconds() <= days * 86400


def evaluate_audit(reader, bucket_arn, kb_arn, region, parameters, *, prefixes=None, selected=None):
    mark = reader.mark()
    trails_response = reader.call("cloudtrail", "describe_trails", region=region, includeShadowTrails=True)
    trails = (trails_response or {}).get("trailList") or []
    audit = []
    s3_scopes = [f"{bucket_arn}/{prefix}" for prefix in prefixes or [""]] if bucket_arn else []
    covered_s3, management, kb_data = set(), False, False
    for trail in trails:
        arn = trail.get("TrailARN")
        home = trail.get("HomeRegion") or region
        if not arn or (home != region and not trail.get("IsMultiRegionTrail")):
            continue
        status = reader.call("cloudtrail", "get_trail_status", region=home, Name=arn)
        selectors = (reader.call("cloudtrail", "get_event_selectors", region=home, TrailName=arn)
                     if selected is None or "SEG-07-M01" in selected else None)
        audit.append((trail, status or {}, home))
        if (status or {}).get("IsLogging") and selectors is not None:
            has_management, matched_s3, has_kb = _observed_classes(selectors, s3_scopes, kb_arn)
            covered_s3.update(matched_s3)
            management |= has_management
            kb_data |= has_kb

    classes = {name: CLASS_NAMES.get(name.strip().lower()) for name in parameters.get("audit_event_classes") or []}
    requested = set(classes.values()) - {None}
    observed = {"management": management, "s3_data": bool(s3_scopes) and len(covered_s3) == len(s3_scopes),
                "kb_data": kb_data}
    if not audit:
        state, reason = "Por revisar", "No se observaron trails aplicables en la región. Pueden existir otros mecanismos."
    elif not requested or any(value is None for value in classes.values()):
        state, reason = "Por revisar", "Faltan clases de evento reconocidas para evaluar el requisito."
    elif all(observed[name] for name in requested):
        state, reason = "Cumple", "Las clases configuradas se observaron en trails activos para el alcance."
    else:
        state, reason = "Por revisar", "La cobertura no se acreditó para todas las clases. Se deben revisar filtros y mecanismos adicionales."
    rows = [_row(reader, mark, "SEG-07-M01", kb_arn or bucket_arn, state, reason, {
        "region": region, "trails_observed": len(audit), "trails_activos": sum(status.get("IsLogging") is True for _, status, _ in audit),
        "required_classes": sorted(requested), "unrecognized_classes": [k for k, v in classes.items() if not v],
        "observed_classes": observed, "s3_prefixes_covered": len(covered_s3), "s3_prefixes_in_scope": len(s3_scopes),
    })]

    if not parameters.get("opt_in_enabled") or (selected is not None and "SEG-07-M02" not in selected):
        return rows
    if not audit:
        rows.append(_row(reader, mark, "SEG-07-M02", kb_arn or bucket_arn, "Por revisar",
                         "No se identificó un canal aplicable para observar entregas.", {}))
    for trail, status, home in audit:
        delivery_mark = reader.mark()
        arn = trail["TrailARN"]
        # Replay the cached call so each delivery row references its exact evidence.
        reader.call("cloudtrail", "get_trail_status", region=home, Name=arn)
        names = ["S3"] if trail.get("S3BucketName") else []
        if trail.get("CloudWatchLogsLogGroupArn"):
            names.append("CloudWatch Logs")
        destinations = {
            "S3": (status.get("LatestDeliveryTime"), bool(status.get("LatestDeliveryError"))),
            "CloudWatch Logs": (status.get("LatestCloudWatchLogsDeliveryTime"), bool(status.get("LatestCloudWatchLogsDeliveryError"))),
        }
        evidence = [{"destination": name, "last_delivery": destinations[name][0],
                     "delivery_error_reported": destinations[name][1]} for name in names]
        if evidence and any(item["delivery_error_reported"] for item in evidence):
            state = "No cumple" if parameters.get("require_audit") else "Por revisar"
            reason = "CloudTrail informa un error en su último estado de entrega."
        elif evidence and status.get("IsLogging") and all(_recent(item["last_delivery"], parameters["observation_window_days"]) for item in evidence):
            state, reason = "Cumple", "Se observó una entrega dentro de la ventana para cada destino configurado."
        else:
            state, reason = "Por revisar", "No hay entregas recientes observadas para todos los destinos."
        rows.append(_row(reader, delivery_mark, "SEG-07-M02", arn, state, reason, {
            "is_logging": status.get("IsLogging"), "destinations": evidence,
            "observation_window_days": parameters["observation_window_days"],
        }))
    return rows

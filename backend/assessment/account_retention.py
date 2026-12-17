"""Read metadata of existing backups and explicitly linked delivery targets."""

from datetime import timedelta


def _location(arn):
    fields = (arn or "").split(":", 5)
    if len(fields) == 6 and fields[0] == "arn":
        return fields[3] or None
    return None


def _published_destinations(reader, kb_arn, source_arn, region):
    linked = {arn for arn in (kb_arn, source_arn) if arn}
    if not linked:
        return []
    sources = reader.pages("logs", "describe_delivery_sources", "deliverySources", region=region)
    names = sorted({source["name"] for source in sources or [] if source.get("name")
                    and linked.intersection(source.get("resourceArns") or [])})
    destinations = set()
    for offset in range(0, len(names), 20):
        deliveries = reader.pages("logs", "describe_deliveries", "deliveries", region=region,
                                  deliverySourceNames=names[offset:offset + 20])
        for delivery in deliveries or []:
            arn = delivery.get("deliveryDestinationArn")
            if not arn:
                continue
            if ":delivery-destination:" in arn:
                response = reader.call("logs", "get_delivery_destination", region=_location(arn) or region,
                                       name=arn.rsplit(":", 1)[-1])
                details = (response or {}).get("deliveryDestination") or {}
                arn = (details.get("deliveryDestinationConfiguration") or {}).get("destinationResourceArn")
            if arn:
                destinations.add(arn.removesuffix(":*"))
    return sorted(destinations)


def evaluate_related_retention(reader, kb_arn, source_arn, bucket_arn, region, source_region, parameters):
    if not parameters.get("opt_in_enabled"):
        return []
    mark = reader.mark()
    days = parameters["observation_window_days"]
    source_region = source_region or region
    points, copies = [], []
    if bucket_arn:
        points = reader.pages("backup", "list_recovery_points_by_resource", "RecoveryPoints",
                              region=source_region, ResourceArn=bucket_arn, input_token="NextToken", output_token="NextToken")
        copies = reader.pages("backup", "list_copy_jobs", "CopyJobs", region=source_region,
                              ByResourceArn=bucket_arn, ByCreatedAfter=reader.started_at - timedelta(days=days),
                              input_token="NextToken", output_token="NextToken")
    backups = []
    for point in points or []:
        arn, vault = point.get("RecoveryPointArn"), point.get("BackupVaultName")
        if not arn or not vault:
            continue
        detail = reader.call("backup", "describe_recovery_point", region=_location(arn) or source_region,
                             BackupVaultName=vault, RecoveryPointArn=arn)
        if detail:
            backups.append({"status": detail.get("Status"), "region": _location(detail.get("BackupVaultArn")),
                            "expire_after_days": (detail.get("Lifecycle") or {}).get("DeleteAfterDays"),
                            "expiration_date": (detail.get("CalculatedLifecycle") or {}).get("DeleteAt")})
    copy_regions = [_location(job.get("DestinationBackupVaultArn")) for job in copies or [] if job.get("State") == "COMPLETED"]
    destinations = _published_destinations(reader, kb_arn, source_arn, region)
    logged = []
    locations = [item["region"] for item in backups if item.get("status") == "COMPLETED"] + copy_regions
    for arn in destinations:
        if ":log-group:" in arn:
            log_region = _location(arn)
            locations.append(log_region)
            groups = reader.pages("logs", "describe_log_groups", "logGroups", region=log_region or region, logGroupIdentifiers=[arn])
            for group in groups or []:
                identifier = (group.get("logGroupArn") or group.get("arn") or "").removesuffix(":*")
                if identifier != arn:
                    continue
                logged.append({"arn": arn, "days": group.get("retentionInDays"),
                               "indefinite": group.get("retentionInDays") is None})
        elif ":s3:::" in arn:
            name = arn.split(":::")[-1].split("/", 1)[0]
            result = reader.call("s3", "get_bucket_location", Bucket=name)
            if result is not None:
                location = result.get("LocationConstraint") or "us-east-1"
                locations.append("eu-west-1" if location == "EU" else location)
            else:
                locations.append(None)
        else:
            locations.append(_location(arn))

    allowed = set(parameters.get("allowed_regions") or [])
    resolved = {loc for loc in locations if loc}
    outside = resolved - allowed if allowed else set()
    if outside:
        residency, residence_reason = "No cumple", "Se observó una copia o un destino fuera de las regiones permitidas."
    elif allowed and locations and all(locations):
        residency, residence_reason = "Cumple", "Las copias y destinos vinculados observados están en regiones permitidas."
    else:
        residency, residence_reason = "Por revisar", "Faltan destinos vinculados, ubicaciones o un criterio de residencia."

    minimum, maximum = parameters.get("retention_min_days"), parameters.get("retention_max_days")
    expiry_days = [row["expire_after_days"] for row in backups if row["expire_after_days"] is not None]
    expiry_days += [row["days"] for row in logged if row["days"] is not None]
    indefinite_logs = sum(group["indefinite"] for group in logged)
    violations = sum((minimum is not None and n < minimum) or (maximum is not None and n > maximum) for n in expiry_days)
    if violations or (maximum is not None and indefinite_logs):
        retention, retention_reason = "No cumple", "La expiración observada incumple el plazo configurado."
    elif (minimum is not None or maximum is not None) and expiry_days and len(expiry_days) == len(backups) + len(destinations):
        retention, retention_reason = "Cumple", "Los plazos observados de copias y registros vinculados satisfacen el criterio."
    else:
        retention, retention_reason = "Por revisar", "Faltan plazos de las copias o registros vinculados o un criterio de retención."

    evidence = {
        "linked_destinations": destinations, "backup_points": len(points or []), "backup_details": backups,
        "copy_jobs_in_window": len(copies or []), "completed_copies": len(copy_regions),
        "regions_observed": sorted(resolved), "regions_outside_policy": sorted(outside), "log_retention": logged,
        "window_days": days,
    }
    errors = reader.errors(mark)
    output = []
    for mid, status, reason in [("CUM-02-M03", residency, residence_reason), ("CUM-06-M02", retention, retention_reason)]:
        output.append({
            "measurement_id": mid, "resource_arn": bucket_arn or kb_arn, "resource_type": "related-backup-and-logs",
            "status": "No medido" if errors else status,
            "reason": "Alguna consulta sobre los destinos vinculados falló." if errors else reason,
            "raw_evidence": evidence, "error": errors or None,
            "limitations": ["Se consideran respuestas de servicios existentes y destinos con asociación explícita. No se consultan copias ni entradas de log."],
            "evidence_refs": reader.refs(mark),
        })
    return output

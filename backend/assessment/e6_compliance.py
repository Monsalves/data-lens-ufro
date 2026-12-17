"""Data sensitivity, locations and lifecycle configuration for linked resources."""

from collections import Counter
import re
import unicodedata

from .e6_model import NA, Probe
from .e6_security import observed
from .e6_visibility import deliveries, document_ref, log_group, tag_keys
from .origin_rules import _parse_time

CLASS_KEYS = {"classification", "dataclassification", "clasificacion", "sensitivity", "datasensitivity",
              "sensibilidad", "confidentiality", "confidencialidad", "pii", "dataclass"}
COUNTRIES = {
    "us-east-1": "US", "us-east-2": "US", "us-west-1": "US", "us-west-2": "US",
    "us-gov-east-1": "US", "us-gov-west-1": "US", "ca-central-1": "CA", "ca-west-1": "CA",
    "sa-east-1": "BR", "mx-central-1": "MX", "eu-west-1": "IE", "eu-west-2": "GB",
    "eu-west-3": "FR", "eu-central-1": "DE", "eu-central-2": "CH", "eu-north-1": "SE",
    "eu-south-1": "IT", "eu-south-2": "ES", "ap-northeast-1": "JP", "ap-northeast-2": "KR",
    "ap-northeast-3": "JP", "ap-south-1": "IN", "ap-south-2": "IN", "ap-east-1": "HK",
    "ap-east-2": "TW", "ap-southeast-1": "SG", "ap-southeast-2": "AU", "ap-southeast-3": "ID",
    "ap-southeast-4": "AU", "ap-southeast-5": "MY", "ap-southeast-6": "NZ", "ap-southeast-7": "TH",
    "af-south-1": "ZA", "me-south-1": "BH", "me-central-1": "AE", "il-central-1": "IL",
    "cn-north-1": "CN", "cn-northwest-1": "CN",
}


def classification(scan, ref):
    p = Probe(scan, [ref])
    keys, issue = tag_keys(p, scan.resources[ref])
    rows = [{"resource_ref": ref, "key": key, "value": None, "match_reason": "nombre de clave indicativo"} for key in keys or []
            if re.sub(r"[^a-z]", "", unicodedata.normalize("NFD", key.casefold())) in CLASS_KEYS]
    p.add("classification_tags_observed", len(rows) if keys is not None else None, issue=issue)
    p.unit("CUM-01", {"classification_tags": rows if keys is not None else None, "macie": None},
           identity=ref, limitations=["Las claves indican clasificación declarada. Los valores de etiquetas se omiten por privacidad."])


def macie(scan, source, scope):
    p = Probe(scan, scope)
    region, name, arn = source["region"], source["bucket_arn"].split(":::")[-1], source["bucket_arn"]
    session, issue = p.api("macie2", "get_macie_session", region=region)
    # AccessDeniedException can also mean Macie has not been enabled. Only a positive session status resolves this.
    state = (session or {}).get("status")
    availability = "disabled" if state in {"PAUSED", "DISABLED"} else "available" if state == "ENABLED" else "unknown"
    p.add("macie_available", availability == "available" if availability != "unknown" else None,
          issue="SERVICE_NOT_ENABLED" if availability == "disabled" else issue)
    rows = {}
    coverage = None
    findings_issue = None
    ids = None
    if availability == "available":
        criteria = {"criterion": {"category": {"eq": ["CLASSIFICATION"]}, "resourcesAffected.s3Bucket.name": {"eq": [name]},
                                  "archived": {"eq": ["false"]}}}
        ids, findings_issue = p.api("macie2", "list_findings", key="findingIds", region=region, findingCriteria=criteria)
        ids = list(dict.fromkeys(ids)) if ids is not None else None
        for start in range(0, min(len(ids or []), 1000), 50):
            part = ids[start:start + 50]
            raw, problem = p.api("macie2", "get_findings", region=region, findingIds=part)
            findings_issue = findings_issue or problem
            retrieved = {f.get("id") for f in (raw or {}).get("findings", [])}
            if set(part) - retrieved:
                findings_issue = findings_issue or "DETAIL_MISSING"
            for finding in (raw or {}).get("findings", []):
                if finding.get("id") not in part or finding.get("category") != "CLASSIFICATION":
                    continue
                resources = finding.get("resourcesAffected") or {}
                bucket, obj = resources.get("s3Bucket") or {}, resources.get("s3Object") or {}
                key = obj.get("key")
                if bucket.get("name") != name or not key:
                    continue
                if not p.reader.object_key_startswith(key, source["prefixes"] or [""]) or (
                        p.reader.object_key_startswith(key, source["exclusions"])):
                    continue
                result = (finding.get("classificationDetails") or {}).get("result") or {}
                types = []
                result_sets = [d for s in result.get("sensitiveData", []) for d in s.get("detections", [])]
                result_sets += ((result.get("customDataIdentifiers") or {}).get("detections") or [])
                for detection in result_sets:
                    types.append({"type": detection.get("type") or detection.get("arn"),
                                  "occurrence_count": detection.get("count")})
                doc = document_ref(scan, source, key)
                row = {"document_ref": doc, "category": finding.get("category"), "type": finding.get("type"),
                       "occurrence_count": (
                           sum(t["occurrence_count"] for t in types) if types and all(t["occurrence_count"] is not None for t in types) else None),
                       "severity": (finding.get("severity") or {}).get("description"), "detections": types}
                dedup = (doc, obj.get("versionId"), row["type"])
                updated_at = _parse_time(finding.get("updatedAt"))
                previous = rows.get(dedup)
                if previous is None or updated_at and (previous[0] is None or updated_at > previous[0]):
                    rows[dedup] = updated_at, row
        if ids and len(ids) > 1000:
            findings_issue = findings_issue or "DETAIL_LIMIT"
        if source["unknown_filters"]:
            findings_issue = findings_issue or "FILTER_UNRESOLVED"
        profile, problem = p.api("macie2", "get_resource_profile", region=region, resourceArn=arn)
        statistics = (profile or {}).get("statistics") or {}
        items = statistics.get("totalItemsClassified")
        coverage = {"metric_name": "totalItemsClassified", "scope": "bucket", "observed_value": items, "denominator": None,
                    "observed_at": (profile or {}).get("profileUpdatedAt"),
                    "method": "Macie GetResourceProfile. Estadística del bucket completo."}
        p.add("macie_bucket_items_classified", items, issue=problem)
        observed(p, "macie_findings_observed", len(rows) if ids is not None else None, findings_issue)
    else:
        p.add("macie_findings_observed", None, status=NA if availability == "disabled" else None,
              issue="SERVICE_NOT_ENABLED" if availability == "disabled" else issue)
    findings = [row for _, row in rows.values()]
    counts = Counter(row["type"] for row in findings)
    occurrences = Counter()
    for row in findings:
        for detection in row["detections"]:
            if detection["type"] and detection["occurrence_count"] is not None:
                occurrences[detection["type"]] += detection["occurrence_count"]
    p.unit("CUM-01", {"classification_tags": None, "macie": {"availability": availability,
        "query_complete": not findings_issue if ids is not None else None,
        "findings": findings if ids is not None else None, "finding_count": len(rows) if ids is not None else None,
        "unique_documents": len({r["document_ref"] for r in findings}) if ids is not None else None,
        "counts_by_type": dict(counts) if ids is not None else None,
        "occurrences_by_data_type": dict(occurrences) if ids is not None else None, "coverage": coverage}},
        limitations=["Macie aplica su propia cobertura por formato, cifrado y muestreo. Cero no acredita ausencia de datos sensibles.",
                     "Los hallazgos repetidos conservan el más reciente por objeto, versión y tipo."])


def region_of(arn):
    fields = (arn or "").split(":", 5)
    return fields[3] or None if len(fields) == 6 and fields[0] == "arn" else None


def bucket_location(p, arn, *, owner=None, initial_region=None):
    if owner is not None and owner != p.scan.account:
        return None, "OUT_OF_SCOPE"
    name = arn.split(":::")[-1]
    result, issue = p.api("s3", "get_bucket_location", region=initial_region, Bucket=name,
                          **({"ExpectedBucketOwner": owner} if owner else {}))
    if result is not None:
        value = result.get("LocationConstraint") or "us-east-1"
        return "eu-west-1" if value == "EU" else value, None
    if issue in {"ACCESS_DENIED", "OUT_OF_SCOPE"}:
        return None, issue
    head, head_issue = p.api("s3", "head_bucket", region=initial_region, Bucket=name,
                    **({"ExpectedBucketOwner": owner} if owner else {}))
    if head_issue in {"ACCESS_DENIED", "OUT_OF_SCOPE"}:
        return None, head_issue
    event = p.reader.last_error()
    value = ((head or {}).get("BucketRegion") or ((head or {}).get("ResponseMetadata", {}).get("HTTPHeaders") or {}).get(
        "x-amz-bucket-region") or (event or {}).get("observed_bucket_region"))
    return (value, None) if isinstance(value, str) and re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-\d{1,2}", value) else (None, issue)


def replication(p, source):
    bucket = source["bucket_arn"].split(":::")[-1]
    response, issue = p.api("s3", "get_bucket_replication", region=source["region"], Bucket=bucket,
                            absent=("ReplicationConfigurationNotFoundError",))
    if response is None:
        return [] if issue == "ABSENT_CONFIRMED" else None, issue
    return (response.get("ReplicationConfiguration") or {}).get("Rules", []), issue


def backups(p, source):
    arn, region = source["bucket_arn"], source["region"]
    params = {"region": region, "input_token": "NextToken", "output_token": "NextToken"}
    points, point_issue = p.api("backup", "list_recovery_points_by_resource", key="RecoveryPoints", ResourceArn=arn, **params)
    copies, copy_issue = p.api("backup", "list_copy_jobs", key="CopyJobs", ByResourceArn=arn,
                              ByCreatedAfter=_parse_time(p.scan.window["from"]), **params)
    rows = []
    for point in (points or [])[:200]:
        ref, vault = point.get("RecoveryPointArn"), point.get("BackupVaultName")
        if not ref or not vault:
            point_issue = point_issue or "DETAIL_MISSING"
            continue
        detail, problem = p.api("backup", "describe_recovery_point", region=region_of(ref) or region,
                                BackupVaultName=vault, RecoveryPointArn=ref)
        point_issue = point_issue or problem
        rows.append((point, detail))
    if points and len(points) > 200:
        point_issue = point_issue or "DETAIL_LIMIT"
    return rows if points is not None else None, copies, point_issue, copy_issue


def location_fact(ref, role, region, basis, certainty):
    return {"resource_ref": ref, "role": role, "region": region, "country": COUNTRIES.get(region),
            "jurisdiction_label": None, "location_basis": basis, "certainty": certainty if region else "unresolved"}


def place(scan, ref, role):
    p = Probe(scan, [ref], *scan.resources[ref]["evidence_refs"])
    region = scan.resources[ref]["region"]
    p.add("region", region, issue="ASSOCIATION_UNRESOLVED" if not region else None)
    p.unit("CUM-02", {"locations": [location_fact(ref, role, region,
        "S3 GetBucketLocation o cabecera de HeadBucket" if role == "source" else "ARN o configuración E5", "verified")],
        "replication_rules": None, "backup_destinations": None, "log_destinations": None,
        "processing_profiles": None, "geo_edges": []}, identity=(ref, role),
        limitations=["La región configurada aproxima la localización. No identifica tránsito real ni jurisdicción aplicable."])


def related_locations(scan, source, scope):
    p = Probe(scan, scope)
    src_ref = scope[-1]
    rules, issue = replication(p, source)
    rows, locations, geo = [], [], []
    observed(p, "replication_rules_observed", len(rules) if rules is not None else None, issue)
    for rule in rules or []:
        dest = rule.get("Destination") or {}
        arn, account = dest.get("Bucket"), dest.get("Account")
        prefix = rule.get("Prefix") or (rule.get("Filter") or {}).get("Prefix") or (
            (rule.get("Filter") or {}).get("And") or {}).get("Prefix") or ""
        rule_filter = rule.get("Filter") or {}
        and_filter = rule_filter.get("And") or {}
        extra = bool((set(rule_filter) - {"Prefix", "And"}) or (set(and_filter) - {"Prefix"}))
        included = source["prefixes"] or [""]
        applies = "unresolved" if extra or source["unknown_filters"] else "overlap" if any(
            x.startswith(prefix) or prefix.startswith(x) for x in included) else "disjoint"
        region = problem = ref = None
        enabled = rule.get("Status") == "Enabled"
        if arn and enabled and applies != "disjoint":
            region, problem = bucket_location(p, arn, owner=account, initial_region=source["region"])
            p.add(f"replica_region_{len(rows) + 1}", region, issue=problem)
            ref = scan.resource("s3_bucket", "s3", arn, arn=arn, name=arn.split(":::")[-1], region=region, account=account)
            locations.append(location_fact(ref, "replica", region, "GetBucketReplication y GetBucketLocation", "configured"))
            scan.edge(src_ref, ref, "replicates_to", p.reader.refs(p.mark), certainty="configured" if region else "unresolved")
            geo.append({"from_ref": src_ref, "to_ref": ref, "relation_type": "replicates_to",
                        "certainty": "configured" if region else "unresolved", "evidence_refs": p.reader.refs(p.mark)})
        rows.append({"source_ref": src_ref, "destination_ref": ref, "destination_region": region,
                     "enabled": enabled, "prefix_filter": prefix, "scope_applicability": applies, "replication_configured": True})
    points, copies, point_issue, copy_issue = backups(p, source)
    observed(p, "backup_points_observed", len(points) if points is not None else None, point_issue)
    observed(p, "backup_copy_jobs_observed", len(copies) if copies is not None else None, copy_issue)
    destinations = {}
    for row, detail in points or []:
        arn = (detail or {}).get("BackupVaultArn")
        if arn:
            destinations.setdefault(arn, {"copy_configured": None, "observed_recovery_point": False})
            destinations[arn]["observed_recovery_point"] |= ((detail or {}).get("Status") or row.get("Status")) == "COMPLETED"
    for copy in copies or []:
        arn = copy.get("DestinationBackupVaultArn")
        if arn:
            data = destinations.setdefault(arn, {"copy_configured": None, "observed_recovery_point": False})
            data["observed_recovery_point"] |= copy.get("State") == "COMPLETED" and bool(copy.get("DestinationRecoveryPointArn"))
    results = []
    for arn, values in sorted(destinations.items()):
        region = region_of(arn)
        ref = scan.resource("backup_vault", "backup", arn, arn=arn, region=region)
        results.append({"resource_ref": ref, "source_ref": src_ref, "kind": "vault", "region": region, **values})
        locations.append(location_fact(ref, "backup", region, "AWS Backup", "verified" if values["observed_recovery_point"] else "potential"))
        certainty = "verified" if values["observed_recovery_point"] else "potential"
        scan.edge(src_ref, ref, "backup_destination", p.reader.refs(p.mark), certainty=certainty)
        geo.append({"from_ref": src_ref, "to_ref": ref, "relation_type": "backup_destination",
                    "certainty": certainty, "evidence_refs": p.reader.refs(p.mark)})
    p.unit("CUM-02", {"locations": locations, "replication_rules": rows if rules is not None else None,
        "backup_destinations": results if points is not None or copies is not None else None, "log_destinations": None,
        "processing_profiles": None, "geo_edges": geo},
        limitations=["Una regla documenta un destino configurado. Los trabajos de copia corresponden a la ventana observada."])


def processing_locations(scan, kb, kb_ref, models):
    p = Probe(scan, [kb_ref])
    profiles, logs, locations, geo = [], [], [], []
    for action, arn in sorted(set(models)):
        if "inference-profile/" not in arn:
            continue
        model, issue = p.api("bedrock", "get_inference_profile", region=region_of(arn), inferenceProfileIdentifier=arn)
        regions = sorted({r for m in (model or {}).get("models", []) if (r := region_of(m.get("modelArn")))})
        p.add(f"{action}_possible_regions", regions or None, issue=issue)
        ref = scan.resource("inference_profile", "bedrock", arn, arn=arn, region=region_of(arn))
        scan.edge(kb_ref, ref, f"uses_{action}_profile", p.reader.refs(p.mark))
        profiles.append({"profile_ref": ref, "operation": action, "profile_type": (model or {}).get("type"),
                         "possible_regions": regions or None, "region_resolution": "potential" if regions else "unresolved"})
        locations.extend(location_fact(ref, "processing", region, "GetInferenceProfile", "potential") for region in regions)
        geo.append({"from_ref": kb_ref, "to_ref": ref, "relation_type": "uses_processing_profile",
                    "certainty": "potential" if regions else "unresolved", "evidence_refs": p.reader.refs(p.mark)})
    outputs, issue = deliveries(p, kb["arn"])
    observed(p, "log_destinations_observed", len(outputs) if outputs is not None else None, issue)
    for output in outputs or []:
        arn = output.get("resource_ref")
        if not arn:
            continue
        region = region_of(arn)
        if ":s3:::" in arn:
            region, problem = bucket_location(p, arn, initial_region=scan.region)
            p.add(f"log_destination_region_{len(logs) + 1}", region, issue=problem)
        kind = "log_group" if ":log-group:" in arn else "s3_bucket" if ":s3:::" in arn else "log_destination"
        ref = scan.resource(kind, arn.split(":")[2], arn, arn=arn, region=region)
        locations.append(location_fact(ref, "log", region, "CloudWatch Logs delivery", "configured"))
        scan.edge(kb_ref, ref, "delivers_logs_to", p.reader.refs(p.mark), certainty="configured" if region else "unresolved")
        logs.append({"source_ref": kb_ref, "destination_ref": ref, "region": region})
        geo.append({"from_ref": kb_ref, "to_ref": ref, "relation_type": "delivers_logs_to",
                    "certainty": "configured" if region else "unresolved", "evidence_refs": p.reader.refs(p.mark)})
    p.unit("CUM-02", {"locations": locations, "replication_rules": None, "backup_destinations": None,
        "log_destinations": logs if outputs is not None else None, "processing_profiles": profiles, "geo_edges": geo},
        identity=(kb_ref, "destinations"), limitations=["Las regiones de inferencia son destinos posibles."])


def retention(scan, source, scope):
    p = Probe(scan, scope)
    src_ref = scope[-1]
    args = {"region": source["region"], "Bucket": source["bucket_arn"].split(":::")[-1]}
    life, issue = p.api("s3", "get_bucket_lifecycle_configuration", **args, absent=("NoSuchLifecycleConfiguration",))
    rules = (life or {}).get("Rules", []) if life is not None or issue == "ABSENT_CONFIRMED" else None
    p.add("lifecycle_rules_observed", len(rules) if rules is not None else None, issue=issue)
    version, issue = p.api("s3", "get_bucket_versioning", **args)
    p.add("versioning_status", version.get("Status", "not_configured") if version is not None else None, issue=issue)
    lock, issue = p.api("s3", "get_object_lock_configuration", **args, absent=("ObjectLockConfigurationNotFoundError",))
    locked = (lock or {}).get("ObjectLockConfiguration") or {}
    default = (locked.get("Rule") or {}).get("DefaultRetention") or {}
    lock_observed = lock is not None or issue == "ABSENT_CONFIRMED"
    p.add("object_lock_enabled", locked.get("ObjectLockEnabled") == "Enabled" if lock_observed else None, issue=issue)
    replicas, issue = replication(p, source)
    p.add("replication_configuration_observed", len(replicas) if replicas is not None else None, issue=issue)
    projected = [{"rule_ref": r.get("ID"), "enabled": r.get("Status") == "Enabled", "filters": r.get("Filter", r.get("Prefix")),
                  "transitions": r.get("Transitions"), "expiration": r.get("Expiration"),
                  "noncurrent_transitions": r.get("NoncurrentVersionTransitions"), "noncurrent_expiration": r.get("NoncurrentVersionExpiration"),
                  "expired_delete_marker": (r.get("Expiration") or {}).get("ExpiredObjectDeleteMarker")}
                 for r in rules] if rules is not None else None
    points, _, backup_issue, _ = backups(p, source)
    observed(p, "backup_retention_observed", sum(detail is not None for _, detail in points) if points is not None else None, backup_issue)
    retained = []
    for summary, detail in points or []:
        data = detail or {}
        key = summary["RecoveryPointArn"]
        ref = scan.resource("recovery_point", "backup", key, arn=key, region=region_of(key) or source["region"])
        scan.edge(src_ref, ref, "has_recovery_point", p.reader.refs(p.mark))
        plan = data.get("CreatedBy") or {}
        lifecycle = data.get("Lifecycle") or {}
        rule = None
        if plan.get("BackupPlanId") and plan.get("BackupPlanVersion") and plan.get("BackupRuleId"):
            plan_region = region_of(plan.get("BackupPlanArn")) or source["region"]
            versioned, problem = p.api("backup", "get_backup_plan", region=plan_region,
                BackupPlanId=plan["BackupPlanId"], VersionId=plan["BackupPlanVersion"])
            rule = next((row for row in ((versioned or {}).get("BackupPlan") or {}).get("Rules", [])
                         if row.get("RuleId") == plan["BackupRuleId"]), None)
            p.add(f"backup_rule_observed_{len(retained) + 1}", True if rule else None, issue=problem)
        retained.append({"recovery_point_ref": ref, "plan_ref": plan.get("BackupPlanArn"),
                         "delete_after_days": lifecycle.get("DeleteAfterDays"),
                         "move_to_cold_after_days": lifecycle.get("MoveToColdStorageAfterDays"),
                         "calculated_delete_at": (data.get("CalculatedLifecycle") or {}).get("DeleteAt"),
                         "basis": "observed_recovery_point" if detail is not None else "unresolved",
                         "plan_rule_lifecycle": (rule or {}).get("Lifecycle"),
                         "plan_copy_actions": [{"destination_vault": row.get("DestinationBackupVaultArn"),
                                                "lifecycle": row.get("Lifecycle")} for row in rule.get("CopyActions", [])]
                         if rule is not None else None})
    if "id" in source:
        p.add("kb_deletion_policy", source.get("data_deletion_policy"))
    p.unit("CUM-06", {"s3_lifecycle": {"rules": projected, "versioning_status": version.get("Status", "not_configured") if version is not None else None,
        "object_lock": {"enabled": locked.get("ObjectLockEnabled") == "Enabled", "default_mode": default.get("Mode"),
                        "default_retention_days": default.get("Days"), "default_retention_years": default.get("Years")}
        if lock_observed else None},
        "kb_deletion_policy": source.get("data_deletion_policy"),
        "replication_delete_marker_status": [{"rule_ref": row.get("ID"), "status": (row.get("DeleteMarkerReplication") or {}).get("Status")}
                                             for row in replicas] if replicas is not None else None,
        "backup_retention": retained if points is not None else None, "logs_retention": None,
        "links_to_freshness": ["CAL-02"] if "id" in source else []},
        limitations=["Las reglas describen configuración. Los plazos se registran por capa y no se suman."])


def log_retention(scan, kb, ref):
    p = Probe(scan, [ref])
    outputs, issue = deliveries(p, kb["arn"])
    observed(p, "associated_delivery_count", len(outputs) if outputs is not None else None, issue)
    rows = []
    for output in outputs or []:
        arn = output.get("resource_ref")
        if not arn or ":log-group:" not in arn:
            continue
        arn, region, group, problem = log_group(p, arn)
        days = group.get("retentionInDays") if group is not None else None
        target = scan.resource("log_group", "logs", arn, arn=arn, region=region)
        scan.edge(ref, target, "delivers_logs_to", p.reader.refs(p.mark))
        rows.append({"destination_ref": target, "retention_days": days,
                     "retention_mode": "configured" if days is not None else "indefinite" if group is not None else "unknown"})
        p.add(f"log_retention_mode_{len(rows)}", rows[-1]["retention_mode"] if group is not None else None,
              issue=problem or ("ASSOCIATION_UNRESOLVED" if group is None else None))
    p.unit("CUM-06", {"s3_lifecycle": None, "kb_deletion_policy": None, "replication_delete_marker_status": None,
        "backup_retention": None, "logs_retention": rows if outputs is not None else None, "links_to_freshness": []},
        identity=(ref, "logs"), limitations=["Considera grupos CloudWatch Logs vinculados a la KB. Las entregas a S3 o Firehose tienen políticas separadas."])


def collect_replica_retention(scan, source, origin):
    p = Probe(scan, [origin])
    rules, _ = replication(p, source)
    for rule in rules or []:
        destination = rule.get("Destination") or {}
        arn, owner = destination.get("Bucket"), destination.get("Account")
        if not arn or rule.get("Status") != "Enabled":
            continue
        filters = rule.get("Filter") or {}
        prefix = rule.get("Prefix") or filters.get("Prefix") or (filters.get("And") or {}).get("Prefix") or ""
        if not any(x.startswith(prefix) or prefix.startswith(x) for x in source["prefixes"] or [""]):
            continue
        if owner and owner != scan.account:
            p.add("replica_retention_observed", None, issue="OUT_OF_SCOPE")
            continue
        region, issue = bucket_location(p, arn, owner=owner or scan.account, initial_region=source["region"])
        if not region:
            p.add("replica_retention_observed", None, issue=issue)
            continue
        ref = scan.resource("s3_bucket", "s3", arn, arn=arn, name=arn.split(":::")[-1], region=region,
                            account=owner, refs=p.reader.refs(p.mark))
        scan.edge(origin, ref, "replicates_to", p.reader.refs(p.mark))
        p.reader.bucket_owners[arn.split(":::")[-1]] = owner or scan.account
        unique_key = (ref, "replica_retention")
        if unique_key not in scan.cache:
            retention(scan, {"bucket_arn": arn, "region": region}, [ref])
            scan.cache[unique_key] = True
    if p.indicators:
        p.unit("CUM-06", {"s3_lifecycle": None, "replica_retention_coverage": None, "links_to_freshness": []},
               identity=(origin, "replica_coverage"), limitations=["Retención de réplicas limitada a destinos de la cuenta accesible."])

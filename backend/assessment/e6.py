"""Execute the E6 evidence contract against a validated E5 selection."""

from collections import defaultdict

from backend.discovery.review import ReviewError
from backend.discovery.topology import MANAGED_CONNECTOR, _arn, _identity_partition

from .aws_reader import Reader
from .e6_catalog import ALIASES, CATALOG, PILLARS
from .e6_compliance import (bucket_location, classification, collect_replica_retention, log_retention, macie, place,
                            processing_locations, related_locations, retention)
from .e6_model import NA, PAGE_LIMIT, UNKNOWN, Probe, Scan, reason, unique
from .e6_quality import freshness, indexing, reliability, vector_health
from .e6_security import audit, exposure_backing, exposure_s3, identity, malware, storage_crypto, transit
from .e6_visibility import metadata, observability, processing, responsibility, sidecars
from .engine import _agent, _fold, _kb_data, _source_data, _vector

SOURCE_ONLY = {"VIS-02-M02", "CAL-02", "CAL-04", "CAL-07", "SEG-08"}
SOURCE_DEPENDENT = SOURCE_ONLY | {"RES-01-M01", "VIS-02-M01", "VIS-04-M01", "SEG-01-06",
                                  "SEG-02", "SEG-03", "SEG-07", "CUM-01", "CUM-02", "CUM-06"}
VECTOR_INSPECTION = {"SEG-01-06": "SEG-01-M01", "SEG-03": "SEG-03-M02", "CAL-08": "SEG-01-M01",
                     "VIS-02-M01": "SEG-01-M01"}


def select(controls, pillars):
    matches = set()
    for item in controls:
        choices = {mid for mid, (_, _, originals) in CATALOG.items()
                   if item in (mid, ALIASES.get(mid), *originals) or ALIASES.get(item) == mid or
                   (item == "VIS-02" and mid.startswith("VIS-02-"))}
        if not choices:
            raise ReviewError(f"Medición E6 v1.0 desconocida: {item}.")
        matches.update(choices)
    requested_pillars = {_fold(pillar) for pillar in pillars}
    supported = {_fold(value) for key, label in PILLARS.items() for value in (key, label)} | {"cumplimiento"}
    if requested_pillars - supported:
        raise ReviewError("El pilar seleccionado no pertenece al catálogo E6 v1.0.")
    selected = [mid for mid, (key, _, _) in CATALOG.items() if (not controls or mid in matches) and
                (not requested_pillars or {_fold(PILLARS[key]), key, "cumplimiento" if key == "compliance" else key}
                 & requested_pillars)]
    if not selected:
        raise ReviewError("Los selectores no incluyen mediciones E6 v1.0.")
    return selected


def missing(scan, ids, scope, code, *, refs=(), status=UNKNOWN):
    for mid in ids:
        p = Probe(scan, scope, *refs)
        p.add("scope_available", None, issue=code, status=status)
        p.unit(mid, {})


def import_evidence(scan, events, prefix):
    for index, item in enumerate(events):
        if isinstance(item, dict):
            eid = f"{prefix}-{index}"
            scan.extra_evidence[eid] = scan.evidence(item, eid)


def attachment_refs(scan, *items):
    return unique(f"e5-{idx}" for item in items for idx in item.get("evidence_indices", [])
                  if type(idx) is int and f"e5-{idx}" in scan.extra_evidence)


def add_cases(scan, kb_ref, links, agents, roles, *, verified):
    for link in links:
        if link is None:
            scan.cases.add(kb_ref)
            continue
        scope = agents[link["agent_scope_id"]]
        agent, alias = _agent(scope, link)
        refs = attachment_refs(scan, link)
        arn = agent.get("arn")
        kind = agent["kind"] if agent["kind"] in {"harness", "runtime", "gateway"} else "agent"
        service = "bedrock-agent" if kind == "agent" else "bedrock-agentcore-control"
        parent = scan.resource(kind, service, arn or agent["id"], arn=arn,
                               name=scope.get("agent_name"), region=scan.region, account=scan.account, refs=refs)
        tail = parent
        if alias.get("id"):
            alias_kind = "agent_alias" if kind == "agent" else "agent_endpoint"
            tail = scan.resource(alias_kind, service, (parent, alias["id"]), name=alias["id"],
                                 region=scan.region, account=scan.account, refs=refs, version=alias.get("version"))
            scan.edge(parent, tail, "has_deployment", refs)
        scan.cases.add(tail)
        gateway = alias.get("gateway_arn")
        op_confirmed = agent["association_status"] == "operator_confirmed"
        provenance, certainty = ("operator_confirmed", "configured") if op_confirmed else ("configuration", "verified")
        gateway_ref = None
        if gateway:
            gateway_ref = scan.resource("gateway", "bedrock-agentcore-control", gateway, arn=gateway, region=scan.region,
                                        account=scan.account, refs=refs)
            if gateway_ref != tail:
                scan.edge(tail, gateway_ref, "uses_gateway", refs, provenance=provenance, certainty=certainty)
            register_role(scan, gateway_ref, alias.get("gateway_role_arn"), "gateway", roles, refs)
        configured = register_role(scan, parent, agent.get("role_arn"), "agent", roles, refs)
        for finding in link["findings"] or [{}]:
            route = gateway_ref or tail
            nodes = {arn: (parent, "agent")} if arn else {}
            if gateway:
                nodes[gateway] = (gateway_ref, "gateway")
            if target := finding.get("target_id"):
                target_ref = scan.resource("gateway_target", "bedrock-agentcore-control", (gateway, target),
                                           name=target, region=scan.region, account=scan.account, refs=refs)
                scan.edge(route, target_ref, "has_gateway_target", refs)
                route = target_ref
            if function := finding.get("lambda_arn"):
                function_ref = scan.resource("lambda", "lambda", function, arn=function,
                                             region=scan.region, account=scan.account, refs=refs)
                native = any(segment.get("kind") == "gateway_lambda" and segment.get("discovery_status") == "VERIFIED_CONFIG"
                             for segment in finding.get("segments", []))
                scan.edge(route, function_ref, "uses_lambda", refs,
                          provenance="configuration" if native else provenance,
                          certainty="verified" if native else certainty)
                if finding.get("discovery_status") == "VERIFIED_CONFIG":
                    register_role(scan, function_ref, finding.get("role_arn"), "gateway_lambda", roles, refs)
                nodes[function] = (function_ref, "gateway_lambda")
                if unqualified := finding.get("lambda_source_function_arn"):
                    nodes[unqualified] = nodes[function]
                route = function_ref
            native_kb = any(segment.get("kind") == "gateway_kb" and segment.get("discovery_status") == "VERIFIED_CONFIG"
                            for segment in finding.get("segments", []))
            scan.edge(route, kb_ref, "references_knowledge_base", refs,
                      provenance="configuration" if native_kb else provenance,
                      certainty="verified" if native_kb else certainty)
            for segment in finding.get("segments", []):
                if segment.get("kind") != "iam_source_role":
                    continue
                role = segment.get("target_arn")
                node, role_kind = nodes.get(segment.get("source_arn"), (None, None))
                if node and role in agent.get("suggested_role_arns", []):
                    register_role(scan, node, role, role_kind, roles, attachment_refs(scan, segment) or refs, suggested=True)
        if kind != "gateway" and verified and not configured and "SEG-04" in scan.selected:
            missing(scan, ["SEG-04"], [tail], "ASSOCIATION_UNRESOLVED", refs=refs)


def register_role(scan, parent, arn, function, roles, refs, *, suggested=False):
    parts = _arn(arn)
    if not parts or parts[:4] != (scan.reader.partition, "iam", "", scan.account) or not parts[-1].startswith("role/"):
        return
    ref = scan.resource("iam_role", "iam", arn, arn=arn, name=arn.rsplit("/", 1)[-1], account=scan.account, refs=refs)
    scan.edge(parent, ref, "uses_role", refs,
              provenance="iam_policy" if suggested else "configuration",
              certainty="suggested" if suggested else "configured")
    roles[ref].add(function)
    return ref


def tagged_resource(scan, ref):
    if "RES-01-M01" in scan.selected:
        responsibility(scan, ref)
    if "CUM-01" in scan.selected:
        classification(scan, ref)


def vector_units(scan, item, kb, kb_ref):
    p = Probe(scan, [kb_ref])
    mids = scan.selected
    selected = {old for new, old in VECTOR_INSPECTION.items() if new in mids}
    vector, problem = _vector(scan.reader, kb, item.get("vector_store") or {}, selected, {})
    region = vector.get("region") or scan.region
    kind = vector.get("type")
    refs = unique(attachment_refs(scan, item.get("vector_store") or {}) + scan.reader.refs(p.mark))
    if problem:
        status = NA if kb["storage"]["type"] not in {None, "MANAGED", "S3_VECTORS", "OPENSEARCH_SERVERLESS"} else UNKNOWN
        code = "UNSUPPORTED_CAPABILITY" if status == NA else "ASSOCIATION_UNRESOLVED"
        if "CAL-08" in mids:
            missing(scan, ["CAL-08"], [kb_ref], code, refs=refs, status=status)
        if status == UNKNOWN:
            missing(scan, set(mids) & {"RES-01-M01", "VIS-02-M01", "SEG-01-06", "SEG-03", "SEG-07", "CUM-01", "CUM-02"},
                    [kb_ref], code, refs=refs)
            scan.edge(kb_ref, None, "uses_vector_storage", refs, certainty="unresolved", reason=code)
        return []
    if kind == "MANAGED":
        if "SEG-01-06" in mids:
            storage_crypto(scan, kb_ref, vector=vector, kind="managed_storage", refs=refs)
        if "CAL-08" in mids:
            vector_health(scan, kb, vector, [kb_ref], refs)
        return []
    if kind not in {"S3_VECTORS", "OPENSEARCH_SERVERLESS"}:
        return []
    service = "s3vectors" if kind == "S3_VECTORS" else "opensearchserverless"
    backing_arn = vector["arn"].partition("/index/")[0] if kind == "S3_VECTORS" else vector["arn"]
    backing_kind = "vector_bucket" if kind == "S3_VECTORS" else "aoss_collection"
    name = backing_arn.rsplit("/", 1)[-1] if kind == "S3_VECTORS" else vector.get("collection_name")
    backing = scan.resource(backing_kind, service, backing_arn, arn=backing_arn, name=name, region=region,
                            account=scan.account, refs=refs)
    index_name = vector.get("index_name") or (kb.get("storage") or {}).get("index_name")
    ix = scan.resource("vector_index", service, vector.get("index_arn") or (backing_arn, index_name) if index_name else None,
                       arn=vector.get("index_arn"), name=index_name, region=region, account=scan.account, refs=refs)
    scan.edge(kb_ref, backing, "uses_vector_storage", refs)
    if ix:
        scan.edge(backing, ix, "contains_index", refs)
        scan.edge(kb_ref, ix, "uses_index", refs)
    tagged_resource(scan, backing)
    if ix and kind == "S3_VECTORS":
        tagged_resource(scan, ix)
    if "VIS-02-M01" in mids:
        metadata(scan, backing, vector.get("description") if service == "opensearchserverless" else None,
                 supported=service == "opensearchserverless", observed=vector.get("collection_confirmed"), refs=refs)
        if ix:
            metadata(scan, ix, None, supported=False, refs=refs)
    if "SEG-03" in mids:
        exposure_backing(scan, kb, vector, backing, refs)
    if "SEG-01-06" in mids:
        if kind == "S3_VECTORS":
            backing_config = (vector.get("bucket") or {}).get("encryptionConfiguration")
            storage_crypto(scan, backing, vector={"encryption": backing_config}, refs=refs)
            if ix:
                raw, _ = scan.reader.cached("s3vectors", "get_index", region=region, indexArn=vector.get("index_arn"))
                settings = ((raw or {}).get("index") or {}).get("encryptionConfiguration")
                storage_crypto(scan, ix, vector={"encryption": settings or backing_config if raw is not None else None}, refs=refs)
        else:
            storage_crypto(scan, backing, vector=vector, refs=refs)
    if "SEG-07" in mids:
        audit(scan, backing)
        if ix and service == "s3vectors":
            audit(scan, ix)
    if "CAL-08" in mids:
        vector_health(scan, kb, vector, [kb_ref, backing] + ([ix] if ix else []), refs)
    if "CUM-02" in mids:
        place(scan, backing, "vector_store")
        if ix:
            place(scan, ix, "vector_store")
    return [backing] + ([ix] if ix else [])


def collect_source(scan, kb, kb_ref, source_item):
    p = Probe(scan, [kb_ref])
    reader, mids = scan.reader, scan.selected
    source, error = _source_data(reader, kb["id"], source_item)
    refs = unique(attachment_refs(scan, source_item) + reader.refs(p.mark))
    if not source:
        errors = reader.errors(p.mark)
        code = reason(errors[-1]) if errors else error or "ASSOCIATION_UNRESOLVED"
        scan.edge(kb_ref, None, "has_data_source", refs, certainty="unresolved", reason=code)
        source_ref = scan.resource("data_source", "bedrock-agent",
                                   (kb["arn"], source_item["id"]), name=source_item.get("name"), region=scan.region,
                                   account=scan.account, refs=refs, freshly_verified=False, native_id=source_item["id"])
        missing(scan, set(mids) & SOURCE_DEPENDENT, [kb_ref, source_ref], code, refs=refs)
        return []
    src_ref = scan.resource("data_source", "bedrock-agent", (kb["arn"], source["id"]), name=source["name"],
                            region=scan.region, account=scan.account, refs=refs, native_id=source["id"],
                            connector_type=source["type"])
    scan.edge(kb_ref, src_ref, "has_data_source", refs, certainty="verified")
    raw, _ = reader.cached("bedrock-agent", "get_data_source", knowledgeBaseId=kb["id"], dataSourceId=source["id"])
    raw = (raw or {}).get("dataSource")
    source["processing_config"] = ((source["detail"].get("dataSourceConfiguration") or {}).get(
        "managedProcessing") or {})
    source["ingestion_config"] = source["detail"].get("vectorIngestionConfiguration") or {}
    if source["bucket_arn"] and (acl_key := source["processing_config"].get("global_acl_document_key")):
        bucket_name = source["bucket_arn"].split(":::")[-1]
        source["processing_config"]["global_acl_document_key"] = reader.object_key(bucket_name, acl_key)
    if kb["type"] == "MANAGED" and raw is not None:
        source["processing_config"]["managed_source_config_observed"] = True
    if "VIS-02-M01" in mids:
        metadata(scan, src_ref, source["detail"]["description"], refs=refs)
    if "CAL-07" in mids:
        reliability(scan, kb, source, [kb_ref, src_ref])
    if "SEG-01-06" in mids:
        key = source.get("server_side_encryption_kms_key_arn")
        if key:
            storage_crypto(scan, src_ref, config=key, kind="ingestion_transient", refs=refs)
    if source["type"] != "S3" or not source["bucket_arn"]:
        if "VIS-04-M01" in mids:
            processing(scan, kb, raw, [kb_ref, src_ref], refs)
        code = "UNSUPPORTED_CAPABILITY" if source_item.get("type") == MANAGED_CONNECTOR else "OUT_OF_SCOPE"
        missing(scan, set(mids) & (SOURCE_ONLY - {"CAL-07"}), [kb_ref, src_ref], code, refs=refs, status=NA)
        return model_refs(None, raw)
    arn = source["bucket_arn"]
    mark = reader.mark()
    owner = source.get("bucket_owner_account_id")
    external = owner is not None and owner != scan.account
    region, loc_issue = (None, "OUT_OF_SCOPE") if external else bucket_location(p, arn, initial_region=scan.region)
    source["region"] = region or scan.region
    source["region_verified"] = bool(region)
    source["kb_type"] = kb["type"]
    source["unknown_filters"] = source.get("inventory_filter_unverified", False)
    bucket = scan.resource("s3_bucket", "s3", arn, arn=arn, name=arn.split(":::")[-1], region=region,
                           account=source.get("bucket_owner_account_id"), refs=reader.refs(mark))
    scan.edge(src_ref, bucket, "reads_from_bucket", refs,
              certainty="unresolved" if external else "configured", reason=loc_issue if external else None)
    scope = [kb_ref, src_ref, bucket]
    if "VIS-04-M01" in mids:
        # Configuration is from the in-scope KB. Format inventory requires S3 access.
        processing(scan, kb, raw, scope, refs, None if external else source)
    if external:
        missing(scan, set(mids) & {"RES-01-M01", "VIS-02-M02", "CAL-02", "CAL-04", "SEG-01-06",
                                    "SEG-02", "SEG-03", "SEG-07", "SEG-08", "CUM-01", "CUM-02", "CUM-06"},
                scope, "OUT_OF_SCOPE", refs=refs)
        return model_refs(None, raw)
    tagged_resource(scan, bucket)
    actions = {
        "VIS-02-M02": lambda: sidecars(scan, source, scope, kb["type"]),
        "CAL-02": lambda: freshness(scan, kb, source, scope),
        "CAL-04": lambda: indexing(scan, kb, source, scope),
        "SEG-01-06": lambda: storage_crypto(scan, bucket, source=source),
        "SEG-02": lambda: transit(scan, source, bucket),
        "SEG-03": lambda: exposure_s3(scan, source, bucket),
        "SEG-07": lambda: audit(scan, bucket, source=source) if region else
                              missing(scan, ["SEG-07"], scope, loc_issue or "ASSOCIATION_UNRESOLVED", refs=reader.refs(mark)),
        "SEG-08": lambda: malware(scan, source, scope) if region and source.get("bucket_owner_account_id") in {None, scan.account} else
                              missing(scan, ["SEG-08"], scope, loc_issue or "OUT_OF_SCOPE", refs=reader.refs(mark)),
        "CUM-01": lambda: macie(scan, source, scope) if region and source.get("bucket_owner_account_id") in {None, scan.account} else
                              missing(scan, ["CUM-01"], scope, loc_issue or "OUT_OF_SCOPE", refs=reader.refs(mark)),
        "CUM-02": lambda: (place(scan, bucket, "source"), related_locations(scan, source, scope)),
        "CUM-06": lambda: retention(scan, source, scope),
    }
    for mid, action in actions.items():
        if mid in mids:
            action()
    if "CUM-06" in mids and reader.opt_in:
        collect_replica_retention(scan, source, bucket)
    return model_refs(None, raw)


def model_refs(kb, data_source):
    refs = []
    if kb:
        detail = kb["detail"]["knowledgeBaseConfiguration"]
        for cfg in (detail.get("vectorKnowledgeBaseConfiguration") or {}, detail.get("managedKnowledgeBaseConfiguration") or {}):
            if cfg.get("embeddingModelArn"):
                refs.append(("embedding", cfg["embeddingModelArn"]))
    source = (data_source or {}).get("vectorIngestionConfiguration") or {}
    config = ((source.get("parsingConfiguration") or {}).get("bedrockFoundationModelConfiguration") or {})
    if config.get("modelArn"):
        refs.append(("parsing", config["modelArn"]))
    return refs


def run(snapshot, scope, selected, connection, session, config, *, opt_in=False, days=30, failure=None):
    reader = Reader(session, config)
    scan = Scan(snapshot, selected, days, reader)
    connection = connection or {}
    actual, expected = connection.get("identity") or {}, snapshot["identity"]
    actual_partition, expected_partition = _identity_partition(actual), _identity_partition(expected)
    if not failure and (actual_partition != "aws" or actual.get("account_id") != expected["account_id"]
                        or connection.get("region") != scan.region
                        or (expected_partition and expected_partition != actual_partition)):
        failure = "ASSESSMENT_SCOPE_MISMATCH"
    if not failure and not scope[1]:
        failure = "NO_SELECTED_KNOWLEDGE_BASE"
    reader.account_id = actual.get("account_id")
    reader.partition = _identity_partition(actual)
    reader.opt_in = opt_in
    reader.max_pages = PAGE_LIMIT
    import_evidence(scan, snapshot.get("evidence", []), "e5")
    import_evidence(scan, connection.get("evidence", []), "sts")
    roles = defaultdict(set)
    if not failure:
        review, subjects = scope
        agents = {r["id"]: r for r in review["agents"]}
        kb_groups = {}
        for item, link, canonical in subjects:
            kb_groups.setdefault(item["knowledge_base_id"], (item, canonical, []))[2].append(link)
        for item, canonical, links in kb_groups.values():
            mark = reader.mark()
            kb, problem = _kb_data(reader, item, canonical)
            refs = unique(attachment_refs(scan, item) + reader.refs(mark))
            arn = kb["arn"] if kb else canonical.get("reviewed_arn")
            kb_ref = scan.resource("knowledge_base", "bedrock-agent", arn or item["knowledge_base_id"],
                                   arn=arn, name=kb.get("name") if kb else None, region=scan.region,
                                   account=scan.account, refs=refs, freshly_verified=bool(kb))
            add_cases(scan, kb_ref, links, agents, roles, verified=kb is not None)
            if not kb or kb["type"] not in {"VECTOR", "MANAGED"}:
                errors = reader.errors(mark)
                missing(scan, selected, [kb_ref], reason(errors[-1]) if errors else
                        "ASSOCIATION_UNRESOLVED" if not kb else "UNSUPPORTED_CAPABILITY", refs=refs,
                        status=UNKNOWN if not kb else NA)
                continue
            tagged_resource(scan, kb_ref)
            kb_role = register_role(scan, kb_ref, kb["detail"].get("roleArn"), "knowledge_base", roles, refs)
            if "SEG-04" in selected and not kb_role:
                missing(scan, ["SEG-04"], [kb_ref], "ASSOCIATION_UNRESOLVED", refs=refs)
            if "VIS-02-M01" in selected:
                metadata(scan, kb_ref, kb["detail"]["description"], refs=refs)
            if "VIS-05-M02" in selected:
                observability(scan, kb, kb_ref)
            if "SEG-03" in selected:
                exposure_backing(scan, kb, {}, kb_ref, refs)
            if "SEG-07" in selected:
                audit(scan, kb_ref)
            vector_units(scan, item, kb, kb_ref)
            source_inventory = item.get("data_sources") or {}
            sources = source_inventory.get("items", [])
            source_refs = attachment_refs(scan, source_inventory)
            if sources and source_inventory.get("status") == "partial":
                missing(scan, set(selected) & (SOURCE_ONLY | {"CUM-01", "CUM-02", "CUM-06"}), [kb_ref],
                        "SOURCE_INVENTORY_INCOMPLETE", refs=source_refs)
            models = model_refs(kb, None)
            if not sources:
                known_empty = source_inventory.get("status") in {"empty", "complete", "resolved"}
                missing(scan, set(selected) & SOURCE_ONLY, [kb_ref], "OUT_OF_SCOPE" if known_empty else "UNKNOWN_APPLICABILITY",
                        refs=unique(refs + source_refs), status=NA if known_empty else UNKNOWN)
                if "VIS-04-M01" in selected:
                    processing(scan, kb, None, [kb_ref], refs,
                               source_applicability=False if known_empty else None)
            for source in sources:
                models.extend(collect_source(scan, kb, kb_ref, source))
            if "CUM-02" in selected:
                place(scan, kb_ref, "kb")
                processing_locations(scan, kb, kb_ref, models)
            if "CUM-06" in selected:
                log_retention(scan, kb, kb_ref)
        if "SEG-04" in selected:
            for ref, functions in roles.items():
                identity(scan, ref, functions)
    return scan.result(failure)

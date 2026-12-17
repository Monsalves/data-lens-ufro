"""Declared security configuration. No content, traffic or permission simulation."""

from fnmatch import fnmatchcase

from .account_rules import _list_value, _policy_document, _secure_transport
from .e6_model import NA, PARTIAL, Probe, unique
from .observations import _accounts, _principals, _statements

NO_POLICY = ("NoSuchBucketPolicy", "NoSuchPolicy", "ResourceNotFoundException")
SCOPE_CONDITION_KEYS = {"aws:sourceaccount", "aws:sourcearn", "aws:principalaccount", "aws:principalarn",
                        "aws:principalorgid", "aws:sourcevpc", "aws:sourcevpce", "aws:securetransport", "s3:tlsversion"}
BLOCK_FIELDS = ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")


def observed(p, key, value, issue, **kwargs):
    return p.add(key, value, issue=issue, status=PARTIAL if value is not None and issue and issue != "ABSENT_CONFIRMED" else None,
                 **kwargs)


def statement_facts(policy):
    rows = []
    for index, row in enumerate(_statements(policy), 1):
        actions = _list_value(row.get("Action"))
        categories = sorted({label for action in actions for prefix, label in (
            ("get", "read"), ("list", "read"), ("retrieve", "read"), ("search", "read"), ("query", "read"),
            ("put", "write"), ("update", "write"), ("write", "write"), ("delete", "delete"), ("*", "wildcard")
        ) if isinstance(action, str) and action.split(":")[-1].lower().startswith(prefix)})
        conditions = {op: sorted(values) for op, values in (row.get("Condition") or {}).items() if isinstance(values, dict)}
        perimeter = {op: {key: value for key, value in fields.items() if key.casefold() in SCOPE_CONDITION_KEYS}
                     for op, fields in (row.get("Condition") or {}).items() if isinstance(fields, dict)}
        rows.append({"statement_ref": f"statement-{index}", "effect": row.get("Effect"), "actions": actions or None,
                     "not_actions": row.get("NotAction"), "resource_patterns": row.get("Resource"),
                     "not_resources": row.get("NotResource"), "principals": row.get("Principal"),
                     "not_principals": row.get("NotPrincipal"), "conditions": conditions,
                     "scope_condition_values": {op: fields for op, fields in perimeter.items() if fields},
                     "applies_to_scope": None,
                     "permissions_categories": categories})
    return rows


def policy_read(p, bucket, region):
    result, issue = p.api("s3", "get_bucket_policy", region=region, Bucket=bucket, absent=NO_POLICY)
    if result is None:
        return None, issue
    document = _policy_document(result.get("Policy"))
    return (document, None) if document else (None, "INVALID_RESPONSE")


def transit(scan, source, bucket_ref):
    p = Probe(scan, [bucket_ref])
    arn = source["bucket_arn"]
    data, issue = policy_read(p, arn.split(":::")[-1], source["region"])
    checked = data is not None or issue == "ABSENT_CONFIRMED"
    statements = []
    tls = []
    broad = _secure_transport(data or {}, arn)
    for raw, row in zip(_statements(data or {}), statement_facts(data or {})):
        if raw.get("Effect") != "Deny":
            continue
        cond = raw.get("Condition") or {}
        transport = [(op, k, v) for op, fields in cond.items() if isinstance(fields, dict)
                     for k, v in fields.items() if k.lower() == "aws:securetransport" and
                     str(v).lower() in {"false", "['false']"} and op in {"Bool", "BoolIfExists"}]
        if transport:
            statements.append({"statement_ref": row["statement_ref"], "actions": row["actions"],
                "resource_refs": row["resource_patterns"], "principals_summary": row["principals"],
                "condition_summary": [{"operator": op, "key": key, "value": value} for op, key, value in transport],
                "coverage_scope": "ver condiciones y recursos de la sentencia",
                "exceptions": sorted(set(k for keys in row["conditions"].values() for k in keys)
                                     - {entry[1] for entry in transport})})
        for op, fields in cond.items():
            for k, v in fields.items() if isinstance(fields, dict) else []:
                if k.lower() == "s3:tlsversion":
                    tls.append({"statement_ref": row["statement_ref"], "operator": op, "value": v})
    p.add("explicit_transport_deny_observed", bool(statements) if checked else None, issue=issue)
    p.unit("SEG-02", {"policy_present": data is not None if checked else None,
        "secure_transport_deny_statements": statements if checked else None,
        "bucket_scope_covered": "bucket" in broad if checked else None, "object_scope_covered": "objects" in broad if checked else None,
        "tls_version_restrictions": tls if checked else None,
        "interpretation": ("explicit_deny_identified" if statements else "no_explicit_deny_identified")
        if checked else "indeterminate", "native_transport_context": None},
        identity=bucket_ref, limitations=["Cobertura del patrón explícito observado de GetObject y ListBucket. La política no describe tráfico real."])


def key_details(scan, parent, key, region):
    if not key:
        return None
    parts = key.split(":")
    is_arn = len(parts) == 6 and parts[2] == "kms"
    region = parts[3] if is_arn else region
    account = parts[4] if is_arn else scan.account
    p = Probe(scan, [])
    result, issue = p.api("kms", "describe_key", KeyId=key, region=region)
    meta = (result or {}).get("KeyMetadata")
    canonical = (meta or {}).get("Arn") or (key if is_arn else None)
    ref = scan.resource("kms_key", "kms", canonical or (account, region, key), arn=canonical,
                        name=None if canonical else key, region=region, account=account)
    scan.edge(parent, ref, "encrypted_with", p.reader.refs(p.mark), provenance="configuration")
    p.scopes = [ref]
    if ref in scan.cache.setdefault("keys_processed", set()):
        return ref
    scan.cache["keys_processed"].add(ref)
    management = (meta or {}).get("KeyManager")
    support = (management in {"AWS", "CUSTOMER"} and meta.get("KeySpec") == "SYMMETRIC_DEFAULT"
               and meta.get("KeyUsage") == "ENCRYPT_DECRYPT" and meta.get("Origin") == "AWS_KMS") if meta is not None and meta.get("Origin") else None
    observed(p, "key_state", (meta or {}).get("KeyState"), issue)
    key_id = (meta or {}).get("Arn") or key
    rotation, policy, grants = None, None, None
    if support:
        rotation, problem = p.api("kms", "get_key_rotation_status", region=region, KeyId=key_id)
        p.add("rotation_enabled", (rotation or {}).get("KeyRotationEnabled"), issue=problem)
    if management == "CUSTOMER":
        raw, problem = p.api("kms", "get_key_policy", region=region, KeyId=key_id, PolicyName="default")
        policy = statement_facts(_policy_document(raw.get("Policy"))) if raw is not None else None
        observed(p, "key_policy_statement_count", len(policy) if policy is not None else None, problem)
        raw, problem = p.api("kms", "list_grants", region=region, key="Grants", input_token="Marker",
                             output_token="NextMarker", KeyId=key_id)
        grants = [{"grant_ref": row.get("GrantId"), "operations": row.get("Operations"),
                   "grantee": row.get("GranteePrincipal"), "has_constraints": bool(row.get("Constraints"))}
                  for row in raw] if raw is not None else None
        observed(p, "grant_count", len(grants) if grants is not None else None, problem)
    canonical_management = {"AWS": "aws_managed", "CUSTOMER": "customer_managed"}.get(management, "unknown")
    p.unit("SEG-01-06", {"resource_ref": ref, "encryption_scope": "key", "algorithm": None, "encryption_configured": None,
        "key_ref": ref, "key_management": canonical_management, "key_details": {
            "state": (meta or {}).get("KeyState"), "enabled": (meta or {}).get("Enabled"),
            "origin": (meta or {}).get("Origin"), "key_spec": (meta or {}).get("KeySpec"), "key_usage": (meta or {}).get("KeyUsage"),
            "region": region, "multi_region": (meta or {}).get("MultiRegion"), "rotation_supported": support,
            "rotation_enabled": (rotation or {}).get("KeyRotationEnabled"), "rotation_period_days": (rotation or {}).get("RotationPeriodInDays"),
            "next_rotation_at": (rotation or {}).get("NextRotationDate"), "policy_summary": policy, "grants_summary": grants},
        "object_sample": None}, identity=ref, limitations=["El tipo de clave es un atributo de configuración."])
    return ref


def storage_crypto(scan, ref, *, source=None, vector=None, config=None, kind="storage", refs=()):
    p = Probe(scan, [ref], *refs)
    region = scan.resources[ref]["region"]
    rules, issue = None, None
    if source:
        raw, issue = p.api("s3", "get_bucket_encryption", region=region, Bucket=scan.resources[ref]["name"],
                           absent=("ServerSideEncryptionConfigurationNotFoundError",))
        rules = [x.get("ApplyServerSideEncryptionByDefault", {}) for x in
                 ((raw or {}).get("ServerSideEncryptionConfiguration") or {}).get("Rules", [])] if raw is not None else None
    elif vector:
        encryption = vector.get("encryption")
        if encryption:
            rules = [{"SSEAlgorithm": encryption.get("sseType"), "KMSMasterKeyID": encryption.get("kmsKeyArn")}]
        else:
            policies = vector.get("encryption_policies") or []
            key = vector.get("kms_key_arn")
            if key is None:
                key = next((item.get("kms_key_arn") for item in policies if item.get("kms_key_arn")), None)
            if key is not None:
                rules = [{"SSEAlgorithm": "SSE-KMS" if key not in {"auto", "AWSOwnedKey"} else "AWS_OWNED",
                          "KMSMasterKeyID": key if key not in {"auto", "AWSOwnedKey"} else None}]
            elif any(item.get("aws_owned_key") is True for item in policies):
                rules = [{"SSEAlgorithm": "AWS_OWNED", "KMSMasterKeyID": None}]
    elif config:
        rules = [{"SSEAlgorithm": "SSE-KMS", "KMSMasterKeyID": config}]
    algorithm = (rules or [{}])[0].get("SSEAlgorithm")
    key = (rules or [{}])[0].get("KMSMasterKeyID")
    configured = bool(rules) if rules is not None else False if issue == "ABSENT_CONFIRMED" else None
    p.add("encryption_configuration_observed", configured, issue=issue)
    key_ref = key_details(scan, ref, key, region)
    key_units = scan.units["SEG-01-06"].values()
    management = next((row["facts"]["key_management"] for row in key_units
                       if key_ref and row["facts"].get("encryption_scope") == "key" and row["facts"]["key_ref"] == key_ref), None)
    p.unit("SEG-01-06", {"resource_ref": ref, "encryption_scope": kind, "algorithm": algorithm,
        "encryption_configured": configured, "key_ref": key_ref,
        "key_management": "service_owned" if algorithm in {"AES256", "AWS_OWNED"} else management or "unknown",
        "key_details": None, "object_sample": None, "configured_rules": rules},
        identity=(ref, kind), limitations=["La configuración predeterminada no acredita el cifrado histórico de cada objeto."])


def exposure_s3(scan, source, ref):
    p = Probe(scan, [ref])
    bucket, region = source["bucket_arn"].split(":::")[-1], source["region"]
    bucket_args = {"region": region, "Bucket": bucket}
    block_absent = ("NoSuchPublicAccessBlockConfiguration",)
    block, b_issue = p.api("s3", "get_public_access_block", **bucket_args, absent=block_absent)
    account = source.get("bucket_owner_account_id") or scan.account
    if account == scan.account:
        account_block, a_issue = p.api("s3control", "get_public_access_block", region=region, AccountId=account, absent=block_absent)
    else:
        account_block, a_issue = None, "OUT_OF_SCOPE"
    def fields(response, issue):
        if issue == "ABSENT_CONFIRMED":
            return {key: False for key in BLOCK_FIELDS}
        return (response or {}).get("PublicAccessBlockConfiguration")
    bc, ac = fields(block, b_issue), fields(account_block, a_issue)
    both = {}
    for field in BLOCK_FIELDS:
        values = [(bc or {}).get(field), (ac or {}).get(field)]
        both[field] = True if True in values else False if values == [False, False] else None
    p.add("bucket_public_access_block", bc, issue=b_issue)
    p.add("account_public_access_block", ac, issue=a_issue)
    policy, pol_issue = policy_read(p, bucket, region)
    checked = policy is not None or pol_issue == "ABSENT_CONFIRMED"
    p.add("policy_present", policy is not None if checked else None, issue=pol_issue)
    status, issue = p.api("s3", "get_bucket_policy_status", **bucket_args, absent=NO_POLICY)
    public = ((status or {}).get("PolicyStatus") or {}).get("IsPublic")
    p.add("policy_is_public", public, issue=issue)
    acl, issue = p.api("s3", "get_bucket_acl", **bucket_args)
    p.add("acl_grant_count", len(acl.get("Grants", [])) if acl is not None else None, issue=issue)
    owners, issue = p.api("s3", "get_bucket_ownership_controls", **bucket_args,
                          absent=("OwnershipControlsNotFoundError", "NoSuchOwnershipControls"))
    ownership = next((r.get("ObjectOwnership") for r in ((owners or {}).get("OwnershipControls") or {}).get("Rules", [])), None)
    p.add("object_ownership", ownership, issue=issue)
    rows = statement_facts(policy or {}) if checked else None
    prefixes = source["prefixes"] or [""]
    for row in rows or []:
        if row["not_resources"]:
            continue
        patterns = _list_value(row["resource_patterns"])
        arn = source["bucket_arn"]
        if any(fnmatchcase(arn, pattern) or any(fnmatchcase(f"{arn}/{prefix}__object__", pattern)
                for prefix in prefixes) for pattern in patterns):
            row["applies_to_scope"] = True
    accounts = _accounts(pname for st in _statements(policy or {}) for pname in _principals(st.get("Principal")))
    p.unit("SEG-03", {"resource_ref": ref, "policy_present": policy is not None if checked else None, "policy_statements": rows,
        "principals_summary": unique(pname for st in _statements(policy or {}) for pname in _principals(st.get("Principal"))) if checked else None,
        "external_account_refs": [a for a in accounts if a != account] if checked else None,
        "scope_resolution": "bucket_policy_with_source_prefix_hints", "owner_account_ref": source.get("bucket_owner_account_id"),
        "public_access_block": {"bucket": bc, "account": ac, "combined": both}, "policy_is_public": public,
        "acl_grants": [{"type": (r.get("Grantee") or {}).get("Type"), "group_uri": (r.get("Grantee") or {}).get("URI"),
                        "permission": r.get("Permission")} for r in acl.get("Grants", [])] if acl is not None else None,
        "object_ownership": ownership, "source_owner_declared": bool(source.get("bucket_owner_account_id")),
        "write_delete_grants": [r for r in rows if r["effect"] == "Allow" and
                               {"write", "delete", "wildcard"} & set(r["permissions_categories"])] if rows is not None else None},
        identity=(ref, tuple(prefixes)), limitations=["La política, el bloqueo y la ACL son señales declaradas. No se calcula acceso efectivo."])


def exposure_backing(scan, kb, vector, ref, refs):
    p = Probe(scan, [ref], *refs)
    r = scan.resources[ref]
    kind = r["type"]
    facts = {"resource_ref": ref, "policy_present": None, "policy_statements": None, "principals_summary": None,
             "external_account_refs": None, "scope_resolution": r["type"], "owner_account_ref": r["account_ref"]}
    if kind == "knowledge_base":
        supported = kb["type"] == "MANAGED"
        facts["resource_policy_supported"] = supported
        if not supported:
            p.add("resource_policy_supported", False, status=NA)
            p.unit("SEG-03", facts)
            return
        raw, issue = p.api("bedrock-agent", "get_resource_policy", resourceArn=kb["arn"], absent=NO_POLICY)
        policy = _policy_document((raw or {}).get("policy"))
        facts["identity_source_conditions"] = sorted({key for row in _statements(policy) for fields in (row.get("Condition") or {}).values()
                                                      if isinstance(fields, dict) for key in fields})
    elif kind == "vector_bucket":
        target = {"vectorBucketArn": r["arn"]} if isinstance(r.get("arn"), str) and r["arn"].startswith("arn:") else {"vectorBucketName": r["name"]}
        raw, issue = p.api("s3vectors", "get_vector_bucket_policy", region=r["region"], **target, absent=NO_POLICY)
        policy = _policy_document((raw or {}).get("policy"))
        facts.update(native_public_block=True, index_scope=vector.get("index_name"), bucket_policy=statement_facts(policy) if policy else None)
    else:
        networks, data = vector.get("network_policies"), vector.get("data_policies")
        events = [event for event in scan.reader.evidence if event["id"] in refs]
        uncertain = any(not e["ok"] and e["operation"] in {"list_security_policies", "get_security_policy",
                                                          "list_access_policies", "get_access_policy"} for e in events)
        observed(p, "matched_network_rules", len(networks or []) if networks or not uncertain else None,
                 "INSUFFICIENT_EVIDENCE" if uncertain else None)
        observed(p, "matched_data_rules", len(data or []) if data or not uncertain else None,
                 "INSUFFICIENT_EVIDENCE" if uncertain else None)
        projected_network = [{"resource_type": "collection_or_index", "patterns": row["matched_resource_patterns"],
                              "public_access": row["public_network"], "source_vpce": row.get("source_vpce"),
                              "source_services": row.get("source_services")} for row in networks or []]
        projected_data = [{"principals": row["principals"], "permissions": row["matched_permissions"],
                           "resource_patterns": row["matched_resource_patterns"]} for row in data or []]
        facts.update(network_rules=projected_network if projected_network or not uncertain else None,
                     data_access_rules=projected_data if projected_data or not uncertain else None,
                     matched_network_exposure="public_rule_observed" if any(x["public_access"] for x in projected_network)
                     else "indeterminate" if uncertain or not projected_network else "restricted_rules_observed",
                     other_writers=sorted({principal for row in projected_data if any(
                         perm in {"aoss:WriteDocument", "aoss:*", "*"} for perm in row["permissions"])
                         for principal in row["principals"] if principal != kb["detail"].get("roleArn")}) if projected_data or not uncertain else None)
        p.unit("SEG-03", facts, identity=(ref, vector.get("index_name"), kb["detail"].get("roleArn")),
               limitations=["Exposición de red pública y autorización de datos son dimensiones distintas."])
        return
    checked = bool(policy) or issue == "ABSENT_CONFIRMED"
    principals = unique(name for row in _statements(policy) for name in _principals(row.get("Principal")))
    facts.update(policy_present=bool(policy) if checked else None, policy_statements=statement_facts(policy) if checked else None,
                 principals_summary=principals if checked else None,
                 external_account_refs=[a for a in _accounts(principals) if a != r["account_ref"]] if checked else None)
    p.add("policy_present", facts["policy_present"], issue=issue)
    p.unit("SEG-03", facts, limitations=["La evidencia describe concesiones declaradas de la política del recurso."])


def identity(scan, role_ref, functions):
    p = Probe(scan, [role_ref])
    arn = scan.resources[role_ref]["arn"]
    name = arn.rsplit("/", 1)[-1]
    raw, issue = p.api("iam", "get_role", RoleName=name)
    role = (raw or {}).get("Role")
    if role and role.get("Arn") not in {None, arn}:
        role, issue = None, "ASSOCIATION_UNRESOLVED"
    p.add("role_observed", True if role else None, issue=issue)
    attached, issue_a = p.api("iam", "list_attached_role_policies", key="AttachedPolicies", RoleName=name,
                               input_token="Marker", output_token="Marker") if role else (None, issue)
    inline, issue_i = p.api("iam", "list_role_policies", key="PolicyNames", RoleName=name,
                             input_token="Marker", output_token="Marker") if role else (None, issue)

    def managed(policy_arn):
        meta, e = p.api("iam", "get_policy", PolicyArn=policy_arn)
        version = ((meta or {}).get("Policy") or {}).get("DefaultVersionId")
        if not version:
            return None, None, e or "FIELD_NOT_EXPOSED"
        payload, e = p.api("iam", "get_policy_version", PolicyArn=policy_arn, VersionId=version)
        doc = ((payload or {}).get("PolicyVersion") or {}).get("Document")
        return statement_facts(_policy_document(doc)) if doc is not None else None, version, e

    policies, detail_issue = [], issue_a or issue_i
    for policy in attached or []:
        ref = policy.get("PolicyArn")
        if not ref:
            continue
        statements, version, code = managed(ref)
        policies.append({"policy_ref": ref, "type": "managed", "version": version, "statements": statements})
        detail_issue = detail_issue or code
    for policy_name in inline or []:
        payload, code = p.api("iam", "get_role_policy", RoleName=name, PolicyName=policy_name)
        doc = (payload or {}).get("PolicyDocument")
        policies.append({"policy_ref": policy_name, "type": "inline", "version": None,
                         "statements": statement_facts(_policy_document(doc)) if doc is not None else None})
        detail_issue = detail_issue or code
    boundary = ((role or {}).get("PermissionsBoundary") or {}).get("PermissionsBoundaryArn")
    boundary_rows = None
    if boundary:
        boundary_rows, _, code = managed(boundary)
        detail_issue = detail_issue or code
    wildcard = []
    actions, resources = set(), set()
    for policy in policies:
        for row in policy["statements"] or []:
            acts, rs = row["actions"] or [], _list_value(row["resource_patterns"])
            actions.update(acts)
            resources.update(rs)
            aw, rw = any("*" in a or "?" in a for a in acts), any("*" in a or "?" in a for a in rs)
            if aw or rw or row["not_actions"] or row["not_resources"]:
                wildcard.append({"policy_ref": policy["policy_ref"], "statement_ref": row["statement_ref"],
                                 "action_wildcard": aw, "resource_wildcard": rw, "not_action": bool(row["not_actions"]),
                                 "not_resource": bool(row["not_resources"]), "has_conditions": bool(row["conditions"])})
    trust = statement_facts(_policy_document(role["AssumeRolePolicyDocument"])) if role and "AssumeRolePolicyDocument" in role else None
    p.add("trust_policy_observed", True if trust is not None else None)
    observed(p, "policies_observed", len(policies) if attached is not None or inline is not None else None, detail_issue)
    p.unit("SEG-04", {"role_ref": role_ref, "linked_functions": sorted(functions), "shared_role": None,
        "policies": policies if attached is not None or inline is not None else None, "trust_statements": trust,
        "trust_condition_keys": sorted({k for r in trust for values in r["conditions"].values() for k in values}) if trust is not None else None,
        "permissions_boundary_ref": boundary, "boundary_statements": boundary_rows,
        "wildcard_statements": wildcard if not detail_issue or policies else None,
        "declared_actions": sorted(actions) if not detail_issue or policies else None,
        "declared_resource_patterns": sorted(resources) if not detail_issue or policies else None,
        "outside_discovered_scope_candidates": None},
        identity=role_ref, limitations=["Se conservan claves de condición y patrones declarados. La suficiencia y el acceso efectivo quedan sin evaluar."])


def malware(scan, source, scope):
    p = Probe(scan, scope)
    region = source["region"]
    source_prefixes = source["prefixes"] or [""]
    plans, issue = p.api("guardduty", "list_malware_protection_plans", key="MalwareProtectionPlans", region=region,
                         input_token="NextToken", output_token="NextToken")
    rows, effective_prefixes = [], []
    for summary in (plans or [])[:200]:
        plan_id = summary.get("MalwareProtectionPlanId")
        if not plan_id:
            issue = issue or "INVALID_RESPONSE"
            continue
        raw, code = p.api("guardduty", "get_malware_protection_plan", region=region, MalwareProtectionPlanId=plan_id)
        issue = issue or code
        bucket = ((raw or {}).get("ProtectedResource") or {}).get("S3Bucket") or {}
        if bucket.get("BucketName") != source["bucket_arn"].split(":::")[-1]:
            continue
        prefixes = bucket.get("ObjectPrefixes") or [""]
        status = raw.get("Status")
        if status in {"ACTIVE", "WARNING"}:
            effective_prefixes.extend(prefixes)
        rows.append({"plan_ref": raw.get("Arn") or plan_id, "status": status,
                     "status_reasons": [reason.get("Code") for reason in raw.get("StatusReasons", [])],
                     "bucket_ref": scope[-1], "prefix_filters": prefixes,
                     "tagging_status": ((raw.get("Actions") or {}).get("Tagging") or {}).get("Status")})
    if plans and len(plans) > 200:
        issue = issue or "DETAIL_LIMIT"
    full = all(any(prefix.startswith(rule) for rule in effective_prefixes) for prefix in source_prefixes)
    overlap = any(prefix.startswith(rule) or rule.startswith(prefix) for prefix in source_prefixes for rule in effective_prefixes)
    coverage = "full" if full else "unknown" if issue else "partial" if overlap else "none"
    observed(p, "relevant_plan_count", len(rows) if plans is not None else None, issue)
    p.add("prefix_coverage", coverage if coverage != "unknown" else None, issue=issue)
    p.unit("SEG-08", {"service_availability": "available" if plans is not None else "unknown",
        "plans": rows if plans is not None else None, "relevant_plan_count": len(rows) if plans is not None else None,
        "prefix_coverage": coverage, "coverage_reason": issue, "source_prefixes": source_prefixes},
        limitations=["Cobertura de prefijos según configuración y estado publicados. No se consultan resultados de escaneo."])


def selector_matches(payload, event, mode, kind, scopes):
    """Identify selectors whose simple predicates cover the complete target."""
    advancing = {"Management", "Data"}
    if event not in advancing:
        return False
    for row in payload.get("EventSelectors", []):
        if row.get("ReadWriteType", "All") not in {"All", "ReadOnly" if mode else "WriteOnly"}:
            continue
        if event == "Management" and row.get("IncludeManagementEvents") and not row.get("ExcludeManagementEventSources"):
            return True
        if event == "Data" and kind == "AWS::S3::Object":
            patterns = [prefix for resource in row.get("DataResources", []) if resource.get("Type") == kind
                        for prefix in resource.get("Values", [])]
            if all(any(scope.startswith(prefix) for prefix in patterns) for scope in scopes):
                return True
    for row in payload.get("AdvancedEventSelectors", []):
        fields = row.get("FieldSelectors", [])
        by_field = {f.get("Field"): f for f in fields}
        if len(by_field) != len(fields) or set(by_field) - {"eventCategory", "readOnly", "resources.type", "resources.ARN"}:
            continue
        checks = (("eventCategory", event), ("readOnly", str(mode).lower()), ("resources.type", kind))
        if any(set(by_field.get(name, {})) - {"Field", "Equals"} or
               (name in by_field and value not in by_field[name].get("Equals", []))
               for name, value in checks):
            continue
        if "eventCategory" not in by_field or (event == "Data" and "resources.type" not in by_field):
            continue
        arn = by_field.get("resources.ARN")
        if arn and (set(arn) - {"Field", "StartsWith", "Equals"} or not all(
                any(scope.startswith(prefix) for prefix in arn.get("StartsWith", [])) or
                (kind != "AWS::S3::Object" and scope in arn.get("Equals", [])) for scope in scopes)):
            continue
        return True
    return False


def audit(scan, resource_ref, *, source=None):
    p = Probe(scan, [resource_ref])
    resource = scan.resources[resource_ref]
    kind, arn = resource["type"], resource["arn"]
    region = resource["region"] or scan.region
    listed, issue = p.api("cloudtrail", "list_trails", key="Trails", input_token="NextToken",
                          output_token="NextToken", region=region)
    rows, active = [], []
    for summary in (listed or [])[:200]:
        ref = summary.get("TrailARN")
        if not ref:
            issue = issue or "INVALID_RESPONSE"
            continue
        home = summary.get("HomeRegion") or region
        raw, problem = p.api("cloudtrail", "get_trail", region=home, Name=ref)
        trail = (raw or {}).get("Trail")
        if not trail:
            issue = issue or problem or "INVALID_RESPONSE"
            continue
        if home != region and not trail.get("IsMultiRegionTrail"):
            continue
        mark = p.reader.mark()
        status, problem1 = p.api("cloudtrail", "get_trail_status", region=home, Name=ref)
        selectors, problem2 = p.api("cloudtrail", "get_event_selectors", region=home, TrailName=ref)
        issue = issue or problem1 or problem2
        trail_ref = scan.resource("trail", "cloudtrail", ref, arn=ref, name=trail.get("Name"), region=home,
                                  account=ref.split(":")[4], refs=p.reader.refs(mark))
        destinations = []
        log = trail.get("CloudWatchLogsLogGroupArn")
        if log:
            destinations.append(scan.resource("log_group", "logs", log, arn=log, region=log.split(":")[3]))
        bucket = trail.get("S3BucketName")
        if bucket:
            bucket_arn = f"arn:{p.reader.partition}:s3:::{bucket}"
            destinations.append(scan.resource("s3_bucket", "s3", bucket_arn, arn=bucket_arn, name=bucket))
        for destination in destinations:
            scan.edge(trail_ref, destination, "delivers_to", p.reader.refs(mark))
        status_facts = status or {}
        rows.append({"trail_ref": trail_ref, "home_region": home, "is_multi_region": trail.get("IsMultiRegionTrail"),
            "is_organization_trail": trail.get("IsOrganizationTrail"), "is_logging": status_facts.get("IsLogging"),
            "integrity_validation_enabled": trail.get("LogFileValidationEnabled"), "destination_refs": destinations,
            "last_delivery_at": status_facts.get("LatestDeliveryTime"),
            "last_delivery_error": bool(status_facts.get("LatestDeliveryError")) if status is not None else None,
            "last_cloudwatch_delivery_at": status_facts.get("LatestCloudWatchLogsDeliveryTime"),
            "last_cloudwatch_delivery_error": bool(status_facts.get("LatestCloudWatchLogsDeliveryError")) if status is not None else None,
            "selectors": [{"type": key, "selectors": selectors[key]} for key in
                          ("EventSelectors", "AdvancedEventSelectors") if key in selectors] if selectors is not None else None})
        if status_facts.get("IsLogging") and selectors is not None:
            active.append((trail_ref, selectors))
    if listed and len(listed) > 200:
        issue = issue or "DETAIL_LIMIT"
    types = {"s3_bucket": "AWS::S3::Object", "knowledge_base": "AWS::Bedrock::KnowledgeBase",
             "vector_bucket": "AWS::S3Vectors::VectorBucket", "vector_index": "AWS::S3Vectors::Index",
             "aoss_collection": "AWS::AOSS::Collection"}
    types["vector_index"] = None if resource["service"] != "s3vectors" and kind == "vector_index" else types["vector_index"]
    scopes = [f"{arn}/{prefix}" for prefix in (source or {}).get("prefixes") or [""]] if kind == "s3_bucket" else [arn]
    event_classes = [("Management", None, [arn])] + ([("Data", types[kind], scopes)] if types.get(kind) else [])
    facts = []
    for category, event_kind, targets in event_classes:
        for read in (True, False):
            found = [ref for ref, selectors in active if selector_matches(selectors, category, read, event_kind, targets)]
            # An operation subset may match even if no selector covers the entire class.
            complex_selectors = any(selector.get("AdvancedEventSelectors") for _, selector in active)
            checked = True if found else None if issue or complex_selectors else False
            p.add(f"{category.lower()}_{'read' if read else 'write'}", checked,
                  issue=(issue or "SELECTOR_SCOPE_UNRESOLVED") if checked is None else None)
            facts.append({"resource_ref": resource_ref, "event_category": category,
                          "operation_class": "read" if read else "write", "configured": checked,
                          "active_trail_refs": found, "selector_match_reason": "selector_covers_entire_class" if found else None,
                          "granularity": "source_prefixes" if category == "Data" and source else
                          "regional" if category == "Management" else "resource"})
    observed(p, "trails_observed", len(rows) if listed is not None else None, issue)
    p.unit("SEG-07", {"trails": rows if listed is not None else None, "event_coverage": facts,
        "coverage_scope": "CloudTrail trails observables en la región"},
        identity=(resource_ref, tuple(scopes)), limitations=["Solo se clasifican selectores de alcance completo.",
            "CloudTrail Lake, mecanismos externos y contenido de eventos quedan fuera del escaneo."])

"""Project the small subset of IAM statements used for declarative discovery."""

from fnmatch import fnmatchcase
import json
import re
from urllib.parse import unquote

from backend.discovery.relations import lambda_identity

CORE_PRINCIPAL = "bedrock-agentcore.amazonaws.com"
LAMBDA_PRINCIPAL = "lambda.amazonaws.com"
ACTIONS = ("bedrock:Retrieve", "bedrock-agentcore:InvokeGateway", "lambda:InvokeFunction")
IAM_NAME = re.compile(r"[A-Za-z0-9_+=,.@-]{1,128}")
IAM_PATH = re.compile(r"(?:[A-Za-z0-9_+=,.@-]+/)*[A-Za-z0-9_+=,.@-]+")
MAX_ROLES = 200
MAX_POLICIES = 100


def strings(value):
    if isinstance(value, str):
        return [value]
    return value if isinstance(value, list) and all(isinstance(x, str) for x in value) else []


def statements(doc):
    if isinstance(doc, str):
        try:
            doc = json.loads(doc if doc.lstrip().startswith("{") else unquote(doc))
        except (ValueError, RecursionError):
            return None
    rows = doc.get("Statement") if isinstance(doc, dict) else None
    if isinstance(rows, dict):
        rows = [rows]
    return rows if isinstance(rows, list) and all(isinstance(row, dict) for row in rows) else None


def _iam_resource(arn, account, kind):
    prefix = f"arn:aws:iam::{account}:{kind}/"
    return (isinstance(arn, str) and arn.startswith(prefix)
            and IAM_PATH.fullmatch(arn[len(prefix):]) is not None)


def _conditions(row, account):
    """Only single literal values under a positive equality (or literal Like) are attributable."""
    conditions = row.get("Condition", {})
    if not isinstance(conditions, dict):
        return None
    values = {}
    for op, entries in conditions.items():
        if op not in {"ArnEquals", "StringEquals", "ArnLike", "StringLike"} or not isinstance(entries, dict):
            return None
        for key, value in entries.items():
            key = key.lower()
            opts = strings(value)
            if len(opts) != 1 or key in values or any(char in opts[0] for char in "*?$"):
                return None
            if key == "aws:sourceaccount":
                if op not in {"StringEquals", "StringLike"} or opts[0] != account:
                    return None
            elif key not in {"aws:sourcearn", "aws:agentcoreruntimesourcearn", "lambda:sourcefunctionarn"}:
                return None
            values[key] = opts[0]
    return values


def trust(row, reader, origins):
    """A broad or second principal may share this role. Never attribute it by role name."""
    arn = row.get("Arn")
    if not _iam_resource(arn, reader.account, "role"):
        return None
    grants = set()
    for statement in statements(row.get("AssumeRolePolicyDocument")) or []:
        if statement.get("Effect") != "Allow" or "NotAction" in statement or "NotPrincipal" in statement:
            return None
        principal = statement.get("Principal")
        if not isinstance(principal, dict) or set(principal) != {"Service"}:
            return None
        services = strings(principal["Service"])
        if len(services) != 1 or services[0] not in {CORE_PRINCIPAL, LAMBDA_PRINCIPAL}:
            return None
        actions = [action.lower() for action in strings(statement.get("Action"))]
        if "sts:assumerole" not in actions:
            if any("*" in action or "?" in action for action in actions):
                return None
            continue
        conditions = _conditions(statement, reader.account)
        if conditions is None or conditions.keys() - {"aws:sourcearn", "aws:sourceaccount"}:
            return None
        origin = conditions.get("aws:sourcearn")
        if origin and (services[0] != CORE_PRINCIPAL or origin not in origins):
            return None
        grants.add((services[0], origin))
    if len(grants) != 1:
        return None
    principal, origin = grants.pop()
    return {"arn": arn, "principal": principal, "origin": origin, "boundary": bool(row.get("PermissionsBoundary"))}


def _glob(value, pattern):
    return fnmatchcase(value, pattern.replace("[", "[[]"))


def _action_matches(row, action):
    neg = "NotAction" in row
    patterns = strings(row.get("NotAction" if neg else "Action"))
    matches = any(_glob(action.lower(), item.lower()) for item in patterns)
    return bool(patterns) and (not matches if neg else matches)


def _resource_matches(row, arn):
    neg = "NotResource" in row
    patterns = strings(row.get("NotResource" if neg else "Resource"))
    matches = any(_glob(arn, pattern) for pattern in patterns)
    return bool(patterns) and (not matches if neg else matches)


def _policy(doc, reader, role, origins, targets):
    """A cached policy contains only exact permitted endpoints and relevant denial predicates."""
    rows = statements(doc)
    if rows is None:
        return None
    allows, denies = [], []
    for row in rows:
        if row.get("Effect") != "Allow" or "NotAction" in row or "NotResource" in row:
            continue
        conditions = _conditions(row, reader.account)
        if conditions is None:
            continue
        origin = role["origin"]
        if role["principal"] == LAMBDA_PRINCIPAL:
            if set(conditions) != {"lambda:sourcefunctionarn"}:
                continue
            origin = conditions["lambda:sourcefunctionarn"]
            if not origin or lambda_identity(reader, origin) != origin:
                continue
        elif conditions:
            if set(conditions) != {"aws:agentcoreruntimesourcearn"}:
                continue
            runtime = conditions["aws:agentcoreruntimesourcearn"]
            if origins.get(runtime) != "Runtime" or (origin and origin != runtime):
                continue
            origin = runtime
        if not origin:
            continue
        for action in ACTIONS:
            if action.lower() not in {a.lower() for a in strings(row.get("Action"))}:
                continue
            if role["principal"] == LAMBDA_PRINCIPAL and action != ACTIONS[0]:
                continue
            for target in strings(row.get("Resource")):
                valid = lambda_identity(reader, target) if action == ACTIONS[2] else target in targets[action]
                if valid:
                    allows.append((origin, action, target, tuple(sorted(conditions))))
    # Deny is evaluated across all identity policies. Project the matching action and
    # resource patterns only. Unresolved conditions are treated conservatively.
    for row in rows:
        if row.get("Effect") != "Deny":
            continue
        actions = [action for action in ACTIONS if _action_matches(row, action)]
        if not actions:
            continue
        key = "NotResource" if "NotResource" in row else "Resource"
        patterns = [v for v in strings(row.get(key)) if len(v) <= 2048 and
                    (v == "*" or v.startswith("arn:") or any(c in v for c in "*?"))]
        denies.append((actions, {key: patterns}, bool(row.get("Condition"))))
    return allows, denies


def _collect(reader, role, origins, targets):
    arn = role["arn"]
    name = arn.rsplit("/", 1)[1]
    detail, refs = reader.get("iam", "get_role", lambda r: trust(r.get("Role", {}), reader, origins), RoleName=name)
    if not detail or detail["arn"] != arn or any(role[k] != detail[k] for k in ("principal", "origin")):
        return [], "iam_role_unresolved", refs
    if detail["boundary"]:
        return [], "permissions_boundary_present", refs
    inline, state, inline_refs = reader.pages("iam", "list_role_policies", "PolicyNames",
                                               lambda rows: [n for n in rows if IAM_NAME.fullmatch(n)], RoleName=name)
    attached, attached_state, attached_refs = reader.pages(
        "iam", "list_attached_role_policies", "AttachedPolicies", lambda rows: [r.get("PolicyArn") for r in rows],
        RoleName=name)
    trace = refs + inline_refs + attached_refs
    if state != "complete" or attached_state != "complete" or len(inline) + len(attached) > MAX_POLICIES:
        return [], "iam_policy_coverage_incomplete", trace
    # Projection of a managed policy depends on the role's trust; cache by role as well.
    def project(doc):
        return _policy(doc, reader, role, origins, targets)
    documents = []
    for policy in dict.fromkeys(inline):
        data, indices = reader.get("iam", "get_role_policy", lambda r: project(r.get("PolicyDocument")),
                                   RoleName=name, PolicyName=policy)
        documents.append((data, indices))
    for policy in dict.fromkeys(attached):
        if not (_iam_resource(policy, reader.account, "policy") or _iam_resource(policy, "aws", "policy")):
            return [], "iam_policy_outside_scope", trace
        version, indices = reader.get("iam", "get_policy", lambda r: r.get("Policy", {}).get("DefaultVersionId"),
                                      PolicyArn=policy)
        if not isinstance(version, str) or not re.fullmatch(r"v[1-9][0-9]*", version):
            return [], "iam_policy_version_unresolved", trace + indices
        data, version_refs = reader.get("iam", "get_policy_version",
            lambda r: project(r.get("PolicyVersion", {}).get("Document")), projection_key=arn,
            PolicyArn=policy, VersionId=version)
        documents.append((data, indices + version_refs))
    for _, indices in documents:
        trace += indices
    if any(doc is None for doc, _ in documents):
        return [], "iam_policy_coverage_incomplete", trace
    denied = [deny for doc, _ in documents for deny in doc[1]]
    facts = []
    origins_seen = set()
    for doc, indices in documents:
        for origin, action, target, keys in doc[0]:
            origins_seen.add(origin)
            if not any(action in acts and _resource_matches(patterns, target) for acts, patterns, _ in denied):
                facts.append({"origin": origin, "action": action, "target": target, "role": arn,
                              "trust_indices": refs, "policy_indices": indices, "condition_keys": sorted(keys)})
    if len(origins_seen) > 1:
        return [], "shared_role_observed", trace
    return facts, ("iam_deny_or_condition_observed" if denied else None), trace


def role_index(reader, origins, targets, result):
    def project(rows):
        candidates = (trust(row, reader, origins) for row in rows)
        return [role for role in candidates if role]
    roles, status, refs = reader.pages("iam", "list_roles", "Roles", project)
    if status != "complete":
        result["status"] = "partial"
        result["observations"].append({"reason": "iam_role_listing_incomplete", "evidence_indices": refs})
    indexed = {}
    for role in roles:
        indexed[role["arn"]] = role
    if len(indexed) > MAX_ROLES:
        result["status"] = "partial"
        result["observations"].append({"reason": "iam_role_limit", "evidence_indices": refs})
    facts = []
    for role in list(indexed.values())[:MAX_ROLES]:
        rows, reason, trace = _collect(reader, role, origins, targets)
        for row in rows:
            row["trust_indices"] = list(dict.fromkeys(refs + row["trust_indices"]))
        facts.extend(rows)
        if reason:
            if reason not in {"shared_role_observed", "iam_deny_or_condition_observed"}:
                result["status"] = "partial"
            result["observations"].append({"reason": reason, "suggested_role_arns": [role["arn"]],
                                           "evidence_indices": list(dict.fromkeys(refs + trace))})
    return facts

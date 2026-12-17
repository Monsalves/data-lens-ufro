"""Explicit agent–Knowledge Base relationships from AWS control-plane APIs."""

import json
import re

from botocore.exceptions import BotoCoreError, ClientError

from backend.discovery.inventory import _client, _evidence_error, _list_pages, _utc_now


CLASSIC = "bedrock-agent"
CORE = "bedrock-agentcore-control"
KB_ID = re.compile(r"[A-Za-z0-9]{10}")
VERSION = re.compile(r"[1-9][0-9]{0,4}")


class RelationshipReader:
    def __init__(self, session, report, config):
        self.session = session
        self.config = config
        self.region = report["region"]
        self.account = report["identity"]["account_id"]
        self.evidence = report["evidence"]
        self.clients = {}
        self.cache = {}
        self.kb_ids = {row["id"] for row in report.get("knowledge_bases", {}).get("items", []) if row.get("id")}

    def client(self, service):
        if service not in self.clients:
            begin = len(self.evidence)
            client = _client(self.session, service, self.region, self.config, self.evidence)
            self.clients[service] = client, list(range(begin, len(self.evidence)))
        return self.clients[service]

    def get(self, service, operation, project, *, projection_key=None, **params):
        key = (service, operation, projection_key, json.dumps(params, sort_keys=True))
        if key in self.cache:
            return self.cache[key]

        client, indices = self.client(service)
        if client is None:
            return None, indices

        indices = [len(self.evidence)]
        method = getattr(client, operation, None)
        event = {"service": service, "operation": operation, "region": self.region,
                 "parameters": params, "timestamp_utc": _utc_now()}
        value = None
        if method is None:
            self.evidence.append({**event, "ok": False, "code": "UnknownOperationError",
                                  "category": "sdk_incompatible", "request_id": None, "http_status": None})
        else:
            try:
                response = method(**params)
            except (BotoCoreError, ClientError) as exc:
                _evidence_error(self.evidence, service, operation, self.region, params, exc)
            else:
                metadata = response.get("ResponseMetadata", {})
                self.evidence.append({**event, "ok": True, "request_id": metadata.get("RequestId"),
                                      "http_status": metadata.get("HTTPStatusCode")})
                value = project(response)
        self.cache[key] = value, indices
        return self.cache[key]

    def pages(self, service, operation, response_key, project, **params):
        key = (service, operation, json.dumps(params, sort_keys=True))
        if key not in self.cache:
            client, indices = self.client(service)
            if client is None:
                return [], "unavailable", indices
            begin = len(self.evidence)
            items, status = _list_pages(client, service, operation, self.region,
                                        response_key, params, self.evidence, project=project)
            self.cache[key] = (items, status, list(range(begin, len(self.evidence))))
        return self.cache[key]

    def scoped_id(self, arn, service, resource):
        if isinstance(arn, str):
            parts = arn.split(":", 5)
            if (len(parts) == 6 and parts[:2] == ["arn", "aws"]
                    and parts[2:5] == [service, self.region, self.account]
                    and parts[5].startswith(resource + "/")):
                return parts[5].split("/", 1)[1]
        return None

    def knowledge_base(self, kb_id):
        if kb_id not in self.kb_ids:
            return None, []

        def project(response):
            kb = response.get("knowledgeBase", {})
            if (kb.get("knowledgeBaseId") == kb_id
                    and self.scoped_id(kb.get("knowledgeBaseArn"), "bedrock", "knowledge-base") == kb_id):
                return {
                    "id": kb_id, "arn": kb["knowledgeBaseArn"], "name": kb.get("name"),
                    "status": kb.get("status"), "type": kb.get("knowledgeBaseConfiguration", {}).get("type"),
                }
            return None

        return self.get(CLASSIC, "get_knowledge_base", project, knowledgeBaseId=kb_id)


def _observation(result, path, reason, evidence, *, incomplete=False):
    result["observations"].append({**path, "reason": reason, "evidence_indices": evidence})
    if incomplete:
        result["status"] = "partial"


def _verified(result, path, kb, evidence):
    result["items"].append({**path, "knowledge_base": kb, "discovery_status": "VERIFIED_CONFIG",
                            "evidence_indices": evidence})


def _classic_alias(response):
    alias = response.get("agentAlias", {})
    return {
        "id": alias.get("agentAliasId"),
        "agent_id": alias.get("agentId"),
        "status": alias.get("agentAliasStatus"),
        "invocation_state": alias.get("aliasInvocationState"),
        "versions": list(dict.fromkeys(
            route["agentVersion"] for route in alias.get("routingConfiguration", [])
            if route.get("agentVersion")
        )),
    }


def _classic_associations(items):
    return [(item.get("knowledgeBaseId"), item.get("knowledgeBaseState")) for item in items]


def _resolve_classic(reader, inventory, result):
    for agent in inventory["items"]:
        for alias in agent["aliases"]:
            path = {"rule_id": "C01", "agent_id": agent["id"], "agent_name": agent["name"],
                    "alias_id": alias["id"], "alias_name": alias["name"]}
            detail, evidence = reader.get(CLASSIC, "get_agent_alias", _classic_alias,
                                          agentId=agent["id"], agentAliasId=alias["id"])
            if not detail or detail["id"] != alias["id"] or detail["agent_id"] != agent["id"]:
                _observation(result, path, "alias_unresolved", evidence, incomplete=True)
                continue
            versions = detail["versions"]
            if alias["id"] == "TSTALIASID":
                versions = ["DRAFT"]
            if not versions:
                _observation(result, path, "alias_version_unresolved", evidence, incomplete=True)
                continue
            for version in versions:
                _resolve_classic_version(reader, result, {**path, "version": version}, detail, evidence)


def _resolve_classic_version(reader, result, path, alias, evidence):
    version = path["version"]
    if version != "DRAFT" and (not isinstance(version, str) or not VERSION.fullmatch(version)):
        _observation(result, path, "alias_version_unresolved", evidence, incomplete=True)
        return
    associations, status, refs = reader.pages(CLASSIC, "list_agent_knowledge_bases",
                                               "agentKnowledgeBaseSummaries", _classic_associations,
                                               agentId=path["agent_id"], agentVersion=version)
    evidence = evidence + refs
    if status != "complete":
        _observation(result, path, "association_listing_incomplete", evidence, incomplete=True)
    elif version != "DRAFT" and not any(state == "ENABLED" for _, state in associations):
        _observation(result, path, "no_enabled_native_association", evidence)
    for kb_id, state in dict.fromkeys(associations):
        association = {**path, "knowledge_base_id": kb_id, "association_state": state}
        if state != "ENABLED":
            _observation(result, association, "association_not_enabled", evidence)
        elif version == "DRAFT":
            _observation(result, association, "draft_version", evidence)
        elif (alias["status"] != "PREPARED" or alias["invocation_state"] == "REJECT_INVOCATIONS"):
            _observation(result, association, "alias_not_invocable", evidence)
        elif isinstance(kb_id, str) and KB_ID.fullmatch(kb_id):
            kb, refs = reader.knowledge_base(kb_id)
            if kb:
                alias_arn = f"arn:aws:bedrock:{reader.region}:{reader.account}:agent-alias/{path['agent_id']}/{path['alias_id']}"
                edge = segment("classic_kb", alias_arn, kb["arn"], evidence + refs)
                _verified(result, {**association, "segments": [edge]}, kb, evidence + refs)
            else:
                _observation(result, association, "knowledge_base_unresolved", evidence + refs, incomplete=True)
        else:
            _observation(result, association, "knowledge_base_id_unresolved", evidence, incomplete=True)


def _gateway(response):
    return {key: response.get(key) for key in ("gatewayArn", "gatewayId", "status", "protocolType")}


def _gateway_targets(items):
    return [(target["targetId"], target.get("targetType")) for target in items]


def _object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return {}
    return value if isinstance(value, dict) else {}


def _overridable(tool, field):
    for override in tool.get("parameterOverrides", []):
        if override.get("visible") is True:
            path = override.get("path", "")
            roots = {"$", "$.*", "*", field, f"$.{field}"}
            prefixes = (f"{field}.", f"{field}[", f"$.{field}.", f"$.{field}[",
                        f"$['{field}']", f'$["{field}"]', "$[*]", "$..")
            if path in roots or path.startswith(prefixes):
                return True
    return False


def _connector_tools(configurations):
    for tool in configurations:
        operation = tool.get("name")
        values = _object(tool.get("parameterValues"))
        if operation == "Retrieve":
            ids = [values.get("knowledgeBaseId")]
            mutable = _overridable(tool, "knowledgeBaseId")
        elif operation == "AgenticRetrieveStream":
            ids = [
                _object(_object(_object(item).get("configuration")).get("knowledgeBase")).get("knowledgeBaseId")
                for item in values.get("retrievers", [])
            ] if isinstance(values.get("retrievers"), list) else []
            mutable = _overridable(tool, "retrievers")
            if not isinstance(values.get("agenticRetrieveConfiguration"), dict):
                ids = []
        else:
            continue

        fixed = list(dict.fromkeys(kb_id for kb_id in ids
                                  if isinstance(kb_id, str) and KB_ID.fullmatch(kb_id)))
        yield operation, fixed, mutable


def _target(response):
    mcp = response.get("targetConfiguration", {}).get("mcp", {})
    connector = mcp.get("connector", {})
    function = mcp.get("lambda", {})
    native = connector.get("source", {}).get("connectorId") == "bedrock-knowledge-bases"
    return {"id": response.get("targetId"), "gateway_arn": response.get("gatewayArn"),
            "name": response.get("name"), "status": response.get("status"), "native": native,
            "tools": list(_connector_tools(connector.get("configurations", []))) if native else [],
            "lambda_arn": function.get("lambdaArn"),
            }


def segment(kind, source, target, indices, status="VERIFIED_CONFIG", **details):
    return {"kind": kind, "source_arn": source, "target_arn": target,
            "discovery_status": status, "evidence_indices": list(dict.fromkeys(indices)), **details}


def lambda_identity(reader, arn):
    """A qualifier on a configured target is retained, the IAM context key is unqualified."""
    prefix = f"arn:aws:lambda:{reader.region}:{reader.account}:function:"
    if not isinstance(arn, str) or not arn.startswith(prefix):
        return None
    if re.fullmatch(r"[A-Za-z0-9_-]{1,64}(?::(?:[A-Za-z0-9_-]{1,128}|\$LATEST))?", arn[len(prefix):]):
        return prefix + arn[len(prefix):].split(":", 1)[0]
    return None


def _resolve_gateways(reader, inventory, result):
    for row in inventory["items"]:
        gateway_id = row.get("id")
        if not isinstance(gateway_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", gateway_id):
            _observation(result, {}, "gateway_id_unresolved", [], incomplete=True)
            continue
        path = {"rule_id": "C02", "agent_type": "Gateway", "agent_id": gateway_id, "agent_name": row.get("name")}
        gateway, refs = reader.get(CORE, "get_gateway", _gateway, gatewayIdentifier=gateway_id)
        if not gateway or gateway["gatewayId"] != gateway_id or reader.scoped_id(
                gateway["gatewayArn"], "bedrock-agentcore", "gateway") != gateway_id:
            _observation(result, path, "gateway_unresolved", refs, incomplete=True)
            continue
        if gateway["status"] != "READY" or gateway["protocolType"] != "MCP":
            _observation(result, path, "gateway_not_ready_for_mcp", refs)
            continue
        path.update(gateway_arn=gateway["gatewayArn"], agent_arn=gateway["gatewayArn"])
        _resolve_gateway_targets(reader, result, path, gateway_id, refs)


def _resolve_gateway_targets(reader, result, path, gateway_id, evidence):
    arn = path["gateway_arn"]
    ids, status, refs = reader.pages(CORE, "list_gateway_targets", "items", _gateway_targets,
                                    gatewayIdentifier=gateway_id)
    evidence = evidence + refs
    if status != "complete":
        _observation(result, path, "target_listing_incomplete", evidence, incomplete=True)
    for target_id, target_type in dict.fromkeys(ids):
        if target_type not in {None, "CONNECTOR", "HTTP_CONNECTOR", "LAMBDA"}:
            _observation(result, {**path, "target_id": target_id}, "unsupported_gateway_target", evidence)
            continue
        target, refs = reader.get(CORE, "get_gateway_target", _target,
                                  gatewayIdentifier=gateway_id, targetId=target_id)
        target_path = {**path, "target_id": target_id}
        if not target or target["id"] != target_id or target["gateway_arn"] != arn:
            _observation(result, target_path, "gateway_target_unresolved", evidence + refs, incomplete=True)
        elif target["native"]:
            _resolve_target(reader, result, target_path, target, evidence + refs)
        elif target["status"] == "READY" and lambda_identity(reader, target["lambda_arn"]):
            result["segments"].append({**target_path, **segment("gateway_lambda", arn, target["lambda_arn"], evidence + refs)})
        else:
            _observation(result, target_path, "gateway_target_unresolved", evidence + refs, incomplete=True)


def _resolve_target(reader, result, path, target, evidence):
    if target["status"] != "READY":
        _observation(result, path, "gateway_target_not_ready", evidence)
        return
    for operation, ids, mutable in target["tools"]:
        name = f"{target['name']}___{operation}"
        tool_path = {**path, "gateway_tool": name, "operation": operation,
                     "connector": "bedrock-knowledge-bases"}
        if mutable or not ids:
            _observation(result, tool_path, "knowledge_base_not_fixed", evidence)
        else:
            for kb_id in ids:
                resolved_path = {**tool_path, "knowledge_base_id": kb_id}
                kb, refs = reader.knowledge_base(kb_id)
                if not kb:
                    _observation(result, resolved_path, "knowledge_base_unresolved", evidence + refs, incomplete=True)
                elif kb["type"] != "MANAGED":
                    _observation(result, resolved_path, "knowledge_base_not_managed", evidence + refs)
                else:
                    edge = segment("gateway_kb", path["gateway_arn"], kb["arn"], evidence + refs)
                    _verified(result, {**resolved_path, "segments": [edge]}, kb, evidence + refs)


def relationship_report(report=None, *, session=None, config=None, reader=None):
    if report and reader is None:
        reader = RelationshipReader(session, report, config)
    cases = {}
    for case, key, resolve in (("C01", "agents_classic", _resolve_classic),
                               ("C02", "gateways", _resolve_gateways)):
        inventory = report.get(key) if report else None
        status = inventory["status"] if inventory else "unavailable"
        cases[case] = {"status": status, "items": [], "observations": []}
        if case == "C02":
            cases[case]["segments"] = []
        if status != "unavailable":
            resolve(reader, inventory, cases[case])

    statuses = {case["status"] for case in cases.values()}
    status = statuses.pop() if len(statuses) == 1 else "partial"
    return {"status": status, **cases}

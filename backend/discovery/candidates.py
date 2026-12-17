"""Compose bounded IAM suggestions from exact ARNs and native Gateway segments."""

from collections import defaultdict

from backend.discovery.iam_candidates import ACTIONS, role_index
from backend.discovery.relations import CORE, KB_ID, VERSION, lambda_identity, segment, _observation


def _endpoint_paths(reader, report, result):
    paths = defaultdict(list)
    for key, family in (("runtimes", "Runtime"), ("harnesses", "Harness")):
        for agent in report[key]["items"]:
            arn = agent.get("arn")
            base = {"agent_id": agent["id"], "agent_name": agent.get("name"), "agent_type": family, "agent_arn": arn}
            if reader.scoped_id(arn, "bedrock-agentcore", family.lower()) != agent["id"]:
                _observation(result, base, "agent_outside_inventory_scope", [], incomplete=True)
                continue
            for endpoint in agent.get("endpoints", []):
                name = endpoint.get("name")
                if not name:
                    _observation(result, base, "endpoint_unresolved", [], incomplete=True)
                    continue
                if family == "Harness":
                    detail, refs = reader.get(CORE, "get_harness_endpoint", _harness_endpoint,
                                               harnessId=agent["id"], endpointName=name)
                    identity = agent["id"]
                else:
                    detail, refs = reader.get(CORE, "get_agent_runtime_endpoint", _runtime_endpoint,
                                               agentRuntimeId=agent["id"], endpointName=name)
                    identity = arn
                path = {**base, "endpoint": name}
                if not detail or detail[0:2] != (identity, name):
                    _observation(result, path, "endpoint_unresolved", refs, incomplete=True)
                elif detail[3] not in {"READY", "UPDATING", "UPDATE_FAILED"}:
                    _observation(result, path, "endpoint_not_ready", refs)
                elif not isinstance(detail[2], str) or not VERSION.fullmatch(detail[2]):
                    _observation(result, path, "endpoint_live_version_unresolved", refs, incomplete=True)
                else:
                    paths[arn].append(({**path, "version": detail[2]}, refs))
    return paths


def _harness_endpoint(row):
    ep = row.get("endpoint", {})
    return ep.get("harnessId"), ep.get("endpointName"), ep.get("liveVersion"), ep.get("status")


def _runtime_endpoint(row):
    return row.get("agentRuntimeArn"), row.get("name"), row.get("liveVersion"), row.get("status")


def _iam_segments(fact):
    return [
        segment("iam_source_role", fact["origin"], fact["role"], fact["trust_indices"] + (
            fact["policy_indices"] if fact["condition_keys"] else []), "SUGGESTED",
            condition_keys=fact["condition_keys"]),
        segment("iam_permission", fact["role"], fact["target"], fact["policy_indices"], "SUGGESTED",
                action=fact["action"], condition_keys=fact["condition_keys"]),
    ]


def candidate_report(report=None, reader=None, explicit=None):
    state = report["status"] if report else "unavailable"
    cases = {rule: {"status": state, "items": [], "observations": []} for rule in ("C03", "C04", "C05")}
    if not reader:
        return {"status": "unavailable", **cases}
    native = explicit["C02"] if explicit else {}
    if native.get("status") != "complete" and state == "complete":
        cases["C03"]["status"] = cases["C05"]["status"] = "partial"
    paths = _endpoint_paths(reader, report, cases["C04"])
    gateway_kbs = defaultdict(list)
    gateway_functions = defaultdict(list)
    gateways = {}
    for row in native.get("items", []):
        gateway_kbs[row["gateway_arn"]].append(row)
        gateways[row["gateway_arn"]] = row
    for row in native.get("segments", []):
        gateway_functions[row["gateway_arn"]].append(row)
        gateways[row["gateway_arn"]] = row
    origins = {arn: rows[0][0]["agent_type"] for arn, rows in paths.items()}
    kb_ids = {f"arn:aws:bedrock:{reader.region}:{reader.account}:knowledge-base/{kb}": kb
              for kb in reader.kb_ids if isinstance(kb, str) and KB_ID.fullmatch(kb)}
    facts = role_index(reader, origins, {ACTIONS[0]: kb_ids, ACTIONS[1]: gateways}, cases["C04"]) if (
        kb_ids and (origins or gateway_functions)) else []
    outgoing = defaultdict(list)
    for fact in facts:
        outgoing[fact["origin"]].append(fact)

    def emit(rule, path, kb_arn, segments, refs):
        kb, kb_refs = reader.knowledge_base(kb_ids[kb_arn])
        indices = list(dict.fromkeys(refs + [i for edge in segments for i in edge["evidence_indices"]] + kb_refs))
        if not kb or kb["arn"] != kb_arn:
            _observation(cases[rule], {**path, "knowledge_base_id": kb_ids[kb_arn]},
                         "knowledge_base_unresolved", indices, incomplete=True)
            return
        segments = [dict(edge) for edge in segments]
        segments[-1]["evidence_indices"] = list(dict.fromkeys(segments[-1]["evidence_indices"] + kb_refs))
        row = {**path, "rule_id": rule, "discovery_status": "SUGGESTED", "knowledge_base": kb,
               "knowledge_base_id": kb["id"], "basis": ["declared_iam_path"], "segments": segments,
               "suggested_role_arns": sorted({edge["target_arn"] for edge in segments if edge["kind"] == "iam_source_role"}),
               "evidence_indices": indices}
        if row not in cases[rule]["items"]:
            cases[rule]["items"].append(row)

    def via_lambda(path, arn, segments, refs):
        function = lambda_identity(reader, arn)
        path = {**path, "lambda_arn": arn, "lambda_source_function_arn": function}
        rows = [row for row in outgoing[function] if row["action"] == ACTIONS[0]]
        if not rows:
            _observation(cases["C05"], path, "lambda_without_specific_kb_evidence",
                         list(dict.fromkeys(refs + [i for edge in segments for i in edge["evidence_indices"]])))
        for row in rows:
            emit("C05", path, row["target"], segments + _iam_segments(row), refs)

    for gateway, targets in gateway_functions.items():
        for target in targets:
            path = {k: target[k] for k in ("agent_id", "agent_name", "agent_type", "agent_arn", "gateway_arn", "target_id")}
            via_lambda(path, target["target_arn"], [target], [])
    for origin, deployments in paths.items():
        for path, refs in deployments:
            for fact in outgoing[origin]:
                target = fact["target"]
                segments = _iam_segments(fact)
                if fact["action"] == ACTIONS[0]:
                    emit("C04", path, target, segments, refs)
                elif fact["action"] == ACTIONS[2]:
                    via_lambda(path, target, segments, refs)
                elif fact["action"] == ACTIONS[1]:
                    for gateway_row in gateway_kbs[target]:
                        route = {**path, "gateway_arn": target, "target_id": gateway_row["target_id"]}
                        emit("C03", route, gateway_row["knowledge_base"]["arn"], segments + gateway_row["segments"], refs)
                    for edge in gateway_functions[target]:
                        route = {**path, "gateway_arn": target, "target_id": edge["target_id"]}
                        via_lambda(route, edge["target_arn"], segments + [edge], refs)
    if cases["C04"]["status"] != "complete":
        for rule in ("C03", "C05"):
            if cases[rule]["status"] == "complete":
                cases[rule]["status"] = "partial"
    states = {case["status"] for case in cases.values()}
    return {"status": states.pop() if len(states) == 1 else "partial", **cases}

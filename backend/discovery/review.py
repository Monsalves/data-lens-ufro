"""Offline review of agent–Knowledge Base links from a discovery snapshot."""

from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shlex
import sys

FAMILIES = {"agents_classic": "Classic", "harnesses": "Harness", "runtimes": "Runtime"}
RULES = ("C01", "C02", "C03", "C04", "C05")
DISCOVERY_STAGES = {"E1", "E2", "E3"}
REVIEW_STATES = {"PENDING", "CONFIRMED", "REJECTED"}
ACTIONS = {"confirm", "reject", "manual", "no_rag", "reopen"}
STATUS_RANK = {"SUGGESTED": 0, "VERIFIED_CONFIG": 1}


class ReviewError(Exception):
    pass


def read_json(path):
    try:
        filename = Path(path)
        if any(name == ".env" or name.startswith(".env.") for name in (filename.name, filename.resolve().name)):
            raise ReviewError("Usa un archivo JSON de Data Lens para la revisión.")
        return json.loads(filename.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ReviewError("No se pudo leer un archivo JSON de revisión.") from exc


def _id(prefix, *fields):
    identity = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
    return f"{prefix}-{sha256(identity.encode()).hexdigest()[:24]}"


def _section(report, key):
    section = report.get(key)
    if (not isinstance(section, dict) or not isinstance(section.get("items"), list)
            or not all(isinstance(row, dict) for row in section["items"])):
        raise ReviewError(f"Falta un listado válido en {key}.")
    return section


def _nonempty_string(value):
    return isinstance(value, str) and bool(value.strip())


def _nested_rows(row, key):
    entries = row.get(key, [])
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise ReviewError(f"El reporte contiene un listado inválido en {key}.")
    return entries


def _alias_versions(alias):
    versions = alias.get("versions", [])
    if not isinstance(versions, list) or not all(_nonempty_string(version) for version in versions):
        raise ReviewError("El reporte contiene versiones de alias inválidas.")
    return versions or (["DRAFT"] if alias["id"] == "TSTALIASID" else [None])


def _source(report):
    if not isinstance(report, dict):
        raise ReviewError("Se necesita un reporte JSON de discover.")
    stage = report.get("stage")
    if not isinstance(stage, str) or stage not in {*DISCOVERY_STAGES, "E4"}:
        raise ReviewError("Se necesita un reporte de discover (E1–E3) o review (E4).")
    identity = report.get("identity")
    if not isinstance(identity, dict) or not all(_nonempty_string(value) for value in (
        identity.get("account_id"), report.get("region"), report.get("scan_id")
    )):
        raise ReviewError("El reporte debe identificar la cuenta, la región y la ejecución de origen.")
    for key in (*FAMILIES, "knowledge_bases"):
        _section(report, key)
    if not isinstance(report.get("evidence"), list) or not all(isinstance(row, dict) for row in report["evidence"]):
        raise ReviewError("La evidencia del reporte debe ser una lista de consultas.")
    if stage == "E4":
        review = report.get("review")
        if (not isinstance(review, dict) or not isinstance(review.get("source_stage"), str)
                or review["source_stage"] not in DISCOVERY_STAGES):
            raise ReviewError("Falta la procedencia del reporte revisado.")
        if not isinstance(review.get("events"), list):
            raise ReviewError("Falta el historial de decisiones del reporte revisado.")
        return review["source_stage"], review["events"]
    return stage, []


def _family(row, rule):
    if row.get("agent_type") in {"Runtime", "Harness", "Gateway"}:
        return row["agent_type"]
    if rule == "C01":
        return "Classic"
    if rule == "C02" or row.get("harness_tool"):
        return "Harness"
    return "Runtime"


def _findings(report, source_stage):
    cases = report.get("relations", {})
    expected = () if source_stage == "E1" else RULES[:2] if source_stage == "E2" else RULES
    if not isinstance(cases, dict) or any(rule not in cases for rule in expected):
        raise ReviewError("Faltan secciones de relaciones para la etapa declarada.")
    for rule in expected:
        section = _section(cases, rule)
        observations = section.get("observations")
        if not isinstance(observations, list) or not all(isinstance(row, dict) for row in observations):
            raise ReviewError(f"Faltan las observaciones de {rule}.")
        for field, entries in (("link", section["items"]), ("observation", observations)):
            for row in entries:
                if _nonempty_string(row.get("agent_id")):
                    yield _family(row, rule), rule, field, row


def _scope_key(family, row):
    fields = tuple(row.get(key) for key in ("agent_id", "alias_id", "endpoint", "version"))
    if any(value is not None and not _nonempty_string(value) for value in fields):
        raise ReviewError("El reporte contiene un identificador o una versión de agente inválida.")
    return (family, *fields)


def _scopes(report, findings, namespace):
    agents = {}
    slots = defaultdict(dict)
    families = {**FAMILIES, **({"gateways": "Gateway"} if "gateways" in report else {})}
    for section, family in families.items():
        for agent in report[section]["items"]:
            if not _nonempty_string(agent.get("id")):
                continue
            base = {"agent_id": agent["id"], "agent_name": agent.get("name"), "agent_arn": agent.get("arn")}
            agents[(family, agent["id"])] = base
            if family == "Classic":
                deployments = [
                    {**base, "alias_id": alias["id"], "alias_name": alias.get("name"), "version": version}
                    for alias in _nested_rows(agent, "aliases") if alias.get("id")
                    for version in _alias_versions(alias)
                ]
            else:
                deployments = [
                    {**base, "endpoint": endpoint["name"], "version": endpoint.get("live_version")}
                    for endpoint in _nested_rows(agent, "endpoints") if endpoint.get("name")
                ]
            for deployment in deployments:
                key = _scope_key(family, deployment)
                slots[key[:-1]][key[-1]] = deployment

    reported = defaultdict(dict)
    for family, _, _, row in findings:
        key = _scope_key(family, row)
        if (family, row["agent_id"]) not in agents:
            agents[(family, row["agent_id"])] = {k: row[k] for k in ("agent_id", "agent_name", "agent_arn") if k in row}
        if row.get("agent_arn") and not agents[(family, row["agent_id"])].get("agent_arn"):
            agents[(family, row["agent_id"])]["agent_arn"] = row["agent_arn"]
        if key[2] or key[3]:
            reported[key[:-1]][key[-1]] = {**agents[(family, row["agent_id"])],
                                           **{k: row[k] for k in ("alias_id", "alias_name", "endpoint", "version") if k in row}}

    scopes = {}
    covered = set()
    for slot in sorted(slots.keys() | reported.keys(), key=str):
        observed = reported.get(slot, {})
        # Keep both snapshots when versions differ so the reviewer selects the version explicitly.
        versions = {**slots.get(slot, {}), **observed}
        if None in versions and len(versions) > 1:
            del versions[None]
        for version, deployment in versions.items():
            key = (*slot, version)
            scopes[key] = {"id": _id("ag", *namespace, *key), "family": key[0], **deployment}
        covered.add(slot[:2])
    for key, agent in agents.items():
        if key not in covered:
            scope = (*key, None, None, None)
            scopes[scope] = {"id": _id("ag", *namespace, *scope), "family": key[0], **agent}
    return scopes


def _kb_catalog(report, findings, namespace):
    catalog = {
        item["id"]: {key: item[key] for key in ("id", "name", "arn", "status", "type") if key in item}
        for item in report["knowledge_bases"]["items"] if _nonempty_string(item.get("id"))
    }
    for _, _, kind, row in findings:
        kb = row.get("knowledge_base")
        if kind != "link" or not isinstance(kb, dict) or not _nonempty_string(kb.get("id")):
            continue
        entry = catalog.setdefault(kb["id"], {"id": kb["id"]})
        entry.update({key: kb[key] for key in ("name", "arn", "status", "type") if _nonempty_string(kb.get(key))})
    for kb_id, entry in catalog.items():
        entry["node_id"] = _id("kb", *namespace, kb_id)
    return catalog


def _indices(row, evidence):
    values = row.get("evidence_indices", [])
    if not isinstance(values, list):
        raise ReviewError("Una relación contiene referencias de evidencia inválidas.")
    return sorted({index for index in values
                   if type(index) is int and 0 <= index < len(evidence)})


def _link(scope_id, kb_id, status):
    return {
        "id": _id("rel", scope_id, kb_id), "agent_scope_id": scope_id, "knowledge_base_id": kb_id,
        "discovery_status": status, "findings": [], "contradictions": [], "evidence_indices": [],
        "user_confirmation": {"status": "PENDING"}, "eligibility_for_scan": False,
    }


def _association_queries(report):
    aliases, versions = defaultdict(list), defaultdict(list)
    for index, event in enumerate(report["evidence"]):
        params = event.get("parameters")
        if event.get("service") != "bedrock-agent" or not isinstance(params, dict):
            continue
        agent, alias, version = (params.get(key) for key in ("agentId", "agentAliasId", "agentVersion"))
        if not _nonempty_string(agent):
            continue
        if event.get("operation") == "get_agent_alias" and event.get("ok") is True and _nonempty_string(alias):
            aliases[agent, alias].append(index)
        if event.get("operation") == "list_agent_knowledge_bases" and _nonempty_string(version):
            versions[agent, version].append((event.get("ok") is True, index))
    return aliases, versions


def _native_absence(scope, findings, aliases, versions):
    if scope["family"] != "Classic" or scope.get("version") in {None, "DRAFT"}:
        return []
    agent, alias, version = scope["agent_id"], scope.get("alias_id"), scope["version"]
    queries = versions.get((agent, version), [])
    if not queries or (agent, alias) not in aliases or not all(ok for ok, _ in queries):
        return []
    if any(
        row.get("agent_id") == agent and (
            (row.get("version") == version and row.get("association_state") == "ENABLED")
            or (row.get("alias_id") == alias and row.get("reason") in {"alias_unresolved", "alias_version_unresolved"})
        )
        for row in findings
    ):
        return []
    return sorted(aliases[agent, alias] + [index for _, index in queries])


def _discovery_links(report, scopes, catalog, findings):
    observations = defaultdict(list)
    links = {}
    for family, rule, kind, row in findings:
        key = _scope_key(family, row)
        scope = scopes.get(key)
        if not scope and kind == "observation":
            # An unresolved version can still be relevant to every known version of that endpoint.
            for other_key, other in scopes.items():
                if key[:2] == other_key[:2] and (key[2:4] == other_key[2:4] or not any(key[2:4])):
                    observations[other["id"]].append({**row, "rule_id": rule})
            continue
        if not scope:
            continue
        if kind == "observation":
            observations[scope["id"]].append({**row, "rule_id": rule})
            continue
        kb = row.get("knowledge_base")
        kb_id = kb.get("id") if isinstance(kb, dict) else None
        status = row.get("discovery_status")
        if not isinstance(kb_id, str) or kb_id not in catalog or not isinstance(status, str) or status not in STATUS_RANK:
            continue
        link = _link(scope["id"], kb_id, status)
        entry = links.setdefault(link["id"], link)
        if STATUS_RANK[status] > STATUS_RANK[entry["discovery_status"]]:
            entry["discovery_status"] = status
        entry["findings"].append({**row, "rule_id": rule})
        entry["evidence_indices"] = sorted(set(entry["evidence_indices"] + _indices(row, report["evidence"])))
    return links, observations


def _graph(agents, links, catalog):
    nodes = {agent["id"]: {"id": agent["id"], "kind": "agent_scope",
             "label": agent.get("agent_name") or agent["agent_id"]} for agent in agents}
    nodes.update({kb["node_id"]: {"id": kb["node_id"], "kind": "knowledge_base",
                  "label": kb.get("name") or key} for key, kb in catalog.items()})
    edges = []
    for link in links:
        start = link["agent_scope_id"]
        end = catalog[link["knowledge_base_id"]]["node_id"]
        routes = []
        for finding in link["findings"]:
            route = [start]
            gateway, target, function = (finding.get(key) for key in ("gateway_arn", "target_id", "lambda_arn"))
            for kind, identity, label in (
                ("gateway", (gateway,), gateway),
                ("gateway_target", (gateway, target), target),
                ("lambda", (function, finding.get("lambda_version")), function),
            ):
                if _nonempty_string(label):
                    node_id = _id(kind, *identity)
                    nodes.setdefault(node_id, {"id": node_id, "kind": kind, "label": label})
                    route.append(node_id)
            route.append(end)
            if route not in routes:
                routes.append(route)
        edges.append({"id": link["id"], "from": start, "to": end,
                      "status": link["user_confirmation"]["status"],
                      "eligible_for_scan": link["eligibility_for_scan"], "routes": routes or [[start, end]]})
    return {"nodes": list(nodes.values()), "edges": edges}


class Review:
    def __init__(self, report):
        self.source_stage, history = _source(report)
        self.report = report
        self.scan_id = report["scan_id"]
        namespace = (report["identity"]["account_id"], report["region"])
        findings = list(_findings(report, self.source_stage))
        scopes = _scopes(report, findings, namespace)
        self.agents = {scope["id"]: scope for scope in scopes.values()}
        self.catalog = _kb_catalog(report, findings, namespace)
        self.links, self.observations = _discovery_links(report, scopes, self.catalog, findings)
        aliases, versions = _association_queries(report)
        classic = [row for family, _, _, row in findings if family == "Classic"]
        self.native_absence = {key: _native_absence(scope, classic, aliases, versions)
                               for key, scope in self.agents.items()}
        self.no_rag = {}
        self.events = []
        for event in history:
            self._apply(event, replay=True)

    def apply(self, command, actor):
        if not isinstance(command, dict):
            raise ReviewError("Cada decisión debe ser un objeto JSON.")
        self._apply({**command, "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                     "actor": actor, "source": "operator"})

    def _apply(self, event, *, replay=False):
        if not isinstance(event, dict) or event.get("source") != "operator":
            raise ReviewError("La decisión debe identificar su procedencia.")
        action, reason = event.get("action"), event.get("reason")
        if not isinstance(action, str) or action not in ACTIONS or not _nonempty_string(reason):
            raise ReviewError("Indica una acción válida y su motivo.")
        if not all(_nonempty_string(event.get(key)) for key in ("actor", "timestamp_utc")):
            raise ReviewError("Falta el responsable o la fecha de una decisión.")
        if replay:
            try:
                timestamp = datetime.fromisoformat(event["timestamp_utc"].replace("Z", "+00:00"))
            except ValueError as exc:
                raise ReviewError("El historial contiene una fecha inválida.") from exc
            if timestamp.utcoffset() is None or timestamp.utcoffset().total_seconds() != 0:
                raise ReviewError("El historial debe indicar una fecha UTC.")
        decision = {key: event[key] for key in ("action", "reason", "timestamp_utc", "actor", "source")}
        decision["reason"] = reason.strip()

        if action in {"confirm", "reject"}:
            link_id = event.get("link_id")
            if not isinstance(link_id, str) or link_id not in self.links:
                raise ReviewError("El ID del vínculo no existe en este reporte.")
            link = self.links[link_id]
            if action == "confirm" and link["agent_scope_id"] in self.no_rag:
                raise ReviewError("Reabre el ámbito declarado sin RAG antes de confirmar vínculos.")
            decision["link_id"] = link_id
            link["user_confirmation"] = {**decision, "status": "CONFIRMED" if action == "confirm" else "REJECTED"}
        else:
            scope_id = event.get("agent_scope_id")
            if not isinstance(scope_id, str) or scope_id not in self.agents:
                raise ReviewError("El ID del ámbito del agente no existe en este reporte.")
            decision["agent_scope_id"] = scope_id
            if action == "manual":
                self._manual(event, decision, scope_id)
            elif action == "no_rag":
                if any(link["agent_scope_id"] == scope_id and link["user_confirmation"]["status"] == "CONFIRMED"
                       for link in self.links.values()):
                    raise ReviewError("Rechaza los vínculos confirmados de este ámbito antes de declararlo sin RAG.")
                self.no_rag[scope_id] = decision
            elif scope_id in self.no_rag:
                del self.no_rag[scope_id]
            else:
                raise ReviewError("El ámbito no tiene una declaración sin RAG que reabrir.")
        self.events.append(decision)

    def _manual(self, event, decision, scope_id):
        if scope_id in self.no_rag:
            raise ReviewError("Reabre el ámbito declarado sin RAG antes de vincular una base.")
        kb_id = event.get("knowledge_base_id")
        if not isinstance(kb_id, str) or kb_id not in self.catalog:
            raise ReviewError("Elige una Knowledge Base identificada en este reporte.")
        link = _link(scope_id, kb_id, "MANUAL")
        if link["id"] in self.links:
            raise ReviewError("Ese vínculo ya existe. Puedes confirmar o rechazar el vínculo existente.")
        decision["knowledge_base_id"] = kb_id
        decision["link_id"] = link["id"]
        link["user_confirmation"] = {**decision, "status": "CONFIRMED"}
        self.links[link["id"]] = link

    def result(self):
        links_by_agent = defaultdict(list)
        active_bases = set()
        for link in self.links.values():
            scope = self.agents[link["agent_scope_id"]]
            status = link["user_confirmation"]["status"]
            link["contradictions"] = [
                row for row in self.observations[scope["id"]]
                if row.get("knowledge_base_id") == link["knowledge_base_id"]
            ]
            deployed = (scope.get("version") not in {None, "DRAFT"} and
                        (scope.get("alias_id") or scope.get("endpoint")))
            if scope["family"] == "Gateway":
                deployed = bool(scope.get("agent_arn") and link["findings"])
            link["eligibility_for_scan"] = bool(
                status == "CONFIRMED" and deployed
                and not any(row.get("reason") in {"association_not_enabled", "alias_not_invocable", "draft_version"}
                            for row in link["contradictions"])
            )
            links_by_agent[scope["id"]].append(link)
            if status in {"CONFIRMED", "PENDING"} and scope["id"] not in self.no_rag:
                active_bases.add(link["knowledge_base_id"])

        unresolved = []
        agents = []
        for scope_id, scope in self.agents.items():
            accepted = any(link["user_confirmation"]["status"] == "CONFIRMED" for link in links_by_agent[scope_id])
            pending = any(link["user_confirmation"]["status"] == "PENDING" for link in links_by_agent[scope_id])
            absence = self.native_absence[scope_id]
            if scope_id in self.no_rag:
                state = "DECLARED_NO_RAG"
            elif accepted:
                state = "HAS_CONFIRMED_LINK"
            elif pending:
                state = "PENDING_REVIEW"
            elif absence:
                state = "NO_ENABLED_NATIVE_ASSOCIATION_OBSERVED"
            else:
                state = "UNRESOLVED"
            item = {**scope, "review_status": state}
            if scope_id in self.no_rag:
                item["declaration"] = self.no_rag[scope_id]
            if state in {"UNRESOLVED", "NO_ENABLED_NATIVE_ASSOCIATION_OBSERVED", "DECLARED_NO_RAG"}:
                unresolved.append({
                    "agent_scope_id": scope_id, "status": state, "native_evidence_indices": absence,
                    "observations": self.observations[scope_id],
                })
            agents.append(item)

        coverage = self._coverage()
        independent = [kb for key, kb in self.catalog.items() if key not in active_bases]
        return {**self.report, "stage": "E4", "review": {
            "source_stage": self.source_stage, "source_scan_id": self.scan_id, "agents": agents,
            "knowledge_bases": list(self.catalog.values()), "links": list(self.links.values()),
            "C06": unresolved, "C07": independent, "C08": coverage,
            "events": self.events, "graph": _graph(agents, self.links.values(), self.catalog),
        }}

    def _coverage(self):
        sections = {}
        for key in (*FAMILIES, "knowledge_bases", "gateways"):
            if key not in self.report:
                continue
            section = self.report[key]
            sections[key] = {"status": section.get("status"), "resource_count": len(section["items"])}
        relations = {key: value.get("status") for key, value in self.report.get("relations", {}).items()
                     if key in RULES and isinstance(value, dict)}
        failures = [index for index, event in enumerate(self.report["evidence"]) if event.get("ok") is False]
        return {"status": self.report.get("status"), "inventory": sections, "relations": relations,
                "failed_evidence_indices": failures}


def apply_batch(review, bundle, actor):
    if not isinstance(bundle, dict) or bundle.get("scan_id") != review.scan_id or not isinstance(bundle.get("decisions"), list):
        raise ReviewError("Las decisiones deben incluir el scan_id del reporte y una lista decisions.")
    for index, command in enumerate(bundle["decisions"], start=1):
        try:
            review.apply(command, actor)
        except ReviewError as exc:
            raise ReviewError(f"Decisión {index}: {exc}") from exc


def _agent_label(agent):
    route = agent.get("alias_name") or agent.get("alias_id") or agent.get("endpoint") or "ámbito de agente"
    version = agent.get("version")
    return f"{agent['family']} · {agent.get('agent_name') or agent['agent_id']} · {route}" + (
        f" · versión {version}" if version else ""
    )


def _print_catalog(review, stream):
    state = review.result()["review"]
    print("\nÁmbitos", file=stream)
    for agent in state["agents"]:
        print(f"  {agent['id']}  {_agent_label(agent)}  [{agent['review_status']}]", file=stream)
    print("\nKnowledge Bases", file=stream)
    for kb in state["knowledge_bases"]:
        print(f"  {kb['id']}  {kb.get('name') or kb['id']}", file=stream)
    print("\nVínculos", file=stream)
    for link in state["links"]:
        print(f"  {link['id']}  {link['agent_scope_id']}  →  {link['knowledge_base_id']}  "
              f"[{link['discovery_status']} / {link['user_confirmation']['status']}]", file=stream)
    print("Escribe ver <vínculo> para consultar el fundamento y la evidencia.", file=stream)


def interactive(review, actor, *, stdin=None, stderr=None):
    stdin = stdin if stdin is not None else sys.stdin
    stderr = stderr if stderr is not None else sys.stderr
    usage = ('Comandos\n  lista | ver <vínculo> | terminar\n'
             '  confirmar <vínculo> "motivo" | rechazar <vínculo> "motivo"\n'
             '  vincular <ámbito> <KB> "motivo"\n'
             '  sin-rag <ámbito> "motivo" | reabrir <ámbito> "motivo"')
    commands = {
        "confirmar": ("confirm", ("link_id",)), "rechazar": ("reject", ("link_id",)),
        "vincular": ("manual", ("agent_scope_id", "knowledge_base_id")),
        "sin-rag": ("no_rag", ("agent_scope_id",)), "reabrir": ("reopen", ("agent_scope_id",)),
    }
    _print_catalog(review, stderr)
    print(usage, file=stderr)
    while True:
        print("\nE4> ", file=stderr, end="", flush=True)
        line = stdin.readline()
        if not line:
            return
        try:
            parts = shlex.split(line)
            if not parts:
                continue
            command, *args = parts
            if command == "terminar" and not args:
                return
            if command == "lista" and not args:
                _print_catalog(review, stderr)
                continue
            if command == "ver" and len(args) == 1 and args[0] in review.links:
                link = next(row for row in review.result()["review"]["links"] if row["id"] == args[0])
                value = {**link, "evidence": [review.report["evidence"][index] for index in link["evidence_indices"]]}
                print(json.dumps(value, indent=2, ensure_ascii=False), file=stderr)
                continue
            if command not in commands:
                raise ReviewError(usage)
            action, fields = commands[command]
            if len(args) != len(fields) + 1:
                raise ReviewError('Verifica los identificadores y escribe el motivo entre comillas.')
            review.apply({"action": action, **dict(zip(fields, args)), "reason": args[-1]}, actor)
            print("Decisión registrada.", file=stderr)
        except (ReviewError, ValueError) as exc:
            print(str(exc), file=stderr)

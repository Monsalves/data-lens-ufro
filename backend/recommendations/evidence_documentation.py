"""AWS Documentation MCP adapter sharing Evidence-First safety and ledgers."""

from __future__ import annotations

from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
import json
import os
import re
from shutil import which
import time
from typing import Any
from urllib.parse import urlsplit

from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import Tool
from strands.tools.mcp import MCPAgentTool, MCPClient

from backend.recommendations.document_policy import check_credentials, public_url, valid_document_text
from backend.recommendations.evidence_adapter import SensitiveLeakError, assert_safe_mcp_query
from backend.recommendations.evidence_research import EvidenceKnowledge
from backend.recommendations.inference import OperationError
from backend.recommendations.knowledge import _DocumentError, _MAX_DOCUMENT_INDEX


SERVER = "awslabs.aws-documentation-mcp-server"
PACKAGE = "awslabs.aws-documentation-mcp-server"
UPSTREAM_VERSION = "1.2.8"
LICENSE = "Apache-2.0"
TOOLS = {
    "documentation_search": {
        "remote": "search_documentation",
        "description": "Busca documentación AWS. Usa product_types y guide_types para acotar el producto y la guía.",
        "required": ["search_phrase"],
        "properties": {
            "search_phrase": {"type": "string"},
            "search_intent": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 10},
            "product_types": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
            "guide_types": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
            "measurement_id": {"type": "string"},
            "finding_ref": {"type": "string"},
        },
    },
    "documentation_read": {
        "remote": "read_documentation",
        "description": "Lee una página AWS pública encontrada por búsqueda, paginada por start_index.",
        "required": ["source_id"],
        "properties": {
            "source_id": {"type": "string"},
            "max_length": {"type": "integer", "minimum": 1, "maximum": 10000},
            "start_index": {"type": "integer", "minimum": 0, "maximum": _MAX_DOCUMENT_INDEX},
        },
    },
    "documentation_read_sections": {
        "remote": "read_sections",
        "description": "Lee secciones concretas por título exacto de documentación AWS. Preferir para condiciones y excepciones.",
        "required": ["source_id", "section_titles"],
        "properties": {
            "source_id": {"type": "string"},
            "section_titles": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 8},
        },
    },
    "documentation_search_table": {
        "remote": "search_table",
        "description": "Busca filas específicas en tablas AWS grandes (cuotas, precios, modelos). Preferir para datos tabulares.",
        "required": ["source_id", "query"],
        "properties": {
            "source_id": {"type": "string"},
            "section_title": {"type": "string"},
            "query": {"type": "string"},
            "max_rows": {"type": "integer", "minimum": 1, "maximum": 20},
        },
    },
    "documentation_recommend": {
        "remote": "recommend",
        "description": "Encuentra páginas relacionadas con una fuente AWS ya consultada.",
        "required": ["source_id"],
        "properties": {"source_id": {"type": "string"}},
    },
}


def _spec(name: str, item: dict[str, Any]) -> dict[str, Any]:
    return {"toolSpec": {"name": name, "description": item["description"], "inputSchema": {"json": {
        "type": "object", "required": item["required"], "properties": item["properties"],
        "additionalProperties": False,
    }}}}


DOCUMENTATION_STDIO_ENV = "DATA_LENS_DOCUMENTATION_MCP_STDIO"
# Literal accepted instead of the JSON: the pinned and allowlisted upstream package, with no free-form command.
DEFAULT_DOCUMENTATION_STDIO = {
    "command": "uvx", "args": [f"{PACKAGE}@{UPSTREAM_VERSION}"],
    "env": {"FASTMCP_LOG_LEVEL": "ERROR", "AWS_DOCUMENTATION_PARTITION": "aws"},
}
REQUIRED_DOCUMENTATION_TOOLS = ("search_documentation", "read_documentation")
OPTIONAL_DOCUMENTATION_TOOLS = ("read_sections", "search_table", "recommend")


def resolve_documentation_stdio(env=None) -> dict[str, Any]:
    """Resolve the Documentation MCP command from the environment of *this* process, with an explicit cause.

    The variable is read from the backend process, not from the shell that opened the browser: exporting it in
    another terminal, or after ``serve_local.sh`` started, leaves ``env_var_missing``.
    """
    source = os.environ if env is None else env
    raw = source.get(DOCUMENTATION_STDIO_ENV)
    result = {"status": "not_configured", "reason": "env_var_missing", "config": None,
              "env_var": DOCUMENTATION_STDIO_ENV, "version": UPSTREAM_VERSION, "license": LICENSE}
    if raw is None:
        return result
    if not raw.strip():
        return {**result, "reason": "env_var_empty"}
    if raw.strip().lower() == "default":
        config = deepcopy(DEFAULT_DOCUMENTATION_STDIO)
    else:
        try:
            config = json.loads(raw)
        except (ValueError, RecursionError):
            return {**result, "status": "configuration_invalid", "reason": "invalid_json"}
    try:
        documentation_stdio_factory(config)
    except ValueError:
        return {**result, "status": "configuration_invalid", "reason": "config_rejected"}
    if not which(config["command"]):
        return {**result, "status": "configuration_invalid", "reason": "command_not_found",
                "command": config["command"].rsplit("/", 1)[-1]}
    return {**result, "status": "configured", "reason": None, "config": config}


def documentation_stdio_factory(config: dict[str, Any], *, startup_timeout: float | None = None) -> Any:
    """Create an opt-in stdio MCPClient factory from explicit command settings."""
    if not isinstance(config, dict) or set(config) - {"command", "args", "env", "cwd"}:
        raise ValueError("Configuración stdio inválida.")
    command, args, env = config.get("command"), config.get("args"), config.get("env", {})
    if (not isinstance(command, str) or not command.strip()
            or not isinstance(args, list) or any(not isinstance(arg, str) for arg in args)
            or not isinstance(env, dict)
            or any(not isinstance(key, str) or not isinstance(value, str) for key, value in env.items())):
        raise ValueError("Configuración stdio inválida.")
    package_spec = args[-1] if args else ""
    command_name = command.rsplit("/", 1)[-1]
    package_pattern = re.compile(rf"{re.escape(PACKAGE)}@(?:latest|[0-9]+(?:\.[0-9]+){{1,2}})\Z")
    expected_args = (
        command_name == "uvx" and len(args) == 1 and bool(package_pattern.fullmatch(package_spec))
    ) or (
        command_name == "uv" and len(args) == 3 and args[:2] == ["tool", "run"]
        and bool(package_pattern.fullmatch(package_spec))
    )
    if (not expected_args or len(args) > 16 or any(len(arg) > 1000 for arg in args)
            or set(env) - {"FASTMCP_LOG_LEVEL", "AWS_DOCUMENTATION_PARTITION", "MCP_USER_AGENT"}):
        raise ValueError("Configuración stdio fuera de los límites permitidos.")
    params = StdioServerParameters(command=command, args=args, env=env,
                                   cwd=config.get("cwd"))
    options = {} if startup_timeout is None else {"startup_timeout": startup_timeout}
    return lambda: MCPClient(lambda: stdio_client(params), auto_reconnect=False, **options)


def _result_value(result: dict[str, Any]) -> Any:
    value = result.get("structuredContent")
    if value is not None:
        return value
    blocks = result.get("content", [])
    if isinstance(blocks, list):
        for block in blocks:
            text = block.get("text") if isinstance(block, dict) else None
            if isinstance(text, str):
                try:
                    return json.loads(text)
                except (ValueError, RecursionError):
                    return text
    raise _DocumentError("MCPInvalidResult", "missing_content")


def _unwrap(value: Any) -> Any:
    while isinstance(value, dict):
        for field in ("result", "content", "data"):
            if field in value and len(value) <= 5:
                value = value[field]
                break
        else:
            return value
    return value


def _text(value: Any) -> str:
    value = _unwrap(value)
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _doc_url(value: Any) -> bool:
    if not isinstance(value, str) or not public_url(value):
        return False
    try:
        return (urlsplit(value).hostname or "").lower() == "docs.aws.amazon.com"
    except ValueError:
        return False


def _search_rows(value: Any) -> list[dict[str, Any]]:
    value = _unwrap(value)
    if isinstance(value, dict):
        for key in ("search_results", "results", "items"):
            if isinstance(value.get(key), list):
                value = value[key]
                break
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise _DocumentError("MCPInvalidResult", "invalid_search_result")
    return value


class DocumentationKnowledge(EvidenceKnowledge):
    """AWS Documentation server adapted to the existing run hooks and evidence ledger."""

    DEFAULT_PAGE_CHARS = 6000
    MAX_PAGE_CHARS = 10000
    MAX_SEARCH_RESULTS = 10

    def __init__(self, run, factory):
        if factory is None:
            raise OperationError(
                "MCPDocumentationNotConfigured",
                "El servidor AWS Documentation MCP no tiene una configuración stdio explícita.",
                400,
            )
        # Reuse report privacy checks, timeouts, stream buffers, and run policy.
        super().__init__(run, factory)
        self.tools = [
            MCPAgentTool(Tool(name=item["remote"], description=item["description"],
                              inputSchema={"type": "object", "required": item["required"],
                                           "properties": item["properties"],
                                           "additionalProperties": False}),
                         self.client, name_override=name)
            for name, item in TOOLS.items()
        ]
        self.doc_tools = {tool.tool_name: tool for tool in self.tools}
        self.doc_schemas = {}
        self.doc_offsets: set[tuple[str, int, int]] = set()
        self.doc_current = None
        self.reused = None

    @asynccontextmanager
    async def _unused_transport(self):
        raise RuntimeError("Use an explicitly configured stdio documentation client.")
        yield

    def discover(self):
        try:
            self.run.stack.enter_context(self.client)
            available = {tool.tool_name: tool for tool in self.client.list_tools_sync()}
            for alias, item in TOOLS.items():
                remote = item["remote"]
                tool = available.get(remote)
                if tool is None:
                    continue
                self.doc_schemas[alias] = tool.tool_spec["inputSchema"]["json"]
            if "documentation_search" not in self.doc_schemas or "documentation_read" not in self.doc_schemas:
                raise _DocumentError("MCPToolUnavailable")
            state = getattr(self.run, "evidence_ledger", {}).get("document_servers", {}).get("documentation")
            if isinstance(state, dict):
                state["tools"] = sorted(TOOLS[alias]["remote"] for alias in self.doc_schemas)
                state["missing_optional_tools"] = sorted(
                    TOOLS[alias]["remote"] for alias in TOOLS if alias not in self.doc_schemas)
        except OperationError:
            raise
        except Exception:
            raise _DocumentError("MCPToolUnavailable") from None

    def _safe_source(self, source_id: Any) -> dict[str, Any]:
        if not isinstance(source_id, str) or source_id not in self.run.sources:
            raise _DocumentError("MCPArgumentsRejected")
        source = self.run.sources[source_id]
        if source.get("server") != "documentation" or not _doc_url(source.get("url")):
            raise _DocumentError("MCPArgumentsRejected")
        return source

    def arguments(self, name, args):
        item = TOOLS.get(name)
        if item is None or not isinstance(args, dict):
            raise _DocumentError("MCPArgumentsRejected")
        allowed = set(item["properties"])
        required = set(item["required"])
        if set(args) - allowed or not required <= args.keys():
            raise _DocumentError("MCPArgumentsRejected")
        for key, value in args.items():
            schema = item["properties"][key]
            if schema["type"] == "string":
                if not isinstance(value, str) or len(value) > 1000 or not value.isprintable():
                    raise _DocumentError("MCPArgumentsRejected")
            elif schema["type"] == "integer":
                if type(value) is not int or not schema["minimum"] <= value <= schema["maximum"]:
                    raise _DocumentError("MCPArgumentsRejected")
            elif schema["type"] == "array":
                if (not isinstance(value, list) or len(value) > schema["maxItems"]
                        or (schema.get("minItems") and len(value) < schema["minItems"])
                        or any(not isinstance(v, str) or not v or len(v) > 200 for v in value)):
                    raise _DocumentError("MCPArgumentsRejected")
        if name == "documentation_search":
            query = args["search_phrase"].strip()
            if not query or len(query) > 1000:
                raise _DocumentError("MCPArgumentsRejected")
            query_args = {"search_phrase": query}
            for field in ("search_intent", "product_types", "guide_types"):
                if args.get(field):
                    query_args[field] = args[field]
            try:
                assert_safe_mcp_query(query_args, self.report, check_private=self.check_private)
            except SensitiveLeakError:
                raise
            params = {key: deepcopy(args[key]) for key in ("search_phrase", "search_intent", "limit",
                      "product_types", "guide_types") if key in args}
            params["search_phrase"] = query
            params["limit"] = min(params.get("limit", self.MAX_SEARCH_RESULTS), self.MAX_SEARCH_RESULTS)
            return params
        source = self._safe_source(args["source_id"])
        url = source["url"]
        if name == "documentation_read":
            start = args.get("start_index", 0)
            length = min(args.get("max_length", self.DEFAULT_PAGE_CHARS), self.MAX_PAGE_CHARS)
            marker = (args["source_id"], start, length)
            if marker in self.doc_offsets:
                raise _DocumentError("MCPArgumentsRejected")
            return {"url": url, "max_length": length, "start_index": start}
        if name == "documentation_read_sections":
            for section in args["section_titles"]:
                self.check_private(section)
                check_credentials(section, public_excerpt=True)
            return {"url": url, "section_titles": list(args["section_titles"])}
        if name == "documentation_search_table":
            query = args["query"].strip()
            if not query:
                raise _DocumentError("MCPArgumentsRejected")
            if args.get("section_title"):
                self.check_private(args["section_title"])
                check_credentials(args["section_title"], public_excerpt=True)
            try:
                assert_safe_mcp_query(
                    {"query": query, **({"section_title": args["section_title"]}
                                        if args.get("section_title") else {})},
                    self.report, check_private=self.check_private,
                )
            except SensitiveLeakError:
                raise
            return {"url": url, "query": query, "max_rows": min(args.get("max_rows", 20), 20),
                    **({"section_title": args["section_title"]} if args.get("section_title") else {})}
        return {"url": url}

    @staticmethod
    def _wire_params(name, params, schema):
        """Map local aliases to parameters actually advertised by the live server."""
        properties = schema.get("properties", {})
        required = set(schema.get("required", []))
        wire = {}
        if name == "documentation_search":
            for field in ("search_phrase", "search_intent", "limit", "product_types", "guide_types"):
                if field in properties and field in params:
                    wire[field] = params[field]
            defaults = {"search_intent": "", "limit": 10}
        elif name == "documentation_read":
            for field in ("url", "max_length", "start_index"):
                if field in properties and field in params:
                    wire[field] = params[field]
            defaults = {"max_length": 6000, "start_index": 0}
        elif name == "documentation_read_sections":
            wire["url"] = params["url"]
            if "section_titles" in properties:
                wire["section_titles"] = params["section_titles"]
            elif "section" in properties:
                section_schema = properties["section"]
                if section_schema.get("type") == "string" and len(params["section_titles"]) == 1:
                    wire["section"] = params["section_titles"][0]
                else:
                    wire["section"] = params["section_titles"]
            defaults = {}
        elif name == "documentation_search_table":
            for field in ("url", "section_title", "query", "max_rows"):
                if field in properties and field in params:
                    wire[field] = params[field]
            defaults = {"max_rows": 20}
        else:
            wire["url"] = params["url"]
            defaults = {}
        for field in required - wire.keys():
            if field in defaults and field in properties:
                wire[field] = defaults[field]
        if not required <= wire.keys() or not wire.keys() <= properties.keys():
            raise _DocumentError("MCPToolUnavailable", "schema_mismatch")
        for field, value in wire.items():
            schema_field = properties[field]
            if schema_field.get("type") == "integer":
                if type(value) is not int:
                    raise _DocumentError("MCPToolUnavailable", "schema_mismatch")
                minimum, maximum = schema_field.get("minimum"), schema_field.get("maximum")
                if minimum is not None and value < minimum:
                    value = minimum
                if maximum is not None and value > maximum:
                    value = maximum
                wire[field] = value
            elif schema_field.get("type") == "string" and not isinstance(value, str):
                raise _DocumentError("MCPToolUnavailable", "schema_mismatch")
            elif schema_field.get("type") == "array" and not isinstance(value, list):
                raise _DocumentError("MCPToolUnavailable", "schema_mismatch")
        return wire

    def before(self, event):
        call = event.tool_use
        name, tid = call["name"], call["toolUseId"]
        if (name not in TOOLS or name not in self.doc_tools or event.selected_tool is not self.doc_tools[name]
                or tid not in self.run.pending):
            raise _DocumentError("UnexpectedToolRetry")
        self.run.pending.remove(tid)
        self.call, self.rejected = call, None
        self.reused = None
        self.privacy_scope = "arguments"
        self.started = time.monotonic()
        self.doc_current = dict(tool=name, round=len(self.run.attempts), status="pending",
                                phase="arguments", counted=False, server="documentation")
        self.run.inference["document_calls"].append(self.doc_current)
        try:
            params = self.arguments(name, call["input"])
        except (SensitiveLeakError, OperationError) as exc:
            self.rejected = "MCPPrivacyRejected" if isinstance(exc, SensitiveLeakError) else exc.code
            if isinstance(exc, SensitiveLeakError):
                self.trace_privacy(exc)
            call["input"].clear()
            event.cancel_tool = self.rejected
            return
        self.doc_current["phase"] = "budget"
        memo_key = sha256(json.dumps({"server": "documentation", "tool": name, "params": params},
                                     sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        cached = self.run.evidence_document_memo.get(memo_key)
        if cached is not None:
            self.reused = deepcopy(cached)
            self.reused["reused"] = True
            self.doc_current.update(phase="memo", reused=True, counted=False)
            self.doc_memo_key = memo_key
            event.cancel_tool = "EvidenceDocumentReuse"
            return
        self.doc_memo_key = memo_key
        if getattr(self.run, "stage", None) in {"evidence_research", "evidence_focused_research"}:
            used = self.run.queries - self.run.research_query_start
            if used >= self.run.research_query_limit:
                raise _DocumentError("MCPQueryLimit")
        self.run.limit("max_queries", self.run.queries + 1, "MCPQueryLimit")
        if not self.doc_schemas:
            try:
                self.discover()
            except OperationError as exc:
                self.rejected = exc.code if exc.code else "MCPToolUnavailable"
                self.doc_current.update(phase="discovery", cause="tool_unavailable")
                event.cancel_tool = self.rejected
                return
        schema = self.doc_schemas.get(name, {})
        if not schema:
            self.rejected = "MCPToolUnavailable"
            self.doc_current.update(phase="contract", cause="missing_tool")
            event.cancel_tool = self.rejected
            return
        try:
            wire_params = self._wire_params(name, params, schema)
        except OperationError:
            self.rejected = "MCPToolUnavailable"
            self.doc_current.update(phase="contract", cause="schema_mismatch")
            event.cancel_tool = self.rejected
            return
        event.selected_tool.timeout = timedelta(seconds=min(self.timeout, self.run.remaining()))
        event.tool_use = {**call, "input": wire_params}
        self.run.queries += 1
        self.doc_current.update(phase="transport", counted=True)
        self.doc_wire_params = wire_params
        if name == "documentation_read":
            self.doc_offsets.add((call["input"]["source_id"], wire_params.get("start_index", 0),
                                  wire_params.get("max_length", params["max_length"])))

    def _source(self, url, title, excerpt, *, metadata=None):
        if not _doc_url(url):
            raise _DocumentError("MCPInvalidResult", "unapproved_document_url")
        self.check_url(url)
        for value in (title, excerpt):
            self.check_private(value)
            check_credentials(value, public_excerpt=True)
        if not valid_document_text(title) or not valid_document_text(excerpt):
            raise _DocumentError("MCPInvalidResult", "invalid_document_text")
        source_id = "src_doc_" + sha256(url.encode()).hexdigest()[:16]
        source = {"id": source_id, "url": url, "title": title[:240] or "AWS documentation",
                  "excerpt": excerpt[:500], "consulted_at": self.run.utc(), "server": "documentation"}
        if metadata:
            source["metadata"] = deepcopy(metadata)
        self.run.sources.setdefault(source_id, source)
        return self.run.sources[source_id]

    def _passage(self, source, origin, text, *, metadata=None, start=None):
        if not text or self.run.passages is None:
            return None
        if len(text) > self.MAX_PAGE_CHARS:
            raise _DocumentError("MCPResponseLimit", "documentation_page_limit")
        self.check_private(text)
        check_credentials(text, public_excerpt=True)
        key = json.dumps([source["id"], origin, start, text], ensure_ascii=False, separators=(",", ":"))
        passage_id = "psg_" + sha256(key.encode()).hexdigest()[:24]
        if passage_id not in self.run.passages:
            self.run.passages[passage_id] = {
                "id": passage_id, "source_id": source["id"], "text": text, "origin": origin,
                "start_index": start, "end_index": (start + len(text)) if start is not None else None,
                "next_start_index": (start + len(text)) if start is not None and len(text) >= self.MAX_PAGE_CHARS else None,
                "total_length": None, "server": "documentation", **(metadata or {}),
            }
            self.run.research.setdefault("passages", []).append(self.run.passages[passage_id])
        return passage_id

    def _normalize(self, name, value, args, elapsed_ms, *, wire_params=None):
        if name == "documentation_search":
            rows = _search_rows(value)
            results, source_ids, passage_ids = [], [], []
            for row in rows[:args.get("limit", self.MAX_SEARCH_RESULTS)]:
                url = row.get("url") or row.get("link")
                title = row.get("title") or row.get("name") or ""
                excerpt = next((row.get(key) for key in ("snippet", "context", "summary", "description", "text")
                                if isinstance(row.get(key), str)), "")
                try:
                    source = self._source(url, title, excerpt, metadata={
                        key: deepcopy(row[key]) for key in ("product_type", "guide_type", "relevance")
                        if key in row
                    })
                except _DocumentError:
                    continue
                passage_id = self._passage(source, "search", excerpt, metadata={"section": None}) if excerpt else None
                result = {"id": source["id"], "url": source["url"], "title": source["title"],
                          "context": excerpt[:500]}
                if passage_id:
                    result["passage_id"] = passage_id
                    passage_ids.append(passage_id)
                results.append(result)
                source_ids.append(source["id"])
            self.run.research.setdefault("searches", []).append({
                "server": "documentation", "query": args.get("search_phrase"),
                "measurement_id": args.get("measurement_id"), "finding_ref": args.get("finding_ref"),
                "params": {key: value for key, value in args.items()
                           if key not in {"search_phrase", "finding_ref", "measurement_id"}},
                "duration_ms": elapsed_ms, "results_count": len(results),
                "returned_source_ids": list(dict.fromkeys(source_ids)),
                "returned_passage_ids": list(dict.fromkeys(passage_ids)), "status": "completed",
            })
            return {"results": results, "returned_source_ids": list(dict.fromkeys(source_ids)),
                    "returned_passage_ids": list(dict.fromkeys(passage_ids)), "server": "documentation"}

        source_id = args["source_id"]
        source = self._safe_source(source_id)
        exact = _text(value)
        origin = {
            "documentation_read": "read",
            "documentation_read_sections": "read_sections",
            "documentation_search_table": "search_table",
            "documentation_recommend": "recommend",
        }[name]
        page_start = ((wire_params or {}).get("start_index", args.get("start_index", 0))
                      if name == "documentation_read" else None)
        passage_id = self._passage(source, origin, exact, metadata={
            "section_titles": deepcopy(args.get("section_titles", [])),
            "section_title": deepcopy(args.get("section_title")),
            "query": deepcopy(args.get("query")),
        }, start=page_start)
        payload = {"id": source_id, "url": source["url"], "title": source["title"],
                   "document": exact, "passage_id": passage_id, "server": "documentation"}
        if name == "documentation_read":
            wire_params = wire_params or {}
            start = wire_params.get("start_index", args.get("start_index", 0))
            length = wire_params.get("max_length", args.get("max_length", self.DEFAULT_PAGE_CHARS))
            payload.update(start_index=start, next_start_index=(start + len(exact)
                            if len(exact) >= length else None))
        self.run.research.setdefault("reads", []).append({
            "server": "documentation", "source_id": source_id, "url": source["url"],
            "tool": name, "duration_ms": elapsed_ms,
            "section_titles": deepcopy(args.get("section_titles", [])),
            "section_title": deepcopy(args.get("section_title")), "status": "completed",
            **({"passage_id": passage_id} if passage_id else {}),
        })
        if source_id not in self.run.research.setdefault("read_source_ids", []):
            self.run.research["read_source_ids"].append(source_id)
        return payload

    def after(self, event):
        if getattr(self, "reused", None) is not None:
            self.run.remaining()
            payload = self.reused
            self.reused = None
            event.result = {"toolUseId": self.call["toolUseId"], "status": "success",
                            "content": [{"json": payload}]}
            self.buffered += self.run.size({"toolResult": event.result}) + 2
            self.run.retain(event.agent.messages, self.buffered)
            self.doc_current.update(status="completed", duration_ms=0, phase="memo")
            call_args = self.call["input"]
            self.run.research.setdefault("memo_reuses", []).append({
                "round": len(self.run.attempts), "server": "documentation",
                "tool": self.call["name"], "finding_ref": call_args.get("finding_ref"),
                "measurement_id": call_args.get("measurement_id"),
                "source_ids": [sid for sid in payload.get("returned_source_ids", [])
                               if sid in self.run.sources],
                "passage_ids": [pid for pid in payload.get("returned_passage_ids", [])
                                if pid in (self.run.passages or {})],
            })
            return
        if self.rejected:
            code, self.rejected = self.rejected, None
            self._error_result(event, code)
            return
        if event.exception:
            if isinstance(event.exception, SensitiveLeakError):
                raise event.exception
            if isinstance(event.exception, OperationError) and event.exception.code in {
                    "MCPQueryLimit", "RecommendationCancelled", "RecommendationTimeLimit",
                    "RecommendationRetentionLimit"}:
                raise event.exception
            self._error_result(event, getattr(event.exception, "code", "MCPUnavailable"))
            return
        self.run.remaining()
        if event.result.get("cancelled") or event.result.get("isError") or event.result.get("status") == "error":
            sections = (self._available_sections(event.result)
                        if self.call["name"] == "documentation_read_sections" else [])
            if sections:
                self._error_result(event, "MCPSectionNotFound", {
                    "available_sections": sections,
                    "message": "La página no tiene esas secciones. Repite con títulos de available_sections "
                               "o usa documentation_read para la página completa."})
            else:
                self._error_result(event, "MCPToolError")
            return
        try:
            self.doc_current["phase"] = "decode"
            value = _result_value(event.result)
            self.doc_current["phase"] = "validation"
            payload = self._normalize(self.call["name"], value, self.call["input"],
                                      round((event.duration or 0) * 1000),
                                      wire_params=getattr(self, "doc_wire_params", {}))
            self.run.evidence_document_memo[self.doc_memo_key] = deepcopy(payload)
            self.run.document_bytes += self.run.size(payload)
            if self.call["name"] == "documentation_read":
                start = self.doc_wire_params.get("start_index", 0)
                length = self.doc_wire_params.get("max_length", self.DEFAULT_PAGE_CHARS)
                self.doc_offsets.add((self.call["input"]["source_id"], start, length))
            event.result = {"toolUseId": self.call["toolUseId"], "status": "success",
                            "content": [{"json": payload}]}
            self.buffered += self.run.size({"toolResult": event.result}) + 2
            self.run.retain(event.agent.messages, self.buffered)
            self.doc_current.update(status="completed", duration_ms=round((event.duration or 0) * 1000))
            self.doc_current.pop("phase", None)
        except (SensitiveLeakError, OperationError) as exc:
            if isinstance(exc, SensitiveLeakError):
                self.trace_privacy(exc)
                raise
            code = exc.code if isinstance(exc, OperationError) and exc.code else "MCPInvalidResult"
            self.doc_current.update(status="failed", code=code,
                                    duration_ms=round((time.monotonic() - self.started) * 1000))
            self.run.research.setdefault("rejections", []).append({
                "round": len(self.run.attempts), "tool": self.call["name"], "code": code,
                "server": "documentation",
            })
            payload = {"code": code, "message": "No se pudo validar la respuesta documental."}
            event.result = {"toolUseId": self.call["toolUseId"], "status": "error",
                            "content": [{"json": payload}]}
            self.buffered += self.run.size({"toolResult": event.result}) + 2
            self.run.retain(event.agent.messages, self.buffered)

    def _available_sections(self, result):
        """Section titles the server itself lists when a requested title does not exist (public page data)."""
        text = " ".join(block.get("text", "") for block in result.get("content", [])
                        if isinstance(block, dict) and isinstance(block.get("text"), str))
        match = re.search(r"Available sections:\s*(.+?)\.\s*Please retry", text, re.S)
        titles = []
        for title in re.findall(r'"([^"]{1,200})"', match.group(1)) if match else []:
            try:
                self.check_private(title)
                check_credentials(title, public_excerpt=True)
            except (SensitiveLeakError, OperationError, ValueError):
                continue
            if title.isprintable() and valid_document_text(title) and title not in titles:
                titles.append(title)
        return titles[:24]

    def _error_result(self, event, code, extra=None):
        if self.doc_current:
            self.doc_current.update(status="failed", code=code,
                                    duration_ms=round((time.monotonic() - self.started) * 1000))
        self.run.research.setdefault("rejections", []).append({
            "round": len(self.run.attempts), "tool": self.call["name"],
            "code": code, "server": "documentation",
        })
        payload = {
            "code": code,
            "message": "No se pudo consultar AWS Documentation MCP. Usa Knowledge MCP si está habilitado o registra la brecha.",
        }
        payload.update(extra or {})
        event.result = {"toolUseId": self.call["toolUseId"], "status": "error", "content": [{"json": payload}]}
        self.buffered += self.run.size({"toolResult": event.result}) + 2
        self.run.retain(event.agent.messages, self.buffered)

    def record_failure(self, exc, recoverable=False):
        if self.doc_current and self.doc_current.get("status") == "pending":
            code = exc.code if isinstance(exc, OperationError) else "MCPUnavailable"
            self.doc_current.update(status="failed", code=code,
                                    duration_ms=round((time.monotonic() - self.started) * 1000),
                                    recoverable=recoverable)


class _EvidenceKnowledgeMux:
    """Route Knowledge and Documentation tools while preserving the Run hook surface."""

    def __init__(self, adapters):
        self.adapters = adapters
        self.tools = [tool for adapter in adapters for tool in adapter.tools]

    def _for_event(self, event):
        name = event.tool_use["name"]
        return next(adapter for adapter in self.adapters
                    if any(tool.tool_name == name for tool in adapter.tools))

    @property
    def buffered(self):
        return max((adapter.buffered for adapter in self.adapters), default=0)

    @buffered.setter
    def buffered(self, value):
        for adapter in self.adapters:
            adapter.buffered = value

    @property
    def transport_failure(self):
        return next((adapter.transport_failure for adapter in self.adapters
                     if adapter.transport_failure is not None), None)

    @property
    def errors(self):
        return sum(adapter.errors for adapter in self.adapters)

    def valid_id(self, tid):
        return all(adapter.valid_id(tid) for adapter in self.adapters)

    def before(self, event):
        return self._for_event(event).before(event)

    def after(self, event):
        return self._for_event(event).after(event)

    def record_failure(self, exc, recoverable=False):
        for adapter in self.adapters:
            adapter.record_failure(exc, recoverable)


def make_evidence_knowledge(run, factory):
    """Select one or both public documentation adapters from explicit run config."""
    mode = getattr(run, "documentation_mcp", "knowledge")
    ledger = getattr(run, "evidence_ledger", None)
    server_state = {
        "mode": mode,
        "knowledge": {"status": "configured"} if mode != "documentation" else {"status": "disabled"},
        "documentation": {"status": "disabled"},
    }
    if mode == "knowledge":
        if isinstance(ledger, dict):
            ledger["document_servers"] = server_state
        return EvidenceKnowledge(run, factory)
    doc_factory = getattr(run, "documentation_client_factory", None)
    if doc_factory is None:
        config = getattr(run, "documentation_stdio", None)
        if config is not None:
            try:
                doc_factory = documentation_stdio_factory(config)
            except ValueError:
                doc_factory = None
                config_invalid = True
            else:
                config_invalid = False
        else:
            config_invalid = False
    resolution = getattr(run, "documentation_resolution", None) or {}

    def unavailable_state():
        status = resolution.get("status")
        if status not in {"not_configured", "configuration_invalid"}:
            status = "configuration_invalid" if config_invalid else "not_configured"
        return {"status": status, "reason": resolution.get("reason"), "env_var": DOCUMENTATION_STDIO_ENV,
                "fallback": None, "version": UPSTREAM_VERSION, "license": LICENSE}

    if mode == "documentation":
        if doc_factory is None:
            server_state["documentation"] = unavailable_state()
            if isinstance(ledger, dict):
                ledger["document_servers"] = server_state
            raise OperationError(
                "MCPDocumentationNotConfigured",
                "El servidor AWS Documentation MCP no tiene una configuración stdio explícita.",
                400,
            )
        server_state["documentation"] = {
            "status": "configured", "version": UPSTREAM_VERSION, "license": LICENSE,
        }
        if isinstance(ledger, dict):
            ledger["document_servers"] = server_state
        return DocumentationKnowledge(run, doc_factory)
    if mode == "both":
        if doc_factory is None:
            # Never substitute Documentation with Knowledge: the user selected both servers explicitly.
            server_state["documentation"] = unavailable_state()
            if isinstance(ledger, dict):
                ledger["document_servers"] = server_state
            raise OperationError(
                "MCPDocumentationNotConfigured",
                "Seleccionaste ambos servidores MCP y Documentation no está configurado. No se sustituye por Knowledge.",
                400,
            )
        server_state["documentation"] = {
            "status": "configured", "version": UPSTREAM_VERSION, "license": LICENSE,
        }
        if isinstance(ledger, dict):
            ledger["document_servers"] = server_state
        return _EvidenceKnowledgeMux([
            EvidenceKnowledge(run, factory), DocumentationKnowledge(run, doc_factory),
        ])
    raise ValueError("documentation_mcp debe ser knowledge, documentation o both.")

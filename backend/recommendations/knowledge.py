"""Public AWS Knowledge boundary for the native Strands MCP tools."""
from collections import Counter
from contextlib import asynccontextmanager
from datetime import timedelta
from hashlib import sha256
import json
import re
import time
from urllib.parse import unquote, urlsplit

import httpx2
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Tool
from strands.tools.mcp import MCPAgentTool, MCPClient

from backend.recommendations.document_policy import check_credentials, public_url, valid_document_text
from backend.recommendations.evidence_adapter import (
    SensitiveLeakError, assert_safe_mcp_query, private_report_check,
)
from backend.recommendations.inference import OperationError

ENDPOINT = "https://knowledge-mcp.global.api.aws"
REMOTE = {"document_search": "aws___search_documentation", "document_read": "aws___read_documentation"}
# Public transport values for an optional filter, independent of what the model investigates.
_PUBLIC_TOPICS = frozenset((
    "reference_documentation", "current_awareness", "troubleshooting", "amplify_docs",
    "amplify_gen2_docs", "cdk_docs", "cdk_constructs", "cloudformation",
    "agent_skills", "strands_docs", "general",
))
_MAX_DOCUMENT_INDEX = 2**31 - 1


class _DocumentError(OperationError):
    """Local classification only, independent of any telemetry supplied by a provider."""

    def __init__(self, code="MCPUnavailable", cause=None):
        super().__init__(code, "No se pudo consultar documentación pública dentro de los límites permitidos.", 502)
        self.document_cause = cause


ERRORS = {
    "MCPArgumentsRejected": "Ajusta los parámetros a los admitidos por la herramienta documental.",
    "MCPPrivacyRejected": "Reformula la consulta con términos públicos y genéricos.",
    "MCPToolError": "No se pudo consultar el documento. Puedes probar otra fuente pública.",
    "MCPInvalidResult": "Resultado documental incompatible. Reformula la búsqueda o usa otra fuente.",
    "MCPDocumentRejected": "Se descartó el contenido de la fuente. Puedes usar otras fuentes públicas.",
    "MCPNoDocumentSources": "Sin documentos verificables. Prueba otros términos o usa las fuentes anteriores.",
    "MCPTransientError": "Servicio documental temporalmente no disponible. Puedes continuar con las fuentes anteriores.",
}
# Only local classifications may enter telemetry. Never retain SDK or remote error text.
CAUSES = {
    "MCPArgumentsRejected": "invalid_arguments", "MCPPrivacyRejected": "private_arguments",
    "MCPToolUnavailable": "incompatible_tool_schema", "MCPUnavailable": "sdk_failure",
    "MCPProtocolError": "invalid_page_metadata", "MCPToolError": "tool_reported_error",
    "MCPDocumentRejected": "rejected_document",
    "SensitiveDataLeakBlocked": "protected_content", "RecommendationCancelled": "cancelled",
    "MCPResponseLimit": "response_too_large", "MCPTimeLimit": "request_deadline",
    "MCPQueryLimit": "query_budget", "RecommendationTimeLimit": "execution_deadline",
    "RecommendationRetentionLimit": "retention_budget",
}
# Allowlisted local labels only. Never log exception text or the matched value.
_PRIVACY_RULES = {
    "credential_pattern": "credential", "credential_assignment": "credential",
    "ambiguous_encoding": "encoding", "email": "contact", "ipv4": "network",
    "ipv6": "network", "private_network": "network", "url_scheme": "locator",
    "local_path": "locator", "arn": "locator", "s3_uri": "locator",
    "account_id": "account", "grouped_account": "account", "internal_reference": "diagnostic",
    "normalized_mention": "diagnostic", "diagnostic_field": "diagnostic",
}
STRING = {"type": "string"}
POSITIVE = {"type": "integer", "minimum": 1, "maximum": _MAX_DOCUMENT_INDEX}


def _spec(name, description, required, **properties):
    return {"toolSpec": {"name": name, "description": description, "inputSchema": {"json": {
        "type": "object", "required": [required], "properties": properties, "additionalProperties": False}}}}


TOOLS = {"tools": [
    _spec("document_search", "Busca documentación pública AWS. Las referencias opcionales son solo locales.",
          "query", query=STRING, limit={**POSITIVE, "maximum": 50},
          topics={"type": "array", "items": STRING, "minItems": 1, "maxItems": 3, "uniqueItems": True},
          measurement_id=STRING, finding_ref=STRING),
    _spec("document_read", "Lee una fuente src_ de la búsqueda. Usa next_start_index para continuar.",
          "source_id", source_id=STRING, max_length=POSITIVE, start_index={**POSITIVE, "minimum": 0}),
]}
SPECS = {t["toolSpec"]["name"]: t["toolSpec"] for t in TOOLS["tools"]}


class _BoundedStream(httpx2.AsyncByteStream):
    """Bound both JSON and SSE before the MCP transport buffers or decodes them."""

    def __init__(self, stream, knowledge, deadline):
        self.stream, self.knowledge, self.deadline = stream, knowledge, deadline

    async def __aiter__(self):
        size = 0
        async for chunk in self.stream:
            size += len(chunk)
            self.knowledge.guard(size, self.deadline)
            yield chunk

    async def aclose(self):
        await self.stream.aclose()


def _rows(result):
    value = result.get("structuredContent")
    if value is None:
        try:
            value = json.loads(result["content"][0]["text"])
        except (KeyError, IndexError, TypeError, ValueError, RecursionError):
            raise _DocumentError("MCPInvalidResult", "invalid_json_content") from None
    while isinstance(value, dict) and "url" not in value:
        value = value.get("result", value.get("results", value.get("content")))
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        raise _DocumentError("MCPInvalidResult", "invalid_result_shape")
    return value


def _page(rows, url, start):
    if len(rows) != 1 or not isinstance(rows[0], dict) or rows[0].get("url") != url:
        raise _DocumentError("MCPProtocolError", "page_identity_mismatch")
    page = rows[0]
    if page.get("status") == "ERROR":
        raise _DocumentError("MCPToolError")
    text, redirect = page.get("content"), page.get("redirected_url")
    end, total, more = page.get("end_index"), page.get("total_length"), page.get("truncated")
    if (page.get("status") != "SUCCESS" or not isinstance(text, str)
            or type(page.get("start_index")) is not int or page["start_index"] != start
            or type(end) is not int or type(total) is not int or not 0 <= total <= _MAX_DOCUMENT_INDEX
            or not (start <= end <= total or (start >= total and end == start and not text))
            or type(more) is not bool or more != (end < total)
            or (more and (end == start or not text)) or (redirect is not None and not public_url(redirect))):
        raise _DocumentError("MCPProtocolError")
    return text, end if more else None, total, redirect


class Knowledge:
    """Only approved arguments leave the process. Only verified excerpts enter the conversation."""

    source_server = None

    def __init__(self, run, factory):
        self.run = run
        self.report = run.case.original_report
        self.check_private = private_report_check(self.report)
        self.timeout = run.limits["mcp_request_timeout_seconds"]
        self.cap = run.limits["max_retained_bytes"]
        self.client = factory() if factory else MCPClient(
            self.transport, tool_filters={"allowed": list(REMOTE.values())}, auto_reconnect=False,
            startup_timeout=min(self.timeout, run.remaining()))
        self.tools = [MCPAgentTool(Tool(name=REMOTE[name], description=spec["description"],
                      inputSchema=spec["inputSchema"]["json"]), self.client, name_override=name)
                      for name, spec in SPECS.items()]
        self.discovered = {}
        self.offsets, self.unreadable, self.ends = set(), set(), {}
        self.errors = self.buffered = 0
        self.transport_failure = None
        self.current = None

    def guard(self, size, deadline):
        try:
            self.run.remaining()
            if size > self.cap:
                raise _DocumentError("MCPResponseLimit")
            if time.monotonic() >= deadline:
                raise _DocumentError("MCPTimeLimit")
        except OperationError as exc:
            self.transport_failure = exc
            raise

    async def on_request(self, request):
        self.guard(0, self.run.deadline)
        if str(request.url) != ENDPOINT or request.method not in ("GET", "POST", "DELETE"):
            self.transport_failure = _DocumentError("MCPProtocolError", "unexpected_endpoint_or_method")
            raise self.transport_failure
        # HTTPX stores server cookies on the client between requests. Knowledge is anonymous.
        for header in ("cookie", "authorization", "proxy-authorization", "baggage", "traceparent", "tracestate"):
            request.headers.pop(header, None)
        request.extensions["deadline"] = min(self.run.deadline, time.monotonic() + self.timeout)
        request.extensions["timeout"] = httpx2.Timeout(min(self.timeout, self.run.remaining())).as_dict()

    async def on_response(self, response):
        if response.is_redirect or response.headers.get("content-encoding", "identity") != "identity":
            self.transport_failure = _DocumentError("MCPProtocolError", "redirect" if response.is_redirect else "content_encoding")
            await response.aclose()
            raise self.transport_failure
        if (response.request.method == "POST" and response.is_error and self.current
                and self.current["status"] == "pending"):
            self.current["http_status"] = response.status_code
        response.stream = _BoundedStream(response.stream, self, response.request.extensions["deadline"])

    @asynccontextmanager
    async def transport(self):
        async with httpx2.AsyncClient(trust_env=False, follow_redirects=False, max_redirects=0,
                headers={"Accept-Encoding": "identity"}, timeout=self.timeout,
                event_hooks={"request": [self.on_request], "response": [self.on_response]}) as http:
            async with streamable_http_client(ENDPOINT, http_client=http, max_sse_event_size=self.cap) as streams:
                yield streams

    def discover(self):
        try:
            self.run.stack.enter_context(self.client)
            self.discovered = {t.tool_name: t.tool_spec["inputSchema"]["json"]["properties"]
                               for t in self.client.list_tools_sync() if t.tool_name in REMOTE.values()}
            if ("search_phrase" not in self.discovered[REMOTE["document_search"]]
                    or "url" not in self.discovered[REMOTE["document_read"]]["requests"]["items"]["properties"]):
                raise KeyError("contract")
        except (KeyError, TypeError):
            raise _DocumentError("MCPToolUnavailable") from None
        except Exception:
            raise self.transport_failure or _DocumentError() from None

    def valid_id(self, tid):
        try:
            if not isinstance(tid, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", tid):
                return False
            assert_safe_mcp_query({"tool_id": tid}, self.report, check_private=self.check_private)
            return True
        except SensitiveLeakError:
            return False

    def arguments(self, name, args):
        spec = SPECS[name]["inputSchema"]["json"]
        if not isinstance(args, dict) or not set(spec["required"]) <= args.keys() <= spec["properties"].keys():
            raise _DocumentError("MCPArgumentsRejected")
        for key, value in args.items():
            field = spec["properties"][key]
            if type(value) is not {"string": str, "integer": int, "array": list}[field["type"]]:
                raise _DocumentError("MCPArgumentsRejected")
            if type(value) is int and not field["minimum"] <= value <= field["maximum"]:
                raise _DocumentError("MCPArgumentsRejected")
        if name == "document_read":
            sid, start, length = args["source_id"], args.get("start_index", 0), args.get("max_length")
            if (sid not in self.run.sources or sid in self.unreadable or (sid, start, length) in self.offsets
                    or start >= self.ends.get(sid, _MAX_DOCUMENT_INDEX + 1) or (length or 0) > self.cap):
                raise _DocumentError("MCPArgumentsRejected")
            url = self.run.sources[sid]["url"]
            return {"requests": [{"url": url, "start_index": start, **({"max_length": length} if length else {})}]}
        query, topics = args["query"].strip(), args.get("topics", [])
        if (not query or len(query) > 1000 or not query.isprintable()
                or ("measurement_id" in args and args["measurement_id"] not in self.run.case.measurement_definitions)
                or ("finding_ref" in args and args["finding_ref"] not in self.run.case.reference_map.finding_by_ref)):
            raise _DocumentError("MCPArgumentsRejected")
        params = {"search_phrase": query, **{k: args[k] for k in ("topics", "limit") if k in args}}
        if unquote(unquote(query)) != unquote(query):
            raise SensitiveLeakError("Codificación ambigua.", rule="ambiguous_encoding")
        if re.search(r"(?i)\b(?:case_ref|scope_refs|finding_refs?|evidence_refs?|resource_refs?|diagnostic_origin|measurement_results)\b", unquote(query)):
            raise SensitiveLeakError("Campo del diagnóstico.", rule="diagnostic_field")
        assert_safe_mcp_query(params, self.report, check_private=self.check_private)
        args["query"] = query
        if "topics" in args and (not 1 <= len(topics) <= 3 or any(type(t) is not str or t not in _PUBLIC_TOPICS for t in topics)
                                 or len(set(topics)) != len(topics)):
            raise _DocumentError("MCPArgumentsRejected")
        return params

    def before(self, event):
        run = self.run
        call = event.tool_use
        name, tid, args = call["name"], call["toolUseId"], call["input"]
        if tid not in run.pending or name not in REMOTE or event.selected_tool not in self.tools:
            raise _DocumentError("UnexpectedToolRetry")
        run.pending.remove(tid)
        self.call, self.rejected = call, None
        self.reused = None
        self.privacy_scope = "arguments"
        self.started = time.monotonic()
        self.current = dict(tool=name, round=len(run.attempts), status="pending", phase="arguments", counted=False)
        run.inference["document_calls"].append(self.current)
        run.remaining()
        try:
            params = self.arguments(name, args)
        except (SensitiveLeakError, OperationError) as exc:
            self.rejected = "MCPPrivacyRejected" if isinstance(exc, SensitiveLeakError) else exc.code
            if isinstance(exc, SensitiveLeakError):
                self.trace_privacy(exc)
            args.clear()
            event.cancel_tool = self.rejected
            return
        self.current["phase"] = "budget"
        self.approved_params = params
        self.reused = self.reuse(params)
        if self.reused is not None:
            self.current.update(phase="memo", reused=True)
            event.cancel_tool = "EvidenceDocumentReuse"
            return
        self.check_query_budget()
        if not self.discovered:
            self.current["phase"] = "discovery"
            self.discover()
            # A successful negotiation may have used a protocol fallback.
            self.current.pop("http_status", None)
        self.current["phase"] = "contract"
        props = self.discovered[REMOTE[name]]
        if name == "document_read":
            props, fields = props["requests"]["items"]["properties"], params["requests"][0]
        else:
            fields = params
        if not fields.keys() <= props.keys() or any(
                type(v) is int and not props[k].get("minimum", 0) <= v <= props[k].get("maximum", _MAX_DOCUMENT_INDEX)
                for k, v in fields.items()) or any(
                t not in props["topics"]["items"].get("enum", _PUBLIC_TOPICS) for t in fields.get("topics", [])):
            args.clear()
            self.rejected = event.cancel_tool = "MCPArgumentsRejected"
            return
        event.selected_tool.timeout = timedelta(seconds=min(self.timeout, run.remaining()))
        event.tool_use = {**call, "input": params}
        run.queries += 1
        self.current.update(phase="transport", counted=True)

    def check_query_budget(self):
        self.run.limit("max_queries", self.run.queries + 1, "MCPQueryLimit")

    def reuse(self, params):
        return None

    def remember(self, params, payload):
        pass

    def search(self, rows, args, ms):
        run = self.run
        found, discarded = {}, Counter()
        for row in rows:
            if not isinstance(row, dict):
                discarded["invalid_document_fields"] += 1
                continue
            if "url" not in row:
                # Remote skills are outside the tool contract exposed to the model.
                cause = "remote_skill" if isinstance(row.get("skill_name"), str) else "missing_document_url"
                discarded[cause] += 1
                continue
            url = row["url"]
            if not public_url(url):
                discarded["unapproved_url"] += 1
                continue
            title, excerpt = row.get("title", ""), row.get("context", "")
            self.check_url(url)
            self.privacy_scope = "search_results"
            # Check full fields before discarding a row or shortening the title for display.
            for value in (title, excerpt):
                if isinstance(value, str):
                    self.check_private(value)
            if not valid_document_text(title) or not valid_document_text(excerpt):
                discarded["invalid_document_fields"] += 1
                continue
            try:
                check_credentials(url)
                check_credentials(title, public_excerpt=True)
                check_credentials(excerpt, public_excerpt=True)
            except SensitiveLeakError as exc:
                discarded[exc.rule] += 1
                continue
            if len(found) < args.get("limit", 50):
                sid = "src_" + sha256(url.encode()).hexdigest()[:16]
                result = {"id": sid, "url": url, "title": title[:240] or "AWS documentation", "context": excerpt}
                found.setdefault((sid, excerpt) if run.passages is not None else sid, result)
        if discarded:
            self.current["discarded_documents"] = dict(discarded)
            if "remote_skill" in discarded:
                self.current["ignored_skills"] = discarded["remote_skill"]
        if not found:
            for cause in ("missing_document_url", "invalid_document_fields"):
                if cause in discarded:
                    raise _DocumentError("MCPInvalidResult", cause)
            raise _DocumentError("MCPNoDocumentSources", "no_eligible_documents")
        metadata = {k: args.get(k) for k in ("measurement_id", "finding_ref")}
        params = {k: args[k] for k in ("limit", "topics") if k in args}
        results = list(found.values())
        returned = dict(returned_source_ids=list(dict.fromkeys(row["id"] for row in results)))
        if run.passages is not None:
            for row in results:
                if row["context"]:
                    row["passage_id"] = self.passage(row["id"], "search", row["context"])
            returned["returned_passage_ids"] = [row["passage_id"] for row in results if "passage_id" in row]
        run.research["searches"].append(dict(query=args["query"], **metadata, params=params,
            duration_ms=ms, results_count=len(found), **returned, status="completed"))
        run.emit("mcp_search", "Búsqueda de documentación pública", query=args["query"], **metadata,
                 search_params=params or None, results_count=len(found), duration_ms=ms)
        for row in results:
            sid = row["id"]
            if sid not in run.sources:
                run.research["retrieved_source_ids"].append(sid)
            run.sources[sid] = dict(id=sid, url=row["url"], title=row["title"],
                                    excerpt=row["context"][:500], consulted_at=run.utc())
            if self.source_server:
                run.sources[sid]["server"] = self.source_server
            run.emit("mcp_source", "Fuente pública encontrada", source_id=sid, title=row["title"],
                     url=row["url"], **metadata)
        return {"results": results}

    def passage(self, sid, origin, text, *, start=None, end=None, after=None, total=None):
        # The content hash distinguishes overlapping reads and distinct result snippets.
        key = json.dumps([sid, origin, start, end, after, total, text], ensure_ascii=False, separators=(",", ":"))
        pid = "psg_" + sha256(key.encode()).hexdigest()[:24]
        if pid not in self.run.passages:
            record = dict(id=pid, source_id=sid, text=text, origin=origin, start_index=start, end_index=end,
                          next_start_index=after, truncated=None if start is None else after is not None, total_length=total)
            if self.source_server:
                record["server"] = self.source_server
            self.run.passages[pid] = record
            self.run.research["passages"].append(record)
        return pid

    def trace_privacy(self, exc):
        rule = exc.rule if exc.rule in _PRIVACY_RULES else "protected_pattern"
        self.current.update(privacy_category=_PRIVACY_RULES.get(rule, "protected_content"),
                            privacy_rule=rule, privacy_scope=self.privacy_scope)

    def check_url(self, url):
        self.privacy_scope = "document_url"
        self.check_private(urlsplit(url).path)

    def read(self, rows, args, ms):
        sid, start, length = args["source_id"], args.get("start_index", 0), args.get("max_length")
        source = self.run.sources[sid]
        raw, nxt, total, redirect = _page(rows, source["url"], start)
        if total != self.ends.get(sid, total):
            raise _DocumentError("MCPToolError", "page_length_changed")
        if redirect:
            self.check_url(redirect)
        self.privacy_scope = "page"
        self.check_private(raw)
        if not valid_document_text(raw):
            raise _DocumentError("MCPInvalidResult", "invalid_document_fields")
        try:
            if redirect:
                check_credentials(redirect)
            check_credentials(raw, public_excerpt=True)
        except SensitiveLeakError as exc:
            self.unreadable.add(sid)
            self.current["discarded_documents"] = {exc.rule: 1}
            raise _DocumentError("MCPDocumentRejected", exc.rule) from None
        self.offsets.add((sid, start, length))
        self.ends[sid] = total
        params = dict(start_index=start, returned_length=len(raw), original_length=len(raw),
                      next_start_index=nxt, total_length=total)
        info = dict(source_id=sid, url=source["url"], title=source["title"], duration_ms=ms)
        if redirect:
            params["redirected_url"] = redirect
        if self.run.passages is not None and raw:
            params["passage_id"] = self.passage(sid, "read", raw, start=start, end=rows[0]["end_index"], after=nxt, total=total)
        self.run.research["reads"].append(dict(**info, **params, requested_max_length=length, status="completed"))
        if sid not in self.run.research["read_source_ids"]:
            self.run.research["read_source_ids"].append(sid)
        self.run.emit("mcp_read", "Lectura de documentación pública", **info, read_params=dict(**params, max_length=length))
        return dict(id=sid, url=source["url"], title=source["title"], document=raw, **params)

    def record_failure(self, exc, recoverable=False):
        # Strands may invoke the after hook again when the first callback raises.
        entry = self.current
        if not entry or entry["status"] != "pending":
            return
        code = exc.code if exc.code in CAUSES or exc.code in ERRORS else "MCPUnavailable"
        cause = exc.document_cause if isinstance(exc, _DocumentError) else None
        if entry.get("http_status") and not cause:
            cause = f"http_{entry['http_status']}"
        rejected = code in ("MCPPrivacyRejected", "MCPArgumentsRejected")
        entry.update(status="rejected" if rejected else "failed", code=code,
                     cause=cause or CAUSES.get(code, "document_error"), recoverable=recoverable,
                     duration_ms=round((time.monotonic() - self.started) * 1000))
        kind = {"MCPPrivacyRejected": "mcp_query_blocked", "MCPArgumentsRejected": "mcp_tool_rejected"}
        label = f"{entry['tool']} · {entry['phase']} · {code} · {entry['cause']}"
        if "privacy_rule" in entry:
            label += f" · {entry['privacy_scope']} · {entry['privacy_category']} · {entry['privacy_rule']}"
        self.run.emit(kind.get(code, "mcp_document_error"), label,
                      duration_ms=entry["duration_ms"])

    def after(self, event):
        if self.reused is not None:
            self.run.remaining()
            event.result = {"toolUseId": self.call["toolUseId"], "status": "success",
                            "content": [{"json": self.reused}]}
            self.reused = None
            self.buffered += self.run.size({"toolResult": event.result}) + 2
            self.run.retain(event.agent.messages, self.buffered)
            self.current.update(status="completed", duration_ms=0)
            return
        if self.transport_failure:
            raise self.transport_failure
        if event.exception:
            raise event.exception if isinstance(event.exception, (OperationError, SensitiveLeakError)) else _DocumentError()
        run = self.run
        run.remaining()
        name, tid = self.call["name"], self.call["toolUseId"]
        try:
            if self.rejected:
                raise _DocumentError(self.rejected)
            if event.result.get("cancelled"):
                raise _DocumentError("MCPUnavailable", "sdk_cancelled")
            http_status = self.current.get("http_status")
            if http_status:
                if http_status in (408, 429) or 500 <= http_status < 600:
                    raise _DocumentError("MCPTransientError")
                raise _DocumentError("MCPUnavailable")
            if event.result["status"] != "success":
                if event.result.get("isError"):
                    self.current["phase"] = "tool"
                    raise _DocumentError("MCPToolError")
                raise _DocumentError("MCPToolError", "sdk_call_failed")
            self.current["phase"] = "decode"
            rows = _rows(event.result)
            self.current["phase"] = "validation"
            self.privacy_scope = "document_url"
            normalize = self.read if name == "document_read" else self.search
            payload = normalize(rows, self.call["input"], round(event.duration * 1000))
            self.remember(self.approved_params, payload)
            self.current["phase"] = "retention"
            run.document_bytes += run.size(payload)
            status = "success"
        except SensitiveLeakError as exc:
            self.trace_privacy(exc)
            raise
        except OperationError as exc:
            if exc.code not in ERRORS:
                raise
            self.call["input"].clear()
            run.research["rejections"].append(dict(round=len(run.attempts), tool=name, code=exc.code))
            self.errors += 1
            self.record_failure(exc, recoverable=self.errors < 3)
            if self.errors >= 3:
                raise _DocumentError("MCPRecoveryLimit")
            payload, status = {"code": exc.code, "message": ERRORS[exc.code]}, "error"
        event.result = {"toolUseId": tid, "status": status, "content": [{"json": payload}]}
        self.buffered += run.size({"toolResult": event.result}) + 2
        run.retain(event.agent.messages, self.buffered)
        if status == "success":
            self.current.update(status="completed", duration_ms=round(event.duration * 1000))
            del self.current["phase"]
            self.errors = 0

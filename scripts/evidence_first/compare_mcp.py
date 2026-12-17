"""Compare both MCP servers on ten public questions without invoking Bedrock."""

import argparse
from datetime import timedelta
import json
import logging
import re
from time import monotonic
from urllib.parse import urlsplit

from backend.recommendations.document_policy import public_url
from backend.recommendations.evidence_documentation import documentation_stdio_factory, resolve_documentation_stdio
from backend.recommendations.evidence_preflight import knowledge_client as _knowledge_client
from backend.recommendations.knowledge import REMOTE


QUESTIONS = (
    ("managed-kb", "Amazon Bedrock managed knowledge base parser and vector store customization restrictions",
     "/bedrock/", ("managed", "parser")),
    ("s3-vectors", "Amazon S3 Vectors GetIndex dimension and data type metadata",
     "/amazons3/", ("dimension", "datatype")),
    ("ingestion-jobs", "Amazon Bedrock ListIngestionJobs complete and failed status pagination",
     "/bedrock/", ("list ingestion", "nexttoken")),
    ("document-status", "Amazon Bedrock ListKnowledgeBaseDocuments indexed and failed status",
     "/bedrock/", ("indexed", "failed")),
    ("log-delivery", "CloudWatch Logs DescribeDeliverySources and delivery destinations service support",
     "/amazoncloudwatchlogs/", ("delivery", "destination")),
    ("trail-selectors", "AWS CloudTrail advanced event selectors S3 data events resource type and ARN",
     "/awscloudtrail/", ("data events", "resources.arn")),
    ("macie-state", "Amazon Macie GetMacieSession account status and access denied response",
     "/macie/", ("status", "accessdenied")),
    ("guardduty-plans", "GuardDuty Malware Protection for S3 plan prefix and new objects",
     "/guardduty/", ("prefix", "object")),
    ("s3-encryption", "Amazon S3 default bucket encryption SSE-S3 versus SSE-KMS key permissions",
     "/amazons3/", ("sse-s3", "sse-kms")),
    ("replication-delete", "Amazon S3 replication delete marker replication conditions and exceptions",
     "/amazons3/", ("delete marker", "replication")),
)
API_SECTIONS = {
    "s3-vectors": "Response Elements",
    "ingestion-jobs": "Response Elements",
    "document-status": "Response Elements",
    "log-delivery": "Response Elements",
    "macie-state": "Errors",
}


def _json_size(value):
    return len(json.dumps(value, ensure_ascii=False).encode())


def _urls(value):
    if isinstance(value, dict):
        return [url for item in value.values() for url in _urls(item)]
    if isinstance(value, list):
        return [url for item in value for url in _urls(item)]
    if not isinstance(value, str):
        return []
    if public_url(value):
        return [value]
    for start, end in (("{", "}"), ("[", "]")):
        if value.strip().startswith(start) and value.strip().endswith(end):
            try:
                return _urls(json.loads(value))
            except (ValueError, RecursionError):
                return []
    return []


class ToolError(RuntimeError):
    """MCP tool error. ``text`` is the server message, used only to learn which sections exist."""

    def __init__(self, text=""):
        super().__init__("MCPToolError")
        self.text = text


# Section titles that API reference pages use for the same idea (a page lists only the titles it really has).
SECTION_ALIASES = {
    "response elements": ("Response Elements", "Contents", "Response Syntax"),
    "errors": ("Errors", "Properties", "Schemas", "HTTP methods"),
}


def _check_tool(client, tool_name, params, index):
    raw = client.call_tool_sync(str(index), tool_name, params, read_timeout_seconds=timedelta(seconds=25))
    if raw.get("isError") or raw.get("status") == "error":
        text = " ".join(block.get("text", "") for block in raw.get("content", [])
                        if isinstance(block, dict) and isinstance(block.get("text"), str))
        raise ToolError(text)
    return raw


def _result_json(raw):
    structured = raw.get("structuredContent")
    if structured is not None:
        return structured
    for block in raw.get("content", []):
        text = block.get("text") if isinstance(block, dict) else None
        if isinstance(text, str):
            try:
                return json.loads(text)
            except (ValueError, RecursionError):
                continue
    return None


def _page_sections(search, url):
    """Sections that the search result itself advertises for ``url``."""
    found = []

    def walk(value):
        if isinstance(value, dict):
            if value.get("url") == url:
                for key in ("recommended_sections", "sections"):
                    if isinstance(value.get(key), list):
                        found.extend(title for title in value[key] if isinstance(title, str))
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(_result_json(search))
    return list(dict.fromkeys(found))


def _error_sections(text):
    match = re.search(r"Available sections:\s*(.+?)\.\s*Please retry", text or "", re.S)
    return list(dict.fromkeys(re.findall(r'"([^"]{1,200})"', match.group(1)))) if match else []


def choose_section(requested, available):
    """Exact title first, then a documented alias, never a title the page does not list."""
    lowered = {title.casefold(): title for title in available}
    for candidate in SECTION_ALIASES.get(requested.casefold(), (requested,)):
        if candidate.casefold() in lowered:
            return lowered[candidate.casefold()]
    return None


def compare_server(client, server):
    search_name = REMOTE["document_search"] if server == "knowledge" else "search_documentation"
    read_name = REMOTE["document_read"] if server == "knowledge" else "read_documentation"
    rows = []
    with client:
        schemas = {tool.tool_name: tool.tool_spec["inputSchema"]["json"].get("properties", {})
                   for tool in client.list_tools_sync()}
        for index, (identifier, question, service, signals) in enumerate(QUESTIONS):
            began = monotonic()
            row = {"id": identifier, "question": question, "queries_attempted": 0,
                   "response_bytes": 0, "service_match": False, "text_signals": []}
            try:
                row["queries_attempted"] += 1
                search = _check_tool(client, search_name, {"search_phrase": question, "limit": 5}, 2 * index)
                row["response_bytes"] += _json_size(search)
                urls = list(dict.fromkeys(_urls(search)))
                matches = [url for url in urls if service in urlsplit(url).path.lower()]
                selected = (matches or urls or [None])[0]
                row.update(search_urls=urls, selected_url=selected, service_match=bool(matches))
                if selected:
                    selected_tool = read_name
                    args = {"url": selected, "max_length": 6500, "start_index": 0}
                    if server == "knowledge":
                        args = {"requests": [args]}
                    else:
                        args = {key: value for key, value in args.items() if key in schemas.get(read_name, {})}
                        section = API_SECTIONS.get(identifier)
                        props = schemas.get("read_sections", {})
                        section_key = next((name for name in ("section_titles", "section") if name in props), None)
                        if matches and section and section_key:
                            row["requested_section"] = section
                            advertised = _page_sections(search, selected)
                            # Unknown sections: try the requested title once; the error path below recovers.
                            chosen = choose_section(section, advertised) if advertised else section
                            if chosen:
                                selected_tool, args = "read_sections", {"url": selected, section_key: [chosen]}
                                row["section_recovery"] = {"selected": chosen, "source": "search_sections"}
                            else:
                                # The page does not advertise the section: do not ask for a title that is absent.
                                row["section_recovery"] = {"selected": None, "source": "search_sections",
                                                           "fallback": read_name}
                    row["queries_attempted"] += 1
                    row["read_tool"] = selected_tool
                    try:
                        page = _check_tool(client, selected_tool, args, 2 * index + 1)
                    except ToolError as failure:
                        if selected_tool != "read_sections":
                            raise
                        # One controlled alternative: the server names the sections it has; otherwise read the page.
                        recovery = row.setdefault("section_recovery", {})
                        available = _error_sections(failure.text)
                        recovery.update(failed_section=args[section_key][0], available=available[:12])
                        chosen = choose_section(row["requested_section"], available)
                        row["queries_attempted"] += 1
                        if chosen and chosen != args[section_key][0]:
                            selected_tool, args = "read_sections", {"url": selected, section_key: [chosen]}
                            recovery.update(selected=chosen, source="server_error")
                            try:
                                page = _check_tool(client, selected_tool, args, 2 * index + 1)
                            except ToolError:
                                chosen = None
                        else:
                            chosen = None
                        if not chosen:
                            selected_tool = read_name
                            args = {key: value for key, value in
                                    {"url": selected, "max_length": 6500, "start_index": 0}.items()
                                    if key in schemas.get(read_name, {})}
                            recovery.update(selected=None, fallback=read_name)
                            row["queries_attempted"] += 1
                            page = _check_tool(client, selected_tool, args, 2 * index + 1)
                        row["read_tool"] = selected_tool
                    row["response_bytes"] += _json_size(page)
                    flattened = json.dumps(page, ensure_ascii=False).casefold()
                    row["text_signals"] = [signal for signal in signals if signal in flattened]
                    row["read_available"] = True
                row["status"] = "completed" if selected else "no_sources"
            except Exception as exc:
                row.update(status="unavailable", error_type=type(exc).__name__)
            row["latency_ms"] = round((monotonic() - began) * 1000)
            rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mcp", choices=("knowledge", "documentation", "both"), default="both")
    parser.add_argument("--execute-public", action="store_true", help="Send the fixed public questions to MCP.")
    args = parser.parse_args()
    providers = ["knowledge", "documentation"] if args.mcp == "both" else [args.mcp]
    result = {"live_mcp_requested": args.execute_public, "executed_public_mcp": False,
              "bedrock_calls": 0, "providers": {}}
    if not args.execute_public:
        result.update(questions=[{"id": row[0], "question": row[1], "expected_service_path": row[2],
                                  "text_signals": row[3]} for row in QUESTIONS],
                      requested_providers=providers)
    else:
        logging.getLogger("strands.tools.mcp").setLevel(logging.CRITICAL)
        for provider in providers:
            try:
                if provider == "knowledge":
                    client = _knowledge_client()
                else:
                    resolution = resolve_documentation_stdio()
                    if resolution["status"] != "configured":
                        raise RuntimeError(resolution["reason"])
                    client = documentation_stdio_factory(resolution["config"])()
                result["providers"][provider] = {"status": "completed", "results": compare_server(client, provider)}
            except Exception as exc:
                result["providers"][provider] = {"status": "unavailable", "error_type": type(exc).__name__,
                                                 **({"reason": str(exc)} if isinstance(exc, RuntimeError) else {})}
        result["executed_public_mcp"] = any(test["status"] == "completed"
                                           for provider in result["providers"].values()
                                           for test in provider.get("results", []))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(any(row["status"] != "completed" or not any(
        test["status"] == "completed" for test in row.get("results", [])) for row in result["providers"].values()))


if __name__ == "__main__":
    raise SystemExit(main())

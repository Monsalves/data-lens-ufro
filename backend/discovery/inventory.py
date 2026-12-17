"""Read-only AWS inventory for classic Bedrock and AgentCore resources.

This module deliberately does not import the application entry point or expose
raw AWS responses.  It can be exercised with a boto3 Session or a compatible
session double; no AWS call is made until :func:`collect_inventory` is called.
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any
from botocore.exceptions import BotoCoreError, ClientError


_PAGE_SIZE = 100


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _timestamp(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _aws_error(exc: BaseException) -> tuple[str, str, int | None, str | None]:
    """Extract only bounded error metadata; never include exception text."""
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        response = {}
    error = response.get("Error")
    metadata = response.get("ResponseMetadata")
    if not isinstance(error, dict):
        error = {}
    if not isinstance(metadata, dict):
        metadata = {}

    raw_code = error.get("Code")
    code = raw_code if isinstance(raw_code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", raw_code) else None
    status = metadata.get("HTTPStatusCode")
    if not isinstance(status, int):
        status = None
    request_id = metadata.get("RequestId") or metadata.get("RequestID")
    if not isinstance(request_id, str) or len(request_id) > 200:
        request_id = None

    class_name = type(exc).__name__
    if code in {"ExpiredToken", "ExpiredTokenException", "RequestExpired"}:
        category = "expired"
    elif code in {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}:
        category = "access"
    elif code in {"Throttling", "ThrottlingException", "TooManyRequestsException", "RequestLimitExceeded"} or status == 429:
        category = "throttling"
    elif code in {"InvalidRegion", "InvalidEndpointException", "UnsupportedRegionException", "UnknownEndpoint"}:
        category = "region_incompatible"
    elif class_name in {"InvalidRegionError", "UnknownEndpointError"}:
        category = "region_incompatible"
    elif class_name in {"UnknownServiceError", "UnknownOperationError", "UnknownServiceException", "UnknownOperationException"}:
        category = "sdk_incompatible"
    elif class_name == "EndpointConnectionError":
        category = "endpoint_connection"
    elif class_name in {"NoRegionError", "NoCredentialsError", "PartialCredentialsError"}:
        category = "configuration"
    else:
        category = "service_error" if code or status else "sdk_error"
    return category, code or class_name[:100], status, request_id


def _evidence_error(
    evidence: list[dict[str, Any]], service: str, operation: str,
    region: str, params: dict[str, Any], exc: BaseException,
) -> None:
    category, code, http_status, request_id = _aws_error(exc)
    evidence.append({
        "service": service,
        "operation": operation,
        "region": region,
        "parameters": dict(params),
        "timestamp_utc": _utc_now(),
        "ok": False,
        "request_id": request_id,
        "http_status": http_status,
        "code": code,
        "category": category,
    })


def _client(session: Any, service: str, region: str, client_config: Any,
            evidence: list[dict[str, Any]]) -> Any | None:
    try:
        kwargs: dict[str, Any] = {"region_name": region}
        if client_config is not None:
            kwargs["config"] = client_config
        return session.client(service, **kwargs)
    except (BotoCoreError, ClientError) as exc:  # SDK/service availability differs by installed version.
        _evidence_error(evidence, service, "client", region, {}, exc)
        return None


def _list_pages(
    client: Any,
    service: str,
    operation: str,
    region: str,
    response_key: str,
    params: dict[str, Any],
    evidence: list[dict[str, Any]],
    project=None,
) -> tuple[list[Any], str]:
    """Call an AWS list operation page by page, retaining successful pages."""
    items: list[Any] = []
    had_successful_page = False
    method = getattr(client, operation, None)
    if not callable(method):
        evidence.append({
            "service": service,
            "operation": operation,
            "region": region,
            "parameters": dict(params),
            "timestamp_utc": _utc_now(),
            "ok": False,
            "request_id": None,
            "http_status": None,
            "code": "UnknownOperationError",
            "category": "sdk_incompatible",
        })
        return items, "unavailable"

    token: str | None = None
    seen_tokens: set[str] = set()
    iam = service == "iam"
    cursor_key = "Marker" if iam else "nextToken"
    while True:
        safe_params = {**params, ("MaxItems" if iam else "maxResults"): _PAGE_SIZE}
        request = dict(safe_params)
        if token:
            request[cursor_key] = token
        timestamp = _utc_now()
        try:
            response = method(**request)
        except (BotoCoreError, ClientError) as exc:
            category, code, http_status, request_id = _aws_error(exc)
            evidence.append({
                "service": service,
                "operation": operation,
                "region": region,
                "parameters": safe_params,
                "timestamp_utc": timestamp,
                "ok": False,
                "request_id": request_id,
                "http_status": http_status,
                "code": code,
                "category": category,
            })
            return items, "partial" if had_successful_page else "unavailable"

        metadata = response.get("ResponseMetadata", {}) if isinstance(response, dict) else {}
        if not isinstance(metadata, dict):
            metadata = {}
        request_id = metadata.get("RequestId") or metadata.get("RequestID")
        if not isinstance(request_id, str) or len(request_id) > 200:
            request_id = None
        http_status = metadata.get("HTTPStatusCode")
        if not isinstance(http_status, int):
            http_status = None
        evidence.append({
            "service": service,
            "operation": operation,
            "region": region,
            "parameters": safe_params,
            "timestamp_utc": timestamp,
            "ok": True,
            "request_id": request_id,
            "http_status": http_status,
            "code": None,
            "category": None,
        })
        had_successful_page = True

        page_items = response.get(response_key, []) if isinstance(response, dict) else []
        if isinstance(page_items, list):
            item_type = str if iam and response_key == "PolicyNames" else dict
            rows = [item for item in page_items if isinstance(item, item_type)]
            if project:
                items.extend(project(rows))
            else:
                items.extend(_inventory_row(operation, item) for item in rows)
        token = response.get(cursor_key) if iam else response.get("nextToken") or response.get("NextToken")
        truncated = response.get("IsTruncated") if iam else bool(token)
        if not truncated:
            return items, "complete"
        if not isinstance(token, str) or not token or token in seen_tokens:
            evidence.append({
                "service": service,
                "operation": operation,
                "region": region,
                "parameters": safe_params,
                "timestamp_utc": _utc_now(),
                "ok": False,
                "request_id": None,
                "http_status": None,
                "code": "RepeatedNextToken" if isinstance(token, str) and token in seen_tokens else "MissingNextToken",
                "category": "pagination_error",
            })
            return items, "partial" if had_successful_page else "unavailable"
        seen_tokens.add(token)


# Allowlisted summary fields. Projection happens per page before accumulation.
_INVENTORY_FIELDS = {
    "list_agents": "agentId agentName agentStatus updatedAt latestAgentVersion",
    "list_agent_aliases": "agentAliasId agentAliasName agentAliasStatus createdAt updatedAt",
    "list_agent_versions": "agentVersion agentName agentStatus createdAt updatedAt",
    "list_harnesses": "harnessId harnessName arn status harnessVersion createdAt updatedAt",
    "list_harness_versions": "harnessVersion status createdAt updatedAt",
    "list_harness_endpoints": "endpointName status liveVersion targetVersion arn createdAt updatedAt",
    "list_agent_runtimes": "agentRuntimeId agentRuntimeName status agentRuntimeArn agentRuntimeVersion lastUpdatedAt",
    "list_agent_runtime_versions": "agentRuntimeVersion agentRuntimeName status agentRuntimeArn lastUpdatedAt",
    "list_agent_runtime_endpoints": "name id status liveVersion targetVersion agentRuntimeEndpointArn createdAt lastUpdatedAt",
    "list_knowledge_bases": "knowledgeBaseId name status updatedAt",
    "list_gateways": "gatewayId name status protocolType",
}


def _inventory_row(operation, row):
    item = {key: row[key] for key in _INVENTORY_FIELDS[operation].split() if key in row}
    if operation == "list_agent_aliases":
        item["routingConfiguration"] = [
            {"agentVersion": route["agentVersion"]} for route in row.get("routingConfiguration", [])
            if isinstance(route, dict) and isinstance(route.get("agentVersion"), str)
        ]
    return item


def _field(item: dict[str, Any], *names: str) -> Any:
    for name in names:
        value = item.get(name)
        if value is not None:
            return value
    return None


def _status(items: list[dict[str, Any]], outcomes: list[str]) -> str:
    if not outcomes:
        return "complete"
    if all(outcome == "complete" for outcome in outcomes):
        return "complete"
    if any(outcome != "unavailable" for outcome in outcomes) or items:
        return "partial"
    return "unavailable"


def _classic_agents(client: Any, region: str,
                    evidence: list[dict[str, Any]]) -> dict[str, Any]:
    agents_raw, list_status = _list_pages(
        client, "bedrock-agent", "list_agents", region,
        "agentSummaries", {}, evidence,
    )
    if list_status == "unavailable":
        return {"status": "unavailable", "items": []}

    items: list[dict[str, Any]] = []
    outcomes = [list_status]
    for source in agents_raw:
        agent_id = _field(source, "agentId", "id")
        agent: dict[str, Any] = {
            "id": agent_id,
            "name": _field(source, "agentName", "name"),
            "status": _field(source, "agentStatus", "status"),
            "updated_at": _timestamp(source.get("updatedAt")),
            "latest_version": source.get("latestAgentVersion"),
            "aliases": [],
            "versions": [],
        }
        if agent_id:
            aliases, alias_status = _list_pages(
                client, "bedrock-agent", "list_agent_aliases", region,
                "agentAliasSummaries", {"agentId": agent_id}, evidence,
            )
            agent["aliases"] = [{
                "id": _field(alias, "agentAliasId", "id"),
                "name": _field(alias, "agentAliasName", "name"),
                "status": _field(alias, "agentAliasStatus", "status"),
                "versions": [
                    route["agentVersion"]
                    for route in alias.get("routingConfiguration", [])
                    if isinstance(route, dict) and route.get("agentVersion") is not None
                ],
                "created_at": _timestamp(alias.get("createdAt")),
                "updated_at": _timestamp(alias.get("updatedAt")),
            } for alias in aliases]
            agent["aliases_status"] = alias_status
            outcomes.append(alias_status)

            versions, version_status = _list_pages(
                client, "bedrock-agent", "list_agent_versions", region,
                "agentVersionSummaries", {"agentId": agent_id}, evidence,
            )
            agent["versions"] = [{
                "id": _field(version, "agentVersion", "version"),
                "version": _field(version, "agentVersion", "version"),
                "name": version.get("agentName"),
                "status": version.get("agentStatus"),
                "created_at": _timestamp(version.get("createdAt")),
                "updated_at": _timestamp(version.get("updatedAt")),
            } for version in versions]
            agent["versions_status"] = version_status
            outcomes.append(version_status)
        else:
            agent["aliases_status"] = "unavailable"
            agent["versions_status"] = "unavailable"
            outcomes.extend(("unavailable", "unavailable"))
        items.append(agent)
    return {"status": _status(items, outcomes), "items": items}


def _harnesses(client: Any, region: str,
               evidence: list[dict[str, Any]]) -> dict[str, Any]:
    raw, listing_status = _list_pages(
        client, "bedrock-agentcore-control", "list_harnesses", region,
        "harnesses", {}, evidence,
    )
    if listing_status == "unavailable":
        return {"status": "unavailable", "items": []}
    items: list[dict[str, Any]] = []
    outcomes = [listing_status]
    for source in raw:
        harness_id = _field(source, "harnessId", "id")
        item: dict[str, Any] = {
            "id": harness_id,
            "name": _field(source, "harnessName", "name"),
            "status": source.get("status"),
            "arn": source.get("arn"),
            "version": source.get("harnessVersion"),
            "created_at": _timestamp(source.get("createdAt")),
            "updated_at": _timestamp(source.get("updatedAt")),
            "versions": [],
            "endpoints": [],
        }
        if harness_id:
            versions, versions_status = _list_pages(
                client, "bedrock-agentcore-control", "list_harness_versions", region,
                "harnessVersions", {"harnessId": harness_id}, evidence,
            )
            item["versions"] = [{
                "id": _field(version, "harnessVersion", "version", "id"),
                "version": _field(version, "harnessVersion", "version"),
                "status": version.get("status"),
                "created_at": _timestamp(version.get("createdAt")),
                "updated_at": _timestamp(version.get("updatedAt")),
            } for version in versions]
            item["versions_status"] = versions_status
            outcomes.append(versions_status)

            endpoints, endpoints_status = _list_pages(
                client, "bedrock-agentcore-control", "list_harness_endpoints", region,
                "endpoints", {"harnessId": harness_id}, evidence,
            )
            item["endpoints"] = [{
                "id": _field(endpoint, "endpointName", "id", "endpointId", "name"),
                "name": _field(endpoint, "name", "endpointName"),
                "status": endpoint.get("status"),
                "live_version": endpoint.get("liveVersion"),
                "target_version": endpoint.get("targetVersion"),
                "arn": _field(endpoint, "arn", "endpointArn"),
                "created_at": _timestamp(endpoint.get("createdAt")),
                "updated_at": _timestamp(_field(endpoint, "updatedAt", "lastUpdatedAt")),
            } for endpoint in endpoints]
            item["endpoints_status"] = endpoints_status
            outcomes.append(endpoints_status)
        else:
            item["versions_status"] = "unavailable"
            item["endpoints_status"] = "unavailable"
            outcomes.extend(("unavailable", "unavailable"))
        items.append(item)
    return {"status": _status(items, outcomes), "items": items}


def _runtimes(client: Any, region: str,
              evidence: list[dict[str, Any]]) -> dict[str, Any]:
    raw, listing_status = _list_pages(
        client, "bedrock-agentcore-control", "list_agent_runtimes", region,
        "agentRuntimes", {}, evidence,
    )
    if listing_status == "unavailable":
        return {"status": "unavailable", "items": []}
    items: list[dict[str, Any]] = []
    outcomes = [listing_status]
    for source in raw:
        runtime_id = _field(source, "agentRuntimeId", "id")
        item: dict[str, Any] = {
            "id": runtime_id,
            "name": _field(source, "agentRuntimeName", "name"),
            "status": source.get("status"),
            "arn": source.get("agentRuntimeArn", source.get("arn")),
            "version": source.get("agentRuntimeVersion"),
            "updated_at": _timestamp(_field(source, "lastUpdatedAt", "updatedAt")),
            "versions": [],
            "endpoints": [],
        }
        if runtime_id:
            versions, versions_status = _list_pages(
                client, "bedrock-agentcore-control", "list_agent_runtime_versions", region,
                "agentRuntimes", {"agentRuntimeId": runtime_id}, evidence,
            )
            item["versions"] = [{
                "id": _field(version, "agentRuntimeVersion", "version"),
                "version": _field(version, "agentRuntimeVersion", "version"),
                "name": _field(version, "agentRuntimeName", "name"),
                "status": version.get("status"),
                "arn": version.get("agentRuntimeArn"),
                "updated_at": _timestamp(_field(version, "lastUpdatedAt", "updatedAt")),
            } for version in versions]
            item["versions_status"] = versions_status
            outcomes.append(versions_status)

            endpoints, endpoints_status = _list_pages(
                client, "bedrock-agentcore-control", "list_agent_runtime_endpoints", region,
                "runtimeEndpoints", {"agentRuntimeId": runtime_id}, evidence,
            )
            item["endpoints"] = [{
                "id": _field(endpoint, "id", "agentRuntimeEndpointId", "name"),
                "name": _field(endpoint, "name", "endpointName"),
                "status": endpoint.get("status"),
                "live_version": endpoint.get("liveVersion"),
                "target_version": endpoint.get("targetVersion"),
                "arn": _field(endpoint, "agentRuntimeEndpointArn", "arn"),
                "created_at": _timestamp(endpoint.get("createdAt")),
                "updated_at": _timestamp(_field(endpoint, "lastUpdatedAt", "updatedAt")),
            } for endpoint in endpoints]
            item["endpoints_status"] = endpoints_status
            outcomes.append(endpoints_status)
        else:
            item["versions_status"] = "unavailable"
            item["endpoints_status"] = "unavailable"
            outcomes.extend(("unavailable", "unavailable"))
        items.append(item)
    return {"status": _status(items, outcomes), "items": items}


def _knowledge_bases(client: Any, region: str,
                     evidence: list[dict[str, Any]]) -> dict[str, Any]:
    raw, listing_status = _list_pages(
        client, "bedrock-agent", "list_knowledge_bases", region,
        "knowledgeBaseSummaries", {}, evidence,
    )
    items = [{
        "id": _field(item, "knowledgeBaseId", "id"),
        "name": item.get("name"),
        "status": item.get("status"),
        "updated_at": _timestamp(item.get("updatedAt")),
    } for item in raw]
    return {"status": listing_status, "items": items}


def collect_inventory(session: Any, region: str, client_config: Any) -> dict[str, Any]:
    """Collect a region-scoped inventory without creating resource relations.

    ``session`` is expected to provide ``client(service, region_name=...,
    config=...)`` (normally a boto3 Session).  Knowledge bases are listed
    independently; agents are not joined to knowledge bases.
    """
    evidence: list[dict[str, Any]] = []
    region = region if isinstance(region, str) else ""
    classic_client = _client(session, "bedrock-agent", region, client_config, evidence)
    agentcore_client = _client(session, "bedrock-agentcore-control", region, client_config, evidence)

    agents = (_classic_agents(classic_client, region, evidence) if classic_client is not None
              else {"status": "unavailable", "items": []})
    harnesses = (_harnesses(agentcore_client, region, evidence) if agentcore_client is not None
                 else {"status": "unavailable", "items": []})
    runtimes = (_runtimes(agentcore_client, region, evidence) if agentcore_client is not None
                else {"status": "unavailable", "items": []})
    knowledge_bases = (_knowledge_bases(classic_client, region, evidence) if classic_client is not None
                       else {"status": "unavailable", "items": []})

    gateways = {"status": "unavailable", "items": []}
    if agentcore_client is not None:
        rows, gateway_status = _list_pages(agentcore_client, "bedrock-agentcore-control", "list_gateways",
                                            region, "items", {}, evidence)
        gateways = {"status": gateway_status, "items": [
            {"id": row.get("gatewayId"), "name": row.get("name"), "status": row.get("status"),
             "protocol": row.get("protocolType")} for row in rows]}
    sections = (agents, harnesses, runtimes, knowledge_bases, gateways)
    section_statuses = [section["status"] for section in sections]
    if all(status == "complete" for status in section_statuses):
        status = "complete"
    elif all(status == "unavailable" for status in section_statuses):
        status = "unavailable"
    else:
        status = "partial"
    return {
        "status": status,
        "agents_classic": agents,
        "harnesses": harnesses,
        "runtimes": runtimes,
        "gateways": gateways,
        "knowledge_bases": knowledge_bases,
        "evidence": evidence,
    }

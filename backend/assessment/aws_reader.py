"""AWS metadata calls used by the auditor. No invocation or content APIs."""

from datetime import datetime, timezone
import json
from uuid import uuid4

from botocore.exceptions import BotoCoreError, ClientError


from backend.diagnostics.diagnostic_aws import OPERATIONS as _DIAGNOSTIC_OPERATIONS

from .aws_projection import ReadProjection, region as _valid_region, scalar as _safe_scalar


OPERATIONS = {
    service: set(ops)
    for service, ops in _DIAGNOSTIC_OPERATIONS.items()
    if service not in {"sts", "bedrock-agentcore-control"}
}
OPT_IN = {
    "s3vectors": {"list_vectors"},
    "bedrock": {"get_inference_profile"},
    "kms": {"get_key_rotation_status", "get_key_policy", "list_grants"},
    "logs": OPERATIONS["logs"],
    "cloudwatch": OPERATIONS["cloudwatch"],
    "macie2": OPERATIONS["macie2"],
    "backup": OPERATIONS["backup"],
    "config": OPERATIONS["config"],
}

SENSITIVE_PARAMETERS = {
    "nexttoken", "continuationtoken", "marker", "key", "documentidentifiers",
    "findingids", "accesstoken", "sessiontoken", "secretaccesskey", "accesskeyid",
}
def utc_now():
    return datetime.now(timezone.utc).isoformat()


def _safe_param_value(value):
    if isinstance(value, str):
        return value if _safe_scalar(value) is not None else "[omitido]"
    if isinstance(value, list):
        return [_safe_param_value(item) for item in value]
    if isinstance(value, tuple):
        return [_safe_param_value(item) for item in value]
    if isinstance(value, dict):
        return {k: ("[omitido]" if str(k).replace("_", "").lower() in SENSITIVE_PARAMETERS else _safe_param_value(v))
                for k, v in value.items()}
    return value


def safe_parameters(params):
    """Avoid object keys, continuation tokens and per-document identifiers in the log."""
    clean = {}
    for name, value in params.items():
        if name.replace("_", "").lower() in SENSITIVE_PARAMETERS:
            clean[name] = {"count": len(value)} if isinstance(value, (tuple, list)) else "[omitido]"
        else:
            clean[name] = _safe_param_value(value)
    return clean


class AwsReadError(Exception):
    def __init__(self, event):
        super().__init__(f"{event['service']}.{event['operation']}: {event.get('code', 'Error')}")
        self.event = event


class Reader:
    def __init__(self, session, client_config):
        self.session = session
        self.client_config = client_config
        self.bucket_owners = {}
        self.started_at = datetime.now(timezone.utc)
        self.account_id = None
        self.opt_in = False
        self.max_pages = None
        self.clients = {}
        self.evidence = []
        self._cache = {}
        self._trace = []
        self._namespace = uuid4().hex[:12]
        self._by_id = {}
        self._projection = ReadProjection()

    def object_key_startswith(self, key, prefixes):
        if not prefixes:
            return False
        return self._projection.object_key_startswith(key, prefixes)

    def object_key(self, bucket, key):
        return self._projection.object_key(bucket, key)

    def mark(self):
        return len(self._trace)

    def refs(self, mark):
        return list(dict.fromkeys(self._trace[mark:]))

    def replay(self, refs):
        self._trace.extend(refs)

    def errors(self, mark):
        return [self._by_id[ref] for ref in self.refs(mark) if not self._by_id[ref]["ok"]]

    def last_error(self):
        if self._trace:
            event = self._by_id[self._trace[-1]]
            return event if not event["ok"] else None
        return None

    def _event(self, service, operation, region, params, **outcome):
        event = {
            "id": f"{self._namespace}:{len(self.evidence) + 1}",
            "service": service, "operation": operation, "region": region,
            "parameters": safe_parameters(params), "timestamp_utc": utc_now(),
            **outcome,
        }
        self.evidence.append(event)
        self._by_id[event["id"]] = event
        return event

    def _request(self, service, operation, region, params):
        region = region or self.session.region_name
        bucket = params.get("Bucket") if service == "s3" else None
        if bucket in self.bucket_owners and "ExpectedBucketOwner" not in params:
            params = {**params, "ExpectedBucketOwner": self.bucket_owners[bucket]}
        return region, params, (service, operation, region, json.dumps(params, sort_keys=True, default=str))

    def cached(self, service, operation, *, region=None, **params):
        """Return a response already read in this evaluation. Never calls AWS.

        The result is ``(response, event)``. ``event`` is ``None`` when the
        operation was not executed with these parameters.
        """
        _, _, key = self._request(service, operation, region, params)
        if key not in self._cache:
            return None, None
        result, event = self._cache[key]
        self._trace.append(event["id"])
        return result, event

    def call(self, service, operation, *, region=None, required=False, **params):
        if operation not in OPERATIONS.get(service, ()):
            raise ValueError(f"Operación fuera del catálogo de lectura: {service}.{operation}")
        if operation in OPT_IN.get(service, ()) and not self.opt_in:
            raise ValueError(f"Operación requiere ampliaciones: {service}.{operation}")
        if service == "s3vectors" and operation == "list_vectors" and (
                params.get("maxResults") != 1 or params.get("returnData") is not False or
                params.get("returnMetadata") is not False or set(params) - {
                    "maxResults", "returnData", "returnMetadata", "indexArn"}):
            raise ValueError("ListVectors solo permite una comprobación acotada de presencia.")
        region, params, key = self._request(service, operation, region, params)
        if key not in self._cache:
            try:
                client_key = (service, region)
                if client_key not in self.clients:
                    self.clients[client_key] = self.session.client(
                        service, region_name=region, config=self.client_config, verify=True,
                    )
                sdk_params = self._projection.request(service, operation, params)
                raw = getattr(self.clients[client_key], operation)(**sdk_params)
                meta = raw.get("ResponseMetadata", {}) if isinstance(raw, dict) else {}
                result = self._projection.response(service, operation, raw, params)
                sample = {"sample_size": len(result["vectors"])} if service == "s3vectors" and (
                    operation == "list_vectors" and result.get("vectors") is not None) else {}
                event = self._event(service, operation, region, params, ok=True,
                                    http_status=meta.get("HTTPStatusCode"), request_id=meta.get("RequestId"), **sample)
            except (ClientError, BotoCoreError, AttributeError) as exc:
                response = getattr(exc, "response", {})
                meta = response.get("ResponseMetadata", {})
                code = response.get("Error", {}).get("Code", type(exc).__name__)
                details = {}
                if service == "s3" and operation == "head_bucket":
                    bucket_region = _valid_region((meta.get("HTTPHeaders") or {}).get("x-amz-bucket-region"))
                    if bucket_region:
                        details["observed_bucket_region"] = bucket_region
                event = self._event(service, operation, region, params, ok=False, code=code,
                                    http_status=meta.get("HTTPStatusCode"), request_id=meta.get("RequestId"), **details)
                result = None
            self._cache[key] = (result, event)
        result, event = self._cache[key]
        self._trace.append(event["id"])
        if result is None and required:
            raise AwsReadError(event)
        return result

    def pages(self, service, operation, key, *, region=None, input_token="nextToken",
              output_token="nextToken", required=False, allow_partial=False, page_limit=None, **params):
        rows, seen = [], set()
        args = dict(params)
        has_page = False
        page_limit = page_limit or self.max_pages
        page_count = 0
        while True:
            can_return_partial = allow_partial and has_page
            result = self.call(service, operation, region=region, required=required and not can_return_partial, **args)
            if result is None:
                return rows if can_return_partial else None
            has_page = True
            page_count += 1
            rows.extend(result.get(key, []))
            token = result.get(output_token)
            if result.get("IsTruncated") is True and not token:
                event = self._event(service, operation, region or self.session.region_name, params,
                                    ok=False, code="PaginationTokenMissing", request_id=None)
                self._trace.append(event["id"])
                return rows if allow_partial else None
            if not token:
                return rows
            if page_limit is not None and page_count >= page_limit:
                event = self._event(service, operation, region or self.session.region_name, params,
                                    ok=False, code="PaginationLimit", request_id=None)
                self._trace.append(event["id"])
                return rows if allow_partial else None
            if token in seen:
                event = self._event(service, operation, region or self.session.region_name, params,
                                    ok=False, code="PaginationTokenRepeated", request_id=None)
                self._trace.append(event["id"])
                if allow_partial:
                    return rows
                if required:
                    raise AwsReadError(event)
                return None
            seen.add(token)
            args[input_token] = token

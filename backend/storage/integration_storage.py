"""Storage for connection metadata, E4 review events and immutable E6 snapshots."""

from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
import re
import sqlite3
from threading import Lock
from urllib.parse import urlsplit

from bson import BSON, ObjectId
from gridfs import GridFSBucket
from gridfs.errors import FileExists, GridFSError
from pymongo import MongoClient, ReadPreference, UpdateOne
from pymongo.errors import DuplicateKeyError, PyMongoError
from pymongo.write_concern import WriteConcern


_ACCOUNT = re.compile(r"[0-9]{12}")
_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")
_EVIDENCE_ID = re.compile(r"[A-Za-z0-9_:-]{1,256}")
_SECRET = re.compile(
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?i:\b(?:Bearer\s+|(?:secret[_ -]?access[_ -]?key|session[_ -]?token|"
    r"password|client[_ -]?secret|api[_ -]?key)\s*[:=]\s*)\S+)"
)
_CONNECTION_FIELDS = ("id", "account_id", "name", "region", "identity_arn", "verified_at")
_SUMMARY_FIELDS = ("id", "account_id", "name", "region", "started_at", "finished_at", "status")
_REVIEW_FIELDS = ("account_id", "connection_id", "discovery_id", "revision")
_EVENT_FIELDS = ("action", "reason", "actor", "source", "timestamp_utc")
_RECOMMENDATION_FIELDS = ("id", "finding", "action", "reason", "priority", "origin")
_REFERENCE_FIELDS = ("measurement_refs", "unit_refs", "resource_refs", "evidence_refs")
_RECOMMENDATION_PRIORITIES = frozenset({"high", "medium", "low", "undetermined"})
_RECOMMENDATION_TYPES = frozenset({"SUPPORTED_OPPORTUNITY", "CONDITIONAL_IMPROVEMENT", "EVIDENCE_CHECK"})
_EVIDENCE_CONFIDENCES = frozenset({"HIGH", "LIMITED", "UNKNOWN"})
_RECOMMENDATION_STATUSES = frozenset({"completed", "completed_empty", "no_findings"})
_RECOMMENDATION_TEXT_LIST_FIELDS = ("prerequisites", "tradeoffs", "missing_context", "validation_steps")
_EVENT_TARGETS = {
    "confirm": ("link_id",),
    "reject": ("link_id",),
    "manual": ("agent_scope_id", "knowledge_base_id"),
    "no_rag": ("agent_scope_id",),
    "reopen": ("agent_scope_id",),
}
_UNAVAILABLE = "No se pudo acceder al almacenamiento de Data Lens."
_INVALID = "Los datos no cumplen el contrato de almacenamiento."
_CONFLICT = "Ya existe un registro diferente con el mismo identificador."
_ACTIVE_RECOMMENDATIONS = ("queued", "running", "cancelling")
RECOMMENDATION_ARCHIVE_MAX_BYTES = 16 * 1024 * 1024
_FORBIDDEN_EXPERIMENT_KEYS = frozenset({
    "access_key_id",
    "secret_access_key",
    "session_token",
    "credentials",
    "aws_access_key_id",
    "aws_secret_access_key",
    "aws_session_token",
})
_HEAVY_EXPERIMENT_KEYS = frozenset({
    "execution_trace",
    "sanitization_audit",
    "sanitized_e6_report_json",
})


class StorageError(Exception):
    """Storage rejected the operation. The message is safe to return to the API."""


class StorageConflict(StorageError):
    """An existing record with the same key differs from the supplied record."""


class RecommendationArchiveLimit(StorageError):
    """The validated result exceeds the BSON document size supported by MongoDB."""


def _scope(account_id, *identifiers):
    if (not isinstance(account_id, str) or not _ACCOUNT.fullmatch(account_id)
            or any(not isinstance(value, str) or not _ID.fullmatch(value) for value in identifiers)):
        raise StorageError(_INVALID)


def _safe_text(value, *, allow_empty=False):
    if not isinstance(value, str) or not value.isprintable() or _SECRET.search(value):
        raise StorageError(_INVALID)
    if not allow_empty and not value.strip():
        raise StorageError(_INVALID)
    return value


def _safe_text_list(value, *, allow_empty_items=False):
    if not isinstance(value, list):
        raise StorageError(_INVALID)
    return [_safe_text(item, allow_empty=allow_empty_items) for item in value]


def _recommendation_passages(passages):
    # Document text has already crossed the document policy. Preserve literal
    # whitespace so a quote can still be checked against the archived passage.
    from backend.recommendations.document_policy import check_credentials, valid_document_text
    from backend.recommendations.evidence_adapter import SensitiveLeakError

    if not isinstance(passages, list):
        raise StorageError(_INVALID)
    records = []
    for passage in passages:
        if not isinstance(passage, dict) or not valid_document_text(passage.get("text")):
            raise StorageError(_INVALID)
        text = passage["text"]
        try:
            check_credentials(text, public_excerpt=True)
        except SensitiveLeakError:
            raise StorageError(_INVALID) from None
        record = _safe_metadata_value({key: value for key, value in passage.items() if key != "text"},
                                      3, forbidden_keys=_FORBIDDEN_EXPERIMENT_KEYS)
        records.append({**record, "text": text})
    return records


def _safe_metadata_value(value, depth=0, *, forbidden_keys=frozenset(), max_depth=8, literal=False):
    if depth > max_depth:
        raise StorageError(_INVALID)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise StorageError(_INVALID)
        return value
    if isinstance(value, str):
        if literal:
            if _SECRET.search(value):
                raise StorageError(_INVALID)
            return _safe_trace_text(value)
        return _safe_text(value, allow_empty=True)
    if isinstance(value, list):
        return [_safe_metadata_value(item, depth + 1, forbidden_keys=forbidden_keys, max_depth=max_depth, literal=literal)
                for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            safe_key = _safe_text(key, allow_empty=False)
            if safe_key.strip().lower() in forbidden_keys:
                raise StorageError(_INVALID)
            result[safe_key] = _safe_metadata_value(
                item, depth + 1, forbidden_keys=forbidden_keys, max_depth=max_depth, literal=literal)
        return result
    raise StorageError(_INVALID)


def _safe_trace_text(value, *, allow_empty=True):
    if not isinstance(value, str) or any(not (ch.isprintable() or ch in "\n\r\t") for ch in value):
        raise StorageError(_INVALID)
    if not allow_empty and not value.strip():
        raise StorageError(_INVALID)
    return value


def _safe_trace_value(value, depth=0):
    if depth > 32:
        raise StorageError(_INVALID)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise StorageError(_INVALID)
        return value
    if isinstance(value, str):
        return _safe_trace_text(value, allow_empty=True)
    if isinstance(value, list):
        return [_safe_trace_value(item, depth + 1) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            safe_key = _safe_trace_text(key, allow_empty=False)
            result[safe_key] = _safe_trace_value(item, depth + 1)
        return result
    raise StorageError(_INVALID)


def _safe_mapping(value):
    if not isinstance(value, dict):
        raise StorageError(_INVALID)
    return _safe_metadata_value(value)


def _validate_experiment_filters(*, scan_id=None, account_id=None, limit=200):
    if scan_id is not None and (not isinstance(scan_id, str) or not _ID.fullmatch(scan_id)):
        raise StorageError(_INVALID)
    if account_id is not None and (not isinstance(account_id, str) or not _ACCOUNT.fullmatch(account_id)):
        raise StorageError(_INVALID)
    if type(limit) is not int or limit < 1:
        raise StorageError(_INVALID)


def _experiment(raw):
    if not isinstance(raw, dict):
        raise StorageError(_INVALID)
    experiment_id = raw.get("experiment_id")
    if not isinstance(experiment_id, str) or not _ID.fullmatch(experiment_id):
        raise StorageError(_INVALID)
    account_id = raw.get("account_id")
    if account_id is not None and (not isinstance(account_id, str) or not _ACCOUNT.fullmatch(account_id)):
        raise StorageError(_INVALID)
    scan_id = raw.get("scan_id")
    if scan_id is not None and (not isinstance(scan_id, str) or not _ID.fullmatch(scan_id)):
        raise StorageError(_INVALID)
    created_at = raw.get("created_at")
    if created_at is not None:
        _safe_text(created_at)
    if "experimental_capture_enabled" in raw:
        cap = raw["experimental_capture_enabled"]
        if cap is not None and type(cap) is not bool:
            raise StorageError(_INVALID)

    base_raw = {k: v for k, v in raw.items() if k not in ("execution_trace", "sanitization_audit")}
    validated = _safe_metadata_value(base_raw, forbidden_keys=_FORBIDDEN_EXPERIMENT_KEYS)

    for trace_field in ("execution_trace", "sanitization_audit"):
        if trace_field in raw:
            val = raw[trace_field]
            if val is None:
                validated[trace_field] = None
            elif isinstance(val, dict):
                validated[trace_field] = _safe_trace_value(val)
            else:
                raise StorageError(_INVALID)

    return validated


def _ref_list(raw, field, pattern, *, allow_empty=False):
    refs = raw.get(field)
    if not isinstance(refs, list) or (not allow_empty and not refs) or any(
            not isinstance(ref, str) or not pattern.fullmatch(ref) for ref in refs):
        raise StorageError(_INVALID)
    return list(dict.fromkeys(refs))


def _fields(source, keys):
    if not isinstance(source, dict):
        raise StorageError(_INVALID)
    selected = {key: source.get(key) for key in keys}
    if any(not isinstance(value, str) or not value.isprintable() or _SECRET.search(value)
           for value in selected.values()):
        raise StorageError(_INVALID)
    return selected


def _connection(metadata):
    record = _fields(metadata, _CONNECTION_FIELDS)
    _scope(record["account_id"], record["id"])
    record["state"] = "unverified"
    return record


def _scan(summary, content):
    record = _fields(summary, _SUMMARY_FIELDS)
    if "provenance" in summary:
        provenance = _safe_metadata_value(summary["provenance"])
        allowed_sources = {"aws_live", "historical_import", "sanitized_import", "synthetic_scenario", "legacy_unknown"}
        if (not isinstance(provenance, dict)
                or set(provenance) != {"source", "verified", "reported_account_ref", "reported_regions"}
                or provenance.get("source") not in allowed_sources
                or type(provenance.get("verified")) is not bool
                or (provenance.get("reported_account_ref") is not None
                    and not isinstance(provenance.get("reported_account_ref"), str))
                or not isinstance(provenance.get("reported_regions"), list)
                or any(not isinstance(region, str) for region in provenance["reported_regions"])):
            raise StorageError(_INVALID)
        record["provenance"] = provenance
    _scope(record["account_id"], record["id"])
    if record["status"] not in ("completed", "partial", "failed") or not isinstance(content, bytes) or not content:
        raise StorageError(_INVALID)
    return record, sha256(content).hexdigest()


def _review(account_id, connection_id, discovery_id, revision, events):
    _scope(account_id, connection_id, discovery_id)
    if type(revision) is not int or not 1 <= revision < 2**63 or not isinstance(events, list):
        raise StorageError(_INVALID)
    projected = []
    for raw in events:
        event = _fields(raw, _EVENT_FIELDS)
        targets = _EVENT_TARGETS.get(event["action"])
        if targets is None or event["source"] != "operator":
            raise StorageError(_INVALID)
        if event["action"] == "manual" and raw.get("link_id") is not None:
            targets += ("link_id",)
        event.update(_fields(raw, targets))
        _scope(account_id, *(event[field] for field in targets))
        projected.append(event)
    return {**dict(zip(_REVIEW_FIELDS, (account_id, connection_id, discovery_id, revision))), "events": projected}


def _scan_key(account_id, scan_id):
    _scope(account_id, scan_id)
    return {"metadata.summary.account_id": account_id, "metadata.summary.id": scan_id}


def _practice(raw):
    practice = _fields(raw, ("id", "title", "url"))
    try:
        url = urlsplit(practice["url"])
        allowed = url.scheme == "https" and url.netloc in {"docs.aws.amazon.com", "aws.amazon.com"}
    except ValueError:
        allowed = False
    if not allowed:
        raise StorageError(_INVALID)
    return practice


def _recommendation_item(raw):
    item = _fields(raw, _RECOMMENDATION_FIELDS)
    if item["origin"] != "ai" or item["priority"] not in _RECOMMENDATION_PRIORITIES:
        raise StorageError(_INVALID)

    rec_type = raw.get("type")
    has_new_contract = rec_type is not None
    if "type" in raw:
        if rec_type is not None and rec_type not in _RECOMMENDATION_TYPES:
            raise StorageError(_INVALID)
        item["type"] = rec_type

    for field in _REFERENCE_FIELDS:
        identifier = _EVIDENCE_ID if field == "evidence_refs" else _ID
        allow_empty = has_new_contract and field in {"resource_refs", "evidence_refs"}
        item[field] = _ref_list(raw, field, identifier, allow_empty=allow_empty)

    practices = raw.get("practices")
    if not isinstance(practices, list) or (not has_new_contract and not practices):
        raise StorageError(_INVALID)
    item["practices"] = [_practice(practice) for practice in practices]

    for text_field in ("title", "rationale", "pillar"):
        if text_field in raw:
            val = raw[text_field]
            item[text_field] = None if val is None else _safe_text(val)

    if "evidence_confidence" in raw:
        conf = raw["evidence_confidence"]
        if conf is not None and conf not in _EVIDENCE_CONFIDENCES:
            raise StorageError(_INVALID)
        item["evidence_confidence"] = conf

    if "pillars" in raw:
        item["pillars"] = _safe_text_list(raw["pillars"])

    if "alternatives" in raw:
        alts = raw["alternatives"]
        if not isinstance(alts, list):
            raise StorageError(_INVALID)
        item["alternatives"] = [_fields(alt, ("action", "condition", "tradeoff")) for alt in alts]

    for list_field in _RECOMMENDATION_TEXT_LIST_FIELDS:
        if list_field in raw:
            item[list_field] = _safe_text_list(raw[list_field])

    for ref_field in ("finding_refs", "knowledge_ids"):
        if ref_field in raw:
            item[ref_field] = _ref_list(raw, ref_field, _ID, allow_empty=True)

    return item


def _recommendations(raw):
    record = _fields(raw, ("status", "generated_at"))
    status = record["status"]
    items = raw.get("items")
    if (status not in _RECOMMENDATION_STATUSES or not isinstance(items, list)
            or bool(items) != (status == "completed")):
        raise StorageError(_INVALID)
    model_id = raw.get("model_id")
    if model_id is not None:
        model_id = _fields(raw, ("model_id",))["model_id"]
    if status == "completed" and not model_id:
        raise StorageError(_INVALID)
    usage = raw.get("usage")
    usage_fields = ("input_tokens", "output_tokens")
    if usage is not None:
        if not isinstance(usage, dict) or any(type(usage.get(field)) is not int or usage[field] < 0
                                              for field in usage_fields):
            raise StorageError(_INVALID)
        usage = {field: usage[field] for field in usage_fields}
    record.update(model_id=model_id, usage=usage, items=[_recommendation_item(item) for item in items])

    if "limitations" in raw:
        record["limitations"] = _safe_text_list(raw["limitations"])
    if "no_recommendations_reason" in raw:
        record["no_recommendations_reason"] = _safe_text(raw["no_recommendations_reason"], allow_empty=True)
    for int_field in ("latency_ms", "retries", "estimated_input_tokens"):
        if int_field in raw:
            val = raw[int_field]
            if val is not None and (type(val) is not int or val < 0):
                raise StorageError(_INVALID)
            record[int_field] = val
    for text_opt in ("stop_reason", "usage_status"):
        if text_opt in raw:
            val = raw[text_opt]
            record[text_opt] = None if val is None else _safe_text(val)
    for map_field in ("versions", "inference_config", "retrieval_summary", "usage_detail", "cost_estimate"):
        if map_field in raw:
            val = raw[map_field]
            record[map_field] = None if val is None else _safe_mapping(val)
    if "attempts" in raw:
        attempts = raw["attempts"]
        if not isinstance(attempts, list):
            raise StorageError(_INVALID)
        record["attempts"] = [_safe_mapping(item) for item in attempts]
    if "uses_unapproved_artifacts" in raw:
        val = raw["uses_unapproved_artifacts"]
        if type(val) is not bool:
            raise StorageError(_INVALID)
        record["uses_unapproved_artifacts"] = val

    return record


def _recommendation_run(raw):
    if not isinstance(raw, dict):
        raise StorageError(_INVALID)
    _scope(raw.get("account_id"), raw.get("scan_id"), raw.get("run_id"))
    if raw.get("status") not in {"completed", "completed_empty", "partial", "failed", "cancelled", "limit_reached"}:
        raise StorageError(_INVALID)
    if not isinstance(raw.get("items"), list) or bool(raw["items"]) != (raw["status"] in {"completed", "partial"}):
        raise StorageError(_INVALID)
    if not isinstance(raw.get("generated_at"), str):
        raise StorageError(_INVALID)
    # New executions stay separate from E6 and the original single-result collection.
    def normalize(value):
        if isinstance(value, str):
            # Preserve readable prose while keeping the existing secret/text choke point.
            return " ".join(value.split())
        if isinstance(value, list):
            return [normalize(item) for item in value]
        if isinstance(value, dict):
            return {key: (item if key == "value_json" and isinstance(item, str) else normalize(item))
                    for key, item in value.items()}
        return value
    research = raw.get("research_trace")
    if isinstance(research, dict):
        raw = {**raw, "research_trace": {key: value for key, value in research.items()
                                        if key not in {"passages", "grounding_recovery"}}}
    ledger = raw.get("evidence_ledger")
    base = {key: value for key, value in raw.items() if key not in {"evidence_ledger", "original_model_responses"}}
    record = _safe_metadata_value(normalize(base), forbidden_keys=_FORBIDDEN_EXPERIMENT_KEYS)
    if "original_model_responses" in raw:
        responses = raw["original_model_responses"]
        # Preserve JSON formatting, including the optional BOM accepted by the model validator.
        if not isinstance(responses, list) or any(not isinstance(text, str) or _SECRET.search(text)
                                                  for text in responses):
            raise StorageError(_INVALID)
        record["original_model_responses"] = responses.copy()
    if ledger is not None:
        if not isinstance(ledger, dict):
            raise StorageError(_INVALID)
        record["evidence_ledger"] = _safe_metadata_value(
            ledger, forbidden_keys=_FORBIDDEN_EXPERIMENT_KEYS, max_depth=32, literal=True)
    if isinstance(research, dict) and "passages" in research:
        record["research_trace"]["passages"] = _recommendation_passages(research["passages"])
    if isinstance(research, dict) and "grounding_recovery" in research:
        record["research_trace"]["grounding_recovery"] = _safe_metadata_value(
            normalize(research["grounding_recovery"]), forbidden_keys=_FORBIDDEN_EXPERIMENT_KEYS, max_depth=20)
    if len(BSON.encode({**record, "_id": ObjectId()})) > RECOMMENDATION_ARCHIVE_MAX_BYTES:
        raise RecommendationArchiveLimit(_INVALID)
    return record


def _recovered_execution(row, historical):
    if historical is None:
        status = "failed"
        error = {"code": "RecommendationInterrupted", "message": "La ejecución se interrumpió al reiniciar el servicio."}
        label = "Ejecución interrumpida"
        if row["status"] == "cancelling":
            status = "cancelled"
            error = {"code": "RecommendationCancelled", "message": "La cancelación quedó registrada antes del reinicio."}
            label = "Generación cancelada"
        usage = {}
    else:
        status = historical["status"]
        error = historical.get("error")
        label = ("Trabajo intermedio recuperado del historial" if historical.get("checkpoint")
                 else "Estado final recuperado del historial")
        if historical.get("checkpoint") and row["status"] == "cancelling":
            status = "cancelled"
            error = {"code": "RecommendationCancelled", "message": "La cancelación quedó registrada antes del reinicio."}
        detail = historical.get("usage_detail") or historical.get("usage") or {}
        cost = historical.get("cost_estimate") or {}
        usage = {key: detail[key] for key in ("input_tokens", "output_tokens") if detail.get(key) is not None}
        if historical.get("usage_status") is not None:
            usage["usage_status"] = historical["usage_status"]
        if cost.get("estimated_cost_usd") is not None:
            usage["estimated_cost_usd"] = cost["estimated_cost_usd"]
    sequence = row.get("last_sequence", 0) + 1
    event = {"sequence": sequence, "kind": status, "label": label, "elapsed_seconds": row.get("elapsed_seconds", 0)}
    return {**row, **usage, "status": status, "error": error, "last_sequence": sequence, "events": [event]}


def _events_before_checkpoint(previous, record):
    # Persist the old tail before replacing the checkpoint. If the replace fails,
    # those copies stay invisible until the checkpoint advances and can be retried.
    cutoff = previous["last_sequence"] + 1
    sequences = [event["sequence"] for event in record.get("events", [])]
    if not sequences or sequences != list(range(cutoff, cutoff + len(sequences))) or sequences[-1] != record["last_sequence"]:
        raise StorageConflict(_CONFLICT)
    return [event for event in previous.get("events", []) if event["sequence"] < cutoff]


class MemoryStore:
    """Process-local store for explicit ephemeral use and synthetic tests."""

    def __init__(self):
        self._lock = Lock()
        self._connections = {}
        self._reviews = {}
        self._scans = {}
        self._recommendations = {}
        self._experiments = {}
        self._recommendation_runs = {}
        self._recommendation_executions = {}
        self._recommendation_events = None

    def initialize(self):
        pass

    def close(self):
        with self._lock:
            if self._recommendation_events is not None:
                self._recommendation_events.close()
                self._recommendation_events = None

    def _persist_recommendation_events(self, run_id, events):
        if not events:
            return
        try:
            if self._recommendation_events is None:
                # SQLite owns a temporary file and deletes it when the store closes.
                self._recommendation_events = sqlite3.connect("", check_same_thread=False)
                self._recommendation_events.execute("PRAGMA temp_store = FILE")
                self._recommendation_events.execute("CREATE TABLE events (run_id TEXT, sequence INTEGER, "
                    "body TEXT, PRIMARY KEY (run_id, sequence)) WITHOUT ROWID")
            with self._recommendation_events:
                self._recommendation_events.executemany("INSERT OR IGNORE INTO events VALUES (?, ?, ?)",
                    ((run_id, event["sequence"], json.dumps(event)) for event in events))
        except sqlite3.Error:
            raise StorageError(_UNAVAILABLE) from None

    def save_connection(self, metadata):
        record = _connection(metadata)
        with self._lock:
            existing = self._connections.get(record["id"])
            if existing is not None and existing["account_id"] != record["account_id"]:
                raise StorageConflict(_CONFLICT)
            self._connections[record["id"]] = record

    def list_connections(self):
        with self._lock:
            return [record.copy() for record in sorted(
                self._connections.values(), key=lambda row: (row["verified_at"], row["id"]), reverse=True
            )]

    def save_review(self, account_id, connection_id, discovery_id, revision, events):
        record = _review(account_id, connection_id, discovery_id, revision, events)
        key = account_id, connection_id, discovery_id, revision
        with self._lock:
            if self._reviews.setdefault(key, record) != record:
                raise StorageConflict(_CONFLICT)

    def list_reviews(self, account_id, connection_id, discovery_id):
        _scope(account_id, connection_id, discovery_id)
        key = account_id, connection_id, discovery_id
        with self._lock:
            return [deepcopy(record) for scope, record in sorted(self._reviews.items()) if scope[:3] == key]

    def save_scan(self, summary, content):
        record, digest = _scan(summary, content)
        key = record["account_id"], record["id"]
        with self._lock:
            existing, existing_digest, _ = self._scans.setdefault(key, (record, digest, content))
            if existing != record or existing_digest != digest:
                raise StorageConflict(_CONFLICT)

    def list_scans(self, account_id):
        _scope(account_id)
        with self._lock:
            records = [row for (account, _), (row, _, _) in self._scans.items() if account == account_id]
            return [record.copy() for record in sorted(
                records, key=lambda row: (row["finished_at"], row["id"]), reverse=True
            )]

    def list_all_scans(self):
        with self._lock:
            records = [row for row, _, _ in self._scans.values()]
            return [record.copy() for record in sorted(
                records, key=lambda row: (row["finished_at"], row["id"]), reverse=True
            )]

    def get_scan(self, account_id, scan_id):
        _scope(account_id, scan_id)
        with self._lock:
            entry = self._scans.get((account_id, scan_id))
            return entry[2] if entry is not None else None

    def get_scan_summary(self, account_id, scan_id):
        _scope(account_id, scan_id)
        with self._lock:
            entry = self._scans.get((account_id, scan_id))
            return entry[0].copy() if entry is not None else None

    def get_recommendations(self, account_id, scan_id):
        _scope(account_id, scan_id)
        with self._lock:
            return deepcopy(self._recommendations.get((account_id, scan_id)))

    def save_recommendations(self, account_id, scan_id, raw):
        _scope(account_id, scan_id)
        record = _recommendations(raw)
        key = account_id, scan_id
        with self._lock:
            if key not in self._scans:
                raise StorageError(_INVALID)
            if self._recommendations.setdefault(key, record) != record:
                raise StorageConflict(_CONFLICT)

    def save_experiment(self, raw):
        record = _experiment(raw)
        experiment_id = record["experiment_id"]
        with self._lock:
            existing = self._experiments.get(experiment_id)
            if existing is not None:
                if existing != record:
                    raise StorageConflict(_CONFLICT)
                return deepcopy(existing)
            self._experiments[experiment_id] = record
            return deepcopy(record)

    def list_experiments(self, *, scan_id=None, account_id=None, limit=200):
        _validate_experiment_filters(scan_id=scan_id, account_id=account_id, limit=limit)
        with self._lock:
            records = [
                record for record in self._experiments.values()
                if (scan_id is None or record.get("scan_id") == scan_id)
                and (account_id is None or record.get("account_id") == account_id)
            ]
            ordered = sorted(
                records,
                key=lambda row: (row.get("created_at") or "", row["experiment_id"]),
                reverse=True,
            )
            return [
                {k: deepcopy(v) for k, v in record.items() if k not in _HEAVY_EXPERIMENT_KEYS}
                for record in ordered[:limit]
            ]

    def get_experiment(self, experiment_id):
        if not isinstance(experiment_id, str) or not _ID.fullmatch(experiment_id):
            raise StorageError(_INVALID)
        with self._lock:
            return deepcopy(self._experiments.get(experiment_id))

    def save_recommendation_run(self, raw):
        record = _recommendation_run(raw)
        with self._lock:
            if (record["account_id"], record["scan_id"]) not in self._scans:
                raise StorageError(_INVALID)
            existing = self._recommendation_runs.get(record["run_id"])
            if existing is not None and existing != record and not (
                    existing.get("checkpoint") and all(existing[key] == record[key] for key in ("account_id", "scan_id"))):
                raise StorageConflict(_CONFLICT)
            self._recommendation_runs[record["run_id"]] = deepcopy(record)
            return deepcopy(record)

    def list_recommendation_runs(self, account_id, scan_id):
        _scope(account_id, scan_id)
        with self._lock:
            return deepcopy(sorted((r for r in self._recommendation_runs.values()
                if r["account_id"] == account_id and r["scan_id"] == scan_id
                and (not r.get("checkpoint") or
                     self._recommendation_executions.get(r["run_id"], {}).get("status") not in _ACTIVE_RECOMMENDATIONS)),
                key=lambda r: (r["generated_at"], r["run_id"]), reverse=True))

    def get_recommendation_run(self, account_id, scan_id, run_id):
        _scope(account_id, scan_id, run_id)
        with self._lock:
            row = self._recommendation_runs.get(run_id)
            return deepcopy(row) if row and row["account_id"] == account_id and row["scan_id"] == scan_id else None

    def save_recommendation_execution(self, raw):
        record = _safe_metadata_value(raw, forbidden_keys=_FORBIDDEN_EXPERIMENT_KEYS)
        _scope(record.get("account_id"), record.get("scan_id"), record.get("run_id"))
        with self._lock:
            if (record["account_id"], record["scan_id"]) not in self._scans:
                raise StorageError(_INVALID)
            previous = self._recommendation_executions.get(record["run_id"])
            if previous:
                if any(previous[key] != record[key] for key in ("account_id", "scan_id")):
                    raise StorageConflict(_CONFLICT)
                if previous["status"] not in _ACTIVE_RECOMMENDATIONS or previous == record:
                    return deepcopy(previous)
                self._persist_recommendation_events(record["run_id"], _events_before_checkpoint(previous, record))
            self._recommendation_executions[record["run_id"]] = deepcopy(record)
            return deepcopy(record)

    def get_recommendation_execution(self, account_id, scan_id, run_id):
        _scope(account_id, scan_id, run_id)
        with self._lock:
            row = self._recommendation_executions.get(run_id)
            return deepcopy(row) if row and row["account_id"] == account_id and row["scan_id"] == scan_id else None

    def recommendation_event_page(self, row, after, limit):
        tail = row.get("events", [])
        cutoff = tail[0]["sequence"] if tail else row["last_sequence"] + 1
        events = []
        with self._lock:
            if self._recommendation_events is not None and after + 1 < cutoff:
                try:
                    records = self._recommendation_events.execute("SELECT body FROM events WHERE run_id = ? "
                        "AND sequence > ? AND sequence < ? ORDER BY sequence LIMIT ?", (row["run_id"], after, cutoff, limit))
                    events = [json.loads(record[0]) for record in records]
                except sqlite3.Error:
                    raise StorageError(_UNAVAILABLE) from None
        return events + [event for event in tail if event["sequence"] > after][:limit - len(events)]

    def list_recommendation_executions(self, account_id, scan_id):
        _scope(account_id, scan_id)
        with self._lock:
            return deepcopy([row for row in self._recommendation_executions.values()
                if row["account_id"] == account_id and row["scan_id"] == scan_id
                ])

    def recover_recommendation_executions(self):
        with self._lock:
            for row in self._recommendation_executions.values():
                if row["status"] in _ACTIVE_RECOMMENDATIONS:
                    historical = self._recommendation_runs.get(row["run_id"])
                    if historical and any(row[key] != historical[key] for key in ("account_id", "scan_id")):
                        historical = None
                    record = _recovered_execution(row, historical)
                    self._persist_recommendation_events(row["run_id"], _events_before_checkpoint(row, record))
                    row.update(record)


class MongoStore:
    """MongoDB adapter using a GridFS bucket dedicated to E6 snapshots."""

    def __init__(self, uri, database):
        self._uri = uri
        self._database = database
        self._lifecycle = Lock()
        self._client = None

    def initialize(self):
        with self._lifecycle:
            if self._client is not None:
                return
            if (not isinstance(self._uri, str) or not self._uri.startswith(("mongodb://", "mongodb+srv://"))
                    or not isinstance(self._database, str) or not self._database.strip()):
                raise StorageError(_UNAVAILABLE)
            client = None
            try:
                client = MongoClient(
                    self._uri, connect=False, serverSelectionTimeoutMS=3000,
                    connectTimeoutMS=3000, socketTimeoutMS=15000,
                )
                db = client.get_database(
                    self._database, read_preference=ReadPreference.PRIMARY,
                    write_concern=WriteConcern(w="majority", j=True),
                )
                db.command("ping")
                bucket = GridFSBucket(db, bucket_name="snapshots")
                files = db["snapshots.files"]
                chunks = db["snapshots.chunks"]
                files.create_index([("metadata.summary.account_id", 1), ("metadata.summary.id", 1)], unique=True)
                files.create_index([("metadata.summary.account_id", 1), ("metadata.summary.finished_at", -1),
                                    ("metadata.summary.id", -1)])
                files.create_index([("metadata.summary.finished_at", -1), ("metadata.summary.id", -1)])
                files.create_index([("filename", 1), ("uploadDate", 1)])
                chunks.create_index([("files_id", 1), ("n", 1)], unique=True)
                db.connections.create_index([("verified_at", -1), ("id", -1)])
                db.reviews.create_index([(key, 1) for key in _REVIEW_FIELDS], unique=True)
                db.recommendations.create_index([("account_id", 1), ("scan_id", 1)], unique=True)
                db.recommendation_executions.create_index([("run_id", 1)], unique=True)
                db.recommendation_execution_events.create_index([("run_id", 1), ("sequence", 1)], unique=True)
                db.recommendation_runs.create_index([("run_id", 1)], unique=True)
                db.recommendation_runs.create_index([("account_id", 1), ("scan_id", 1), ("generated_at", -1)])
                db.experiments.create_index([("experiment_id", 1)], unique=True)
                db.experiments.create_index([("created_at", -1), ("experiment_id", -1)])
                db.experiments.create_index([("account_id", 1), ("created_at", -1)])
                db.experiments.create_index([("scan_id", 1), ("created_at", -1)])
            except (PyMongoError, GridFSError, TypeError, ValueError):
                if client is not None:
                    client.close()
                raise StorageError(_UNAVAILABLE) from None
            self._connections, self._reviews = db.connections, db.reviews
            self._recommendations = db.recommendations
            self._experiments = db.experiments
            self._recommendation_runs = db.recommendation_runs
            self._recommendation_executions = db.recommendation_executions
            self._recommendation_events = db.recommendation_execution_events
            self._bucket, self._files, self._chunks = bucket, files, chunks
            self._client = client

    def close(self):
        with self._lifecycle:
            if self._client is not None:
                self._client.close()
                self._client = None

    @contextmanager
    def _operation(self):
        if self._client is None:
            raise StorageError(_UNAVAILABLE)
        try:
            yield
        except (PyMongoError, GridFSError):
            raise StorageError(_UNAVAILABLE) from None

    def save_connection(self, metadata):
        record = _connection(metadata)
        key = {"_id": record["id"], "account_id": record["account_id"]}
        with self._operation():
            try:
                self._connections.replace_one(key, record, upsert=True)
            except DuplicateKeyError:
                existing = self._connections.find_one(key, {"_id": 0})
                if existing != record:
                    raise StorageConflict(_CONFLICT) from None

    def list_connections(self):
        with self._operation():
            return list(self._connections.find({}, {"_id": 0}).sort([("verified_at", -1), ("id", -1)]))

    def save_review(self, account_id, connection_id, discovery_id, revision, events):
        record = _review(account_id, connection_id, discovery_id, revision, events)
        key = {field: record[field] for field in _REVIEW_FIELDS}
        with self._operation():
            try:
                self._reviews.insert_one(record.copy())
            except DuplicateKeyError:
                existing = self._reviews.find_one(key, {"_id": 0})
                if existing != record:
                    raise StorageConflict(_CONFLICT) from None

    def list_reviews(self, account_id, connection_id, discovery_id):
        _scope(account_id, connection_id, discovery_id)
        key = {"account_id": account_id, "connection_id": connection_id, "discovery_id": discovery_id}
        with self._operation():
            return list(self._reviews.find(key, {"_id": 0}).sort("revision", 1))

    @staticmethod
    def _check_scan(existing, metadata):
        if existing is None:
            raise StorageError(_UNAVAILABLE) from None
        if existing != metadata:
            raise StorageConflict(_CONFLICT) from None

    def save_scan(self, summary, content):
        record, digest = _scan(summary, content)
        key = _scan_key(record["account_id"], record["id"])
        metadata = {"summary": record, "sha256": digest}
        with self._operation():
            existing = self._files.find_one(key, {"metadata": 1})
            if existing is not None:
                self._check_scan(existing["metadata"], metadata)
                return
            file_id = ObjectId()
            try:
                self._bucket.upload_from_stream_with_id(file_id, "scan.json", content, metadata=metadata)
            except (FileExists, DuplicateKeyError):
                # GridFS writes chunks before the files document. A duplicate key
                # confirms our unique upload lost without publishing its metadata.
                self._chunks.delete_many({"files_id": file_id})
                existing = self._files.find_one(key, {"metadata": 1})
                self._check_scan(existing["metadata"] if existing else None, metadata)
            # Other failures propagate without deleting chunks. A connection
            # interruption can occur after the server publishes the file.

    def list_scans(self, account_id):
        _scope(account_id)
        with self._operation():
            cursor = self._files.find({"metadata.summary.account_id": account_id}, {"metadata.summary": 1})
            cursor.sort([("metadata.summary.finished_at", -1), ("metadata.summary.id", -1)])
            return [row["metadata"]["summary"] for row in cursor]

    def list_all_scans(self):
        with self._operation():
            cursor = self._files.find({}, {"metadata.summary": 1})
            cursor.sort([("metadata.summary.finished_at", -1), ("metadata.summary.id", -1)])
            return [row["metadata"]["summary"] for row in cursor]

    def get_scan(self, account_id, scan_id):
        key = _scan_key(account_id, scan_id)
        with self._operation():
            record = self._files.find_one(key, {"metadata.sha256": 1})
            if record is None:
                return None
            with self._bucket.open_download_stream(record["_id"]) as stream:
                content = stream.read()
            if sha256(content).hexdigest() != record["metadata"]["sha256"]:
                raise StorageError(_UNAVAILABLE)
            return content

    def get_scan_summary(self, account_id, scan_id):
        key = _scan_key(account_id, scan_id)
        with self._operation():
            entry = self._files.find_one(key, {"metadata.summary": 1})
            return entry["metadata"]["summary"] if entry is not None else None

    def get_recommendations(self, account_id, scan_id):
        _scope(account_id, scan_id)
        with self._operation():
            entry = self._recommendations.find_one({"account_id": account_id, "scan_id": scan_id}, {"record": 1})
            return entry["record"] if entry is not None else None

    def save_recommendations(self, account_id, scan_id, raw):
        scan = _scan_key(account_id, scan_id)
        record = _recommendations(raw)
        key = {"account_id": account_id, "scan_id": scan_id}
        with self._operation():
            if self._files.find_one(scan, {"_id": 1}) is None:
                raise StorageError(_INVALID)
            try:
                self._recommendations.insert_one({**key, "record": record})
            except DuplicateKeyError:
                entry = self._recommendations.find_one(key, {"record": 1})
                if entry is None or entry["record"] != record:
                    raise StorageConflict(_CONFLICT) from None

    def save_experiment(self, raw):
        record = _experiment(raw)
        experiment_id = record["experiment_id"]
        with self._operation():
            try:
                self._experiments.insert_one(deepcopy(record))
            except DuplicateKeyError:
                existing = self._experiments.find_one({"experiment_id": experiment_id}, {"_id": 0})
                if existing is None or existing != record:
                    raise StorageConflict(_CONFLICT) from None
                return existing
            return deepcopy(record)

    def list_experiments(self, *, scan_id=None, account_id=None, limit=200):
        _validate_experiment_filters(scan_id=scan_id, account_id=account_id, limit=limit)
        query = {}
        if scan_id is not None:
            query["scan_id"] = scan_id
        if account_id is not None:
            query["account_id"] = account_id
        projection = {"_id": 0, **{key: 0 for key in _HEAVY_EXPERIMENT_KEYS}}
        with self._operation():
            cursor = (
                self._experiments.find(query, projection)
                .sort([("created_at", -1), ("experiment_id", -1)])
                .limit(limit)
            )
            return list(cursor)

    def get_experiment(self, experiment_id):
        if not isinstance(experiment_id, str) or not _ID.fullmatch(experiment_id):
            raise StorageError(_INVALID)
        with self._operation():
            return self._experiments.find_one({"experiment_id": experiment_id}, {"_id": 0})


    def save_recommendation_run(self, raw):
        record = _recommendation_run(raw)
        with self._operation():
            if self.get_scan_summary(record["account_id"], record["scan_id"]) is None:
                raise StorageError(_INVALID)
            try:
                self._recommendation_runs.insert_one(deepcopy(record))
            except DuplicateKeyError:
                existing = self._recommendation_runs.find_one({"run_id": record["run_id"]}, {"_id": 0})
                if existing == record:
                    return deepcopy(record)
                if self._recommendation_runs.replace_one({
                        "run_id": record["run_id"], "account_id": record["account_id"], "scan_id": record["scan_id"],
                        "checkpoint": True}, deepcopy(record)).matched_count != 1:
                    raise StorageConflict(_CONFLICT) from None
            return deepcopy(record)

    def list_recommendation_runs(self, account_id, scan_id):
        _scope(account_id, scan_id)
        with self._operation():
            active_ids = [row["run_id"] for row in self._recommendation_executions.find(
                {"account_id": account_id, "scan_id": scan_id, "status": {"$in": _ACTIVE_RECOMMENDATIONS}}, {"run_id": 1})]
            return list(self._recommendation_runs.find(
                {"account_id": account_id, "scan_id": scan_id,
                 "$or": [{"checkpoint": {"$ne": True}}, {"run_id": {"$nin": active_ids}}]}, {"_id": 0}
            ).sort([("generated_at", -1), ("run_id", -1)]))

    def get_recommendation_run(self, account_id, scan_id, run_id):
        _scope(account_id, scan_id, run_id)
        with self._operation():
            return self._recommendation_runs.find_one({"account_id": account_id, "scan_id": scan_id,
                "run_id": run_id}, {"_id": 0})

    def _replace_recommendation_execution(self, key, previous, record):
        events = _events_before_checkpoint(previous, record)
        if events:
            self._recommendation_events.bulk_write([
                UpdateOne({**key, "sequence": event["sequence"]}, {"$setOnInsert": event}, upsert=True)
                for event in events
            ], ordered=True)
        changed = self._recommendation_executions.replace_one({**key, "status": {"$in": _ACTIVE_RECOMMENDATIONS},
            "last_sequence": previous["last_sequence"]}, record)
        if changed.matched_count != 1:
            raise StorageConflict(_CONFLICT)

    def save_recommendation_execution(self, raw):
        record = _safe_metadata_value(raw, forbidden_keys=_FORBIDDEN_EXPERIMENT_KEYS)
        _scope(record.get("account_id"), record.get("scan_id"), record.get("run_id"))
        with self._operation():
            if self.get_scan_summary(record["account_id"], record["scan_id"]) is None:
                raise StorageError(_INVALID)
            key = {field: record[field] for field in ("account_id", "scan_id", "run_id")}
            previous = self._recommendation_executions.find_one(key, {"_id": 0})
            if previous is None:
                try:
                    self._recommendation_executions.insert_one(deepcopy(record))
                except DuplicateKeyError:
                    raise StorageConflict(_CONFLICT) from None
            elif previous != record and previous["status"] in _ACTIVE_RECOMMENDATIONS:
                self._replace_recommendation_execution(key, previous, record)
            return self._recommendation_executions.find_one(key, {"_id": 0})

    def get_recommendation_execution(self, account_id, scan_id, run_id):
        _scope(account_id, scan_id, run_id)
        with self._operation():
            return self._recommendation_executions.find_one({"account_id": account_id, "scan_id": scan_id,
                "run_id": run_id}, {"_id": 0})

    def recommendation_event_page(self, row, after, limit):
        tail = row.get("events", [])
        cutoff = tail[0]["sequence"] if tail else row["last_sequence"] + 1
        events = []
        if after + 1 < cutoff:
            with self._operation():
                key = {field: row[field] for field in ("account_id", "scan_id", "run_id")}
                events = list(self._recommendation_events.find({**key, "sequence": {"$gt": after, "$lt": cutoff}},
                    {"_id": 0, "account_id": 0, "scan_id": 0, "run_id": 0}).sort("sequence", 1).limit(limit))
        return events + [event for event in tail if event["sequence"] > after][:limit - len(events)]

    def list_recommendation_executions(self, account_id, scan_id):
        _scope(account_id, scan_id)
        with self._operation():
            return list(self._recommendation_executions.find({"account_id": account_id, "scan_id": scan_id,
                }, {"_id": 0}))

    def recover_recommendation_executions(self):
        with self._operation():
            active = {"status": {"$in": _ACTIVE_RECOMMENDATIONS}}
            for row in self._recommendation_executions.find(active, {"_id": 0}):
                key = {field: row[field] for field in ("account_id", "scan_id", "run_id")}
                historical = self._recommendation_runs.find_one(key, {"status": 1, "error": 1, "checkpoint": 1,
                    "usage": 1, "usage_detail": 1, "usage_status": 1, "cost_estimate": 1})
                self._replace_recommendation_execution(key, row, _recovered_execution(row, historical))

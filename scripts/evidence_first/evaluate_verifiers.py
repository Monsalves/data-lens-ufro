#!/usr/bin/env python3
"""Validate and score Evidence-First verifier cases; Bedrock calls require explicit --execute."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys
from time import monotonic
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.recommendations.evidence_verification import (
    VERDICT_SCHEMA, VERDICTS, VERIFICATION_PROMPT, validate_verdict, verification_payload,
)
from backend.recommendations.evidence_adapter import SensitiveLeakError, assert_no_report_literals
from backend.recommendations.document_policy import check_credentials, public_url
from backend.recommendations.inference import InferenceConfig, _build_output_config, _inference_client_config
from backend.recommendations.mcp_capabilities import _base_model_id, public_model_limits, supports_mcp_structured_output
from backend.recommendations.mcp_output import OutputValidationError, parse_output
from backend.recommendations.telemetry import calculate_cost_estimate
from backend.recommendations.mcp_e6_adapter import prepare_e6_input


DEFAULT_DATASET = ROOT / "tests" / "scenarios" / "evidence_first" / "verifier-cases.jsonl"
FROZEN_FIXTURES = ROOT / "tests" / "scenarios" / "v2_int_01"
_ROW_FIELDS = {
    "id", "category", "severity", "expected", "statement", "finding_ref", "label_basis",
    "evidence_paths", "passages", "claim_type",
}
_CLAIM_TYPES = {"observed", "documented", "inference", "hypothesis", "limitation"}
_SEVERITIES = {"grave", "regular"}
_EXPECTED = set(VERDICTS)
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$")
_GLOBAL_UNCERTAINTY = {"UNCERTAIN"}


class DatasetError(ValueError):
    """Safe input contract error with a path to the invalid field."""


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _loads_json(text: str, *, where: str) -> Any:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        return json.loads(text, object_pairs_hook=unique,
                          parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("non-finite")))
    except (ValueError, json.JSONDecodeError, TypeError) as exc:
        raise DatasetError(f"{where}: JSON inválido o con claves duplicadas.") from exc


def _read_jsonl(path: Path) -> tuple[list[dict[str, Any]], str]:
    raw = path.read_bytes()
    rows = []
    for line_no, line in enumerate(raw.decode("utf-8-sig").splitlines(), start=1):
        if not line.strip():
            continue
        value = _loads_json(line, where=f"{path}:{line_no}")
        if not isinstance(value, dict):
            raise DatasetError(f"{path}:{line_no}: cada fila debe ser un objeto JSON.")
        rows.append(value)
    return rows, sha256(raw).hexdigest()


def load_frozen_case() -> tuple[Any, dict[str, Any]]:
    """Load the frozen, hash-checked V2-INT-01 report as a sanitized evidence-first case."""
    manifest_path = FROZEN_FIXTURES / "SHA256SUMS"
    report_path = FROZEN_FIXTURES / "e6-report.json"
    if not manifest_path.is_file() or not report_path.is_file():
        raise DatasetError("No está disponible la fotografía congelada V2-INT-01.")
    manifest = {}
    for line in manifest_path.read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        manifest[name] = digest
    actual = sha256(report_path.read_bytes()).hexdigest()
    if manifest.get(report_path.name) != actual:
        raise DatasetError("La fotografía V2-INT-01 no coincide con SHA256SUMS.")
    report = _loads_json(report_path.read_text(encoding="utf-8"), where=str(report_path))
    case = prepare_e6_input(report, origin="sanitized_import", orientation="evidence_first")
    return case, {
        "name": "V2-INT-01", "file": str(report_path.relative_to(ROOT)),
        "sha256": actual, "manifest": str(manifest_path.relative_to(ROOT)),
    }


def _validate_passages(value: Any, where: str) -> list[dict[str, str]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise DatasetError(f"{where} debe ser una lista.")
    result, seen = [], set()
    for index, passage in enumerate(value):
        path = f"{where}[{index}]"
        if not isinstance(passage, dict) or not {"id", "text"} <= set(passage) or set(passage) - {"id", "url", "title", "text"}:
            raise DatasetError(f"{path} debe incluir id y text; url y title son opcionales.")
        pid, text = passage.get("id"), passage.get("text")
        if not isinstance(pid, str) or not _IDENTIFIER.fullmatch(pid) or pid in seen:
            raise DatasetError(f"{path}.id debe ser único y válido.")
        if not isinstance(text, str) or not text.strip():
            raise DatasetError(f"{path}.text debe contener el pasaje exacto.")
        if any(key in passage and not isinstance(passage[key], str) for key in ("url", "title")):
            raise DatasetError(f"{path}.url y title deben ser cadenas.")
        if passage.get("url") and not public_url(passage["url"]):
            raise DatasetError(f"{path}.url debe ser una URL HTTPS documental pública permitida.")
        seen.add(pid)
        result.append({"id": pid, "text": text,
                       "url": passage.get("url", ""), "title": passage.get("title", "")})
    return result


def validate_dataset(rows: list[dict[str, Any]], case: Any) -> list[dict[str, Any]]:
    """Normalize the agreed case format and bind each row to the frozen canonical finding map."""
    findings = case.reference_map.finding_by_ref
    normalized, seen = [], set()
    for index, source in enumerate(rows):
        path = f"dataset[{index}]"
        unknown = set(source) - _ROW_FIELDS
        missing = _ROW_FIELDS - {"evidence_paths", "passages", "claim_type"} - set(source)
        if unknown or missing:
            raise DatasetError(f"{path}: campos faltantes o no admitidos ({sorted(missing | unknown)}).")
        case_id = source["id"]
        if not isinstance(case_id, str) or not _IDENTIFIER.fullmatch(case_id) or case_id in seen:
            raise DatasetError(f"{path}.id debe ser único y válido.")
        seen.add(case_id)
        if source["severity"] not in _SEVERITIES:
            raise DatasetError(f"{path}.severity debe ser grave o regular.")
        if source["expected"] not in _EXPECTED:
            raise DatasetError(f"{path}.expected debe ser uno de {sorted(_EXPECTED)}.")
        for field in ("category", "statement", "label_basis", "finding_ref"):
            if not isinstance(source[field], str) or not source[field].strip():
                raise DatasetError(f"{path}.{field} debe ser una cadena no vacía.")
        if source["finding_ref"] not in findings:
            raise DatasetError(f"{path}.finding_ref no existe en la fotografía V2-INT-01.")
        claim_type = source.get("claim_type", "documented")
        if claim_type not in _CLAIM_TYPES:
            raise DatasetError(f"{path}.claim_type debe ser uno de {sorted(_CLAIM_TYPES)}.")
        paths = source.get("evidence_paths", [])
        if not isinstance(paths, list):
            raise DatasetError(f"{path}.evidence_paths debe ser una lista de paths.")
        for path_index, item in enumerate(paths):
            if (not isinstance(item, list) or not item or
                    any(not isinstance(part, (str, int)) or isinstance(part, bool) or
                        (isinstance(part, str) and not part) or (isinstance(part, int) and part < 0)
                        for part in item)):
                raise DatasetError(f"{path}.evidence_paths[{path_index}] debe ser un path JSON relativo al finding.")
        normalized.append({
            "id": case_id, "category": source["category"], "severity": source["severity"],
            "expected": source["expected"], "statement": source["statement"],
            "finding_ref": source["finding_ref"], "label_basis": source["label_basis"],
            "claim_type": claim_type, "evidence_paths": deepcopy(paths),
            "passages": _validate_passages(source.get("passages", []), f"{path}.passages"),
        })
    if not normalized:
        raise DatasetError("El dataset debe contener al menos un caso.")
    return normalized


def _resolve_path(root: Any, parts: list[Any], where: str) -> tuple[Any, list[Any]]:
    current, ancestors = root, [root]
    for part in parts:
        try:
            if isinstance(current, dict) and isinstance(part, str):
                current = current[part]
            elif isinstance(current, list) and isinstance(part, int) and not isinstance(part, bool):
                current = current[part]
            else:
                raise KeyError
        except (KeyError, IndexError, TypeError):
            raise DatasetError(f"{where}: path no existe en el finding saneado.") from None
        ancestors.append(current)
    return current, ancestors


def evidence_refs_for_case(row: dict[str, Any], case: Any) -> list[str]:
    """Resolve diagnostic paths to canonical evidence refs attached to the closest measured node."""
    finding = next((item for item in case.payload.get("facts", [])
                    if item.get("finding_ref") == row["finding_ref"]), None)
    if finding is None:
        raise DatasetError(f"{row['id']}: no se encontró el finding saneado.")
    available = set(case.reference_map.evidence_by_ref)
    selected = set()
    for index, parts in enumerate(row["evidence_paths"]):
        target, ancestors = _resolve_path(finding, parts, f"{row['id']}.evidence_paths[{index}]")
        refs = []
        if isinstance(target, dict):
            refs = target.get("evidence_refs", [])
        if not refs:
            refs = next((node.get("evidence_refs", []) for node in reversed(ancestors)
                         if isinstance(node, dict) and node.get("evidence_refs")), [])
        if not refs and isinstance(target, list) and all(isinstance(item, str) for item in target):
            refs = target
        if not isinstance(refs, list) or not refs:
            raise DatasetError(f"{row['id']}.evidence_paths[{index}] no resuelve a evidencia diagnóstica.")
        if any(not isinstance(ref, str) or ref not in available for ref in refs):
            raise DatasetError(f"{row['id']}.evidence_paths[{index}] contiene evidence refs no canónicos.")
        selected.update(refs)
    return sorted(selected)


def _case_objects(row: dict[str, Any], case: Any) -> tuple[dict[str, Any], dict[str, Any], Any]:
    evidence_refs = evidence_refs_for_case(row, case)
    passage_ids = [passage["id"] for passage in row["passages"]]
    claim_id = f"{row['id']}:claim"
    fact = next(fact for fact in case.payload.get("facts", [])
                if fact.get("finding_ref") == row["finding_ref"])
    scopes = set(fact.get("scope_refs", []))
    resources = [item for item in case.payload.get("resources", [])
                 if item.get("resource_ref") in scopes]
    resource_refs = {item.get("resource_ref") for item in resources}
    relationships = [item for item in case.payload.get("relationships", [])
                     if item.get("from_ref") in resource_refs or item.get("to_ref") in resource_refs]
    relationship_ref = relationships[0].get("relationship_ref") if relationships else None
    proposal = {
        "recommendation_id": row["id"],
        "finding_refs": [row["finding_ref"]],
        "evidence_refs": evidence_refs,
        "passage_ids": passage_ids,
        "claims": [{
            "claim_id": claim_id, "type": row["claim_type"], "text": row["statement"],
            "finding_refs": [row["finding_ref"]], "evidence_refs": evidence_refs,
            "passage_ids": passage_ids,
            **({"relationship_ref": relationship_ref} if relationship_ref else {}),
        }],
    }
    passages = {item["id"]: {
        "id": item["id"], "source_id": f"dataset:{row['id']}:{index}",
        "text": item["text"], "url": item["url"], "title": item["title"],
    } for index, item in enumerate(row["passages"])}
    sources = {value["source_id"]: {"id": value["source_id"], "url": value["url"], "title": value["title"]}
               for value in passages.values()}
    facts = [deepcopy(fact) for fact in case.payload.get("facts", [])
             if fact.get("finding_ref") == row["finding_ref"]]
    evidence = [deepcopy(item) for item in case.payload.get("evidence", [])
                if item.get("evidence_ref") in evidence_refs]
    ledger = {"observations": facts, "evidence": evidence,
              "relationships": relationships, "resources": resources}
    from types import SimpleNamespace
    run = SimpleNamespace(case=case, sources=sources, passages=passages, grounding=None,
                          evidence_ledger=ledger)
    batch = {"accepted": {row["id"]: {"proposal": proposal}}}
    prompt_payload = verification_payload(run, batch, row["id"])
    return proposal, prompt_payload, run


def _parse_verdict_response(response: Any, *, where: str) -> dict[str, Any]:
    if isinstance(response, str):
        parsed = _loads_json(response, where=where)
    elif isinstance(response, dict):
        parsed = deepcopy(response)
    else:
        raise DatasetError(f"{where}.response debe ser JSON crudo (texto u objeto).")
    if not isinstance(parsed, dict) or set(parsed) != set(VERDICT_SCHEMA["required"]):
        raise DatasetError(f"{where}.response debe incluir todos los campos del contrato de verificación.")
    return parsed


def _result_defaults(result: dict[str, Any]) -> dict[str, Any]:
    value = deepcopy(result)
    if not isinstance(value.get("status"), str) or value["status"] not in {
        "completed", "execution_failure", "validation_failure",
    }:
        raise DatasetError("result.status debe ser completed, execution_failure o validation_failure.")
    for field in ("model_id", "origin"):
        if not isinstance(value.get(field), str) or not value[field].strip():
            raise DatasetError(f"result.{field} debe ser una cadena no vacía.")
    if value["origin"] not in {"real", "mock", "synthetic"}:
        raise DatasetError("result.origin debe distinguir real, mock o synthetic.")
    config = value.get("configuration", {})
    if not isinstance(config, dict):
        raise DatasetError("result.configuration debe ser un objeto.")
    value["configuration"] = config
    if value["status"] == "completed" and "response" not in value:
        raise DatasetError("result.response es obligatorio cuando status=completed.")
    if value["status"] != "completed" and "response" in value:
        value.pop("response", None)
    for field in ("invocations", "input_tokens", "output_tokens", "latency_ms"):
        raw = value.get(field)
        if raw is not None and (type(raw) is not int or raw < 0):
            raise DatasetError(f"result.{field} debe ser entero no negativo.")
    cost = value.get("cost_usd")
    if cost is not None and (type(cost) not in {int, float} or not math.isfinite(cost) or cost < 0):
        raise DatasetError("result.cost_usd debe ser no negativo o null.")
    value.setdefault("invocations", 1 if value["origin"] == "real" else 0)
    return value


def _case_metric(result: dict[str, Any], row: dict[str, Any], case: Any) -> dict[str, Any]:
    base = {
        "id": row["id"], "category": row["category"], "severity": row["severity"],
        "expected": row["expected"], "origin": result["origin"], "model_id": result["model_id"],
        "configuration": result["configuration"], "status": result["status"],
        "invocations": result["invocations"], "input_tokens": result.get("input_tokens"),
        "output_tokens": result.get("output_tokens"), "cost_usd": result.get("cost_usd"),
        "latency_ms": result.get("latency_ms"),
    }
    if result["status"] != "completed":
        base.update(score_status=result["status"],
                    error_code=result.get("error_code", "ExecutionFailed"))
        return base
    try:
        proposal, _payload, run = _case_objects(row, case)
        parsed = _parse_verdict_response(result["response"], where=f"results[{row['id']}]")
        raw_text = (result["response"] if isinstance(result["response"], str) else
                    json.dumps(result["response"], ensure_ascii=False, separators=(",", ":"), allow_nan=False))
        parse_output(raw_text, case, run.sources, case.original_report, grounding=None)
        checked = validate_verdict(parsed, proposal, case, run.passages, recommendation_id=row["id"])
    except SensitiveLeakError:
        base.update(score_status="validation_failure", error_code="SensitiveDataLeakBlocked")
        return base
    except (DatasetError, OutputValidationError, ValueError, TypeError) as exc:
        base.update(score_status="validation_failure",
                    error_code=getattr(exc, "code", "InvalidVerifierResponse"))
        return base
    claim = checked["claims"][0]
    verdict = claim["verdict"]
    coherence = checked["coherence"]
    applicability = checked["applicability"]
    accepted = verdict == "SUPPORTED" and coherence == "COHERENT" and applicability == "SUPPORTED"
    uncertain = verdict == "UNCERTAIN" or coherence in _GLOBAL_UNCERTAINTY or applicability == "UNCERTAIN"
    base.update(score_status="scored", actual=verdict, coherence=coherence, applicability=applicability,
                accepted=accepted, exact_match=verdict == row["expected"], uncertain=uncertain)
    return base


def score_results(dataset: list[dict[str, Any]], results: list[dict[str, Any]], case: Any) -> dict[str, Any]:
    """Validate raw responses and aggregate metrics by model, exact configuration and origin."""
    by_id = {row["id"]: row for row in dataset}
    scored, seen = [], set()
    for index, raw in enumerate(results):
        result = _result_defaults(raw)
        case_id = result.get("id")
        if case_id not in by_id:
            raise DatasetError(f"results[{index}].id no existe en el dataset.")
        key = (case_id, result["model_id"], json.dumps(result["configuration"], sort_keys=True), result["origin"])
        if key in seen:
            raise DatasetError(f"results[{index}] duplica caso/modelo/configuración/origen.")
        seen.add(key)
        scored.append(_case_metric(result, by_id[case_id], case))
    groups = defaultdict(list)
    for row in scored:
        key = (row["model_id"], json.dumps(row["configuration"], sort_keys=True), row["origin"])
        groups[key].append(row)
    summaries = []
    for (model_id, config_json, origin), rows in sorted(groups.items()):
        valid = [row for row in rows if row["score_status"] == "scored"]
        errors = [row for row in rows if row["score_status"] != "scored"]
        severe = [row for row in valid if row["severity"] == "grave"]
        expected_supported = [row for row in valid if row["expected"] == "SUPPORTED"]
        correct_accepts = [row for row in expected_supported if row["accepted"]]
        rejected_correct = [row for row in expected_supported if not row["accepted"]]
        summaries.append({
            "model_id": model_id, "configuration": json.loads(config_json), "origin": origin,
            "cases_received": len(rows), "validated": len(valid), "failures": len(errors),
            "execution_failures": sum(row["score_status"] == "execution_failure" for row in errors),
            "validation_failures": sum(row["score_status"] == "validation_failure" for row in errors),
            "severe_cases": len(severe),
            "severe_expected_supported_accepted": sum(row["accepted"] for row in severe
                                                        if row["expected"] == "SUPPORTED"),
            "severe_unsupported_detected": sum(
                row.get("actual") in {"CONTRADICTED", "INSUFFICIENT"} for row in severe
                if row["expected"] != "SUPPORTED"),
            "severe_uncertain": sum(row.get("uncertain", False) for row in severe),
            "severe_false_accepts": sum(row["accepted"] for row in severe if row["expected"] != "SUPPORTED"),
            "correct_supported_accepted": len(correct_accepts),
            "rejections_of_expected_supported": len(rejected_correct),
            "uncertain": sum(row.get("uncertain", False) for row in valid),
            "exact_matches": sum(row.get("exact_match", False) for row in valid),
            "invocations": sum(row["invocations"] for row in rows),
            "input_tokens": _sum_metric(rows, "input_tokens"),
            "output_tokens": _sum_metric(rows, "output_tokens"),
            "cost_usd": _sum_metric(rows, "cost_usd"),
            "latency_ms_total": _sum_metric(rows, "latency_ms"),
            "latency_ms_average": _average_metric(rows, "latency_ms"),
        })
    return {"summary": summaries, "cases": scored}


def _sum_metric(rows: list[dict[str, Any]], key: str) -> int | float | None:
    values = [row.get(key) for row in rows if row.get(key) is not None]
    return sum(values) if values else None


def _average_metric(rows: list[dict[str, Any]], key: str) -> float | None:
    values = [row.get(key) for row in rows if row.get(key) is not None]
    return round(sum(values) / len(values), 3) if values else None


def _extract_response(response: dict[str, Any]) -> str:
    output = response.get("output")
    message = output.get("message") if isinstance(output, dict) else None
    blocks = message.get("content") if isinstance(message, dict) else None
    if not isinstance(message, dict) or message.get("role") != "assistant" or not isinstance(blocks, list):
        raise ValueError("InvalidModelResponse")
    return "".join(block["text"] for block in blocks if isinstance(block, dict) and isinstance(block.get("text"), str))


def _validated_response(text: str, row: dict[str, Any], case: Any) -> dict[str, Any]:
    proposal, _payload, run = _case_objects(row, case)
    parse_output(text, case, run.sources, case.original_report, grounding=None)
    parsed = _parse_verdict_response(text, where=f"response[{row['id']}]")
    validate_verdict(parsed, proposal, case, run.passages, recommendation_id=row["id"])
    return parsed


def execute_real(dataset: list[dict[str, Any]], case: Any, *, profile: str, region: str,
                 models: list[tuple[str, int]],
                 session_factory=None) -> list[dict[str, Any]]:
    """Make explicit, one-shot Converse calls; this function is not used by default or in offline tests."""
    for model_id, model_max_tokens in models:
        provider = public_model_limits(model_id)
        if provider["max_output_tokens"] is not None and model_max_tokens > provider["max_output_tokens"]:
            raise DatasetError(f"--max-tokens excede el máximo documentado para {model_id}.")
        effort = "medium" if _base_model_id(model_id) == "anthropic.claude-sonnet-5-5" else None
        InferenceConfig(profile=profile, region=region, model_id=model_id,
                        max_tokens=model_max_tokens, effort=effort)
    origin = "real"
    if session_factory is None:
        import boto3
        session_factory = boto3.Session
    else:
        origin = "mock"
    session = session_factory(profile_name=profile, region_name=region)
    from botocore.config import Config
    client_config = _inference_client_config(180).merge(Config(connect_timeout=5.0))
    client = session.client("bedrock-runtime", region_name=region, config=client_config)
    generated = []
    try:
        for row in dataset:
            proposal, payload, run = _case_objects(row, case)
            serialized_payload = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            assert_no_report_literals(payload, case.original_report, serialized_payload)
            check_credentials(serialized_payload, public_excerpt=True)
            for model_id, model_max_tokens in models:
                provider = public_model_limits(model_id)
                if provider["max_output_tokens"] is not None and model_max_tokens > provider["max_output_tokens"]:
                    raise DatasetError(f"--max-tokens excede el máximo documentado para {model_id}.")
                effort = "medium" if _base_model_id(model_id) == "anthropic.claude-sonnet-5-5" else None
                config = InferenceConfig(profile=profile, region=region, model_id=model_id,
                                         max_tokens=model_max_tokens, effort=effort)
                request = {
                    "modelId": model_id,
                    "system": [{"text": VERIFICATION_PROMPT}],
                    "messages": [{"role": "user", "content": [{"text": json.dumps(
                        payload, ensure_ascii=False, separators=(",", ":"))}]}],
                    "inferenceConfig": {"maxTokens": model_max_tokens},
                }
                structured_output = supports_mcp_structured_output(model_id)
                output_config = _build_output_config(config, VERDICT_SCHEMA) if structured_output else None
                if output_config:
                    request["outputConfig"] = output_config
                started = monotonic()
                result = {
                    "id": row["id"], "model_id": model_id, "origin": origin,
                    "configuration": {"profile": profile, "region": region, "max_tokens": model_max_tokens,
                                      "effort": effort, "structured_output": structured_output},
                    "status": "execution_failure", "invocations": 1,
                }
                try:
                    response = client.converse(**request)
                    result["latency_ms"] = round((monotonic() - started) * 1000)
                    usage = response.get("usage", {})
                    for source, target in (("inputTokens", "input_tokens"), ("outputTokens", "output_tokens")):
                        if type(usage.get(source)) is int and usage[source] >= 0:
                            result[target] = usage[source]
                    measured = {"usage_status": "measured", "input_tokens": result.get("input_tokens"),
                                "output_tokens": result.get("output_tokens")}
                    cost = calculate_cost_estimate(measured, model_id=model_id, region=region)
                    result["cost_usd"] = cost.get("estimated_cost_usd")
                    stop = response.get("stopReason")
                    if stop != "end_turn":
                        result["error_code"] = "BedrockIncompleteOutput"
                    else:
                        raw_text = _extract_response(response)
                        try:
                            parsed = _validated_response(raw_text, row, case)
                        except SensitiveLeakError:
                            result.update(status="validation_failure", error_code="SensitiveDataLeakBlocked")
                        except (DatasetError, OutputValidationError, ValueError, TypeError) as exc:
                            result.update(status="validation_failure",
                                          error_code=getattr(exc, "code", "InvalidVerifierResponse"))
                        else:
                            result["status"] = "completed"
                            result["response"] = raw_text
                except Exception as exc:
                    result["latency_ms"] = round((monotonic() - started) * 1000)
                    result["error_code"] = _safe_error_code(exc)
                generated.append(result)
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            close()
    return generated


def _safe_error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    error = response.get("Error", {}) if isinstance(response, dict) else {}
    code = error.get("Code") if isinstance(error, dict) else None
    if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", code):
        return code
    return type(exc).__name__


def _summary(dataset: list[dict[str, Any]], case: Any, fixture: dict[str, Any], dataset_sha: str,
             scored: dict[str, Any] | None, mode: str) -> dict[str, Any]:
    return {
        "schema_version": "evidence-verifier-evaluation-1.0", "mode": mode,
        "network_calls": mode == "execute", "fixture": fixture,
        "dataset": {"sha256": dataset_sha, "cases": len(dataset),
                    "by_expected": dict(Counter(row["expected"] for row in dataset)),
                    "by_severity": dict(Counter(row["severity"] for row in dataset))},
        "canonical_findings": len(case.reference_map.finding_by_ref),
        "scores": scored["summary"] if scored else [], "cases": scored["cases"] if scored else [],
    }


def _write_json(path: Path | None, value: dict[str, Any]) -> None:
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


def _write_jsonl_new(path: Path, rows: list[dict[str, Any]]) -> None:
    if path.exists():
        raise DatasetError(f"No se sobrescribirá el archivo de resultados existente: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET,
                        help=f"JSONL de casos etiquetados (default: {DEFAULT_DATASET.relative_to(ROOT)}).")
    parser.add_argument("--results", type=Path,
                        help="En dry-run: JSONL previo a puntuar. Con --execute: destino nuevo para resultados crudos.")
    parser.add_argument("--output", type=Path, help="Archivo JSON del informe (default: stdout).")
    parser.add_argument("--execute", action="store_true", help="Ejecuta llamadas reales a Bedrock Converse.")
    parser.add_argument("--profile", help="Perfil AWS exacto; obligatorio con --execute.")
    parser.add_argument("--region", help="Región AWS exacta; obligatoria con --execute.")
    parser.add_argument("--models", help="IDs exactos separados por coma; obligatorio con --execute.")
    parser.add_argument("--max-tokens", default="4096",
                        help="Tokens por modelo: un entero común o lista alineada con --models (default 4096).")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.execute and (not args.profile or not args.region or not args.models or not args.results):
        parser.error("--execute requiere --profile, --region, --models y --results nuevo.")
    if not args.execute and any((args.profile, args.region, args.models)):
        parser.error("--profile, --region y --models solo se usan con --execute.")
    try:
        case, fixture = load_frozen_case()
        raw_dataset, dataset_sha = _read_jsonl(args.dataset)
        dataset = validate_dataset(raw_dataset, case)
        result_rows = []
        if args.execute:
            models = [item.strip() for item in args.models.split(",")]
            if not models or any(not item for item in models) or len(set(models)) != len(models):
                raise DatasetError("--models requiere IDs únicos separados por coma.")
            if args.results.exists():
                raise DatasetError(f"No se sobrescribirá el archivo de resultados existente: {args.results}")
            raw_limits = [item.strip() for item in args.max_tokens.split(",")]
            if any(not item.isdigit() for item in raw_limits):
                raise DatasetError("--max-tokens requiere enteros separados por coma.")
            limits = [int(item) for item in raw_limits]
            if len(limits) == 1:
                limits *= len(models)
            if len(limits) != len(models):
                raise DatasetError("Indica un único --max-tokens o uno por cada modelo.")
            model_limits = list(zip(models, limits))
            # Validate model/region/profile syntax before creating a client or making a call.
            for model_id, model_max_tokens in model_limits:
                provider = public_model_limits(model_id)
                if provider["max_output_tokens"] is not None and model_max_tokens > provider["max_output_tokens"]:
                    raise DatasetError(f"--max-tokens excede el máximo documentado para {model_id}.")
                effort = "medium" if _base_model_id(model_id) == "anthropic.claude-sonnet-5-5" else None
                InferenceConfig(profile=args.profile, region=args.region, model_id=model_id,
                                max_tokens=model_max_tokens, effort=effort)
            result_rows = execute_real(dataset, case, profile=args.profile, region=args.region,
                                       models=model_limits)
            _write_jsonl_new(args.results, result_rows)
        elif args.results:
            result_rows, _ = _read_jsonl(args.results)
        scored = score_results(dataset, result_rows, case) if result_rows else None
        mode = "execute" if args.execute else "validate_and_score" if args.results else "dry_run"
        report = _summary(dataset, case, fixture, dataset_sha, scored, mode)
        _write_json(args.output, report)
        return int(bool(scored and any(row["failures"] for row in scored["summary"])))
    except (OSError, DatasetError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

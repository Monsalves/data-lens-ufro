"""Validate model recommendations and hydrate local evidence references."""
import json
import math
import re
from unicodedata import normalize
from urllib.parse import unquote

from backend.recommendations.evidence_adapter import (
    SensitiveLeakError, _ARN_PATTERN, _LOCAL_PATH_PATTERN, _PRIVATE_IP_PATTERN,
    _PUBLIC_FOUNDATION_MODEL_ARN, _iter_string_values, decode_privacy_entities, private_report_check,
)
from backend.recommendations.inference import OperationError
from backend.recommendations.document_policy import check_credentials, public_url

_MESSAGE = "La generación de recomendaciones no pudo completarse dentro del contrato."
_ROOT_KEYS = {"recommendations", "limitations", "no_recommendations_reason"}
_REQUIRED = {"action", "finding", "reason", "priority", "finding_refs", "evidence_refs", "source_ids", "type"}
_OPTIONAL = {"title"}
_PRIORITIES = ("high", "medium", "low", "undetermined")
_KINDS = ("SUPPORTED_OPPORTUNITY", "CONDITIONAL_IMPROVEMENT", "EVIDENCE_CHECK")
_UNAVAILABLE = {"NOT_MEASURED", "NOT_AUTHORIZED", "ACCESS_DENIED", "ERROR", "UNKNOWN", "SKIPPED"}
# Only literal, standalone service principals in prose. Never exempt a whole field.
_PRINCIPAL = re.compile(
    r"""(?:^|(?<=[\s(\[{"'«“¿\x60]))(?P<em>\*{0,2})(?ai:bedrock|s3|logs)(?ai:\.amazonaws\.com)(?P=em)"""
    r"""(?=$|[\s)\]}"'»”,;!\x60]|[.:?](?=\s|$|[)\]"'»”\x60]))""")
_MARKDOWN = re.compile(r"(?m)\]\(\s*\S|^[ \t]{0,3}\[[^\]\n]+\]:\s*\S|<[^<>\s]+\.[a-zA-Z]{2,}>")
_DOCUMENT_HOST = re.compile(r"(?i)\b(?:aws\.amazon\.com|repost\.aws|strandsagents\.com|docs\.amplify\.aws)\b")
_URL = re.compile(
    r"(?i)(?P<scheme>https?\s*:\s*/|(?<![a-z0-9+.-])[a-z][a-z0-9+.-]*://)"
    r"|(?P<authority>//(?=[\w\[])|\bwww\.[a-z0-9])"
    r"|(?P<aws_host>\b(?:amazonaws\.com|[a-z0-9-]{1,63}\.aws)(?![a-z0-9-]))"
    r"|(?P<bare_host>\b[a-z0-9-]{1,63}\.(?:(?:com|org|net|edu|gov|io|dev|cloud|info|app|cl|xyz)\b"
    r"|[a-z]{2,63}(?=[/?#]|:\d)))")
# Match suffixes directly, without rescanning every prefix of a long dotted name.
_PRIVATE_LOCATOR = re.compile(
    r"(?i)\blocalhost\b|\.(?:internal|localdomain|local)\b|\b(?:s3|file):/|//[^\s/?#@]+@"
    r"|(?<![\w:])(?:f[cd][0-9a-f]{2}|fe[89ab][0-9a-f]):[0-9a-f:]+|(?<![\w:])::1(?![\w:])")
_INVISIBLE = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_LINK_HINTS = {
    "markdown_link": "Retira el enlace Markdown y conserva solo el texto descriptivo.",
    "document_url": "Retira el enlace documental del texto.",
    "url": "Retira la dirección web del texto. Puedes nombrar el servicio o el protocolo.",
}


def _link_view(text):
    """Bounded detection only. Never persist the decoded text or rewrite the output."""
    for _ in range(2):
        decoded = normalize("NFKC", decode_privacy_entities(unquote(text)))
        if decoded == text:
            break
        text = decoded
    return _INVISIBLE.sub("", text).replace("\\", "/").replace("。", ".")


def _private_locator(view):
    view = re.sub(r"(?<=\d)\.(?=[\s/:?#]|$)", " ", view)
    return _PRIVATE_IP_PATTERN.search(view) or _PRIVATE_LOCATOR.search(view)


def _link_error(text):
    view = _link_view(text)
    if _MARKDOWN.search(view):
        return "markdown_link", "markdown_destination"
    if _DOCUMENT_HOST.search(view):
        return "document_url", "documentation_host"
    # Mask before decoding so encoded or disguised names never acquire an exemption.
    masked = _PRINCIPAL.sub(" ", text)
    match = _URL.search(view if masked == text else _link_view(masked))
    if match:
        return "url", match.lastgroup


_FENCE = re.compile(r"```[ \t]*(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.DOTALL | re.IGNORECASE)

_STRINGS = {"type": "array", "items": {"type": "string"}}
# Plain JSON Schema accepted by Bedrock structured outputs (no length/count constraints).
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "recommendations": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "action": {"type": "string"}, "finding": {"type": "string"}, "reason": {"type": "string"},
                "title": {"type": "string"}, "priority": {"type": "string", "enum": list(_PRIORITIES)},
                "type": {"type": "string", "enum": list(_KINDS)},
                "finding_refs": _STRINGS, "evidence_refs": _STRINGS, "source_ids": _STRINGS,
            },
            "required": sorted(_REQUIRED),
            "additionalProperties": False,
        }},
        "limitations": _STRINGS,
        "no_recommendations_reason": {"type": "string"},
    },
    "required": ["recommendations", "limitations", "no_recommendations_reason"],
    "additionalProperties": False,
}


class OutputValidationError(OperationError):
    """Contract rejection with a safe, specific reason.

    `field` and `condition` are built by this module and never echo model text, so they can be
    stored, shown and sent back to the model without exposing protected data.
    """

    def __init__(self, code, field, condition, *, retryable=True, category=None, cause=None):
        super().__init__(code, _MESSAGE, 502)
        self.field, self.condition, self.retryable = field, condition, retryable
        self.category, self.cause = category, cause

    def detail(self):
        detail = {"code": self.code, "field": self.field, "condition": self.condition}
        if self.category:
            detail.update(category=self.category, cause=self.cause)
        return detail


def _fail(field, condition, code="InvalidRecommendationOutput"):
    raise OutputValidationError(code, field, condition)


def _strict_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate key")
        obj[key] = value
    return obj


def _loads(text):
    def reject_nonfinite(_value):
        raise ValueError("non-finite number")

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            reject_nonfinite(value)
        return number

    return json.loads(text, object_pairs_hook=_strict_object, parse_constant=reject_nonfinite,
                      parse_float=finite_float)


def _parse(text):
    """Parse the whole answer; if that fails, accept exactly one Markdown code block around the JSON."""
    if not isinstance(text, str):
        _fail("$", "La respuesta debe ser texto JSON.")
    candidate = text.strip().removeprefix("\ufeff").strip()
    if not candidate:
        _fail("$", "La respuesta no contiene texto. Devuelve únicamente el objeto JSON solicitado.")
    block = _FENCE.fullmatch(candidate)
    if block:
        candidate = block[1]
    try:
        return _loads(candidate)
    except (ValueError, TypeError, RecursionError) as first:
        if isinstance(first, json.JSONDecodeError):
            reason = f"JSON inválido cerca de la línea {first.lineno}, columna {first.colno}."
        elif "duplicate" in str(first):
            reason = "El objeto JSON repite una clave."
        elif "non-finite" in str(first):
            reason = "Los números deben ser finitos (sin NaN ni Infinity)."
        else:
            reason = "La estructura JSON no es válida."
        _fail("$", f"{reason} Devuelve únicamente el objeto JSON, sin texto adicional.")


def _keys(raw, field, required, optional=frozenset()):
    missing = sorted(required - set(raw))
    if missing:
        _fail(f"{field}.{missing[0]}", f"Faltan campos obligatorios: {', '.join(missing)}.")
    extra = len(set(raw) - required - optional)
    if extra:
        allowed = ", ".join(sorted(required | optional))
        _fail(field, f"Contiene {extra} campo(s) no permitido(s). Campos admitidos: {allowed}.")


def _text(value, field, limit, *, allow_empty=False):
    if not isinstance(value, str):
        _fail(field, "Debe ser una cadena de texto.")
    if not allow_empty and not value.strip():
        _fail(field, "No puede estar vacío.")
    if len(value) > limit:
        _fail(field, f"Supera el máximo de {limit} caracteres.")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", value):
        _fail(field, "Contiene caracteres de control o Unicode inválidos.")
    match = _link_error(value)
    if match:
        category, cause = match
        hint = _LINK_HINTS[category] + " Cita únicamente mediante source_ids ya recuperados."
        raise OutputValidationError("InvalidRecommendationOutput", field, hint, category=category, cause=cause)
    return value


def _references(value, allowed, field, *, nonempty=False):
    if not isinstance(value, list) or len(value) > 100:
        _fail(field, "Debe ser una lista de hasta 100 referencias.", "InvalidRecommendationReferences")
    if nonempty and not value:
        _fail(field, "Debe incluir al menos una referencia.", "InvalidRecommendationReferences")
    if any(not isinstance(v, str) for v in value):
        _fail(field, "Todas las referencias deben ser cadenas de texto.", "InvalidRecommendationReferences")
    if len(set(value)) != len(value):
        _fail(field, "Contiene referencias repetidas.", "InvalidRecommendationReferences")
    unknown = [str(i) for i, v in enumerate(value) if v not in allowed]
    if unknown:
        _fail(field, f"Las posiciones {', '.join(unknown)} no corresponden a referencias disponibles; "
                     "usa solo las entregadas en el diagnóstico y las fuentes consultadas.",
              "InvalidRecommendationReferences")
    return value


def _check_privacy(value, check, path="$", offset=0):
    """Narrow a leak only on failure, exposing exclusively known keys and positions."""
    try:
        check(value)
    except SensitiveLeakError:
        if isinstance(value, dict):
            for key in value:
                if key in (_ROOT_KEYS if path == "$" else _REQUIRED | _OPTIONAL):
                    _check_privacy(value[key], check, f"{path}.{key}")
        elif isinstance(value, list) and value:
            # Bisect long lists to avoid rescanning the entire report once per item.
            if len(value) == 1:
                _check_privacy(value[0], check, f"{path}[{offset}]")
            else:
                mid = len(value) // 2
                _check_privacy(value[:mid], check, path, offset)
                _check_privacy(value[mid:], check, path, offset + mid)
        locator = isinstance(value, str) and _private_locator(_link_view(value))
        raise OutputValidationError("SensitiveDataLeakBlocked", path,
                                    "Se bloqueó una salida con datos protegidos.", retryable=False,
                                    category="private_url" if locator else "privacy",
                                    cause="private_locator" if locator else "protected_data") from None


def parse_output(text, adapted, sources, report, *, grounding=None):
    check_private = private_report_check(report)
    refmap = adapted.reference_map
    opaque_refs = {*refmap.finding_by_ref, *refmap.evidence_by_ref, *sources}
    if grounding is not None:
        opaque_refs.update(grounding.opaque_refs)
        opaque_refs.update(grounding.passages)
    public_arns = {m[0] for source in sources.values() for key in ("title", "excerpt")
                   for m in _ARN_PATTERN.finditer(source.get(key) or "") if public_url(source["url"])}

    def strings(node):
        if isinstance(node, dict):
            for key, item in node.items():
                yield key
                yield from strings(item)
        elif isinstance(node, list):
            for item in node:
                yield from strings(item)
        elif isinstance(node, str):
            yield node

    def check(value):
        if isinstance(value, (list, dict)):
            check_credentials(json.dumps(value, ensure_ascii=False))
        for text_value in (strings(value) if grounding is not None else _iter_string_values(value)):
            if text_value not in opaque_refs:
                check_private(text_value)
            view = _link_view(text_value)
            check_credentials(view)
            if _private_locator(view) or _LOCAL_PATH_PATTERN.search(view):
                raise SensitiveLeakError("Localizador privado.")
            for match in _ARN_PATTERN.finditer(view):
                arn = match[0]
                if (arn not in public_arns and arn.split(":", 5)[4] != "*"
                        and not _PUBLIC_FOUNDATION_MODEL_ARN.fullmatch(arn)):
                    raise SensitiveLeakError("ARN sin respaldo documental.")

    try:
        parsed = _parse(text)
    except OutputValidationError:
        # Even malformed or ambiguous output must not trigger a retry on a detected leak.
        _check_privacy(text, check)
        raise
    _check_privacy(parsed, check)
    return parsed


def validate_output(text, adapted, sources, report, *, grounding=None):
    parsed = parse_output(text, adapted, sources, report, grounding=grounding)
    return validate_parsed_output(parsed, adapted, sources, grounding=grounding)


def _capture(errors, check, *args, **kwargs):
    try:
        return check(*args, **kwargs)
    except OutputValidationError as exc:
        if errors is None:
            raise
        errors.append(exc)


def _envelope(parsed):
    if not isinstance(parsed, dict):
        _fail("$", "La respuesta debe ser un objeto JSON.")
    if set(parsed) - _ROOT_KEYS:
        _keys(parsed, "$", _ROOT_KEYS)
    raw_items = parsed.get("recommendations")
    if not isinstance(raw_items, list):
        _fail("$.recommendations", "Debe ser una lista, vacía si no hay recomendaciones.")
    limitations, reason = parsed.get("limitations", []), parsed.get("no_recommendations_reason", "")
    if not isinstance(limitations, list):
        _fail("$.limitations", "Debe ser una lista de cadenas de texto.")
    for i, value in enumerate(limitations):
        _text(value, f"$.limitations[{i}]", 2000, allow_empty=True)
    _text(reason, "$.no_recommendations_reason", 4000, allow_empty=True)
    _keys(parsed, "$", _ROOT_KEYS)
    if not raw_items and not reason.strip():
        _fail("$.no_recommendations_reason", "Explica por qué no hay recomendaciones justificadas.")
    return raw_items, limitations, reason


def _choice(value, choices, path):
    if not isinstance(value, str) or value not in choices:
        _fail(path, f"Debe ser uno de: {', '.join(choices)}.")
    return value


def _source_refs(value, sources, path):
    refs = _references(value, sources, path, nonempty=True)
    if any(not public_url(sources[s]["url"]) for s in refs):
        _fail(path, "Alguna fuente citada no pertenece a la documentación pública permitida.",
              "InvalidRecommendationSources")
    return refs


def _opportunity(frefs, erefs, facts, evidence, path):
    if (not erefs or all(facts[f].get("omission_reason") == "skipped_by_config"
                         or facts[f].get("status") in _UNAVAILABLE for f in frefs)
            or all(evidence.get(e, {}).get("status") in _UNAVAILABLE
                   or evidence.get(e, {}).get("outcome") in {"access_denied", "denied", "error", "not_authorized", "skipped_by_config"}
                   or evidence.get(e, {}).get("error_code") in {"AccessDenied", "AccessDeniedException", "NOT_AUTHORIZED"}
                   for e in erefs)):
        _fail(path, "SUPPORTED_OPPORTUNITY exige evidencia observada y disponible; "
              "usa EVIDENCE_CHECK o CONDITIONAL_IMPROVEMENT si la evidencia es parcial, omitida o inaccesible.",
              "InvalidRecommendationReferences")


def _validate_item(raw, path, rec_id, refmap, facts, evidence, sources, grounding, errors=None):
    if not isinstance(raw, dict):
        _fail(path, "Cada recomendación debe ser un objeto JSON.")
    _capture(errors, _keys, raw, path, _REQUIRED, _OPTIONAL | ({"grounding"} if grounding else set()))
    texts = {field: _capture(errors, _text, raw[field], f"{path}.{field}", limit)
             for field, limit in (("action", 4000), ("finding", 4000), ("reason", 4000), ("title", 240))
             if field in raw}
    priority = _capture(errors, _choice, raw["priority"], _PRIORITIES, path + ".priority") if "priority" in raw else None
    kind = _capture(errors, _choice, raw["type"], _KINDS, path + ".type") if "type" in raw else None
    frefs = (_capture(errors, _references, raw["finding_refs"], refmap.finding_by_ref, path + ".finding_refs",
                      nonempty=True) if "finding_refs" in raw else None)
    erefs = None
    if frefs is not None and "evidence_refs" in raw:
        allowed = set().union(*(refmap.finding_evidence_refs[f] for f in frefs))
        erefs = _capture(errors, _references, raw["evidence_refs"], allowed, path + ".evidence_refs")
    srefs = _capture(errors, _source_refs, raw["source_ids"], sources, path + ".source_ids") if "source_ids" in raw else None
    if kind == "SUPPORTED_OPPORTUNITY" and erefs is not None:
        _capture(errors, _opportunity, frefs, erefs, facts, evidence, path + ".type")

    checked = None
    if grounding is not None:
        grounding_errors = [] if errors is not None else None
        try:
            checked = grounding.verify(raw.get("grounding"), path + ".grounding", frefs, erefs, srefs,
                                       errors=grounding_errors)
        except OutputValidationError as exc:
            if errors is None:
                raise _grounding_error(exc) from None
            grounding_errors.append(exc)
        if grounding_errors:
            errors.extend(_grounding_error(exc) for exc in grounding_errors)
    if errors:
        return None, None
    meta = [refmap.finding_by_ref[f] for f in frefs]
    item = {"id": rec_id, "origin": "ai", "type": kind, "priority": priority,
            **{key: value.strip() for key, value in texts.items()},
            "measurement_refs": list(dict.fromkeys(m.measurement_id for m in meta)),
            "unit_refs": list(dict.fromkeys(m.unit_id for m in meta)),
            "resource_refs": list(dict.fromkeys(r for m in meta for r in m.original_scope_refs)),
            "evidence_refs": [refmap.evidence_by_ref[e] for e in erefs], "finding_refs": frefs,
            "practices": [{"id": sid, "title": sources[sid]["title"], "url": sources[sid]["url"]} for sid in srefs]}
    return item, checked


def _grounding_error(exc):
    return OutputValidationError("InvalidRecommendationGrounding", exc.field, exc.condition,
                                 retryable=exc.retryable, category=exc.category, cause=exc.cause)


def validate_parsed_output(parsed, adapted, sources, *, grounding=None):
    raw_items, limitations, reason = _envelope(parsed)
    facts = {fact["finding_ref"]: fact for fact in adapted.payload["facts"]}
    evidence = {row["evidence_ref"]: row for row in adapted.payload["evidence"]}
    items, grounded_items = [], []
    for index, raw in enumerate(raw_items):
        item, checked = _validate_item(raw, f"$.recommendations[{index}]", f"rec_{index:03d}",
                                       adapted.reference_map, facts, evidence, sources, grounding)
        items.append(item)
        if grounding is not None:
            grounded_items.append({"recommendation_id": item["id"], "grounding": checked})
    if grounding is not None:
        grounding.validated = grounded_items
    return items, limitations, reason


def _semantic_key(proposal):
    action = " ".join(normalize("NFKC", proposal["action"]).casefold().split())
    return frozenset(proposal["finding_refs"]), action


def validate_grounded_batch(parsed, adapted, sources, *, grounding, ids, accepted=(), normalize_proposal=None):
    """Validate isolated candidates first and reconcile duplicates without changing accepted work."""
    raw_items, limitations, reason = _envelope(parsed)
    if len(ids) != len(raw_items) or len(set(ids)) != len(ids):
        _fail("$.recommendations", "Los identificadores del lote deben ser únicos y estar alineados.")
    facts = {fact["finding_ref"]: fact for fact in adapted.payload["facts"]}
    evidence = {row["evidence_ref"]: row for row in adapted.payload["evidence"]}
    valid, rejected, candidates = {}, {}, {}
    for index, (raw, rec_id) in enumerate(zip(raw_items, ids, strict=True)):
        errors = []
        path = f"$.recommendations[{index}]"
        if normalize_proposal is not None:
            normalized = _capture(errors, normalize_proposal, raw, path)
            if errors:
                rejected[rec_id] = {"proposal": raw, "errors": [exc.detail() for exc in errors]}
                continue
            raw = normalized
        pair = _capture(errors, _validate_item, raw, path, rec_id, adapted.reference_map, facts,
                        evidence, sources, grounding, errors)
        if errors:
            rejected[rec_id] = {"proposal": raw, "errors": [exc.detail() for exc in errors]}
            continue
        item, checked = pair
        candidates[rec_id] = {"proposal": {**raw, "recommendation_id": rec_id, "grounding": checked},
                              "item": item, "grounding": {"recommendation_id": rec_id, "grounding": checked},
                              "target_id": rec_id}

    seen = {_semantic_key(row["proposal"]) for row in accepted}
    for index, rec_id in enumerate(ids):
        if rec_id not in candidates:
            continue
        candidate = candidates[rec_id]
        key = _semantic_key(candidate["proposal"])
        if key in seen:
            conflict = OutputValidationError("RecommendationConflict", f"$.recommendations[{index}]",
                "Duplica los hallazgos y la acción de una propuesta ya aceptada.",
                category="semantic", cause="duplicate_recommendation")
            rejected[rec_id] = {"proposal": raw_items[index], "errors": [conflict.detail()]}
        else:
            seen.add(key)
            valid[rec_id] = candidate
    return valid, rejected, limitations, reason

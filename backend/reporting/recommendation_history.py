"""Printable HTML representation of the archived recommendation monitor."""

from html import escape
import json

from backend.recommendations.document_policy import public_url


_STATUSES = {
    "completed": "Completada",
    "partial": "Parcial",
    "completed_empty": "Completada sin recomendaciones",
    "cancelled": "Cancelada",
    "failed": "Fallida",
    "limit_reached": "Límite alcanzado",
}
_MODES = {"default": "Predeterminada", "custom": "Personalizada", "unbounded": "Sin límites de usuario"}
_USAGE = {"measured": "Medido", "partial": "Parcial", "unknown": "No informado"}
_PAGE_START = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer"><title>Historial técnico de recomendaciones · Data Lens</title>
<style>
body{margin:2rem auto;padding:0 1rem;max-width:66rem;font:1rem/1.5 system-ui,sans-serif;color:#23394e}
h1,h2{line-height:1.2}h2{margin-top:1.8rem}dt,th{font-weight:600}dd{margin:0;overflow-wrap:anywhere}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr));gap:.7rem}
dl>div,pre{background:#f0f5f9;padding:.6rem .8rem;border-radius:.3rem}pre{white-space:pre-wrap;overflow-wrap:anywhere}
table{width:100%;border-collapse:collapse;text-align:left}td,th{padding:.5rem;border-bottom:1px solid #cbd7e0;vertical-align:top}
td{overflow-wrap:anywhere}thead{background:#f0f5f9}a{color:#175a84}small{display:block}
@media print{body{margin:0;padding:0}thead{display:table-header-group}tr,dl>div{break-inside:avoid}}
</style></head><body><main><h1>Historial técnico de recomendaciones</h1>"""


def _text(value, missing="No informado"):
    return escape(str(value)) if value is not None else missing


def _fields(entries):
    return "<dl>" + "".join(f"<div><dt>{label}</dt><dd>{value}</dd></div>" for label, value in entries) + "</dl>"


def _settings(title, data):
    rendered = escape(json.dumps(data, ensure_ascii=False, indent=2)) if data else "No informados"
    return f"<h3>{title}</h3><pre>{rendered}</pre>"


def _event_rows(events):
    for event in events:
        parts = []
        if getattr(event, "query", None):
            parts.append(f"Consulta: {escape(event.query)}")
        if getattr(event, "finding_ref", None):
            parts.append(f"Hallazgo: {escape(event.finding_ref)}")
        if event.measurement_id:
            parts.append(escape(event.measurement_id))
        if event.topic:
            parts.append(escape(event.topic))
        if getattr(event, "source_id", None):
            parts.append(f"Fuente: {escape(event.source_id)}")
        if getattr(event, "title", None):
            parts.append(escape(event.title))
        if getattr(event, "results_count", None) is not None:
            parts.append(f"Resultados: {event.results_count}")
        if getattr(event, "search_params", None):
            parts.append(f"Parámetros búsqueda: {escape(json.dumps(event.search_params, ensure_ascii=False, separators=(',', ':')))}")
        if getattr(event, "read_params", None):
            parts.append(f"Parámetros lectura: {escape(json.dumps(event.read_params, ensure_ascii=False, separators=(',', ':')))}")
        r_in = getattr(event, "round_input_tokens", None)
        r_out = getattr(event, "round_output_tokens", None)
        if r_in is not None or r_out is not None:
            parts.append(f"Tokens ronda: entrada {_text(r_in)} / salida {_text(r_out)}")
        if getattr(event, "duration_ms", None) is not None:
            parts.append(f"Duración: {event.duration_ms} ms")
        details = " · ".join(parts)
        details_html = f"<small>{details}</small>" if details else ""
        source = f'<small><a href="{escape(event.url)}">{escape(event.url)}</a></small>' if public_url(event.url) else ""
        yield (f'<tr data-sequence="{event.sequence}"><td>{event.sequence}</td>'
               f'<td>{event.elapsed_seconds:.3f} s</td><td>{_text(event.kind)}</td>'
               f'<td>{_text(event.label)}{details_html}{source}</td></tr>\n')


def _render_versions(versions, orientation=None):
    if not isinstance(versions, dict) or not versions:
        return ""
    entries = [
        ("Motor", _text(versions.get("engine_version"))),
        ("Strands Agents SDK", _text(versions.get("strands_version"))),
        ("SDK MCP", _text(versions.get("mcp_version"))),
        ("Adaptador de evidencias", _text(versions.get("evidence_adapter_version"))),
        ("Contexto", _text(versions.get("context_version"))),
        ("Prompt", _text(versions.get("prompt_version"))),
        ("Esquema de salida", _text(versions.get("schema_version"))),
        ("Guías de medición", "Sin aplicar" if orientation in ("autonomous", "skills", "on_demand", "grounded", "evidence_first")
         else _text(versions.get("guidance_version"))),
    ]
    if versions.get("experimental_configuration"):
        entries.append(("Configuración experimental", _text(versions["experimental_configuration"])))
    return "<h2>Versiones</h2>" + _fields(entries)


def _render_skills(trace, versions):
    yield "<h2>Agent Skills</h2>"
    yield _fields([
        ("Versión del conjunto", _text(versions.get("skills_version"))),
        ("SHA-256 del manifiesto", _text(versions.get("skills_sha256"))),
        ("Disponibles", _text(", ".join(trace["available"]))),
        ("Activadas", _text(", ".join(trace["activated"]) or "Ninguna")),
    ])
    if "skill_orientation_version" in versions:
        yield _fields([
            ("Instrucción de activación", _text(versions["skill_orientation_version"])),
            ("SHA-256 de la instrucción", _text(versions.get("skill_orientation_sha256"))),
        ])
    if trace["calls"]:
        yield ("<table><thead><tr><th>Ronda</th><th>Skill</th><th>Estado</th>"
               "<th>Bytes</th><th>Duración (ms)</th></tr></thead><tbody>")
        for call in trace["calls"]:
            status = "Activada" if call["status"] == "activated" else "Rechazada · " + _text(call.get("reason"))
            yield (f'<tr><td>{_text(call["round"])}</td><td>{_text(call.get("name"), "—")}</td>'
                   f'<td>{status}</td><td>{_text(call["bytes"])}</td><td>{_text(call["duration_ms"])}</td></tr>')
        yield "</tbody></table>"


def _render_preparation(info, *, indexed=False):
    if not info:
        return ""
    before, after = info["before_components"], info["after_components"]
    rows = "".join(
        f"<tr><td>{_text(key)}</td><td>{_text(before.get(key, 0))}</td><td>{_text(after.get(key, 0))}</td></tr>"
        for key in dict.fromkeys([*before, *after])
    )
    description = ("Bytes UTF-8 del diagnóstico base en JSON compacto, previo al índice bajo demanda."
                   if indexed else "Bytes UTF-8 del mensaje inicial en JSON compacto, con las guías cuando se activaron.")
    return (
        "<h2>Preparación del contexto inicial</h2>" + _fields([
            ("Versión", _text(info["version"])), ("Procedencia", _text(info["origin"])),
            ("Evidencias originales", _text(info["original"])), ("Enviadas en detalle", _text(info["sent"])),
            ("Compactadas", _text(info["compacted"])), ("Grupos de cobertura", _text(info["coverage_groups"])),
            ("Excluidas", _text(info["excluded"])), ("Bytes antes", _text(info["before_bytes"])),
            ("Bytes después", _text(info["after_bytes"])), ("SHA-256 del JSON", _text(info["sha256"])),
        ]) + "<ul>" + "".join(f"<li>{_text(c)}</li>" for c in info["criteria"]) + "</ul>"
        f"<p>{description} La fila _json incluye claves y separadores del objeto raíz.</p>"
        "<table><thead><tr><th>Componente</th><th>Antes</th><th>Después</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def _render_context_breakdown(breakdown, usage_status):
    if not isinstance(breakdown, dict) or not breakdown:
        return ""
    method = _text(breakdown.get("estimation_method"), "utf8_bytes_div_4")
    measured_note = (
        "Los totales de tokens en el resumen de consumo reflejan tokens reales medidos por Bedrock."
        if usage_status == "measured"
        else "El estado de medición real de Bedrock se indica en el resumen de consumo superior."
    )
    rows = [
        ("Diagnóstico saneado (sin guías)", breakdown.get("sanitized_diagnostic_bytes"), breakdown.get("sanitized_diagnostic_estimated_tokens")),
        ("Prompt del sistema", breakdown.get("system_prompt_bytes"), breakdown.get("system_prompt_estimated_tokens")),
        ("Esquemas de herramientas", breakdown.get("tool_schemas_bytes"), breakdown.get("tool_schemas_estimated_tokens")),
        ("Guías opcionales", breakdown.get("guidance_bytes"), breakdown.get("guidance_estimated_tokens")),
        ("Resultados documentales MCP", breakdown.get("document_results_bytes"), breakdown.get("document_results_estimated_tokens")),
        ("Historial de mensajes (incluye diagnóstico, guías y resultados)", breakdown.get("accumulated_history_bytes"), breakdown.get("accumulated_history_estimated_tokens")),
    ]
    if "skill_orientation_bytes" in breakdown:
        rows.append(("Instrucción de activación de skills", breakdown["skill_orientation_bytes"],
                     breakdown["skill_orientation_estimated_tokens"]))
    if "skill_context_bytes" in breakdown:
        for key, label in (("effective_system_prompt", "Sistema efectivo con descubrimiento"),
                           ("skill_discovery", "Descubrimiento de skills y separadores"),
                           ("skill_tool", "Herramienta local de activación"),
                           ("skill_instructions", "Instrucciones activadas"),
                           ("skill_context", "Contexto adicional de Agent Skills")):
            rows.append((label, breakdown[key + "_bytes"], breakdown[key + "_estimated_tokens"]))
    if "request_body_bytes" in breakdown:
        rows.append(("Solicitud a Bedrock (incluye historial, sistema y herramientas)",
                     breakdown.get("request_body_bytes"), breakdown.get("request_body_estimated_tokens")))
    for key, label in (("initial_diagnostic", "Diagnóstico inicial bajo demanda"),
                       ("full_diagnostic", "Diagnóstico saneado disponible para consulta"),
                       ("first_request_body", "Primera solicitud a Bedrock")):
        if key + "_bytes" in breakdown:
            rows.append((label, breakdown[key + "_bytes"], breakdown.get(key + "_estimated_tokens")))
    body = "".join(
        f"<tr><td>{escape(label)}</td><td>{_text(num_bytes)}</td><td>{_text(est_tokens)}</td></tr>"
        for label, num_bytes, est_tokens in rows
    )
    digest = breakdown.get("initial_diagnostic_sha256")
    digest_html = f"<p>SHA-256 del índice inicial <code>{_text(digest)}</code></p>" if digest else ""
    return (
        "<h2>Desglose del contexto (estimado vs. tokens medidos)</h2>"
        f"<p>Este desglose es <strong>estimado</strong> a partir de bytes UTF-8 (método: <code>{method}</code>). "
        "Las filas que incluyen otras partidas se solapan y se interpretan por separado. "
        "Cuando consta la solicitud a Bedrock, el historial corresponde a la última ronda enviada. "
        f"{escape(measured_note)}</p>"
        f"{digest_html}"
        "<table><thead><tr><th>Componente</th><th>Bytes UTF-8</th><th>Tokens estimados</th></tr></thead>"
        f"<tbody>{body}</tbody></table>"
    )


def _render_attempts(attempts):
    if not isinstance(attempts, list) or not attempts:
        return ""
    rows = []
    for idx, attempt in enumerate(attempts, start=1):
        if not isinstance(attempt, dict):
            continue
        round_num = attempt.get("attempt_number", idx)
        usage_label = _USAGE.get(attempt.get("usage_status"), "No informado")
        latency = f"{attempt['latency_ms']} ms" if attempt.get("latency_ms") is not None else "No informada"
        cost = attempt.get("estimated_cost_usd")
        rejection = attempt.get("validation_error")
        verdict = (f"Rechazada: {rejection.get('code')} en {rejection.get('field')}. {rejection.get('condition')}"
                   if isinstance(rejection, dict) else "—")
        if isinstance(rejection, dict) and rejection.get("category"):
            verdict += f" ({rejection['category']} · {rejection.get('cause', '—')})"
        rows.append(
            f"<tr><td>{_text(round_num)}{' (corrección)' if attempt.get('is_retry') else ''}</td>"
            f"<td>{_text(attempt.get('input_tokens'))}</td>"
            f"<td>{_text(attempt.get('cache_write_input_tokens'))}</td>"
            f"<td>{_text(attempt.get('cache_read_input_tokens'))}</td>"
            f"<td>{_text(attempt.get('output_tokens'))}</td>"
            f"<td>{_text(attempt.get('total_tokens'))}</td>"
            f"<td>{escape(usage_label)}</td>"
            f"<td>{escape(latency)}</td>"
            f"<td>{_text(cost) if cost is not None else 'No calculado'}</td>"
            f"<td>{_text(attempt.get('stop_reason'))}</td>"
            f"<td>{escape(verdict)}</td></tr>"
        )
    if not rows:
        return ""
    return (
        "<h2>Detalle por ronda Bedrock</h2>"
        "<table><thead><tr><th>Ronda</th><th>Entrada normal</th><th>Escritura de caché</th><th>Lectura de caché</th><th>Salida</th><th>Total</th>"
        "<th>Medición</th><th>Duración</th><th>Costo estimado (USD)</th><th>Motivo de parada</th>"
        "<th>Validación</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _render_document_errors(calls):
    if not isinstance(calls, list):
        return ""
    privacy = any(isinstance(c, dict) and "privacy_rule" in c for c in calls)
    fields = ("round", "tool", "phase", "code", "cause")
    if privacy:
        fields += ("privacy_scope", "privacy_category", "privacy_rule")
    fields += ("duration_ms",)
    rows = [
        "<tr>" + "".join(f"<td>{_text(call.get(key))}</td>" for key in fields) + "</tr>"
        for call in calls if isinstance(call, dict) and call.get("status") in ("failed", "rejected")
    ]
    if not rows:
        return ""
    return (
        "<h2>Incidencias documentales</h2><table><thead><tr><th>Ronda</th><th>Herramienta</th>"
        "<th>Fase</th><th>Código</th><th>Causa técnica</th>"
        f"{'<th>Ámbito</th><th>Categoría</th><th>Regla</th>' if privacy else ''}<th>Duración (ms)</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _render_research_trace(research_trace, sources):
    if not isinstance(research_trace, dict):
        return ""
    retrieved = list(research_trace.get("retrieved_source_ids") or [])
    read_ids = list(research_trace.get("read_source_ids") or [])
    used_ids = list(research_trace.get("used_source_ids") or [])
    reads = list(research_trace.get("reads") or [])
    rejections = list(research_trace.get("rejections") or [])
    unresolved_searches = [
        row for row in (research_trace.get("searches") or [])
        if isinstance(row, dict) and row.get("status") in {"sent", "failed"}
    ]
    sources_by_id = {
        s["id"]: s for s in (sources or [])
        if isinstance(s, dict) and isinstance(s.get("id"), str)
    }
    html_parts = [
        "<h2>Trazabilidad documental</h2>",
        _fields([
            ("Fuentes recuperadas", str(len(retrieved))),
            ("Fuentes leídas", str(len(read_ids))),
            ("Fuentes utilizadas", str(len(used_ids))),
            ("Rechazos documentales", str(len(rejections)) if "rejections" in research_trace else "No informado"),
        ]),
    ]
    if unresolved_searches:
        rows = "".join(
            f"<tr><td>{_text(row.get('query'))}</td>"
            f"<td>{_text(json.dumps(row.get('params', {}), ensure_ascii=False))}</td>"
            f"<td>{_text(row.get('duration_ms'))} ms</td></tr>"
            for row in unresolved_searches
        )
        html_parts.append("<h3>Búsquedas sin resultados validados</h3><table><thead><tr>"
                          "<th>Consulta</th><th>Parámetros</th><th>Duración</th></tr></thead>"
                          f"<tbody>{rows}</tbody></table>")
    all_source_ids = list(dict.fromkeys(retrieved + read_ids + used_ids))
    if all_source_ids:
        read_set = set(read_ids)
        used_set = set(used_ids)
        src_rows = []
        for sid in all_source_ids:
            meta = sources_by_id.get(sid, {})
            title = _text(meta.get("title"), "Documentación pública")
            url = meta.get("url")
            url_html = f'<a href="{escape(url)}">{escape(url)}</a>' if public_url(url) else "No informada"
            flags = ["Recuperada"]
            if sid in read_set:
                flags.append("Leída")
            if sid in used_set:
                flags.append("Utilizada")
            src_rows.append(
                f"<tr><td>{_text(sid)}</td><td>{title}</td><td>{url_html}</td>"
                f"<td>{escape(', '.join(flags))}</td></tr>"
            )
        html_parts.append(
            "<h3>Fuentes consultadas</h3>"
            "<table><thead><tr><th>ID</th><th>Título</th><th>URL</th><th>Uso</th></tr></thead>"
            f"<tbody>{''.join(src_rows)}</tbody></table>"
        )
    if reads:
        read_rows = []
        for entry in reads:
            if not isinstance(entry, dict):
                continue
            url = entry.get("url")
            title = _text(entry.get("title"), "Documentación pública")
            link = f'<small><a href="{escape(url)}">{escape(url)}</a></small>' if public_url(url) else ""
            if entry.get("passage_id"):
                link += f"<small>{_text(entry['passage_id'])}</small>"
            dur = f"{entry['duration_ms']} ms" if entry.get("duration_ms") is not None else "No informada"
            read_rows.append(
                f"<tr><td>{_text(entry.get('source_id'))}</td>"
                f"<td>{title}{link}</td>"
                f"<td>{_text(entry.get('start_index'))}</td>"
                f"<td>{_text(entry.get('requested_max_length'), 'Default servidor')}</td>"
                f"<td>{_text(entry.get('returned_length'))}</td>"
                f"<td>{_text(entry.get('original_length'))}</td>"
                f"<td>{_text(entry.get('next_start_index'), 'Fin' if 'next_start_index' in entry else 'No informado')}</td>"
                f"<td>{escape(dur)}</td></tr>"
            )
        if read_rows:
            html_parts.append(
                "<h3>Lecturas documentales</h3>"
                "<table><thead><tr><th>Fuente</th><th>Documento</th><th>start_index</th>"
                "<th>max_length</th><th>Caracteres saneados</th><th>Caracteres originales</th>"
                "<th>Próximo índice</th><th>Duración</th></tr></thead>"
                f"<tbody>{''.join(read_rows)}</tbody></table>"
            )
    if rejections:
        rows = "".join(
            f"<tr><td>{_text(row.get('round'))}</td><td>{_text(row.get('tool'))}</td>"
            f"<td>{_text(row.get('code'))}</td></tr>"
            for row in rejections if isinstance(row, dict)
        )
        html_parts.append("<h3>Rechazos documentales</h3><table><thead><tr>"
                          "<th>Ronda</th><th>Herramienta</th><th>Motivo</th></tr></thead>"
                          f"<tbody>{rows}</tbody></table>")
    return "".join(html_parts)


def render_recommendation_history(first_page, get_page):
    """Yield one page at a time from a completed run without buffering the export."""
    run = first_page
    archived = run.result
    inference = (archived.inference_config or {}) if archived else {}
    usage = (archived.usage_detail or {}) if archived else {}
    estimate = (archived.cost_estimate or {}) if archived else {}
    duration = f"{run.elapsed_seconds:.3f} s" if run.last_sequence else "No informada"
    cost = f"{run.estimated_cost_usd} USD" if run.estimated_cost_usd is not None else "No calculado"
    orientation = {
        "autonomous_optimized": "Motor autónomo",
        "autonomous": "Autónomo", "guides": "Guías por medición", "skills": "Agent Skills",
        "on_demand": "Autónomo con contexto bajo demanda",
        "grounded": "Autónomo con fundamentación verificable",
        "independent_verifier": "Autónomo con verificación independiente",
        "evidence_first": "Investigación y síntesis fundamentada",
    }.get(run.orientation)
    legacy = {True: "Activado", False: "Desactivado"}.get(run.guidance_enabled, "No informado")
    yield _PAGE_START
    yield _fields([
        ("Diagnóstico", _text(run.scan_id)), ("Ejecución", _text(run.run_id)),
        ("Región", _text(inference.get("region"))),
        ("Modalidad de inferencia", _text(inference.get("inference_mode"))),
        ("Ciclos del agente", _text(inference.get("agent_cycles"))),
        ("Puntos de caché por llamada", _text(inference.get("cache_points"))),
        ("Modelo", _text(run.model_id)),
        *([("Modelo verificador", _text(run.verifier_model_id or (archived.verifier_model_id if archived else None)))]
          if run.orientation in {"independent_verifier", "evidence_first"} else []),
        *([("Modelo de investigación", _text(run.investigator_model_id)),
           ("Modelo de síntesis", _text(run.synthesizer_model_id))]
          if run.orientation == "evidence_first" else []),
        ("Inicio registrado", _text(run.generated_at)),
        ("Estado final", _STATUSES[run.status]),
        ("Orientación del agente", orientation) if orientation else ("Guiado", legacy),
        ("Modalidad", _MODES.get(run.requested_settings.get("mode"), "No informada")),
    ])
    if run.error is not None:
        yield f"<p>{_text(run.error.message)}</p>"
    if archived is not None and archived.versions:
        yield _render_versions(archived.versions, run.orientation)
    if archived is not None and archived.evidence_ledger:
        ledger = archived.evidence_ledger
        yield "<h2>Registro de evidencias</h2>"
        yield _settings("Cobertura y resultado", ledger.get("outcome"))
        yield _settings("Etapas y consumo", ledger.get("stages"))
        yield _settings("Cobertura por hallazgo", ledger.get("coverage"))
        yield _settings("Investigación documental", ledger.get("investigations"))
        if ledger.get("documentation_mcp") or ledger.get("document_selection"):
            yield _settings("Proveedores y selección documental", {
                "mcp": ledger.get("documentation_mcp"), "selection": ledger.get("document_selection"),
                "servers": ledger.get("document_servers"),
            })
        yield _settings("Síntesis y reparaciones mecánicas", {
            "batches": ledger.get("synthesis_batches"), "repairs": ledger.get("mechanical_repairs"),
        })
        yield _settings("Veredictos y correcciones técnicas", ledger.get("verification"))
        yield _settings("Observaciones, consultas y relaciones originales", {
            key: ledger.get(key) for key in ("diagnostic_sha256", "input_sha256", "scope", "families", "resources",
                                            "observations", "evidence", "relationships", "omitted_operations")
        })
    verification = archived.verification_trace if archived is not None else None
    if verification:
        yield "<h2>Verificación técnica independiente</h2>"
        yield _fields([
            ("Estado de verificación", _text(verification.get("status"))),
            ("Etapas registradas", _text(len(verification.get("stages", [])))),
            ("Omisiones de cobertura", _text(len(verification.get("coverage", [])))),
        ])
        yield _settings("Detalle de verificación", verification)
    if inference.get("skills"):
        yield from _render_skills(inference["skills"], archived.versions or {})
    yield "<h2>Resumen de consumo</h2>"
    yield _fields([
        ("Duración", duration), ("Rondas Bedrock", _text(run.rounds if run.last_sequence else archived.rounds if archived else None)),
        ("Consultas MCP", _text(run.queries if run.last_sequence else archived.queries if archived else None)),
        ("Tokens de entrada", _text(run.input_tokens)), ("Tokens de salida", _text(run.output_tokens)),
        ("Tokens de escritura de caché", _text(usage.get("cache_write_input_tokens"))),
        ("Tokens de lectura de caché", _text(usage.get("cache_read_input_tokens"))),
        ("Escritura estimada (USD)", _text(estimate.get("cache_write_cost_usd"))),
        ("Lectura estimada (USD)", _text(estimate.get("cache_read_cost_usd"))),
        ("Consumo conocido", _USAGE.get(run.usage_status, "No informado")), ("Costo estimado", cost),
    ])
    if run.status == "cancelled":
        yield "<p>Una llamada a Bedrock ya enviada puede seguir generando costos después de la cancelación.</p>"
    if archived is not None and archived.context_breakdown:
        yield _render_preparation(archived.context_breakdown.get("preparation"),
                                  indexed="initial_diagnostic_bytes" in archived.context_breakdown)
        yield _render_context_breakdown(archived.context_breakdown, run.usage_status)
    if archived is not None and archived.attempts:
        yield _render_attempts(archived.attempts)
    yield _render_document_errors(inference.get("document_calls"))
    if archived is not None and archived.research_trace:
        yield _render_research_trace(archived.research_trace, archived.sources)
        research = archived.research_trace
        if research.get("passages"):
            yield _settings("Búsquedas con referencias a pasajes", research.get("searches"))
            yield "<h3>Pasajes documentales recuperados</h3>"
            for passage in research["passages"]:
                metadata = {key: value for key, value in passage.items() if key != "text"}
                yield _settings(_text(passage["id"]), metadata)
                snippet = _text(passage["text"]).replace("\r", "&#13;")
                yield f"<pre><code>{snippet}</code></pre>"
        if recovery := research.get("grounding_recovery"):
            yield _settings("Recuperación de fundamentación", recovery.get("totals"))
            yield _settings("Errores de estructura general", recovery.get("global_errors"))
            for batch in recovery.get("batches", []):
                yield _settings("Validación, correcciones y exclusiones del lote", batch)
        if research.get("technical_review") or research.get("technical_review_error"):
            yield _settings("Revisión técnica independiente", {
                "veredictos": research.get("technical_review", []), "error": research.get("technical_review_error"),
            })
        if research.get("document_preflight"):
            yield _settings("Comprobación de fuentes documentales", research["document_preflight"])
        if research.get("grounding"):
            yield _settings("Fundamentación por recomendación", research["grounding"])
    if "local_evidence_calls" in inference:
        yield _settings("Consultas de evidencia local", inference["local_evidence_calls"])
    yield "<h2>Configuración de la ejecución</h2>"
    yield _settings("Configuración solicitada", run.requested_configuration or
                    (archived.requested_configuration if archived else None))
    yield _settings("Configuración efectiva", (archived.effective_configuration if archived else None) or
                    run.effective_configuration)
    yield _settings("Límites solicitados", run.requested_settings)
    yield _settings("Límites efectivos", run.effective_limits)
    yield "<h2>Actividad registrada</h2>"
    if not first_page.events:
        yield "<p>Esta ejecución no tiene eventos archivados.</p>"
    else:
        yield "<table><thead><tr><th>Secuencia</th><th>Tiempo</th><th>Tipo</th><th>Evento y fuente</th></tr></thead><tbody>\n"
        page = first_page
        while True:
            yield "".join(_event_rows(page.events))
            if not page.has_more:
                break
            page = get_page(page.next_after)
        yield "</tbody></table>\n"
    yield "</main></body></html>"

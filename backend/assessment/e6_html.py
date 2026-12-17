"""Static HTML rendered from exactly the same normalized E6 facts as JSON."""

from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .e6_catalog import PILLARS
from .e6_model import STATES, safe

STATE_LABELS = dict(zip(STATES, ("Medida", "Parcialmente medida", "No medida", "No aplica")))
LABELS = {
    "scan_id": "Identificador del escaneo", "scan_status": "Estado del escaneo", "schema_version": "Versión del esquema",
    "catalog_version": "Versión del catálogo", "started_at": "Inicio", "finished_at": "Fin", "account_ref": "Cuenta",
    "regions": "Regiones", "selected_cases": "Casos seleccionados", "discovery_report_id": "Reporte E5 de origen",
    "history_window": "Ventana de ingestas", "source_format": "Alcance documental", "measurements_total": "Mediciones",
    "fully_measured_pct": "Mediciones completas (%)", "applicable_or_unknown": "Aplicables o por confirmar",
    "status_counts": "Mediciones por estado", "units_status_counts": "Unidades por estado",
    "enrichments_status_counts": "Enriquecimientos por estado", "resources": "Recursos",
    "numerator": "Numerador", "denominator": "Denominador", "evidence_refs": "Referencias a consultas",
    "limitations": "Limitaciones", "original_ids": "Identificadores de origen", "reason_codes": "Motivos",
    "practice_refs": "Prácticas relacionadas", "scope_refs": "Recursos vinculados", "availability": "Disponibilidad",
    "observed_at": "Fecha de observación", "coverage": "Cobertura", "unit_id": "Unidad", "resource_id": "Recurso",
    "type": "Tipo", "value": "Valor", "unit": "Unidad de medida", "key": "Indicador", "status": "Estado",
    "name": "Nombre", "region": "Región", "service": "Servicio", "attributes": "Atributos",
    "from_resource_id": "Origen", "to_resource_id": "Destino", "relation_type": "Relación",
    "provenance": "Procedencia", "certainty": "Certeza", "queried_at": "Fecha de consulta", "operation": "Operación",
    "outcome": "Resultado", "request_id": "Solicitud AWS", "error_code": "Código de AWS", "error_message": "Detalle del error",
    "eligible_pdf_count": "PDF elegibles", "matched_pdf_count": "PDF con archivo asociado",
    "unmatched_pdf_count": "PDF sin archivo asociado", "eligible_document_count": "Documentos elegibles observados",
    "matched_document_count": "Documentos con archivo asociado", "unmatched_document_count": "Documentos sin archivo asociado",
    "eligibility_complete": "Elegibilidad resuelta para el inventario",
    "objects_discovered_count": "Objetos descubiertos", "unknown_eligibility_count": "Elegibilidad desconocida",
    "unsupported_format_count": "Fuera de los formatos admitidos", "auxiliary_object_count": "Objetos auxiliares",
    "excluded_object_count": "Objetos excluidos", "observations": "Observaciones de configuración",
    "pagination_complete": "Paginación completa", "sample_size": "Tamaño de muestra", "request_summary": "Solicitud",
}

REASONS = {
    "ABSENT_CONFIRMED": "Ausencia comprobada", "ACCESS_DENIED": "Acceso denegado",
    "NOT_AUTHORIZED": "Lectura opcional sin autorización", "NOT_ATTEMPTED": "Consulta sin ejecutar",
    "UNSUPPORTED_CAPABILITY": "Capacidad fuera del soporte observable", "OUT_OF_SCOPE": "Fuera del alcance",
    "API_ERROR": "Error de la API", "PAGINATION_INCOMPLETE": "Listado incompleto",
    "ASSOCIATION_UNRESOLVED": "Asociación sin confirmar", "FILTER_UNRESOLVED": "Filtro sin resolver",
    "SOURCE_CONFIGURATION_UNINTERPRETABLE": "Configuración de la fuente no interpretable",
    "REQUIRED_CONFIGURATION_FIELD_MISSING": "Faltan campos requeridos en la fuente",
    "SOURCE_CHANGED_SINCE_E5": "La configuración de la fuente cambió desde E5",
    "NO_HISTORY": "Sin ingesta completa observada", "NO_DATAPOINTS": "Sin puntos de datos",
    "ZERO_DENOMINATOR": "Denominador cero", "UNKNOWN_APPLICABILITY": "Aplicabilidad por confirmar",
    "SOURCE_INVENTORY_INCOMPLETE": "Inventario de fuentes incompleto en E5",
    "FIELD_NOT_EXPOSED": "Campo no expuesto", "INSUFFICIENT_EVIDENCE": "Evidencia insuficiente",
    "ELIGIBILITY_INCOMPLETE": "Universo documental sin resolver",
    "CONFIGURATION_INCOMPLETE": "Configuración observada parcialmente",
    "CONFIGURATION_API_LIMITATION": "Configuración limitada por la API",
    "AWS_DOCUMENTED_DEFAULT": "Valor predeterminado documentado por AWS",
    "SERVICE_NOT_ENABLED": "Servicio deshabilitado o pausado", "DETAIL_LIMIT": "Límite de consultas de detalle",
}
CSS = """
:root{color-scheme:light;--ink:#182431;--muted:#435461;--line:#d7e0e5;--accent:#075954}
*{box-sizing:border-box}
body{max-width:88rem;margin:0 auto;padding:1.5rem clamp(1rem,4vw,4rem) 5rem;color:var(--ink);
font:1rem/1.55 system-ui,sans-serif;background:#f7f9f9}
h1,h2,h3,h4{line-height:1.2}h1{font-size:clamp(1.9rem,4vw,3rem);margin:.6rem 0}
h2{border-top:1px solid var(--line);padding-top:1rem;margin-top:2rem}
a{color:var(--accent)}nav ul{display:flex;flex-wrap:wrap;gap:.6rem 1.4rem;padding:0;list-style:none}
.panel,article{background:white;border:1px solid var(--line);border-radius:.65rem;padding:1rem;margin:1rem 0}
.table{overflow-x:auto;margin:.45rem 0}table{width:100%;border-collapse:collapse;font-size:.9rem}
th,td{border-bottom:1px solid var(--line);text-align:left;vertical-align:top;padding:.38rem .6rem;overflow-wrap:anywhere}
th{background:#ecf3f2}th[scope=row]{width:16rem;max-width:35%}td .table{margin:0}
summary{cursor:pointer;color:var(--accent);font-weight:650;padding:.4rem 0}
details{padding:.2rem .65rem;border-left:2px solid var(--line);margin:.45rem 0}
.badge{display:inline-block;border:1px solid var(--line);background:#edf3f4;padding:.06rem .45rem;border-radius:.25rem}
code{overflow-wrap:anywhere}small,.empty{color:var(--muted)}ul{padding-left:1.3rem}td ul{margin:0}
@media print{body{background:white;padding:0}nav{display:none}article{break-inside:avoid}}
"""


def label(key):
    return LABELS.get(key, key.replace("_", " "))


def table(headers, rows, *, row_headers=False):
    header = "<thead><tr>" + "".join(f'<th scope="col">{escape(h)}</th>' for h in headers) + "</tr></thead>"
    body = []
    for row in rows:
        cells = [f'<th scope="row">{item}</th>' if row_headers and i == 0 else f"<td>{item}</td>"
                 for i, item in enumerate(row)]
        body.append("<tr>" + "".join(cells) + "</tr>")
    return '<div class="table"><table>' + header + "<tbody>" + "".join(body) + "</tbody></table></div>"


def value_html(value, field=None):
    if value is None:
        return '<span class="empty">Sin dato</span>'
    if isinstance(value, dict):
        return table(["Campo", "Valor"], ((escape(label(k)), value_html(v, k)) for k, v in value.items()),
                     row_headers=True) if value else '<span class="empty">Sin entradas</span>'
    if isinstance(value, list):
        if not value:
            return '<span class="empty">Sin entradas</span>'
        if all(isinstance(row, dict) for row in value):
            keys = list(dict.fromkeys(k for row in value for k in row))
            if keys:
                if len(keys) > 8:
                    return "".join(details(f"Registro {i}", value_html(row)) for i, row in enumerate(value, 1))
                return table([label(k) for k in keys], ([value_html(row.get(k), k) for k in keys] for row in value))
        return "<ul>" + "".join(f"<li>{value_html(row, field)}</li>" for row in value) + "</ul>"
    if isinstance(value, bool):
        return "Sí" if value else "No"
    if field == "source_format" and value == "MULTIFORMAT":
        return "Multiformato según la modalidad y configuración observadas"
    if field == "status" and isinstance(value, str) and value in STATE_LABELS:
        return f'<span class="badge">{STATE_LABELS[value]}</span> <small>{escape(value)}</small>'
    if field == "reason_codes" and isinstance(value, str):
        return f"{escape(REASONS.get(value, value.replace('_', ' ').capitalize()))} <small>({escape(value)})</small>"
    if field in {"evidence_refs", "scope_refs", "resource_ref", "from_resource_id", "to_resource_id", "selected_cases"}:
        if isinstance(value, str) and (value.startswith("r-") or value.startswith(("e5-", "sts-")) or ":" in value):
            return f'<a href="#{escape(value, quote=True)}"><code>{escape(value)}</code></a>'
    if isinstance(value, float):
        return escape(f"{value:.2f}".rstrip("0").rstrip("."))
    return escape(str(value))


def details(title, content):
    return f"<details><summary>{escape(title)}</summary>{content}</details>"


def measurement_html(measurement):
    mid = measurement["measurement_id"]
    heading = f'<article id="{escape(mid)}"><h4>{escape(mid)} · {escape(measurement["title"])}</h4>'
    opening = value_html({k: measurement[k] for k in ("status", "reason_codes", "original_ids", "summary", "practice_refs")})
    units = "".join(
        details(f"Unidad {index} · {STATE_LABELS[unit['status']]}", value_html({
            k: unit[k] for k in ("unit_id", "scope_refs", "status", "reason_codes", "facts", "indicators",
                                 "evidence_refs", "limitations")}))
        for index, unit in enumerate(measurement["units"], 1)
    )
    refs = details("Consultas y limitaciones de la medición",
                   value_html({k: measurement[k] for k in ("evidence_refs", "limitations")}))
    return heading + opening + units + refs + "</article>"


def render(report):
    header = {k: report[k] for k in ("scan_id", "started_at", "finished_at", "scan_status", "schema_version", "catalog_version")}
    inventory = report["resources"]
    resource_fields = ("type", "name", "arn", "service", "region", "account_ref", "attributes", "evidence_refs")
    rows = []
    for row in sorted(inventory, key=lambda r: (r["type"], r["region"] or "", r["name"] or "")):
        rid = escape(row["resource_id"], quote=True)
        rows.append([f'<code id="{rid}">{rid}</code>', *(value_html(row[k], k) for k in resource_fields)])
    resources = table(["Recurso", *[label(k) for k in resource_fields]], rows)
    related = value_html(report["relationships"])
    pillars = []
    for key, title in PILLARS.items():
        selected = [m for m in report["measurements"] if m["pillar"] == key]
        if selected:
            pillars.append(f'<section id="{key}"><h3>{escape(title)}</h3>' + "".join(map(measurement_html, selected)) + "</section>")
    evidence = []
    for row in report["evidence"]:
        ref = row["evidence_id"]
        evidence.append(f'<div id="{escape(ref, quote=True)}">' + details(
            f'{row["service"]}.{row["operation"]} · {row["outcome"]} · {ref}', value_html(row)) + "</div>")
    enrichments = "".join(details(e["enrichment_id"], value_html(e)) for e in report["enrichments"])
    summary = dict(report["summary"])
    summary["by_pillar"] = [{**item, "pillar": PILLARS[item["pillar"]]} for item in summary["by_pillar"]]
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Data Lens | Evidencia del escaneo</title><style>{CSS}</style></head><body>
<header><h1>Data Lens · Evidencia del escaneo</h1><p><a href="scan.json" download>Descargar JSON del escaneo</a></p></header>
<nav aria-label="Secciones"><ul><li><a href="#alcance">Alcance</a></li><li><a href="#cobertura">Cobertura</a></li>
<li><a href="#inventario">Inventario</a></li><li><a href="#mediciones">Mediciones</a></li>
<li><a href="#enriquecimientos">Enriquecimientos</a></li><li><a href="#consultas">Consultas</a></li>
<li><a href="#limitaciones">Limitaciones</a></li></ul></nav>
<main><section id="alcance" class="panel"><h2>Alcance</h2>{value_html(header)}{value_html(report["scope"])}</section>
<section id="cobertura"><h2>Cobertura del escaneo</h2>{value_html(summary)}</section>
<section id="inventario"><h2>Inventario y relaciones</h2>{resources}{details("Relaciones", related)}</section>
<section id="mediciones"><h2>Mediciones</h2>{"".join(pillars)}</section>
<section id="enriquecimientos"><h2>Enriquecimientos condicionales</h2>{enrichments}</section>
<section id="consultas"><h2>Consultas y errores</h2>{"".join(evidence)}</section>
<section id="limitaciones"><h2>Limitaciones generales</h2>{value_html(report["limitations"])}</section>
</main></body></html>"""


def validate(report):
    resources = {item["resource_id"] for item in report["resources"]}
    evidence = {item["evidence_id"] for item in report["evidence"]}
    if len(resources) != len(report["resources"]) or len(evidence) != len(report["evidence"]):
        raise ValueError("El reporte contiene identificadores duplicados.")
    rows = [*report["resources"], *report["relationships"], *report["enrichments"], *report["measurements"]]
    units = [unit for measurement in report["measurements"] for unit in measurement["units"]]
    indicators = [i for unit in units for i in unit["indicators"]]
    for row in rows + units + indicators + report["evidence"]:
        if set(row.get("scope_refs", [])) - resources or set(row.get("evidence_refs", [])) - evidence:
            raise ValueError("El reporte contiene una referencia sin resolver.")
        if "status" in row and row["status"] not in STATES:
            raise ValueError("El reporte contiene un estado de medición inválido.")
    for row in report["relationships"]:
        if row["from_resource_id"] not in resources or row["to_resource_id"] not in resources | {None}:
            raise ValueError("El reporte contiene una relación sin resolver.")
    for indicator in indicators:
        if indicator["unit"] == "percent" and indicator["value"] is not None:
            n, d = indicator["numerator"], indicator["denominator"]
            if not (type(n) is int and type(d) is int and 0 <= n <= d and d > 0 and
                    indicator["value"] == 100 * n / d):
                raise ValueError("El reporte contiene un porcentaje sin numerador y denominador válidos.")


def write(report, destination):
    """Publish both files together by renaming a directory on the same volume."""
    report = safe(report)
    validate(report)
    payload = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    html = render(report)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(f"El directorio de salida ya existe: {destination}")
    with TemporaryDirectory(dir=destination.parent) as temp:
        path = Path(temp) / "report"
        path.mkdir(mode=0o700)
        (path / "scan.json").write_text(payload + "\n", encoding="utf-8")
        (path / "scan-report.html").write_text(html + "\n", encoding="utf-8")
        path.rename(destination)
    return payload

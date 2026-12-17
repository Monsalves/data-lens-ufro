"""Local filesystem export for archived recommendation executions."""

from contextlib import contextmanager
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import shlex
from subprocess import PIPE, run
from unicodedata import normalize

from backend.recommendations.autonomous_settings import ORIENTATION

LOGGER = logging.getLogger(__name__)
ROOT_NAME = "Data-Lens-Ejecuciones"
REPORT_RENDERER = Path(__file__).resolve().parents[2] / "frontend-v4/scripts/render-diagnostic.mjs"
ORIENTATIONS = {
    ORIENTATION: "MotorAutonomo",
    "autonomous": "Autonomo", "guides": "Guias", "skills": "Skills",
    "on_demand": "AutonomoBajoDemanda", "grounded": "AutonomoFundamentado",
    "independent_verifier": "AutonomoVerificadorIndependiente",
    "evidence_first": "EvidenceFirst",
}
REPORT_STATUSES = {"completed", "completed_empty", "partial", "no_findings"}


def downloads_directory():
    """Read XDG user directories without evaluating the configuration as shell code."""
    home = Path.home()
    config_home = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    if not config_home.is_absolute():
        config_home = home / ".config"
    config = config_home / "user-dirs.dirs"
    try:
        lines = config.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    for line in lines:
        key, _, raw = line.strip().partition("=")
        if key != "XDG_DOWNLOAD_DIR":
            continue
        values = shlex.split(raw, comments=True)
        if len(values) == 1:
            value = values[0]
            if value.startswith("$HOME/"):
                return Path(str(home) + value[len("$HOME"):])
            if Path(value).is_absolute():
                return Path(value)
    return home / "Downloads"


def _slug(value, fallback, limit):
    ascii_value = normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^A-Za-z0-9]+", "-", ascii_value).strip("-")[:limit].rstrip("-") or fallback


def _model_label(model_id):
    if model_id:
        claude = re.search(r"(?:^|\.)anthropic\.claude-(sonnet|opus|haiku)-(\d{1,2})(?:-(\d{1,2}))?(?=-|:|$)", model_id)
        if claude:
            family, major, minor = claude.groups()
            version = major
            if minor:
                version += minor if len(major) == len(minor) == 1 else "-" + minor
            return family.capitalize() + version
    return _slug((model_id or "").rsplit("/", 1)[-1], "ModeloNoInformado", 64)


@contextmanager
def _directory(parent_fd, name):
    try:
        os.mkdir(name, 0o700, dir_fd=parent_fd)
    except FileExistsError:
        pass
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    try:
        yield fd
    finally:
        os.close(fd)


def _reserve_execution(diagnosis_fd, label):
    # A claim depends only on the number, so different labels cannot reserve it twice.
    with _directory(diagnosis_fd, ".correlativo") as claims_fd:
        number = 1 + max((int(entry) for entry in os.listdir(claims_fd) if entry.isascii() and entry.isdecimal()),
                         default=0)
        while True:
            try:
                claim = os.open(str(number), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=claims_fd)
            except FileExistsError:
                number += 1
            else:
                os.close(claim)
                break
    name = f"{number:03d}_{label}"
    os.mkdir(name, 0o700, dir_fd=diagnosis_fd)
    return name


def _write(fd, name, chunks):
    temporary = "." + name + ".tmp"
    file_fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(file_fd, "w", encoding="utf-8", newline="") as output:
            output.writelines(chunks)
        os.link(temporary, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    finally:
        os.unlink(temporary, dir_fd=fd)


def _render_report(snapshot, execution):
    result = execution.result
    if not result or result.run_id != execution.run_id or snapshot.report.scan_id != execution.scan_id:
        raise ValueError("Unmatched recommendation report")
    items = [item.model_dump(mode="json") for item in result.items] if execution.status in {"completed", "partial"} else []
    args = [snapshot.report.model_dump(mode="json"), items,
            snapshot.name, "api", "Evaluación completa", "completed", result.limitations,
            result.model_dump(mode="json")]
    rendered = run(["node", "--experimental-strip-types", str(REPORT_RENDERER)],
                   input=json.dumps(args).encode("utf-8"), stdout=PIPE, stderr=PIPE, timeout=30, check=True)
    return rendered.stdout.decode("utf-8")


def export_execution(execution, diagnosis_name, *, history, snapshot, payload, model_id=None):
    """Export the artifacts independently so a renderer error does not discard other evidence."""
    result = execution.result
    if result is not None and result.run_id != execution.run_id:
        raise ValueError("Unmatched recommendation execution")

    downloads = downloads_directory()
    downloads.mkdir(exist_ok=True)
    downloads = downloads.resolve(strict=True)
    diagnostic_ref = sha256(f"{execution.account_id}/{execution.scan_id}".encode()).hexdigest()[:12]
    diagnosis = f"{_slug(diagnosis_name, 'Diagnostico', 80)}--{diagnostic_ref}"
    model = _model_label((result.model_id if result else None) or execution.model_id or model_id)
    orientation = ORIENTATIONS[execution.orientation]
    cache = "ConCache" if execution.effective_limits["prompt_caching"] else "SinCache"
    files = {"historial-tecnico.html": history}
    if result and ((result.context_breakdown or {}).get("preparation") or {}).get("sha256"):
        files["entrada-saneada.json"] = lambda: (payload(),)
    if execution.status in REPORT_STATUSES:
        files["recomendaciones.html"] = lambda: (_render_report(snapshot(), execution),)

    saved = []
    with _directory(None, downloads / ROOT_NAME) as root_fd, _directory(root_fd, diagnosis) as diagnosis_fd:
        folder = _reserve_execution(diagnosis_fd, f"{orientation}_{model}_{cache}")
        with _directory(diagnosis_fd, folder) as execution_fd:
            for name, content in files.items():
                try:
                    _write(execution_fd, name, content())
                except Exception as exc:
                    # Exception bodies may contain diagnostic content or provider details.
                    LOGGER.warning("No se pudo exportar %s para %s (%s)", name, execution.run_id, type(exc).__name__)
                else:
                    saved.append(name)
    complete = len(saved) == len(files) and (execution.status not in REPORT_STATUSES or len(saved) == 3)
    return {"status": "completed" if complete else "partial" if saved else "failed",
            "path": str(downloads / ROOT_NAME / diagnosis / folder)}

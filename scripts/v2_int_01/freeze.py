"""Rebuild the importable E6 fixture and the exact recommendation payload."""

from hashlib import sha256
import json
from pathlib import Path

from backend.api.integration_api import Workflow
from backend.api.integration_schemas import ImportScanRequest, ScanSnapshot
from backend.storage.integration_storage import MemoryStore
from backend.recommendations.mcp_context import payload_text
from backend.recommendations.mcp_e6_adapter import prepare_e6_input
from scripts.v2_int_01.generator import build_scenario


TITLE = "Escenario controlado integral"
FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "scenarios" / "v2_int_01"


def fixture_files():
    report = build_scenario()["report"]

    # Use the same validation, normalization and provenance as a real E6 import.
    store = MemoryStore()
    workflow = Workflow(None, store, None)
    saved = workflow.import_scan(ImportScanRequest(report=report, name=TITLE))
    snapshot = ScanSnapshot.model_validate_json(store.get_scan(saved.account_id, saved.id))
    case = prepare_e6_input(snapshot.report.model_dump(mode="json"),
                            origin=snapshot.provenance.source, guidance_enabled=False)

    outputs = {
        "e6-report.json": (json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode(),
        "entrada-saneada.json": payload_text(case.payload).encode(),
    }
    outputs["SHA256SUMS"] = "".join(
        f"{sha256(content).hexdigest()}  {name}\n" for name, content in outputs.items()
    ).encode()
    return outputs


if __name__ == "__main__":
    outputs = fixture_files()
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for name, content in outputs.items():
        (FIXTURES / name).write_bytes(content)

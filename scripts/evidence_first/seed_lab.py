"""Import the frozen V2-INT-01 scenario into the dedicated local laboratory."""

import json
from pathlib import Path
from urllib.parse import quote

from backend.api.integration_api import Workflow
from backend.api.integration_schemas import ImportScanRequest
from backend.storage.integration_storage import MongoStore
from scripts.v2_int_01.freeze import FIXTURES, TITLE


def seed(store):
    report = json.loads((FIXTURES / "e6-report.json").read_bytes())
    return Workflow(None, store, None).import_scan(ImportScanRequest(report=report, name=TITLE))


def main():
    root = Path(__file__).resolve().parents[2]
    socket = root / ".data-lens-local" / "8836" / "mongo.sock"
    store = MongoStore("mongodb://" + quote(str(socket), safe=""), "data_lens_evidence_first")
    try:
        store.initialize()
        summary = seed(store)
        print(f"Escenario disponible en Historial · {summary.id}")
    finally:
        store.close()


if __name__ == "__main__":
    main()

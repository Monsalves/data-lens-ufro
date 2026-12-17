"""Controlled V2 validation scenarios loader for Data Lens recommendations (R9)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


SCENARIOS_PATH = Path(__file__).resolve().parent / "v2_controlled_scenarios.json"

SCENARIO_IDS: tuple[str, ...] = (
    "V2-07-INGESTION-FAILURES-NO-ALARMS",
    "V2-09-AWS-MANAGED-ENCRYPTION",
    "V2-13-MACIE-ACCESS-DENIED",
    "V2-05-OLD-INGESTION-NO-CHANGES",
    "V2-15-FAVORABLE-NO-OPPORTUNITIES",
    "V2-08-ARCHITECTURE-INCOMPATIBILITY",
)


def load_v2_scenarios(path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load the controlled V2 scenarios specification and synthetic E6 fixtures."""
    target = Path(path) if path is not None else SCENARIOS_PATH
    with target.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)
    scenarios = raw["scenarios"] if isinstance(raw, dict) else raw
    if not isinstance(scenarios, list):
        raise ValueError("El archivo de escenarios V2 debe contener una lista en 'scenarios'.")
    return scenarios


def get_v2_scenario(scenario_id: str, path: str | Path | None = None) -> dict[str, Any]:
    """Return a single controlled V2 scenario by scenario_id."""
    for scenario in load_v2_scenarios(path=path):
        if scenario.get("scenario_id") == scenario_id:
            return scenario
    raise KeyError(f"Escenario V2 no encontrado: {scenario_id}")

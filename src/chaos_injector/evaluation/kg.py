"""Per-trial knowledge-graph incident history.

The KG variant is meant to reason over topology AND past incidents. If the
incident for the scenario under test were already in the graph, that variant
would just read the answer. So before every trial the runner resets the
incident store and re-seeds it from the scenario catalog, leaving the
scenario under test (and, optionally, anything with the same root cause) out.

Modes:
  none             — empty history: topology only.
  leave-one-out    — every scenario except the one under test.
  leave-cause-out  — additionally excludes scenarios with the same ground-truth
                     service. Stricter: with leave-one-out, a sibling scenario
                     that shares the root cause (e.g. latency vs. timeout on
                     catalog-service) lets the KG variant guess the service from
                     history. This mode removes that shortcut, at the price of a
                     sparser history for the services that have many scenarios.
"""

from datetime import UTC, datetime, timedelta

import httpx

from chaos_injector.evaluation.clients import EvaluationError
from chaos_injector.evaluation.config import EvalConfig

MODES = ("none", "leave-one-out", "leave-cause-out")


def history_scenarios(scenarios: list[dict], under_test: dict, mode: str) -> list[dict]:
    if mode == "none":
        return []
    if mode == "leave-one-out":
        return [s for s in scenarios if s["id"] != under_test["id"]]
    if mode == "leave-cause-out":
        return [s for s in scenarios if s["ground_truth_service"] != under_test["ground_truth_service"]]
    raise ValueError(f"unknown kg_history mode {mode!r}; use one of {MODES}")


def reset(cfg: EvalConfig) -> None:
    """Empty the KG's incident store (topology untouched)."""
    with httpx.Client(timeout=15.0) as c:
        c.delete(f"{cfg.kg_url}/incidents").raise_for_status()


def reset_and_seed(cfg: EvalConfig, scenarios: list[dict], under_test: dict) -> int:
    """Clears the KG's incidents and writes the allowed history. Returns how
    many incidents were seeded."""
    history = history_scenarios(scenarios, under_test, cfg.kg_history)
    past = datetime.now(UTC) - timedelta(days=7)
    reset(cfg)
    with httpx.Client(timeout=15.0) as c:
        for s in history:
            response = c.post(
                f"{cfg.kg_url}/incidents",
                json={
                    "incident_id": f"hist-{s['id']}",
                    "fault_type": s["fault_type"],
                    "caused_by": s["ground_truth_service"],
                    "symptoms": s["expected_symptoms"],
                    "occurred_at": past.isoformat(),
                },
            )
            if response.status_code != 201:
                raise EvaluationError(f"seeding incident for {s['id']} failed: {response.status_code} {response.text}")
    return len(history)

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from chaos_injector.config import settings
from chaos_injector.schemas import Run, RunStatus, Scenario


def now() -> datetime:
    return datetime.now(UTC)


def append_event(event: str, run_id: str, **fields: Any) -> datetime:
    """Append one event to the JSONL log and return its timestamp.

    Append-only on purpose: the log is the evaluation's source of truth, so
    runs are reconstructed from it (see `list_runs`) rather than kept in
    memory where a restart would lose them.
    """
    timestamp = now()
    record = {"event": event, "run_id": run_id, "timestamp": timestamp.isoformat(), **fields}
    path = Path(settings.ground_truth_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(record) + "\n")
    return timestamp


def record_started(run_id: str, scenario: Scenario) -> None:
    append_event(
        "started",
        run_id,
        scenario_id=scenario.id,
        fault_type=scenario.fault_type.value,
        ground_truth_service=scenario.ground_truth_service,
        ground_truth_description=scenario.ground_truth_description,
        parameters={"faults": [f.model_dump() for f in scenario.faults]},
    )


def list_runs() -> list[Run]:
    path = Path(settings.ground_truth_path)
    if not path.exists():
        return []
    runs: dict[str, Run] = {}
    for line in path.read_text().splitlines():
        record = json.loads(line)
        run_id, event = record["run_id"], record["event"]
        if event == "started":
            runs[run_id] = Run(
                run_id=run_id,
                scenario_id=record["scenario_id"],
                fault_type=record["fault_type"],
                ground_truth_service=record["ground_truth_service"],
                ground_truth_description=record["ground_truth_description"],
                parameters=record["parameters"],
                status=RunStatus.RUNNING,
            )
        elif run_id in runs:
            run = runs[run_id]
            if event == "injected":
                run.injected_at = datetime.fromisoformat(record["timestamp"])
            elif event == "reverted":
                run.reverted_at = datetime.fromisoformat(record["timestamp"])
                run.status = RunStatus(record["status"])
                run.error = record.get("error")
    return list(runs.values())


def get_run(run_id: str) -> Run | None:
    return next((r for r in list_runs() if r.run_id == run_id), None)

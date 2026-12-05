from datetime import datetime


def _dt(value: str | datetime | None) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# Workers are separate containers (and Prometheus jobs) but belong to the service
# the ground truth names. An answer that blames the worker has found the right
# component, so it is credited to the owning service. `root_cause` keeps the
# agent's raw answer.
_WORKER_OWNER = {
    "catalog-service-worker": "catalog-service",
    "catalog-service-transcoding-worker": "catalog-service",
    "transcoding-service-worker": "transcoding-service",
    "notification-service-worker": "notification-service",
}


def owning_service(component: str) -> str:
    name = component.strip().lower()
    return _WORKER_OWNER.get(name, name)


def score_variant(*, scenario: dict, injected_at: str, variant: str, investigation: dict | None) -> dict:
    """One result row for one variant in one trial.

    `investigation` is the earliest finished investigation of that variant
    that started after injection, or None if the variant never produced one
    (undetected — counts as a miss when aggregating).
    """
    row = {
        "variant": variant,
        "detected": investigation is not None,
        "trigger": None,  # what started the investigation: "alertmanager" | "polling"
        "alert_started_at": None,
        "time_to_detect_s": None,
        "investigation_started_at": None,
        "time_to_conclusion_s": None,
        "investigation_duration_s": None,
        "status": None,
        "root_cause": None,
        "hit": False,
        "tool_calls": None,
        "tool_names": [],
        "answer": None,
        "input_tokens": None,
        "output_tokens": None,
        "cache_read_tokens": None,
        "cache_creation_tokens": None,
        "forced_conclusion": False,
        "stale_alert": False,
        "rubric_score": None,  # filled in by hand: 1-5 explanation quality
    }
    if investigation is None:
        return row
    injected = _dt(injected_at)
    alert_at = _dt(investigation.get("alert_started_at"))
    started = _dt(investigation["started_at"])
    finished = _dt(investigation.get("finished_at"))
    root_cause = investigation.get("root_cause")

    row.update(
        alert_started_at=alert_at.isoformat() if alert_at else None,
        trigger=investigation.get("trigger"),
        investigation_started_at=started.isoformat(),
        status=investigation["status"],
        root_cause=root_cause,
        hit=bool(root_cause) and owning_service(root_cause) == scenario["ground_truth_service"].lower(),
        tool_calls=len(investigation.get("tool_calls", [])),
        tool_names=[t["name"] for t in investigation.get("tool_calls", [])],
        answer=investigation.get("answer"),
        forced_conclusion=bool(investigation.get("forced_conclusion", False)),
        **{k: investigation.get("usage", {}).get(k) for k in (
            "input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")},
    )
    if alert_at:
        # An alert that began before injection was already firing: its "detection"
        # says nothing about this fault. Flag it instead of reporting a negative time.
        row["stale_alert"] = alert_at < injected
        row["time_to_detect_s"] = round((alert_at - injected).total_seconds(), 1)
    if finished:
        row["time_to_conclusion_s"] = round((finished - injected).total_seconds(), 1)
        row["investigation_duration_s"] = round((finished - started).total_seconds(), 1)
    return row

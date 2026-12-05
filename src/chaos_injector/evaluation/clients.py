"""Thin HTTP wrappers around the services the runner talks to. All sync
httpx — the runner is a sequential batch script, not a server."""

from datetime import datetime

import httpx

from chaos_injector.evaluation.config import EvalConfig


class EvaluationError(Exception):
    """A precondition failed or a service misbehaved; the trial can't be trusted."""


def _client(timeout: float = 15.0) -> httpx.Client:
    return httpx.Client(timeout=timeout)


def check_ready(cfg: EvalConfig) -> None:
    """Fail fast, before any fault is injected, if the pieces aren't up."""
    with _client() as c:
        for name, url in (
            ("chaos-injector", f"{cfg.injector_url}/health/ready"),
            ("agent-service", f"{cfg.agent_url}/health/ready"),
            ("knowledge-graph-service", f"{cfg.kg_url}/health/ready"),
        ):
            try:
                if c.get(url).status_code != 200:
                    raise EvaluationError(f"{name} is not ready ({url})")
            except httpx.HTTPError as exc:
                raise EvaluationError(f"{name} unreachable at {url}: {exc}") from exc


def list_scenarios(cfg: EvalConfig) -> list[dict]:
    with _client() as c:
        return c.get(f"{cfg.injector_url}/scenarios").raise_for_status().json()


def active_run_exists(cfg: EvalConfig) -> bool:
    with _client() as c:
        runs = c.get(f"{cfg.injector_url}/runs").raise_for_status().json()
    return any(r["status"] == "running" for r in runs)


def start_run(cfg: EvalConfig, scenario_id: str) -> dict:
    with _client() as c:
        response = c.post(f"{cfg.injector_url}/scenarios/{scenario_id}/run")
    if response.status_code != 202:
        raise EvaluationError(f"starting {scenario_id} failed: {response.status_code} {response.text}")
    return response.json()


def get_run(cfg: EvalConfig, run_id: str) -> dict:
    with _client() as c:
        return c.get(f"{cfg.injector_url}/runs/{run_id}").raise_for_status().json()


def abort_run(cfg: EvalConfig, run_id: str) -> None:
    with _client() as c:
        c.post(f"{cfg.injector_url}/runs/{run_id}/abort")  # 404 if already over — fine


def investigations_since(cfg: EvalConfig, since: datetime) -> list[dict]:
    with _client() as c:
        return (
            c.get(f"{cfg.agent_url}/investigations", params={"since": since.isoformat()})
            .raise_for_status()
            .json()
        )


def incident_open(cfg: EvalConfig) -> bool:
    with _client() as c:
        return bool(c.get(f"{cfg.agent_url}/alerts/state").raise_for_status().json()["incident_open"])


def active_alert_count(cfg: EvalConfig) -> int:
    with _client() as c:
        alerts = c.get(f"{cfg.alertmanager_url}/api/v2/alerts", params={"active": "true"}).raise_for_status().json()
    return len(alerts)


def get_detector(cfg: EvalConfig) -> dict:
    with _client() as c:
        response = c.get(f"{cfg.agent_url}/detector")
    if response.status_code == 404:
        raise EvaluationError("agent-service has no /detector endpoint — rebuild it (docker compose up -d --build agent-service)")
    return response.raise_for_status().json()


def set_detector(cfg: EvalConfig, mode: str) -> dict:
    with _client() as c:
        response = c.put(f"{cfg.agent_url}/detector", json={"mode": mode})
    if response.status_code != 200:
        raise EvaluationError(f"could not set detector mode {mode!r}: {response.status_code} {response.text}")
    return response.json()

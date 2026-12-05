import logging
import time
import uuid
from datetime import datetime

from chaos_injector.evaluation import clients, kg
from chaos_injector.evaluation.clients import EvaluationError
from chaos_injector.evaluation.config import EvalConfig
from chaos_injector.evaluation.scoring import score_variant
from chaos_injector.evaluation.workload import Workload

logger = logging.getLogger(__name__)

# The agent labels investigations by a boolean; the runner and CLI speak in
# the same names as the agent's ALERT_INVESTIGATION_VARIANTS setting.
_KG_ENABLED = {"kg_off": False, "kg_on": True}


def wait_quiescent(cfg: EvalConfig, sleep=time.sleep) -> None:
    """Blocks until nothing from a previous fault is still in flight: no active
    chaos run, no firing alerts, no open agent incident — and that stays true
    for `settle_seconds`. Without this, the next trial's baseline (and its
    alert-to-investigation mapping) would be contaminated by the last one."""
    deadline = time.monotonic() + cfg.quiesce_timeout_seconds

    def quiet() -> bool:
        return (
            not clients.active_run_exists(cfg)
            and clients.active_alert_count(cfg) == 0
            and not clients.incident_open(cfg)
        )

    while True:
        if quiet():
            sleep(cfg.settle_seconds)
            if quiet():
                return
        if time.monotonic() > deadline:
            raise EvaluationError(
                "stack did not become quiet in time (alerts still firing or an incident still open)"
            )
        sleep(cfg.poll_interval_seconds)


def _wait_injected(cfg: EvalConfig, run_id: str, sleep=time.sleep) -> str:
    """The injector stamps `injected_at` only once every fault is live —
    that, not the moment we asked, is the ground-truth time."""
    for _ in range(60):
        run = clients.get_run(cfg, run_id)
        if run.get("injected_at"):
            return run["injected_at"]
        if run["status"] != "running":
            raise EvaluationError(f"injection did not go live: run ended as {run['status']} ({run.get('error')})")
        sleep(0.5)
    raise EvaluationError("injection did not go live within 30s")


def _wait_investigations(cfg: EvalConfig, injected_at: str, sleep=time.sleep) -> dict[str, dict]:
    """Earliest investigation per variant that started after injection. Returns
    when every variant has a *finished* one, or at the timeout with whatever
    exists (a variant that never started is simply absent = undetected)."""
    since = datetime.fromisoformat(injected_at)
    deadline = time.monotonic() + cfg.detect_timeout_seconds
    while True:
        found: dict[str, dict] = {}
        for inv in sorted(clients.investigations_since(cfg, since), key=lambda i: i["started_at"]):
            variant = "kg_on" if inv["kg_enabled"] else "kg_off"
            found.setdefault(variant, inv)
        if all(v in found and found[v].get("finished_at") for v in cfg.variants):
            return found
        if time.monotonic() > deadline:
            return found
        sleep(cfg.poll_interval_seconds)


def run_trial(
    cfg: EvalConfig, scenarios: list[dict], scenario: dict, repeat: int, sleep=time.sleep
) -> list[dict]:
    """One injection of one scenario, scored for every variant. Returns one row
    per variant. Always reverts the fault and stops the workload."""
    wait_quiescent(cfg, sleep)
    seeded = kg.reset_and_seed(cfg, scenarios, scenario)
    workload = Workload(cfg)
    run_id = None
    try:
        workload.start()
        sleep(cfg.baseline_seconds)
        run_id = clients.start_run(cfg, scenario["id"])["run_id"]
        injected_at = _wait_injected(cfg, run_id, sleep)
        logger.info("injected %s at %s; waiting for investigations", scenario["id"], injected_at)
        found = _wait_investigations(cfg, injected_at, sleep)
    finally:
        if run_id:
            clients.abort_run(cfg, run_id)
        workload.stop()

    trial_id = uuid.uuid4().hex[:12]
    rows = []
    for variant in cfg.variants:
        row = score_variant(
            scenario=scenario, injected_at=injected_at, variant=variant, investigation=found.get(variant)
        )
        rows.append(
            {
                "trial_id": trial_id,
                "scenario_id": scenario["id"],
                "repeat": repeat,
                "fault_type": scenario["fault_type"],
                "ground_truth_service": scenario["ground_truth_service"],
                "detector": cfg.detector,
                "kg_history": cfg.kg_history,
                "kg_incidents_seeded": seeded,
                "injection_run_id": run_id,
                "injected_at": injected_at,
                **row,
            }
        )
    return rows

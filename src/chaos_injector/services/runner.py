import asyncio
import logging
import uuid

from opentelemetry import metrics

from chaos_injector.schemas import RunStatus, Scenario
from chaos_injector.services import faults, ground_truth
from chaos_injector.services import scenarios as scenario_service

logger = logging.getLogger(__name__)

_meter = metrics.get_meter(__name__)
_runs_total = _meter.create_counter(
    "chaos_runs_total", description="Chaos scenario runs by outcome"
)
# 1 while a fault is live, 0 otherwise — lets Grafana overlay the injection
# window on service panels.
_fault_active = _meter.create_up_down_counter(
    "chaos_fault_active", description="Whether a chaos fault is currently injected"
)


class RunAlreadyActiveError(Exception):
    pass


class RunNotActiveError(Exception):
    pass


# Only one fault at a time: overlapping injections would make ground truth
# ambiguous, which defeats the point of the evaluation.
_active: tuple[str, asyncio.Task] | None = None


def start_run(scenario: Scenario) -> str:
    global _active
    if _active is not None and not _active[1].done():
        raise RunAlreadyActiveError(_active[0])
    run_id = uuid.uuid4().hex[:12]
    ground_truth.record_started(run_id, scenario)
    _active = (run_id, asyncio.create_task(_execute(run_id, scenario)))
    return run_id


def abort_run(run_id: str) -> None:
    if _active is None or _active[0] != run_id or _active[1].done():
        raise RunNotActiveError(run_id)
    # _execute's `finally` reverts the fault and records the outcome.
    _active[1].cancel()


async def revert_all(scenario: Scenario) -> None:
    """Revert every fault a scenario could have applied, last-applied first.

    Keeps going past a failing revert so one stuck fault doesn't leave the
    others live; raises afterwards if any failed. Safe to call anytime.
    """
    errors = []
    for fault in reversed(scenario.faults):
        try:
            await faults.revert(fault)
        except Exception as exc:
            errors.append(str(exc))
    if errors:
        raise RuntimeError("; ".join(errors))


async def recover_interrupted() -> None:
    """Revert faults left live by a run that never recorded `reverted`.

    Happens when the injector dies mid-run. Only touches scenarios with an
    unfinished run in the ground-truth log — a blanket revert would, e.g.,
    start a container someone stopped on purpose.
    """
    for run in ground_truth.list_runs():
        if run.status != RunStatus.RUNNING:
            continue
        error = "interrupted: injector restarted mid-run"
        try:
            await revert_all(scenario_service.get_scenario(run.scenario_id))
        except Exception as exc:
            error += f"; revert failed: {exc}"
            logger.exception("recovering run %s failed", run.run_id)
        ground_truth.append_event("reverted", run.run_id, status=RunStatus.FAILED.value, error=error)


async def _execute(run_id: str, scenario: Scenario) -> None:
    labels = {"scenario_id": scenario.id, "ground_truth_service": scenario.ground_truth_service}
    status, error = RunStatus.COMPLETED, None
    injected = False
    applying: asyncio.Future | None = None
    try:
        for fault in scenario.faults:
            # Shielded: an abort mid-apply must not leave the Docker call
            # running in the background while the revert races it.
            applying = asyncio.ensure_future(faults.apply(fault))
            await asyncio.shield(applying)
        injected = True
        # Stamped after Toxiproxy/Docker has accepted every fault, i.e. when the
        # fault is actually live — not when the request arrived.
        ground_truth.append_event("injected", run_id)
        _fault_active.add(1, labels)
        logger.info("fault injected run_id=%s scenario=%s", run_id, scenario.id)
        await asyncio.sleep(scenario.duration_seconds)
    except asyncio.CancelledError:
        status = RunStatus.ABORTED
    except Exception as exc:
        status, error = RunStatus.FAILED, str(exc)
        logger.exception("run failed run_id=%s scenario=%s", run_id, scenario.id)
    finally:
        if applying is not None and not applying.done():
            await asyncio.gather(applying, return_exceptions=True)
        try:
            await asyncio.shield(revert_all(scenario))
        except Exception as exc:
            status, error = RunStatus.FAILED, f"revert failed: {exc}"
            logger.exception("revert failed run_id=%s — toxics may still be active", run_id)
        if injected:
            _fault_active.add(-1, labels)
        ground_truth.append_event("reverted", run_id, status=status.value, error=error)
        _runs_total.add(1, {**labels, "status": status.value})
        logger.info("fault reverted run_id=%s status=%s", run_id, status.value)

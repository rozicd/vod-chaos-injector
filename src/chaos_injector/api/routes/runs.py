from fastapi import APIRouter, HTTPException, status

from chaos_injector.schemas import Run
from chaos_injector.services import ground_truth, runner
from chaos_injector.services import scenarios as scenario_service

router = APIRouter(tags=["runs"])


@router.post("/scenarios/{scenario_id}/run", response_model=Run, status_code=status.HTTP_202_ACCEPTED)
async def run_scenario(scenario_id: str) -> Run:
    """Start a scenario; returns immediately. The fault is reverted
    automatically after the scenario's duration (or on abort)."""
    try:
        scenario = scenario_service.get_scenario(scenario_id)
    except scenario_service.ScenarioNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "scenario not found") from exc
    try:
        run_id = runner.start_run(scenario)
    except runner.RunAlreadyActiveError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"run {exc} is still active — one fault at a time"
        ) from exc
    return ground_truth.get_run(run_id)


@router.get("/runs", response_model=list[Run])
def list_runs() -> list[Run]:
    return ground_truth.list_runs()


@router.get("/runs/{run_id}", response_model=Run)
def get_run(run_id: str) -> Run:
    run = ground_truth.get_run(run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    return run


@router.post("/runs/{run_id}/abort", status_code=status.HTTP_202_ACCEPTED)
def abort_run(run_id: str) -> dict:
    try:
        runner.abort_run(run_id)
    except runner.RunNotActiveError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no active run with that id") from exc
    return {"status": "aborting"}

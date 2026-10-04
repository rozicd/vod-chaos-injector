from fastapi import APIRouter, HTTPException, status

from chaos_injector.schemas import Scenario
from chaos_injector.services import scenarios as scenario_service

router = APIRouter(prefix="/scenarios", tags=["scenarios"])


@router.get("", response_model=list[Scenario])
def list_scenarios() -> list[Scenario]:
    return list(scenario_service.load_scenarios().values())


@router.get("/{scenario_id}", response_model=Scenario)
def get_scenario(scenario_id: str) -> Scenario:
    try:
        return scenario_service.get_scenario(scenario_id)
    except scenario_service.ScenarioNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "scenario not found") from exc

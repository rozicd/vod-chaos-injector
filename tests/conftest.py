import pytest

from chaos_injector.config import settings
from chaos_injector.schemas import FaultType, Scenario, Toxic, ToxiproxyFault
from chaos_injector.services import runner


@pytest.fixture(autouse=True)
def ground_truth_file(tmp_path):
    original = settings.ground_truth_path
    settings.ground_truth_path = str(tmp_path / "ground-truth.jsonl")
    runner._active = None
    yield tmp_path / "ground-truth.jsonl"
    settings.ground_truth_path = original


@pytest.fixture
def scenario() -> Scenario:
    return Scenario(
        id="s1",
        name="s1",
        description="d",
        fault_type=FaultType.LATENCY,
        ground_truth_service="catalog-service",
        ground_truth_description="gt",
        duration_seconds=0.05,
        faults=[
            ToxiproxyFault(
                proxy="catalog-service",
                toxic=Toxic(name="t1", type="latency", attributes={"latency": 100}),
            )
        ],
    )

from functools import lru_cache
from pathlib import Path

import yaml

from chaos_injector.config import settings
from chaos_injector.schemas import Scenario


class ScenarioNotFoundError(Exception):
    pass


@lru_cache
def load_scenarios() -> dict[str, Scenario]:
    scenarios: dict[str, Scenario] = {}
    for path in sorted(Path(settings.scenarios_dir).glob("*.yaml")):
        scenario = Scenario.model_validate(yaml.safe_load(path.read_text()))
        if scenario.id in scenarios:
            raise ValueError(f"duplicate scenario id {scenario.id!r} in {path}")
        scenarios[scenario.id] = scenario
    return scenarios


def get_scenario(scenario_id: str) -> Scenario:
    try:
        return load_scenarios()[scenario_id]
    except KeyError as exc:
        raise ScenarioNotFoundError(scenario_id) from exc

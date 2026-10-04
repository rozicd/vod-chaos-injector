import pytest
from pydantic import ValidationError

from chaos_injector.clients import docker as docker_client
from chaos_injector.schemas import DockerFault, FaultType, RunStatus, Scenario
from chaos_injector.services import faults, ground_truth, runner


def test_limit_requires_a_limit_and_other_actions_reject_one():
    with pytest.raises(ValidationError):
        DockerFault(target="x", action="limit")
    with pytest.raises(ValidationError):
        DockerFault(target="x", action="stop", cpus=0.5)
    DockerFault(target="x", action="limit", memory="64m")


@pytest.fixture
def docker_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(docker_client, "apply", lambda *a: calls.append(("apply", *a)))
    monkeypatch.setattr(docker_client, "revert", lambda *a: calls.append(("revert", *a)))
    return calls


def _scenario(*fs, duration=0.05):
    return Scenario(
        id="d1", name="d1", description="d", fault_type=FaultType.CASCADING_FAILURE,
        ground_truth_service="transcoding-service", ground_truth_description="gt",
        duration_seconds=duration, faults=list(fs),
    )


async def test_docker_fault_applied_then_reverted(docker_calls):
    s = _scenario(DockerFault(target="w", action="stop"))
    run_id = runner.start_run(s)
    await runner._active[1]

    assert docker_calls == [("apply", "w", "stop", None, None), ("revert", "w", "stop")]
    assert ground_truth.get_run(run_id).status == RunStatus.COMPLETED


async def test_reverts_in_reverse_order_and_continues_past_a_failure(monkeypatch):
    order = []

    def revert(target, action):
        order.append(target)
        if target == "b":
            raise docker_client.DockerFaultError("boom")

    monkeypatch.setattr(docker_client, "revert", revert)
    s = _scenario(
        DockerFault(target="a", action="pause"),
        DockerFault(target="b", action="pause"),
        DockerFault(target="c", action="pause"),
    )
    with pytest.raises(RuntimeError, match="boom"):
        await runner.revert_all(s)
    assert order == ["c", "b", "a"]  # a still reverted although b failed


async def test_failed_apply_is_recorded_as_failed(monkeypatch):
    def boom(*a):
        raise docker_client.DockerFaultError("no such container")

    monkeypatch.setattr(docker_client, "apply", boom)
    monkeypatch.setattr(docker_client, "revert", lambda *a: None)
    run_id = runner.start_run(_scenario(DockerFault(target="w", action="kill")))
    await runner._active[1]

    run = ground_truth.get_run(run_id)
    assert run.status == RunStatus.FAILED and "no such container" in run.error
    assert run.injected_at is None


async def test_recover_interrupted_reverts_and_closes_unfinished_run(docker_calls, monkeypatch):
    from chaos_injector.services import scenarios as scenario_service

    s = _scenario(DockerFault(target="w", action="pause"))
    monkeypatch.setattr(scenario_service, "get_scenario", lambda _id: s)
    ground_truth.record_started("r1", s)  # started, never reverted: injector died

    await runner.recover_interrupted()

    assert ("revert", "w", "pause") in docker_calls
    run = ground_truth.get_run("r1")
    assert run.status == RunStatus.FAILED and "interrupted" in run.error


async def test_abort_during_apply_waits_for_apply_before_reverting(monkeypatch):
    import asyncio
    import time

    events = []

    def slow_apply(*a):
        time.sleep(0.2)
        events.append("applied")

    monkeypatch.setattr(docker_client, "apply", slow_apply)
    monkeypatch.setattr(docker_client, "revert", lambda *a: events.append("reverted"))
    run_id = runner.start_run(_scenario(DockerFault(target="w", action="stop"), duration=5))
    await asyncio.sleep(0.05)  # apply is in flight
    runner.abort_run(run_id)
    await asyncio.gather(runner._active[1], return_exceptions=True)

    assert events == ["applied", "reverted"]

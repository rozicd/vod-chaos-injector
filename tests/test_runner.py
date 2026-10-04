import asyncio

import pytest
import respx
from httpx import Response

from chaos_injector.config import settings
from chaos_injector.schemas import RunStatus
from chaos_injector.services import ground_truth, runner

BASE = settings.toxiproxy_url


@respx.mock
async def test_run_injects_waits_and_reverts(scenario):
    add = respx.post(f"{BASE}/proxies/catalog-service/toxics").mock(return_value=Response(200))
    remove = respx.delete(f"{BASE}/proxies/catalog-service/toxics/t1").mock(
        return_value=Response(204)
    )

    run_id = runner.start_run(scenario)
    await runner._active[1]

    run = ground_truth.get_run(run_id)
    assert add.call_count == 1 and remove.call_count == 1
    assert run.status == RunStatus.COMPLETED
    assert run.injected_at is not None and run.reverted_at >= run.injected_at
    assert run.ground_truth_service == "catalog-service"


@respx.mock
async def test_second_run_rejected_while_active(scenario):
    scenario.duration_seconds = 5
    respx.post(f"{BASE}/proxies/catalog-service/toxics").mock(return_value=Response(200))
    respx.delete(f"{BASE}/proxies/catalog-service/toxics/t1").mock(return_value=Response(204))

    run_id = runner.start_run(scenario)
    with pytest.raises(runner.RunAlreadyActiveError):
        runner.start_run(scenario)

    runner.abort_run(run_id)
    await asyncio.gather(runner._active[1], return_exceptions=True)


@respx.mock
async def test_abort_reverts_and_marks_aborted(scenario):
    scenario.duration_seconds = 5
    respx.post(f"{BASE}/proxies/catalog-service/toxics").mock(return_value=Response(200))
    remove = respx.delete(f"{BASE}/proxies/catalog-service/toxics/t1").mock(
        return_value=Response(204)
    )

    run_id = runner.start_run(scenario)
    await asyncio.sleep(0.05)  # let injection happen
    runner.abort_run(run_id)
    await asyncio.gather(runner._active[1], return_exceptions=True)

    assert remove.call_count == 1
    assert ground_truth.get_run(run_id).status == RunStatus.ABORTED


@respx.mock
async def test_failed_injection_is_recorded_and_still_reverts(scenario):
    respx.post(f"{BASE}/proxies/catalog-service/toxics").mock(return_value=Response(500))
    remove = respx.delete(f"{BASE}/proxies/catalog-service/toxics/t1").mock(
        return_value=Response(404)
    )

    run_id = runner.start_run(scenario)
    await runner._active[1]

    run = ground_truth.get_run(run_id)
    assert run.status == RunStatus.FAILED
    assert run.injected_at is None  # never went live, so no injection timestamp
    assert remove.call_count == 1

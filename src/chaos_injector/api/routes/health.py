import httpx
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from chaos_injector.clients import docker as docker_client
from chaos_injector.clients.toxiproxy import get_toxiproxy_client

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
def liveness() -> dict:
    return {"status": "ok"}


@router.get("/ready")
async def readiness() -> JSONResponse:
    checks = {"toxiproxy": await _check_toxiproxy(), "docker": docker_client.ping()}
    healthy = all(checks.values())
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "ok" if healthy else "degraded", "checks": checks},
    )


async def _check_toxiproxy() -> bool:
    try:
        return (await get_toxiproxy_client().get("/version")).status_code == 200
    except httpx.HTTPError:
        return False

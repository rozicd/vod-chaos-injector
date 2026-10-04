import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from chaos_injector.api.routes.health import router as health_router
from chaos_injector.api.routes.runs import router as runs_router
from chaos_injector.api.routes.scenarios import router as scenarios_router
from chaos_injector.config import settings
from chaos_injector.services import runner
from chaos_injector.telemetry import setup_telemetry

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # A previous container may have died mid-run, leaving a fault live and
    # the run unfinished in the ground-truth log — revert and close it out.
    try:
        await runner.recover_interrupted()
    except Exception:
        logger.warning("startup recovery failed", exc_info=True)
    yield


app = FastAPI(title=settings.service_name, lifespan=lifespan)

setup_telemetry(app)

app.include_router(health_router)
app.include_router(scenarios_router)
app.include_router(runs_router)

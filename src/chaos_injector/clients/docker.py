from functools import lru_cache

import docker
from docker.errors import DockerException, NotFound
from docker.models.containers import Container

COMPOSE_SERVICE_LABEL = "com.docker.compose.service"
# Allowlist: the injector holds the Docker socket (root-equivalent on the
# host), so it only ever acts on containers that opted in with this label in
# docker-compose.yml. Keeps it away from LocalStack, Grafana, itself, etc.
CHAOS_TARGET_LABEL = "chaos.target=true"

_CPU_PERIOD = 100_000
# The Docker API treats 0 as "leave unchanged", so "unlimited" must be sent
# explicitly: CpuQuota -1, and for memory the largest page-aligned value
# (Memory -1 is rejected; this one becomes `max` in the cgroup).
_UNLIMITED_MEMORY = 9223372036854771712


class DockerFaultError(Exception):
    pass


@lru_cache
def get_docker_client() -> docker.DockerClient:
    return docker.from_env()


def ping() -> bool:
    try:
        return bool(get_docker_client().ping())
    except DockerException:
        return False


def _find(target: str) -> Container:
    containers = get_docker_client().containers.list(
        all=True,
        filters={"label": [f"{COMPOSE_SERVICE_LABEL}={target}", CHAOS_TARGET_LABEL]},
    )
    if len(containers) != 1:
        raise DockerFaultError(
            f"expected exactly one container for compose service {target!r} labelled "
            f"{CHAOS_TARGET_LABEL}, found {len(containers)}"
        )
    return containers[0]


def _update(container: Container, **fields) -> None:
    """POST /containers/{id}/update with an explicit body.

    `container.update()` in the Docker SDK drops falsy values and mishandles
    the sentinels reverting a limit needs, so the body is sent as-is.
    """
    api = container.client.api
    response = api.post(api._url("/containers/{0}/update", container.id), json=fields)
    api._raise_for_status(response)


def apply(target: str, action: str, cpus: float | None, memory: str | None) -> None:
    try:
        container = _find(target)
        if action == "stop":
            # Short grace period: workers here don't handle SIGTERM, so the
            # default 10s would just delay the SIGKILL.
            container.stop(timeout=2)
        elif action == "kill":
            container.kill()
        elif action == "pause":
            container.pause()
        elif action == "limit":
            fields: dict = {}
            if cpus is not None:
                fields.update(CpuPeriod=_CPU_PERIOD, CpuQuota=int(cpus * _CPU_PERIOD))
            if memory is not None:
                # memswap must move with memory, or Docker rejects the update.
                limit = docker.utils.parse_bytes(memory)
                fields.update(Memory=limit, MemorySwap=limit)
            _update(container, **fields)
        else:
            raise DockerFaultError(f"unknown docker action {action!r}")
    except DockerException as exc:
        raise DockerFaultError(f"{action} {target!r} failed: {exc}") from exc


def revert(target: str, action: str) -> None:
    """Idempotent: return the container to running, unpaused and unlimited."""
    try:
        container = _find(target)
        container.reload()
        if action == "pause":
            if container.status == "paused":
                container.unpause()
        elif action in ("stop", "kill"):
            if container.status != "running":
                container.start()
        elif action == "limit":
            _update(container, CpuPeriod=_CPU_PERIOD, CpuQuota=-1)
            # Memory and swap move together (see apply); a MemorySwap of -1
            # here is rejected by runc once Memory is raised. Swap ends up
            # capped at the same "unlimited" value, i.e. no swap beyond RAM.
            _update(container, Memory=_UNLIMITED_MEMORY, MemorySwap=_UNLIMITED_MEMORY)
            # A memory limit can crash-loop the container; make sure it's up.
            if container.status != "running":
                container.start()
    except NotFound as exc:
        raise DockerFaultError(f"container for {target!r} disappeared: {exc}") from exc
    except DockerException as exc:
        raise DockerFaultError(f"reverting {action} on {target!r} failed: {exc}") from exc

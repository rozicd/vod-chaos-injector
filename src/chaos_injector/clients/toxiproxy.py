from functools import lru_cache

import httpx

from chaos_injector.config import settings
from chaos_injector.schemas import Toxic


class ToxiproxyError(Exception):
    pass


@lru_cache
def get_toxiproxy_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=settings.toxiproxy_url, timeout=settings.toxiproxy_timeout_seconds
    )


async def add_toxic(proxy: str, toxic: Toxic) -> None:
    try:
        response = await get_toxiproxy_client().post(
            f"/proxies/{proxy}/toxics", json=toxic.model_dump()
        )
    except httpx.HTTPError as exc:
        raise ToxiproxyError(f"toxiproxy unreachable: {exc}") from exc
    if response.status_code != 200:
        raise ToxiproxyError(
            f"adding toxic {toxic.name!r} to {proxy!r} failed: "
            f"{response.status_code} {response.text}"
        )


async def remove_toxic(proxy: str, toxic_name: str) -> None:
    """Idempotent: a toxic that's already gone (404) is the desired end state."""
    try:
        response = await get_toxiproxy_client().delete(f"/proxies/{proxy}/toxics/{toxic_name}")
    except httpx.HTTPError as exc:
        raise ToxiproxyError(f"toxiproxy unreachable: {exc}") from exc
    if response.status_code not in (204, 404):
        raise ToxiproxyError(
            f"removing toxic {toxic_name!r} from {proxy!r} failed: "
            f"{response.status_code} {response.text}"
        )

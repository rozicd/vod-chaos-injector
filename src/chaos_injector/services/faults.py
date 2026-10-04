import asyncio

from chaos_injector.clients import docker as docker_client
from chaos_injector.clients import toxiproxy
from chaos_injector.schemas import Fault, ToxiproxyFault


async def apply(fault: Fault) -> None:
    if isinstance(fault, ToxiproxyFault):
        await toxiproxy.add_toxic(fault.proxy, fault.toxic)
    else:
        await asyncio.to_thread(
            docker_client.apply, fault.target, fault.action, fault.cpus, fault.memory
        )


async def revert(fault: Fault) -> None:
    if isinstance(fault, ToxiproxyFault):
        await toxiproxy.remove_toxic(fault.proxy, fault.toxic.name)
    else:
        await asyncio.to_thread(docker_client.revert, fault.target, fault.action)

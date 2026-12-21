"""Private IPv4 listener, discovered via the Pi's existing Avahi daemon."""

import asyncio
import contextlib
import json
import logging
import socket
import subprocess
from dataclasses import dataclass
from ipaddress import IPv4Interface, IPv4Network, ip_address

import uvicorn
from fastapi import FastAPI

LOGGER = logging.getLogger(__name__)
PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


@dataclass(frozen=True)
class Lan:
    index: int
    interface: IPv4Interface

    def allows(self, host: str) -> bool:
        return ip_address(host) in self.interface.network


def detect_lan() -> Lan | None:
    result = subprocess.run(
        ["ip", "-j", "-4", "addr", "show", "up"], capture_output=True, check=True, timeout=2
    )
    for link in sorted(json.loads(result.stdout), key=lambda x: not x["ifname"].startswith("wl")):
        if not link["ifname"].startswith(("wl", "eth", "en")):
            continue
        for item in link["addr_info"]:
            interface = IPv4Interface(f"{item['local']}/{item['prefixlen']}")
            if any(interface.network.subnet_of(network) for network in PRIVATE):
                return Lan(link["ifindex"], interface)
    return None


async def advertise(lan: Lan, port: int):
    from dbus_fast import BusType
    from dbus_fast.aio import MessageBus

    name = "org.freedesktop.Avahi"
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        root = bus.get_proxy_object(name, "/", await bus.introspect(name, "/"))
        server = root.get_interface(name + ".Server")
        path = await server.call_entry_group_new()
        group = bus.get_proxy_object(name, path, await bus.introspect(name, path)).get_interface(
            name + ".EntryGroup"
        )
        host = await server.call_get_host_name_fqdn()
        await group.call_add_service(
            lan.index,
            0,
            0,
            "Pi Jukebox on " + host,
            "_pi-jukebox._tcp",
            "",
            "",
            port,
            [b"v=1", b"path=/v1/ws", b"auth=token"],
        )
        await group.call_commit()
        for _ in range(20):
            state = await group.call_get_state()
            if state == 2:  # AVAHI_ENTRY_GROUP_ESTABLISHED
                break
            if state in (3, 4):
                raise RuntimeError("Avahi service name collision or registration failure")
            await asyncio.sleep(0.1)
        else:
            raise TimeoutError("Avahi registration not confirmed")
        return bus, host
    except BaseException:
        bus.disconnect()
        raise


class Listener(uvicorn.Server):
    def capture_signals(self):
        # Only the parent application server owns process signals.
        return contextlib.nullcontext()


class Network:
    def __init__(self, app: FastAPI, port: int):
        self.app = app
        self.port = port
        self.lan: Lan | None = None
        self.host: str | None = None
        self.changed = asyncio.Event()
        self.enabled = False

    async def wait(self, timeout: float | None = None):
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.changed.wait(), timeout)
        self.changed.clear()

    async def run(self):
        while True:
            if not self.enabled:
                await self.wait()
                continue
            try:
                lan = await asyncio.to_thread(detect_lan)
                if lan and self.enabled:
                    await self.serve(lan)
                    continue
            except Exception:
                LOGGER.exception("Device listener unavailable, retrying")
            await self.wait(10)

    async def serve(self, lan: Lan):
        config = uvicorn.Config(
            self.app,
            log_config=None,
            lifespan="off",
            proxy_headers=False,
            access_log=False,
            ws_max_size=2048,
            ws_max_queue=4,
            ws_per_message_deflate=False,
            ws_ping_interval=15,
            ws_ping_timeout=10,
            timeout_graceful_shutdown=3,
            limit_concurrency=32,
            timeout_keep_alive=3,
        )
        server = Listener(config)
        bus = None
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((str(lan.interface.ip), self.port))
            sock.setblocking(False)
            serving = asyncio.create_task(server.serve(sockets=[sock]))
            try:
                while not server.started and not serving.done():
                    await asyncio.sleep(0.05)
                self.lan = lan
                while self.enabled and not serving.done():
                    if bus is None or not bus.connected:
                        try:
                            bus, self.host = await asyncio.wait_for(advertise(lan, self.port), 3)
                        except Exception:
                            self.host = None
                            LOGGER.warning(
                                "Avahi discovery unavailable. Use the device IP.", exc_info=True
                            )
                    await self.wait(12)
                    if not self.enabled or await asyncio.to_thread(detect_lan) != lan:
                        break
            finally:
                self.lan = self.host = None
                if bus:
                    bus.disconnect()
                server.should_exit = True
                await serving

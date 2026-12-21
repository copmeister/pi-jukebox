"""Loopback-only management and player bridge. The LAN app has its own route table."""

import asyncio
import contextlib
import logging
import os
import re
import secrets
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse
from starlette.requests import HTTPConnection

from pi_jukebox.api.catalogue import get_artwork
from pi_jukebox.external.network import Network
from pi_jukebox.external.protocol import DeviceHub

router = APIRouter(prefix="/api/devices")
LOGGER = logging.getLogger(__name__)


def local(connection: HTTPConnection) -> bool:
    host = connection.headers.get("host", "")
    return bool(
        connection.client
        and connection.client.host in ("127.0.0.1", "::1")
        and re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d+)?", host)
        and connection.headers.get("origin") == "http://" + host
    )


@router.websocket("/player")
async def player(socket: WebSocket):
    if not local(socket):
        await socket.close()
        return
    await socket.app.state.devices.hub.kiosk(socket)


@router.post("/{action}")
async def manage(action: Literal["status", "enable", "rotate", "disable"], request: Request):
    if not local(request) or request.headers.get("x-jukebox") != "touchscreen":
        raise HTTPException(403)
    devices = request.app.state.devices
    try:
        if action != "status":
            devices.configure(action)
    except OSError as exc:
        raise HTTPException(503, "Unable to save device settings.") from exc
    return JSONResponse(devices.status(), headers={"Cache-Control": "no-store"})


class Devices:
    def __init__(self, application: FastAPI):
        state = application.state
        settings = state.settings
        self.path = settings.data_directory / "external-device.key"
        self.hub = DeviceHub(
            state.visualiser_service,
            settings.external_analysis_enabled and settings.visualiser_enabled,
        )
        lan = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
        lan.state.settings = settings
        lan.state.catalogue = state.catalogue
        self.network = Network(lan, settings.external_port)
        self.task = None

        def allowed(client: HTTPConnection):
            interface = self.network.lan
            return bool(
                self.network.enabled
                and interface
                and client.client
                and interface.allows(client.client.host)
            )

        @lan.get("/")
        async def simulator(request: Request):
            if not allowed(request):
                raise HTTPException(403)
            return FileResponse(
                Path(__file__).with_name("simulator.html"),
                headers={
                    "Cache-Control": "no-store",
                    "X-Frame-Options": "DENY",
                    "Content-Security-Policy": (
                        "default-src 'none'; style-src 'unsafe-inline'; "
                        "script-src 'unsafe-inline'; img-src blob: data:; "
                        "connect-src 'self' ws:; frame-ancestors 'none'"
                    ),
                },
            )

        @lan.get("/v1/artwork/{artwork_id}")
        def artwork(artwork_id: int, request: Request):
            auth = request.headers.get("authorization", "")
            if (
                not allowed(request)
                or not auth.startswith("Bearer ")
                or not self.hub.valid(auth[7:])
            ):
                raise HTTPException(401)
            if self.hub.state.get("playback", {}).get("artwork") != f"/v1/artwork/{artwork_id}":
                raise HTTPException(404)
            response = get_artwork(artwork_id, request)
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response

        @lan.websocket("/v1/ws")
        async def ws(socket: WebSocket):
            if not allowed(socket) or socket.headers.get("origin") not in (
                None,
                "http://" + socket.headers.get("host", ""),
            ):
                await socket.close()
                return
            await self.hub.connect(socket)

    def start(self):
        try:
            if self.path.is_file() and not self.path.is_symlink():
                token = self.path.read_text(encoding="ascii")
                if re.fullmatch("[a-f0-9]{24}", token):
                    self.hub.token = token
                    self.network.enabled = True
        except (OSError, UnicodeError):
            LOGGER.warning("Device access key unavailable, LAN disabled.")
        self.task = asyncio.create_task(self.network.run())

    async def stop(self):
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task

    def configure(self, action: str):
        if action == "disable":
            self.path.unlink(missing_ok=True)
            self.hub.token = None
        elif not self.hub.token or action == "rotate":
            token = secrets.token_hex(12)
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as output:
                output.write(token.encode("ascii"))
            try:
                os.replace(output.name, self.path)
            finally:
                Path(output.name).unlink(missing_ok=True)
            self.hub.token = token
        self.network.enabled = bool(self.hub.token)
        self.network.changed.set()

    def status(self):
        lan = self.network.lan
        port = self.network.port
        return {
            "enabled": self.network.enabled,
            "token": self.hub.token,
            "analysis": self.hub.analysis,
            "url": f"http://{lan.interface.ip}:{port}/" if lan else None,
            "mdns": f"http://{self.network.host}:{port}/" if self.network.host else None,
        }

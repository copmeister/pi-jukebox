"""Version 1 external-device sessions. Only the loopback kiosk can publish state."""

import asyncio
import contextlib
import json
import secrets
import time
from typing import Literal

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from pi_jukebox.external.analysis import RESOLUTIONS
from pi_jukebox.visualiser.service import VisualiserService

STATE = ("playback", "queue", "bluetooth", "speaker")
AUDIO = ("levels", "spectrum", "beat")
MAX_CLIENTS = 8


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Subscription(Message):
    type: Literal["subscribe"]
    topics: list[
        Literal["playback", "queue", "bluetooth", "speaker", "levels", "spectrum", "beat"]
    ] = Field(max_length=7)
    hz: int = Field(default=10, ge=1, le=30)
    bands: Literal[8, 16, 32, 64] = 16


class Command(Message):
    type: Literal["command"]
    id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,40}$")
    name: Literal[
        "play",
        "pause",
        "toggle",
        "stop",
        "next",
        "previous",
        "seek",
        "volume",
        "volume_up",
        "volume_down",
        "mute",
        "unmute",
        "source",
    ]
    value: float | str | None = None
    station: str | None = Field(default=None, pattern=r"^[a-z0-9-]{1,50}$")

    @model_validator(mode="after")
    def arguments(self):
        if self.name == "source":
            if self.value not in ("local", "radio", "bluetooth") or (self.value == "radio") != bool(
                self.station
            ):
                raise ValueError("Select local, bluetooth or radio with station.")
        elif self.station is not None:
            raise ValueError("Station is only valid with a radio source.")
        elif self.name in ("volume", "seek"):
            if not isinstance(self.value, float) or not 0 <= self.value <= (
                1 if self.name == "volume" else 86400
            ):
                raise ValueError("Invalid volume or seek position.")
        elif self.value is not None:
            raise ValueError("Unexpected value.")
        return self


def now_ms() -> int:
    return time.time_ns() // 1_000_000


async def send(socket: WebSocket, payload: dict) -> None:
    await asyncio.wait_for(socket.send_json({"v": 1, "time_ms": now_ms(), **payload}), 2)


def error(code: str, identifier=None) -> dict:
    return {"type": "error", "id": identifier, "code": code}


def parse(packet: dict) -> dict:
    text = packet.get("text")
    if packet["type"] == "websocket.disconnect":
        raise WebSocketDisconnect()
    if not text or len(text) > 2048:
        raise ValueError()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError()
    return data


class DeviceHub:
    def __init__(self, visualiser: VisualiserService, analysis: bool):
        self.visualiser = visualiser
        self.analysis = analysis
        self.token: str | None = None
        self.connections = 0
        self.clients = 0
        self.player: WebSocket | None = None
        self.state: dict = {}
        self.pending: dict[str, asyncio.Future] = {}
        self.command_lock = asyncio.Lock()

    def valid(self, token: object) -> bool:
        return bool(
            self.token
            and isinstance(token, str)
            and token.isascii()
            and secrets.compare_digest(self.token, token)
        )

    async def kiosk(self, ws: WebSocket) -> None:
        if self.player:
            await ws.close()
            return
        await ws.accept()
        self.player = ws
        try:
            await send(ws, {"type": "watch", "active": bool(self.clients)})
            while True:
                data = await ws.receive_json()
                if data["type"] == "state" and self.clients:
                    self.state = {k: data[k] for k in STATE}
                if data["type"] == "result":
                    future = self.pending.get(data["id"])
                    if future and not future.done():
                        future.set_result(data.get("error"))
        except (WebSocketDisconnect, ValueError, KeyError, TypeError, TimeoutError):
            pass
        finally:
            self.player = None
            self.state = {}
            for future in self.pending.values():
                if not future.done():
                    future.set_result("player_offline")

    async def watch(self, active: bool) -> None:
        if not active:
            self.state = {}
        if self.player:
            try:
                await send(self.player, {"type": "watch", "active": active})
            except (WebSocketDisconnect, RuntimeError, TimeoutError, OSError):
                self.state = {}

    async def command(self, command: Command) -> dict:
        if not self.player or not self.state:
            return error("player_offline", command.id)
        if command.name not in self.state["playback"]["controls"]:
            return error("unsupported", command.id)
        if self.command_lock.locked():
            return error("busy", command.id)
        async with self.command_lock:
            key = secrets.token_hex(8)
            self.pending[key] = future = asyncio.get_running_loop().create_future()
            try:
                await send(self.player, {**command.model_dump(), "id": key})
                result = await asyncio.wait_for(future, 4)
                if result:
                    return error(result, command.id)
                return {"type": "ack", "id": command.id}
            except (WebSocketDisconnect, TimeoutError, OSError, RuntimeError):
                return error("player_timeout", command.id)
            finally:
                self.pending.pop(key, None)

    async def connect(self, ws: WebSocket) -> None:
        if self.connections >= MAX_CLIENTS or not self.token:
            await ws.close()
            return
        self.connections += 1
        session = None
        try:
            await ws.accept()
            try:
                auth = parse(await asyncio.wait_for(ws.receive(), 5))
                if (
                    auth.get("type") != "auth"
                    or type(auth.get("v")) is not int
                    or auth.get("v") != 1
                    or not self.valid(auth.get("token"))
                ):
                    raise ValueError()
            except (ValueError, TimeoutError, RecursionError):
                # Bound rapid invalid handshakes within the shared connection cap.
                await asyncio.sleep(0.25)
                await ws.close(code=4401)
                return
            session = Session(self, ws)
            self.clients += 1
            if not self.state:
                await self.watch(True)
                for _ in range(20):
                    if self.state or not self.player:
                        break
                    await asyncio.sleep(0.025)
            if self.valid(session.token):
                await session.run()
            else:
                await ws.close(code=4401)
        except (WebSocketDisconnect, OSError):
            pass
        except TimeoutError:
            with contextlib.suppress(RuntimeError, WebSocketDisconnect, TimeoutError, OSError):
                await asyncio.wait_for(ws.close(code=1013), 1)
        finally:
            self.connections -= 1
            if session:
                self.clients -= 1
                if not self.clients:
                    await self.watch(False)


class Session:
    def __init__(self, hub: DeviceHub, ws: WebSocket):
        self.hub, self.ws = hub, ws
        self.token = hub.token
        self.sub = Subscription(type="subscribe", topics=list(STATE))
        self.last: dict = {}
        self.last_audio = None
        self.monitoring = False

    async def subscribe(self, sub: Subscription) -> None:
        self.sub = sub
        enabled = self.hub.analysis and bool(set(sub.topics).intersection(AUDIO))
        if enabled and not self.monitoring:
            self.hub.visualiser.subscribe(display=True)
            self.monitoring = True
        elif not enabled and self.monitoring:
            self.monitoring = False
            await asyncio.to_thread(self.hub.visualiser.unsubscribe, display=True)
        self.last_audio = None
        await send(self.ws, {**sub.model_dump(), "type": "subscribed"})
        await self.publish(snapshot=True)

    async def publish(self, snapshot=False) -> None:
        state = self.hub.state
        current = {
            "online": bool(state),
            **{k: state.get(k) for k in STATE if k in self.sub.topics},
        }
        delta = {k: v for k, v in current.items() if k not in self.last or self.last[k] != v}
        if snapshot or delta:
            await send(
                self.ws,
                {
                    "type": "snapshot" if snapshot else "state",
                    "data": current if snapshot else delta,
                },
            )
        self.last = current
        if not set(self.sub.topics).intersection(AUDIO):
            return
        frame = self.hub.visualiser.analysis() if self.monitoring else {"status": "disabled"}
        sequence = frame.get("time_ms", frame["status"])
        if sequence == self.last_audio:
            return
        self.last_audio = sequence
        payload = {"type": "audio", "status": frame["status"]}
        if frame["status"] == "ready":
            payload["time_ms"] = frame["time_ms"]
            if "levels" in self.sub.topics:
                payload["levels"] = {key: frame[key] for key in ("mix", "left", "right")}
            if "spectrum" in self.sub.topics:
                payload["spectrum"] = frame["spectrum"][self.sub.bands]
            if "beat" in self.sub.topics:
                payload["beat"] = {key: frame[key] for key in ("onset_ms", "bpm", "confidence")}
        await send(self.ws, payload)

    async def handle(self, packet: dict) -> None:
        data = {}
        try:
            data = parse(packet)
            match data.get("type"):
                case "subscribe":
                    await self.subscribe(Subscription.model_validate(data))
                    return
                case "command":
                    reply = await self.hub.command(Command.model_validate(data))
                case "ping":
                    reply = {"type": "pong"}
                case _:
                    reply = error("unknown_message")
        except (ValueError, ValidationError, RecursionError):
            identifier = data.get("id")
            reply = error(
                "invalid_request",
                identifier
                if isinstance(identifier, str) and identifier.isascii() and len(identifier) <= 40
                else None,
            )
        await send(self.ws, reply)

    async def run(self) -> None:
        settings = self.hub.visualiser.settings
        await send(
            self.ws,
            {
                "type": "hello",
                "bands": RESOLUTIONS,
                "min_hz": settings.visualiser_min_frequency,
                "max_hz": settings.visualiser_max_frequency,
                "floor_db": settings.visualiser_quiet_threshold_db,
                "ceiling_db": settings.visualiser_headroom_db,
                "max_rate": 30,
            },
        )
        try:
            await self.subscribe(self.sub)
            deadline = window = time.monotonic()
            count = 0
            while self.hub.valid(self.token):
                now = time.monotonic()
                if now >= deadline:
                    await self.publish()
                    deadline = now + 1 / self.sub.hz
                try:
                    packet = await asyncio.wait_for(
                        self.ws.receive(), max(0.001, deadline - time.monotonic())
                    )
                except TimeoutError:
                    continue
                if not self.hub.valid(self.token):
                    break
                if time.monotonic() - window >= 1:
                    count, window = 0, time.monotonic()
                count += 1
                if count > 20:
                    await send(self.ws, error("rate_limit"))
                    await self.ws.close(code=4429)
                    return
                await self.handle(packet)
            await self.ws.close(code=4401)
        finally:
            if self.monitoring:
                await asyncio.to_thread(self.hub.visualiser.unsubscribe, display=True)

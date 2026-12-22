"""Stateful, race-safe policy for the isolated BlueZ helper."""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic
from typing import Protocol

from pi_jukebox.bluetooth.adapter import BluezDevice, BluezSnapshot, public_device_id
from pi_jukebox.bluetooth.models import (
    BluetoothDevice,
    BluetoothPairingRequest,
    BluetoothPlaybackState,
    BluetoothStatus,
    NearbySource,
)

LOGGER = logging.getLogger(__name__)


def connection_error(exc: Exception) -> str:
    reason = str(exc).lower()
    if "key-missing" in reason or "authentication" in reason:
        return (
            "The pairing key no longer matches. Start Bluetooth on the source, then use Pair Again."
        )
    if "page-timeout" in reason or isinstance(exc, TimeoutError):
        return "No reply. Start Bluetooth on the source, then try Connect or Search."
    if "refused" in reason:
        return "Connection refused. Disconnect other receivers and start Bluetooth on the source."
    return "Connection failed. Start Bluetooth on the source and try Search again."


class AdapterControl(Protocol):
    async def listen(self, enabled: bool) -> None: ...
    async def discover(self, enabled: bool) -> None: ...
    async def pair(self, path: str) -> None: ...

    def set_authorizer(
        self, authorize: Callable[[str, str, str | None], Awaitable[bool]]
    ) -> None: ...

    async def initialize(self, alias: str, pairing_timeout_seconds: int) -> None: ...

    async def close(self) -> None: ...

    async def set_pairing(self, enabled: bool, timeout_seconds: int) -> None: ...

    async def snapshot(self) -> BluezSnapshot: ...

    async def device_name(self, path: str) -> str: ...

    async def set_trusted(self, path: str, trusted: bool) -> None: ...

    async def connect(self, path: str) -> None: ...

    async def wait_for_audio_transport(self, path: str) -> bool: ...

    async def disconnect(self, path: str) -> None: ...

    async def forget(self, path: str) -> None: ...


class BluetoothConflict(RuntimeError):
    """A requested action is unsafe for the broker's current state."""


@dataclass(slots=True)
class PendingAuthorization:
    request: BluetoothPairingRequest
    device_path: str
    decision: asyncio.Future[bool]


class BluetoothBroker:
    def __init__(
        self,
        adapter: AdapterControl,
        *,
        alias: str = "Pi Jukebox",
        pairing_timeout_seconds: int = 120,
    ) -> None:
        self.adapter = adapter
        self.alias = alias
        self.pairing_timeout_seconds = pairing_timeout_seconds
        self.mode_active = False
        self.pairing_deadline = 0.0
        self.pending: PendingAuthorization | None = None
        self.approved_paths: dict[str, float] = {}
        self.active_device_path: str | None = None
        self._pairing_timer: asyncio.Task[None] | None = None
        self.searching = False
        self.action_error: str | None = None
        self.selected: BluezDevice | None = None
        self.probe_address: str | None = None
        self._attempt: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self.adapter.set_authorizer(self.authorize)

    async def _stop_search(self) -> None:
        if self.searching:
            self.searching = False
            await self.adapter.discover(False)

    def _cancel_attempt(self) -> None:
        if self._attempt:
            self._attempt.cancel()
            self._attempt = None
        self.selected = None
        self.probe_address = None
        self.action_error = None

    @staticmethod
    def _eligible(device: BluezDevice) -> bool:
        return (
            device.nearby
            and not device.connected
            and (device.audio_source_capable or device.transmitter)
        )

    async def probe(self, device_id: str) -> BluetoothStatus:
        async with self._lock:
            snapshot = await self.adapter.snapshot()
            device = next((d for d in snapshot.devices if d.id == device_id), None)
            if self.pending or self.selected or not device or device.connected:
                raise BluetoothConflict("Select an available audio source.")
            saved = device.paired and device.trusted and device.audio_source_capable
            if not saved and not (
                self.searching and self._remaining_seconds() and self._eligible(device)
            ):
                raise BluetoothConflict("Search again and select a nearby audio source.")
            if any(d.connected and d.audio_source_capable for d in snapshot.devices):
                raise BluetoothConflict("Disconnect the current audio source before pairing.")
            if saved and not self._remaining_seconds():
                await self._open_window(False)
            await self._stop_search()
            self.selected = device
            self.action_error = None
            if device.paired or device.transmitter:
                # Paired Device1.Pair returns AlreadyExists. A service query lets
                # the transmitter initiate its own confirmed bond renewal.
                self.probe_address = device.path.rsplit("/dev_", 1)[-1].replace("_", ":")
            else:
                self._attempt = asyncio.create_task(self._pair_selected(device))
        return await self.status()

    async def _pair_selected(self, device: BluezDevice) -> None:
        try:
            async with asyncio.timeout(55):
                await self.adapter.pair(device.path)
            async with self._lock:
                # The Pair button itself authorizes this exact outgoing choice.
                # BlueZ may omit an agent callback for outgoing Just Works.
                if self.selected == device and self._remaining_seconds() and not self.pending:
                    self.approved_paths[device.path] = monotonic() + 30
                    await self._finish_window()
        except Exception as exc:
            async with self._lock:
                if self.selected == device:
                    self.action_error = connection_error(exc)
                    await self._finish_window()

    async def _finish_window(self) -> None:
        self.pairing_deadline = 0
        self._cancel_timer()
        self._reject_pending()
        await self._stop_search()
        self.selected = None
        self.probe_address = None
        await self.adapter.set_pairing(False, self.pairing_timeout_seconds)

    async def _connect_selected(self, device: BluezDevice) -> None:
        try:
            async with asyncio.timeout(18):
                await self.adapter.connect(device.path)
                if not await self.adapter.wait_for_audio_transport(device.path):
                    snapshot = await self.adapter.snapshot()
                    if not any(d.path == device.path and d.connected for d in snapshot.devices):
                        self.action_error = (
                            "The source disconnected. Start Bluetooth and try Pair Again."
                        )
        except Exception as exc:
            self.action_error = connection_error(exc)
        finally:
            if self._attempt is asyncio.current_task():
                self._attempt = None
                self.selected = None

    async def start(self) -> None:
        await self.adapter.initialize(self.alias, self.pairing_timeout_seconds)
        await self._deactivate_locked()

    async def close(self) -> None:
        async with self._lock:
            try:
                await self._deactivate_locked()
            finally:
                await self.adapter.close()

    def _cancel_timer(self) -> None:
        if self._pairing_timer is not None:
            if self._pairing_timer is not asyncio.current_task():
                self._pairing_timer.cancel()
            self._pairing_timer = None

    def _reject_pending(self) -> None:
        if self.pending is not None and not self.pending.decision.done():
            self.pending.decision.set_result(False)
        self.pending = None

    async def _pairing_timeout(self) -> None:
        try:
            await asyncio.sleep(self.pairing_timeout_seconds)
            async with self._lock:
                self._cancel_attempt()
                self.action_error = (
                    "Pairing timed out. Start Bluetooth on the source and try again."
                )
                await self._finish_window()
        except asyncio.CancelledError:
            return
        finally:
            if self._pairing_timer is asyncio.current_task():
                self._pairing_timer = None

    async def _deactivate_locked(self) -> None:
        self.mode_active = False
        self.approved_paths.clear()
        self.active_device_path = None
        self._cancel_attempt()
        await self.adapter.listen(False)
        await self._finish_window()
        snapshot = await self.adapter.snapshot()
        for device in snapshot.devices:
            if device.audio_source_capable and device.connected:
                await self.adapter.disconnect(device.path)

    async def authorize(self, device_path: str, kind: str, passkey: str | None) -> bool:
        async with self._lock:
            if kind == "cancel":
                LOGGER.info("Pairing cancelled by BlueZ")
                if self.pending:
                    self._cancel_attempt()
                    self.action_error = (
                        "The source cancelled pairing. Start a new search and accept promptly."
                    )
                    await self._finish_window()
                return False
            snapshot = await self.adapter.snapshot()
            existing = next(
                (device for device in snapshot.devices if device.path == device_path), None
            )
            identifier = public_device_id(device_path)
            if self.mode_active and kind == "service":
                if self.approved_paths.get(device_path, 0) > monotonic() or (
                    existing
                    and existing.paired
                    and existing.trusted
                    and existing.audio_source_capable
                ):
                    return True
                kind = "authorize"
            if kind == "authorize" and self.approved_paths.get(device_path, 0) > monotonic():
                return self.mode_active
            if self.selected and self.selected.path != device_path:
                return False
            remaining = self._remaining_seconds()
            if not self.mode_active or remaining <= 0:
                LOGGER.warning("Rejected %s for %s outside pairing window", kind, identifier)
                return False
            if self.pending is not None:
                if (
                    self.pending.device_path == device_path
                    and self.pending.request.kind == kind
                    and self.pending.request.passkey == passkey
                ):
                    decision = self.pending.decision
                else:
                    return False
            else:
                LOGGER.info("Awaiting touchscreen approval for %s (%s)", identifier, kind)
                request = BluetoothPairingRequest(
                    id=secrets.token_hex(12),
                    device_id=public_device_id(device_path),
                    device_name=(
                        existing.name if existing else await self.adapter.device_name(device_path)
                    ),
                    kind=kind,
                    passkey=passkey,
                )
                decision = asyncio.get_running_loop().create_future()
                self.pending = PendingAuthorization(request, device_path, decision)
        try:
            accepted = await asyncio.wait_for(
                asyncio.shield(decision), timeout=max(1, min(60, remaining))
            )
        except TimeoutError:
            accepted = False
        async with self._lock:
            if self.pending is None or self.pending.decision is not decision:
                return accepted and self.approved_paths.get(device_path, 0) > monotonic()
            self.pending = None
            accepted = accepted and self.mode_active and monotonic() < self.pairing_deadline
            LOGGER.info("Pairing decision for %s: accepted=%s", identifier, accepted)
            if accepted:
                # Bound the grace period for SDP discovery and the follow-up service request.
                self.approved_paths[device_path] = monotonic() + 30
                await self._finish_window()
            elif self.selected:
                self._cancel_attempt()
                await self._finish_window()
            return accepted

    def _remaining_seconds(self) -> int:
        if self.pairing_deadline <= 0:
            return 0
        return max(
            0, min(self.pairing_timeout_seconds, int(self.pairing_deadline - monotonic() + 0.999))
        )

    async def _snapshot_and_reconcile(self) -> BluezSnapshot:
        snapshot = await self.adapter.snapshot()
        for path, deadline in list(self.approved_paths.items()):
            if deadline <= monotonic():
                LOGGER.warning(
                    "No confirmed A2DP pairing for %s before timeout", public_device_id(path)
                )
                del self.approved_paths[path]
                self.action_error = (
                    "No compatible Bluetooth audio source was confirmed. Try Search again."
                )
        for device in snapshot.devices:
            if device.path in self.approved_paths and device.audio_source_capable and device.paired:
                if not device.trusted:
                    await self.adapter.set_trusted(device.path, True)
                del self.approved_paths[device.path]
                LOGGER.info("Approved paired A2DP source %s", device.id)
                # Allow the transmitter to reopen its own link after SDP.
                if not device.connected and not device.transmitter and not device.audio_playing:
                    self.selected = device
                    self._attempt = asyncio.create_task(self._connect_selected(device))
                snapshot = await self.adapter.snapshot()
                break

        # BlueZ can report Connected before the agent has made its decision.
        # Never promote such a link to the active playback source.
        for device in snapshot.devices:
            if (
                device.connected
                and device.audio_source_capable
                and not (device.paired and device.trusted)
                and not self._remaining_seconds()
                and device.path not in self.approved_paths
            ):
                LOGGER.warning("Disconnecting unapproved audio source %s", device.id)
                await self.adapter.disconnect(device.path)
                snapshot = await self.adapter.snapshot()
        connected = [
            device
            for device in snapshot.devices
            if device.audio_source_capable and device.connected and device.paired and device.trusted
        ]
        if not self.mode_active:
            self.active_device_path = None
            for device in connected:
                await self.adapter.disconnect(device.path)
            if connected:
                snapshot = await self.adapter.snapshot()
        elif connected:
            winner = next(
                (device for device in connected if device.path == self.active_device_path),
                None,
            )
            if winner is None:
                winner = min(connected, key=lambda item: (not item.audio_playing, item.path))
            self.active_device_path = winner.path
            extras = [device for device in connected if device.path != winner.path]
            for device in extras:
                await self.adapter.disconnect(device.path)
            if extras:
                snapshot = await self.adapter.snapshot()
        else:
            self.active_device_path = None
        return snapshot

    @staticmethod
    def _public_devices(snapshot: BluezSnapshot) -> list[BluetoothDevice]:
        visible = [
            device
            for device in snapshot.devices
            if device.audio_source_capable and (device.paired or device.trusted or device.connected)
        ]
        visible.sort(key=lambda item: (not item.connected, item.name.casefold(), item.id))
        return [
            BluetoothDevice(
                id=device.id,
                name=device.name,
                paired=device.paired,
                trusted=device.trusted,
                connected=device.connected,
                audio_playing=device.audio_playing,
                track=device.track
                if device.connected and device.trusted and device.paired
                else None,
            )
            for device in visible
        ]

    async def status(self) -> BluetoothStatus:
        async with self._lock:
            snapshot = await self._snapshot_and_reconcile()
            devices = self._public_devices(snapshot)
            active_id = next(
                (item.id for item in snapshot.devices if item.path == self.active_device_path),
                None,
            )
            connected = next(
                (device for device in devices if device.connected and device.id == active_id),
                None,
            )
            if connected and connected.audio_playing:
                self.action_error = None
                if self.searching or (
                    self.selected
                    and self.selected.id == connected.id
                    and self._remaining_seconds()
                    and not self.pending
                ):
                    await self._finish_window()
                    snapshot = await self.adapter.snapshot()
            remaining = self._remaining_seconds()
            if remaining > 0:
                state = BluetoothPlaybackState.PAIRING
                message = f"Pi Jukebox is available for pairing for {remaining} seconds."
            elif not self.mode_active:
                state = BluetoothPlaybackState.INACTIVE
                message = "Bluetooth mode is off. Local jukebox playback remains available."
            elif connected and connected.audio_playing:
                state = BluetoothPlaybackState.AUDIO_PLAYING
                message = f"Playing audio from {connected.name}."
            elif connected:
                state = BluetoothPlaybackState.CONNECTED
                message = f"Connected to {connected.name}. Start audio on the device."
            else:
                state = BluetoothPlaybackState.NOT_CONNECTED
                message = "Bluetooth mode is ready. Connect a trusted device or pair a new one."
            if self.selected and not self.pending:
                message = f"Contacting {self.selected.name}. Watch for a pairing request."
            nearby = (
                [
                    NearbySource(id=d.id, name=d.name, saved=d.paired)
                    for d in snapshot.devices
                    if self._eligible(d)
                ][:12]
                if self.searching and remaining
                else []
            )
            return BluetoothStatus(
                searching=self.searching,
                nearby=nearby,
                connecting_id=self.selected.id if self.selected else None,
                action_error=self.action_error,
                available=True,
                mode_active=self.mode_active,
                state=state,
                adapter_alias=snapshot.alias,
                discoverable=snapshot.discoverable,
                pairable=snapshot.pairable,
                pairing_seconds_remaining=remaining,
                connected_device_id=connected.id if connected else None,
                devices=devices,
                pending_pairing=self.pending.request if self.pending else None,
                message=message,
            )

    async def activate(self) -> BluetoothStatus:
        async with self._lock:
            self.mode_active = True
            self._cancel_attempt()
            await self.adapter.listen(True)
            await self._finish_window()
        return await self.status()

    async def deactivate(self) -> BluetoothStatus:
        async with self._lock:
            await self._deactivate_locked()
        return await self.status()

    async def start_pairing(self, *, search: bool = False) -> BluetoothStatus:
        async with self._lock:
            if search and any(
                d.connected and d.audio_source_capable
                for d in (await self.adapter.snapshot()).devices
            ):
                raise BluetoothConflict("Disconnect the current source before searching.")
            await self._open_window(search)
        return await self.status()

    async def _open_window(self, search: bool) -> None:
        self.mode_active = True
        self._cancel_attempt()
        await self._stop_search()
        await self.adapter.listen(True)
        self._cancel_timer()
        self._reject_pending()
        self.approved_paths.clear()
        self.pairing_deadline = 0
        try:
            await self.adapter.set_pairing(True, self.pairing_timeout_seconds)
            if search:
                await self.adapter.discover(True)
                self.searching = True
        except Exception:
            await self.adapter.set_pairing(False, self.pairing_timeout_seconds)
            raise
        self.pairing_deadline = monotonic() + self.pairing_timeout_seconds
        self._pairing_timer = asyncio.create_task(self._pairing_timeout())

    async def cancel_pairing(self) -> BluetoothStatus:
        async with self._lock:
            self._cancel_attempt()
            await self._finish_window()
        return await self.status()

    async def confirm_pairing(self, request_id: str, accept: bool) -> BluetoothStatus:
        async with self._lock:
            if self.pending is None or self.pending.request.id != request_id:
                raise BluetoothConflict("That pairing request is no longer active.")
            if not self.pending.decision.done():
                self.pending.decision.set_result(accept)
        await asyncio.sleep(0)
        return await self.status()

    async def _device(self, device_id: str) -> BluezDevice:
        snapshot = await self.adapter.snapshot()
        device = next(
            (
                item
                for item in snapshot.devices
                if item.id == device_id
                and item.audio_source_capable
                and (item.paired or item.trusted or item.connected)
            ),
            None,
        )
        if device is None:
            raise BluetoothConflict("That Bluetooth audio-source device is no longer available.")
        return device

    async def connect(self, device_id: str) -> BluetoothStatus:
        async with self._lock:
            self.mode_active = True
            device = await self._device(device_id)
            if not device.paired or not device.trusted:
                raise BluetoothConflict("Only a paired and trusted device can be connected.")
            snapshot = await self.adapter.snapshot()
            for connected in snapshot.devices:
                if (
                    connected.audio_source_capable
                    and connected.connected
                    and connected.path != device.path
                ):
                    await self.adapter.disconnect(connected.path)
            self._cancel_attempt()
            await self.adapter.listen(True)
            if self._remaining_seconds():
                await self._finish_window()
            self.active_device_path = device.path
            self.selected = device
            self._attempt = asyncio.create_task(self._connect_selected(device))
        await asyncio.sleep(0)
        return await self.status()

    async def disconnect(self, device_id: str) -> BluetoothStatus:
        async with self._lock:
            device = await self._device(device_id)
            if self.selected and self.selected.id == device_id:
                self._cancel_attempt()
                await self._finish_window()
            if device.connected:
                await self.adapter.disconnect(device.path)
            if self.active_device_path == device.path:
                self.active_device_path = None
        return await self.status()

    async def forget(self, device_id: str) -> BluetoothStatus:
        async with self._lock:
            device = await self._device(device_id)
            if self.selected and self.selected.id == device_id:
                self._cancel_attempt()
                await self._finish_window()
            if device.connected:
                await self.adapter.disconnect(device.path)
            if self.active_device_path == device.path:
                self.active_device_path = None
            self.approved_paths.pop(device.path, None)
            await self.adapter.forget(device.path)
        return await self.status()

    async def perform(self, action: str, parameters: dict[str, object]) -> BluetoothStatus:
        if action == "status":
            return await self.status()
        if action == "activate":
            return await self.activate()
        if action == "deactivate":
            return await self.deactivate()
        if action == "search":
            return await self.start_pairing(search=True)
        if action == "probe":
            return await self.probe(str(parameters["device_id"]))
        if action == "probe_failed":
            async with self._lock:
                if (
                    self.selected
                    and self.selected.id == parameters["device_id"]
                    and not self.pending
                ):
                    self._cancel_attempt()
                    self.action_error = "No reply. Start the transmitter flashing and search again."
                    await self._finish_window()
            return await self.status()
        if action == "pairing_start":
            return await self.start_pairing()
        if action == "pairing_cancel":
            return await self.cancel_pairing()
        if action == "pairing_confirm":
            return await self.confirm_pairing(
                str(parameters["request_id"]), bool(parameters["accept"])
            )
        if action == "connect":
            return await self.connect(str(parameters["device_id"]))
        if action == "disconnect":
            return await self.disconnect(str(parameters["device_id"]))
        if action == "forget":
            return await self.forget(str(parameters["device_id"]))
        raise BluetoothConflict("That Bluetooth action is not supported.")

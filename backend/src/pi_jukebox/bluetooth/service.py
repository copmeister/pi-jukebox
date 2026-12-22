"""Application-facing Bluetooth service with graceful unavailable behavior."""

from __future__ import annotations

import logging
import subprocess
from threading import Event, Lock, Thread

from pi_jukebox.bluetooth.client import BluetoothHelperClient
from pi_jukebox.bluetooth.models import BluetoothStatus
from pi_jukebox.bluetooth.protocol import BluetoothHelperError, BluetoothProtocolError
from pi_jukebox.config import Settings

LOGGER = logging.getLogger(__name__)


class BluetoothService:
    def __init__(
        self,
        settings: Settings,
        client: BluetoothHelperClient | None = None,
    ) -> None:
        self.enabled = settings.bluetooth_enabled
        self.client = client or BluetoothHelperClient(
            settings.bluetooth_socket_path,
            settings.bluetooth_timeout_seconds,
        )
        self._mutation_lock = Lock()
        self._stop_probe = Event()

    def close(self) -> None:
        self._stop_probe.set()

    def _probe(self, device_id: str, address: str) -> None:
        # The Bluetooth helper has AF_UNIX only. Run this fixed, unprivileged
        # query as the app user, exactly as on the Pi during diagnosis.
        self.close()
        stop = self._stop_probe = Event()

        def browse() -> None:
            try:
                for attempt in range(3):
                    if stop.is_set():
                        return
                    with subprocess.Popen(
                        ["/usr/bin/sdptool", "browse", address],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    ) as process:
                        try:
                            for tick in range(180):
                                if stop.wait(0.25):
                                    return
                                if process.poll() is not None:
                                    break
                                if tick % 8 == 7:
                                    status = self.status()
                                    if (
                                        status.connecting_id != device_id
                                        and not status.pending_pairing
                                    ):
                                        # Allow a confirmed transmitter to finish SDP.
                                        stop.wait(4)
                                        return
                        finally:
                            if process.poll() is None:
                                process.kill()
                                process.wait()
                    status = self.status()
                    if (
                        status.connecting_id != device_id
                        or status.pending_pairing
                        or not status.pairing_seconds_remaining
                    ):
                        return
                    # Some sdptool builds exit successfully even when the
                    # remote did not answer. Only the broker knows the outcome.
                    if attempt == 2 or stop.wait(3):
                        break
                    if self.status().connecting_id != device_id:
                        return
            except OSError:
                LOGGER.warning("Bluetooth service discovery is unavailable")
            if not stop.is_set():
                try:
                    self.client.request("probe_failed", device_id=device_id)
                except (BluetoothHelperError, BluetoothProtocolError):
                    LOGGER.warning("Bluetooth search window is no longer available")

        Thread(target=browse, name="bluetooth-sdp", daemon=True).start()

    def status(self) -> BluetoothStatus:
        if not self.enabled:
            return BluetoothStatus.unavailable(
                "Bluetooth receiver mode is not enabled on this installation."
            )
        try:
            return self.client.request("status")
        except (BluetoothHelperError, BluetoothProtocolError):
            return BluetoothStatus.unavailable(
                "Bluetooth receiver control is not responding right now."
            )

    def perform(self, action: str, **parameters: object) -> BluetoothStatus:
        if not self.enabled:
            raise BluetoothHelperError(
                "Bluetooth receiver mode is not enabled on this installation."
            )
        if not self._mutation_lock.acquire(blocking=False):
            raise BluetoothHelperError(
                "Another Bluetooth action is still in progress.", code="conflict"
            )
        try:
            if action == "probe":
                return self.client.request(
                    action,
                    on_probe=lambda address: self._probe(str(parameters["device_id"]), address),
                    **parameters,
                )
            if action != "pairing_confirm" or not parameters.get("accept"):
                self.close()
            return self.client.request(action, **parameters)
        finally:
            self._mutation_lock.release()

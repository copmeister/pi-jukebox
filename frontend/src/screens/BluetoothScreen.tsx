import { useState, useRef, useEffect } from 'react'
import type { BluetoothDevice } from '../api/types'
import { useBluetooth } from '../bluetooth/BluetoothContext'
import { ScreenState } from '../components/ScreenState'

function stateLabel(state: string): string {
  return state.replaceAll('_', ' ')
}

export function BluetoothScreen() {
  const bluetooth = useBluetooth()
  const { status } = bluetooth
  const [forgetDevice, setForgetDevice] = useState<BluetoothDevice | null>(null)
  const statusCard = useRef<HTMLElement>(null)
  useEffect(() => {
    if (
      status.pending_pairing?.id ||
      status.connecting_id ||
      status.action_error
    ) {
      statusCard.current?.scrollIntoView?.({ block: 'start' })
    }
  }, [status.pending_pairing?.id, status.connecting_id, status.action_error])

  if (bluetooth.loading && !status.available) {
    return (
      <div className="screen bluetooth-screen">
        <ScreenState
          title="Checking Bluetooth"
          message="Looking for the Raspberry Pi Bluetooth receiver service…"
        />
      </div>
    )
  }

  if (!status.available) {
    return (
      <div className="screen bluetooth-screen">
        <div className="screen-header">
          <div>
            <p className="eyebrow">Wireless audio</p>
            <h1>Bluetooth</h1>
          </div>
        </div>
        <ScreenState
          title="Bluetooth is not available here"
          message="This feature is enabled on the Raspberry Pi after its one-time v0.6.0 setup. Local jukebox playback is unaffected."
          actionLabel="Check again"
          onAction={() => void bluetooth.refresh()}
        />
        {bluetooth.error ? (
          <p className="bluetooth-error" role="alert">
            {bluetooth.error}
          </p>
        ) : null}
      </div>
    )
  }

  const trustedDevices = status.devices.filter(
    (device) => device.paired && device.trusted,
  )
  const pending = status.pending_pairing
  const busy = bluetooth.mutating || !!pending || !!status.connecting_id
  const connected = !!status.connected_device_id
  const nearby = status.nearby ?? []

  return (
    <div className="screen bluetooth-screen">
      <div className="screen-header bluetooth-header">
        <div>
          <p className="eyebrow">Wireless audio</p>
          <h1>Bluetooth</h1>
          <p>Play audio from one paired device through the jukebox speakers.</p>
        </div>
        <button
          type="button"
          className={status.mode_active ? 'secondary-button' : 'primary-button'}
          disabled={bluetooth.mutating}
          onClick={() =>
            void (status.mode_active
              ? bluetooth.deactivate()
              : bluetooth.activate())
          }
        >
          {status.mode_active ? 'Return to Jukebox' : 'Use Bluetooth'}
        </button>
      </div>

      <section
        ref={statusCard}
        className="bluetooth-status-card"
        aria-live="polite"
      >
        <span
          className={`bluetooth-state-dot is-${status.state}`}
          aria-hidden="true"
        />
        <div>
          <strong>{stateLabel(status.state)}</strong>
          <p>{status.message}</p>
        </div>
      </section>

      {bluetooth.error ? (
        <p className="bluetooth-error" role="alert">
          {bluetooth.error}
        </p>
      ) : null}

      {status.action_error ? (
        <p className="bluetooth-error" role="alert">
          {status.action_error}
        </p>
      ) : null}
      {pending ? (
        <section className="bluetooth-pairing-confirmation" role="alertdialog">
          <div>
            <p className="eyebrow">Confirm on this screen</p>
            <h2>{pending.device_name}</h2>
            {pending.kind === 'pin' ? (
              <p>
                Use legacy PIN 0000? Accept only for a device you just put in
                pairing mode.
              </p>
            ) : pending.passkey ? (
              <p>
                Does this code match the device?{' '}
                <strong className="bluetooth-passkey">{pending.passkey}</strong>
              </p>
            ) : (
              <p>Allow this device to use the jukebox speakers?</p>
            )}
          </div>
          <div className="bluetooth-card-actions">
            <button
              type="button"
              className="primary-button"
              disabled={bluetooth.mutating}
              onClick={() => void bluetooth.respondToPairing(pending.id, true)}
            >
              Accept
            </button>
            <button
              type="button"
              className="secondary-button"
              disabled={bluetooth.mutating}
              onClick={() => void bluetooth.respondToPairing(pending.id, false)}
            >
              Reject
            </button>
          </div>
        </section>
      ) : null}

      <div className="bluetooth-grid">
        <section className="bluetooth-card">
          <div>
            <p className="eyebrow">Pair a device</p>
            <h2>{status.adapter_alias ?? 'Pi Jukebox'}</h2>
            <p>
              {status.pairable
                ? `Visible for ${status.pairing_seconds_remaining} seconds. Select Pi Jukebox or start pairing on your turntable.`
                : 'Pairing is off until you deliberately open a short pairing window.'}
            </p>
          </div>
          <div className="bluetooth-card-actions">
            {status.pairable ? (
              <button
                type="button"
                className="secondary-button"
                disabled={bluetooth.mutating}
                onClick={() => void bluetooth.cancelPairing()}
              >
                Cancel Pairing
              </button>
            ) : (
              <button
                type="button"
                className="primary-button"
                disabled={busy}
                onClick={() => void bluetooth.startPairing()}
              >
                Pair New Device
              </button>
            )}
          </div>
        </section>

        <section className="bluetooth-card">
          <div>
            <p className="eyebrow">Find audio sources</p>
            <h2>{status.searching ? 'Searching…' : 'Turntable'}</h2>
            <p>
              {connected
                ? 'Disconnect the current source before searching.'
                : 'Start the Air LP flashing blue. Look for CSR Audio Dongle. If already saved, use Pair Again.'}
            </p>
          </div>
          <button
            type="button"
            className="primary-button"
            disabled={busy || connected || status.searching}
            onClick={() => void bluetooth.search()}
          >
            Search
          </button>
        </section>
      </div>

      {status.searching && !pending ? (
        <section className="bluetooth-devices" aria-labelledby="nearby-title">
          <h2 id="nearby-title">Nearby audio sources</h2>
          {!nearby.length ? <p>Waiting for a source in pairing mode…</p> : null}
          {nearby.map((source) => (
            <article className="bluetooth-device" key={source.id}>
              <strong>{source.name}</strong>
              <button
                type="button"
                className="primary-button"
                disabled={busy || connected}
                onClick={() => void bluetooth.pair(source.id)}
              >
                {source.saved ? 'Pair Again' : 'Pair'}
              </button>
            </article>
          ))}
        </section>
      ) : null}

      {trustedDevices.length ? (
        <section className="bluetooth-devices" aria-labelledby="devices-title">
          <h2 id="devices-title">Paired devices</h2>
          {trustedDevices.map((device) => (
            <article className="bluetooth-device" key={device.id}>
              <div>
                <strong>{device.name}</strong>
                <small>
                  {device.audio_playing
                    ? 'Playing audio'
                    : device.connected
                      ? 'Connected'
                      : 'Not connected'}
                </small>
              </div>
              <div className="bluetooth-card-actions">
                <button
                  type="button"
                  className={
                    device.connected ? 'secondary-button' : 'primary-button'
                  }
                  disabled={busy || status.pairable}
                  onClick={() =>
                    void (device.connected
                      ? bluetooth.disconnect(device.id)
                      : bluetooth.connect(device.id))
                  }
                >
                  {device.connected ? 'Disconnect' : 'Connect'}
                </button>
                {!device.connected && !connected && !status.searching ? (
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={busy}
                    onClick={() => void bluetooth.pair(device.id)}
                  >
                    Pair Again
                  </button>
                ) : null}
                <button
                  type="button"
                  className="secondary-button danger-button"
                  disabled={busy || status.pairable}
                  onClick={() => setForgetDevice(device)}
                >
                  Forget
                </button>
              </div>
            </article>
          ))}
        </section>
      ) : null}

      {forgetDevice ? (
        <section className="confirmation-panel" role="alertdialog">
          <p>
            Forget <strong>{forgetDevice.name}</strong>? It must be paired again
            before it can reconnect.
          </p>
          <button
            type="button"
            className="danger-button"
            disabled={bluetooth.mutating}
            onClick={() => {
              void bluetooth.forget(forgetDevice.id).then((forgotten) => {
                if (forgotten) setForgetDevice(null)
              })
            }}
          >
            Forget Device
          </button>
          <button
            type="button"
            disabled={bluetooth.mutating}
            onClick={() => setForgetDevice(null)}
          >
            Keep Device
          </button>
        </section>
      ) : null}

      <p className="settings-note">
        Bluetooth changes the audio source only. Jukebox music volume, queues
        and playback position are not controlled by the device.
      </p>
    </div>
  )
}

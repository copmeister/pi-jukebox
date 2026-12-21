import { useEffect, useState } from 'react'

interface Access {
  enabled: boolean
  url: string | null
  mdns: string | null
  token: string | null
  analysis: boolean
}

export function DeviceSettings() {
  const [access, setAccess] = useState<Access | null>(null)
  const [error, setError] = useState(false)
  const [busy, setBusy] = useState(false)
  const [visible, setVisible] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const waiting = !!access?.enabled && !access.url

  async function manage(action: string) {
    setBusy(true)
    setConfirm(false)
    try {
      const response = await fetch('/api/devices/' + action, {
        method: 'POST',
        headers: { 'X-Jukebox': 'touchscreen' },
      })
      if (!response.ok) throw Error()
      setAccess(await response.json())
      setError(false)
      if (action !== 'status') setVisible(action !== 'disable')
    } catch {
      setError(true)
    } finally {
      setBusy(false)
    }
  }
  useEffect(() => {
    if (!waiting) return
    const retry = window.setTimeout(() => void manage('status'), 3000)
    return () => window.clearTimeout(retry)
  }, [waiting, access])
  useEffect(() => {
    if (!visible) return
    const hide = window.setTimeout(() => setVisible(false), 60000)
    return () => window.clearTimeout(hide)
  }, [visible])
  return (
    <section className="software-card" aria-labelledby="device-title">
      <h2 id="device-title">External devices</h2>
      <p>
        Connect displays and controllers on trusted Wi-Fi. Anyone with the key
        on this network can control playback. Traffic is unencrypted.
      </p>
      {access?.enabled && (
        <>
          <p>
            Simulator ·{' '}
            {access.mdns ?? access.url ?? 'Waiting for a private network…'}{' '}
            {access.mdns && access.url}
          </p>
          {visible && (
            <p>
              Access key · <strong>{access.token}</strong>
            </p>
          )}
          {!access.analysis && <p>Audio analysis is disabled.</p>}
        </>
      )}
      {error && (
        <p role="alert">
          Unable to load device access. Check the local connection.
        </p>
      )}
      {confirm && (
        <p>Replacing the key will disconnect every external device.</p>
      )}
      <div className="software-actions">
        {!access ? (
          <button
            className="secondary-button"
            disabled={busy}
            onClick={() => void manage('status')}
          >
            Manage devices
          </button>
        ) : !access.enabled ? (
          <button
            className="primary-button"
            disabled={busy}
            onClick={() => void manage('enable')}
          >
            Enable LAN access
          </button>
        ) : (
          <>
            <button
              className="secondary-button"
              onClick={() => setVisible(!visible)}
            >
              {visible ? 'Hide key' : 'Show key'}
            </button>
            <button
              className="secondary-button"
              disabled={busy}
              onClick={() =>
                confirm ? void manage('rotate') : setConfirm(true)
              }
            >
              {confirm ? 'Confirm replacement' : 'Replace key'}
            </button>
            <button
              className="secondary-button"
              disabled={busy}
              onClick={() =>
                confirm ? setConfirm(false) : void manage('disable')
              }
            >
              {confirm ? 'Cancel' : 'Disable access'}
            </button>
          </>
        )}
      </div>
    </section>
  )
}

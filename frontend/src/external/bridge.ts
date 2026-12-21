import { useEffect, useRef } from 'react'
import type { useAudioPlayer } from '../audio/AudioPlayerContext'
import type { useBluetooth } from '../bluetooth/BluetoothContext'
import type { useQueue } from '../queue/QueueContext'
import { RADIO_STATIONS, radioStationById } from '../radio/stations'
import type { SpeakerState } from '../speaker/speakerState'

export interface Context {
  player: ReturnType<typeof useAudioPlayer>
  bluetooth: ReturnType<typeof useBluetooth>
  queue: ReturnType<typeof useQueue>
  speaker: SpeakerState
}

interface Command {
  name: string
  value?: number | string
  station?: string
}

// Preserve whole Unicode code points and cap untrusted media tags for MCU buffers.
function label(value: string | null | undefined, limit = 160) {
  if (value == null) return null
  return Array.from(value.slice(0, limit * 2))
    .slice(0, limit)
    .join('')
}

export function snapshot({ player: p, bluetooth, queue, speaker }: Context) {
  const bt = bluetooth.status
  const device = bt.devices.find((d) => d.id === bt.connected_device_id)
  const source = bt.mode_active ? 'bluetooth' : p.source
  const remote = bt.mode_active ? device?.track : null
  const local = source === 'local' ? p.currentTrack : null
  const radio = source === 'radio' ? p.radioStation : null
  const metadata = radio ? p.radioNowPlaying : null
  const controls = ['source']
  const sources = ['local', 'radio']
  if (bt.available) sources.push('bluetooth')
  const position = local
    ? Math.round(p.position() * 10) / 10
    : (remote?.position ?? null)
  const duration = local
    ? p.duration || local.duration_seconds
    : (remote?.duration ?? null)
  if (!bt.mode_active) {
    controls.push(
      'volume',
      'volume_up',
      'volume_down',
      p.muted ? 'unmute' : 'mute',
    )
    if (local || radio) {
      controls.push('stop')
      if (
        p.status === 'paused' ||
        p.status === 'playing' ||
        p.status === 'error'
      )
        controls.push('toggle', p.status === 'playing' ? 'pause' : 'play')
      if (local && !queue.mutating && p.status !== 'loading') {
        if (p.canGoNext) controls.push('next')
        if (p.canGoPrevious || (position ?? 0) > 3) controls.push('previous')
        if (duration) controls.push('seek')
      }
    }
  }
  const q = queue.snapshot
  return {
    playback: {
      source,
      status: bt.mode_active
        ? device?.audio_playing
          ? 'playing'
          : 'idle'
        : p.status,
      title: label(local?.title ?? metadata?.title ?? remote?.title),
      artist: label(local?.artist ?? metadata?.artist ?? remote?.artist),
      album: label(local?.album ?? remote?.album),
      artwork: local?.artwork_id ? '/v1/artwork/' + local.artwork_id : null,
      duration,
      position,
      volume: bt.mode_active ? null : p.volume,
      muted: bt.mode_active ? null : p.muted,
      radio: radio
        ? { id: radio.id, name: radio.name, text: label(metadata?.text) }
        : null,
      stations: RADIO_STATIONS.map(({ id, name }) => ({ id, name })),
      sources,
      controls,
    },
    bluetooth: {
      available: bt.available,
      state: bt.state,
      connected: bt.available ? !!device : null,
      name: device?.name ?? null,
    },
    queue: q
      ? {
          revision: q.revision,
          current: q.current?.track_id ?? null,
          count: q.upcoming_count,
          seconds: q.upcoming_duration_seconds,
          upcoming: q.upcoming
            .slice(0, 5)
            .map(({ track_id, title, artist }) => ({
              track_id,
              title: label(title, 120),
              artist: label(artist, 120),
            })),
        }
      : null,
    speaker: {
      source: speaker.source,
      steps: speaker.volumeSteps,
      muted: speaker.muted,
    },
  }
}

export async function dispatch(
  context: Context,
  { name, value, station }: Command,
) {
  const { player: p, bluetooth, queue } = context
  const { playback } = snapshot(context)
  if (!playback.controls.includes(name)) return 'unsupported'
  if (bluetooth.mutating || queue.mutating) return 'busy'
  switch (name) {
    case 'play':
    case 'pause':
    case 'toggle':
      p.togglePlayback()
      break
    case 'stop':
      p.stopPlayback()
      break
    case 'next':
      p.next()
      break
    case 'previous':
      p.previous()
      break
    case 'seek':
      if (
        typeof value !== 'number' ||
        !Number.isFinite(value) ||
        value < 0 ||
        value > (playback.duration ?? 0)
      )
        return 'invalid_position'
      p.seek(value)
      break
    case 'volume':
      if (
        typeof value !== 'number' ||
        !Number.isFinite(value) ||
        value < 0 ||
        value > 1
      )
        return 'invalid_volume'
      p.setVolume(value)
      break
    case 'volume_up':
    case 'volume_down':
      p.setVolume(
        Math.max(
          0,
          Math.min(1, p.volume + (name === 'volume_up' ? 0.05 : -0.05)),
        ),
      )
      break
    case 'mute':
    case 'unmute':
      p.toggleMute()
      break
    case 'source': {
      if (typeof value !== 'string' || !playback.sources.includes(value))
        return 'invalid_source'
      if (value === 'radio') {
        const selected = radioStationById(station ?? '')
        if (!selected) return 'invalid_station'
        if (!(await p.playRadio(selected))) return 'switch_failed'
      } else if (value === 'bluetooth') {
        if (!bluetooth.status.mode_active && !(await bluetooth.activate()))
          return 'switch_failed'
      } else {
        if (!(await bluetooth.prepareLocalPlayback())) return 'switch_failed'
        if (p.source === 'radio') p.stopRadio()
      }
      break
    }
    default:
      return 'unsupported'
  }
  return null
}

// One loopback connection regardless of LAN client count. Sampling the actual
// element also keeps position correct while the sleeping UI skips timeupdate.
export function useDeviceBridge(context: Context) {
  const current = useRef(context)
  useEffect(() => {
    current.current = context
  })
  useEffect(() => {
    if (import.meta.env.MODE === 'test' || !window.WebSocket) return
    let socket: WebSocket | undefined
    let retry: number | undefined
    let timer: number | undefined
    let disposed = false
    function connect() {
      const ws = new WebSocket('ws://' + location.host + '/api/devices/player')
      socket = ws
      let previous = ''
      const publish = () => {
        if (ws.readyState !== WebSocket.OPEN || ws.bufferedAmount > 16384)
          return
        const state = JSON.stringify({
          type: 'state',
          ...snapshot(current.current),
        })
        if (previous !== state) {
          ws.send(state)
          previous = state
        }
      }
      ws.onmessage = async (event) => {
        const message = JSON.parse(event.data)
        if (message.type === 'watch') {
          window.clearInterval(timer)
          previous = ''
          if (message.active) {
            publish()
            timer = window.setInterval(publish, 125)
          }
        }
        if (message.type === 'command') {
          const error = await dispatch(current.current, message).catch(
            () => 'command_failed',
          )
          if (ws.readyState === WebSocket.OPEN)
            ws.send(JSON.stringify({ type: 'result', id: message.id, error }))
        }
      }
      ws.onclose = () => {
        window.clearInterval(timer)
        if (!disposed) retry = window.setTimeout(connect, 2500)
      }
    }
    connect()
    return () => {
      disposed = true
      window.clearTimeout(retry)
      window.clearInterval(timer)
      socket?.close()
    }
  }, [])
}

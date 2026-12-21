import { describe, it, expect, vi } from 'vitest'
import { snapshot, dispatch, type Context } from './bridge'
import { RADIO_STATIONS } from '../radio/stations'

function context(): Context {
  return {
    player: {
      source: 'local',
      currentTrack: {
        title: 'Song',
        artist: 'The band',
        album: 'LP',
        artwork_id: 2,
      },
      status: 'playing',
      position: () => 12.5,
      duration: 100,
      volume: 0.98,
      muted: false,
      canGoNext: true,
      setVolume: vi.fn(),
      toggleMute: vi.fn(),
      togglePlayback: vi.fn(),
      seek: vi.fn(),
      previous: vi.fn(),
      next: vi.fn(),
      playRadio: vi.fn(async () => true),
      stopPlayback: vi.fn(),
      stopRadio: vi.fn(),
    },
    bluetooth: {
      status: {
        available: true,
        mode_active: false,
        state: 'inactive',
        devices: [],
      },
      prepareLocalPlayback: vi.fn(async () => true),
      activate: vi.fn(async () => true),
    },
    speaker: { volumeSteps: 30, muted: true, source: 'pi-jukebox' },
    queue: {
      snapshot: {
        revision: 2,
        current: { track_id: 12 },
        upcoming_count: 99,
        upcoming_duration_seconds: 400,
        upcoming: Array(99).fill({ title: 'Next', artist: 'DJ', track_id: 13 }),
      },
    },
  } as unknown as Context
}
describe('external device playback bridge', () => {
  it('reports bounded queue, track, speaker and player independently', () => {
    const state = snapshot(context())
    expect(state.queue?.upcoming).toHaveLength(5)
    expect(state.queue?.count).toBe(99)
    expect(state.playback).toMatchObject({
      artwork: '/v1/artwork/2',
      position: 12.5,
      title: 'Song',
      muted: false,
      volume: 0.98,
    })
    expect(state.speaker).toMatchObject({ steps: 30, muted: true })
  })
  it('dispatches only valid local transport actions without clearing the queue', async () => {
    const ctx = context()
    for (const name of [
      'pause',
      'toggle',
      'next',
      'previous',
      'stop',
      'mute',
      'volume_up',
    ])
      expect(await dispatch(ctx, { name })).toBeNull()
    expect(ctx.player.togglePlayback).toHaveBeenCalledTimes(2)
    expect(ctx.player.stopPlayback).toHaveBeenCalledOnce()
    expect(ctx.player.next).toHaveBeenCalledOnce()
    expect(ctx.player.previous).toHaveBeenCalledOnce()
    expect(ctx.player.toggleMute).toHaveBeenCalledOnce()
    expect(ctx.player.setVolume).toHaveBeenCalledWith(1)
    expect(await dispatch(ctx, { name: 'seek', value: 101 })).toBe(
      'invalid_position',
    )
    expect(await dispatch(ctx, { name: 'seek', value: 5 })).toBeNull()
    expect(ctx.player.seek).toHaveBeenCalledExactlyOnceWith(5)
    ctx.player.status = 'paused'
    ctx.player.muted = true
    for (const name of ['play', 'unmute', 'volume_down'])
      expect(await dispatch(ctx, { name })).toBeNull()
    expect(ctx.player.toggleMute).toHaveBeenCalledTimes(2)
  })
  it('switches through curated stations and rejects arbitrary URLs', async () => {
    const ctx = context()
    expect(
      await dispatch(ctx, {
        name: 'source',
        value: 'radio',
        station: 'http://other',
      }),
    ).toBe('invalid_station')
    await dispatch(ctx, {
      name: 'source',
      value: 'radio',
      station: 'classic-fm',
    })
    expect(ctx.player.playRadio).toHaveBeenCalledExactlyOnceWith(
      RADIO_STATIONS[0],
    )
    ctx.player.source = 'radio'
    ctx.player.radioStation = RADIO_STATIONS[0]
    expect(snapshot(ctx).playback).toMatchObject({
      album: null,
      duration: null,
      artwork: null,
      radio: { name: 'Classic FM' },
    })
    expect(await dispatch(ctx, { name: 'seek', value: 1 })).toBe('unsupported')
    await dispatch(ctx, { name: 'source', value: 'bluetooth' })
    expect(ctx.bluetooth.activate).toHaveBeenCalledOnce()
    await dispatch(ctx, { name: 'source', value: 'local' })
    expect(ctx.bluetooth.prepareLocalPlayback).toHaveBeenCalledOnce()
    expect(ctx.player.stopRadio).toHaveBeenCalledOnce()
  })
  it('never sends player commands to vinyl or leaks local metadata', async () => {
    const ctx = context()
    Object.assign(ctx.bluetooth.status, {
      mode_active: true,
      state: 'audio_playing',
      connected_device_id: 'abc',
      devices: [{ id: 'abc', name: 'Deck', audio_playing: true }],
    })
    expect(snapshot(ctx).bluetooth.name).toBe('Deck')
    expect(snapshot(ctx).playback).toMatchObject({
      status: 'playing',
      title: null,
      volume: null,
      muted: null,
      position: null,
      controls: ['source'],
    })
    for (const name of [
      'pause',
      'play',
      'toggle',
      'seek',
      'stop',
      'next',
      'volume',
      'mute',
    ])
      expect(await dispatch(ctx, { name })).toBe('unsupported')
    expect(ctx.player.togglePlayback).not.toHaveBeenCalled()
  })
})

# pi-jukebox

A touchscreen-first local music jukebox for Raspberry Pi. Version 0.6.0 adds a secure, touchscreen-controlled Bluetooth receiver mode while preserving the local catalogue, queue, playback, classic selector, CD ripping and safe updater.

Version 0.6.1 corrects native D-Bus agent compatibility and documents the narrow helper release-path ACL.

Version 0.6.3 improves Sleep with dynamically discovered Touch Display 2 backlight dimming, a minute-updated bedside clock and playing-track information while keeping audio services active.

Version 0.6.5 gives the real-time Spectrum a near-edge-to-edge, label-free touchscreen layout with compact metadata and exit overlays while preserving the v0.6.4 analyser, audio routing and all existing jukebox behaviour.

Version 0.6.6 adds a curated Internet Radio screen using the existing persistent Chromium player and final DAC output path. Radio can be opened from navigation, Now Playing or the mini-player, switches safely with Bluetooth, leaves the queue untouched and feeds the existing Spectrum visualiser.

Version 0.6.7 adds Golden Ratio, Particle Galaxy and Water to the existing fullscreen visualiser pipeline, with swipe rotation and persistent Settings controls for enabling the preferred modes.

Version 0.6.8 polishes the seven-band Golden Ratio renderer, adds locally bundled radio artwork with safe fallbacks, and carries MusicBrainz disc positions into new CD rip tags so multi-disc albums sort and group correctly.

Version 0.6.9 adds guarded album deletion, a six-band edge-filling Golden Ratio composition and the Frequency Waves fullscreen visualiser. The built-in Radio catalogue now uses one consistent station-mark treatment while retaining optional artwork support for future stations.

Version 0.6.10 polishes Frequency Waves with anchored multi-component standing shapes, continuous time-based interpolation and a wider near-full-height response while retaining the existing compact FFT/SSE input.

Version 0.6.11 gives Frequency Waves genuine short-term temporal detail: the existing final-output capture now derives six compact 0.5-second band-limited traces on demand, while the browser morphs complete snapshots in place without raw PCM transport or a scrolling display.

Version 0.6.12 restores the physically tested standing-wave character with responsive six-band energy-driven shapes, smooth 60 FPS interpolation and no additional inverse-FFT trace stream.

Version 0.6.13 makes Frequency Waves more lively and symmetrical with three interpolated log-quartile energy components per band, alternating directions, two or more complete cycles and faster response, while retaining the same compact FFT/SSE path.

Version 0.6.14 balances Frequency Waves toward the centre of the screen and makes its frontend interpolation follow analyser changes almost immediately, without changing audio analysis or transport.

Version 0.6.15 gives Frequency Waves a clearer but restrained bass-to-treble wavelength progression, independent positions at both edges and a wider strong-passage display range while retaining absolute quiet response and the existing analyser transport.

Version 0.6.16 consolidates the fullscreen choices to Spectrum, Golden Ratio and the new nine-band Concentric Squares renderer, adds independent display sensitivity controls, and shows genuine ICY Radio metadata where supplied without proxying audio. Earlier release notes above remain as history for the removed experimental renderers.

Version 0.6.17 removes the slow catalogue Search screen, touchscreen keypad and `/api/search` endpoint. Library, Jukebox and album browsing remain the supported ways to choose local music, with playback and queue behaviour unchanged.

Version 0.6.19 adds status tracking from an external FLIRC USB remote: TV / Pi Jukebox source, Edifier volume positions from 0–50 and mute. Eight-second Volume Up/Down holds resynchronise the endpoints, with temporary feedback and persistent Sleep status; the remote controls the speakers directly and jukebox audio is unchanged.

Version 0.6.20 fixes held speaker-volume tracking: known 0–50 values advance using the measured 128 ms speaker-step interval and remain visible through the hold. A first-press 15-second Volume Down hold calibrates minimum; maximum calibration is removed. FLIRC still only observes the remote, with jukebox audio unchanged.

Version 0.6.21 shortens the continuous Volume Down minimum-resync gesture from 15 seconds to eight seconds, retaining a margin above the measured full-range speaker movement. Normal held-volume tracking and source/mute behaviour are unchanged.

Version 0.6.22 extends touchscreen-approved Bluetooth pairing to headless A2DP sources and adds optional local Wi-Fi displays and controls, stereo levels, spectrum and estimated tempo. Open Settings → External devices → Manage devices to enable access and see the simulator URL. See [External device API v1](EXTERNAL_DEVICE_API.md) and [Pi deployment](docs/pi-deployment.md#upgrading-from-0621).

Version 0.6.23 adds Bluetooth **Search** and **Pair Again** for turntables such as the ION Air LP. Select **CSR Audio Dongle** while the deck is flashing blue and approve the matching request. See [Bluetooth pairing and recovery](https://github.com/copmeister/pi-jukebox/blob/v0.6.23/docs/bluetooth.md#turntable-search-and-recovery-in-0623).

Version 0.6.24 restores the Bluetooth screen and pairing behaviour from 0.6.22. Use **Pair New Device** for new sources and **Connect** for saved devices. The update keeps your settings and saved pairings.

The display target is the official 7-inch Raspberry Pi Touch Display 2 in landscape at its native 1280×720 resolution. The interface provides persistent Standard, Large and Extra Large display modes for that physical screen, with natural touch scrolling and hidden kiosk scrollbars.

## What you need on Windows

Install these tools before starting:

- Python 3.11 or newer. Python 3.12 is recommended.
- Node.js 22 or newer. Node.js 24 is also supported.
- Git, if you want to work with source control.

The commands below use `npm.cmd` instead of `npm`. This works even when Windows PowerShell script execution is restricted.

## First-time installation

Open PowerShell, change to the repository, and run each command in order:

```powershell
cd C:\path\to\pi-jukebox
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e ".[dev]"
npm.cmd install --prefix frontend
Copy-Item .env.example .env
```

If `py -3.12` is unavailable but `python` reports version 3.11 or newer, create the environment with:

```powershell
python -m venv .venv
```

The example configuration is safe to run unchanged. With no music folder configured, the API stays healthy and reports the library as unconfigured.

## Configure a test music folder

Open `.env` in a text editor. Uncomment the library line and replace its example value with the full path to a folder containing test music:

```dotenv
PI_JUKEBOX_MUSIC_LIBRARY_PATH=C:/Music/Pi Jukebox Test
```

Forward slashes are recommended on Windows. The folder must already exist and must be a directory. Do not put quotes around the path. `.env` is ignored by Git, so this machine-specific path will not be committed.

The catalogue database and extracted artwork are written under `./data` by default. That directory is also ignored by Git. The scanner reads source audio files but never changes, renames, copies, or deletes them. Album deletion is a separate, explicit and confirmed Library action.

The frontend normally uses Vite's local `/api` proxy. If the backend is hosted at a different address during development, copy `frontend/.env.example` to `frontend/.env` and set `VITE_API_BASE_URL`. Keep that local file untracked.

## Start the application

The backend and frontend each need their own PowerShell window.

In the first window, start the backend:

```powershell
cd C:\path\to\pi-jukebox
.venv\Scripts\python.exe -m uvicorn pi_jukebox.main:app --reload --host 127.0.0.1 --port 8000
```

In the second window, start the frontend:

```powershell
cd C:\path\to\pi-jukebox
npm.cmd --prefix frontend run dev -- --host 127.0.0.1
```

Open <http://127.0.0.1:5173> in your browser.

The **CD** and **Bluetooth** screens are safe to open on Windows. Without Pi hardware they show honest unavailable states; automated tests use fakes and never control a real drive or Bluetooth adapter. The **Settings** screen includes Display Size and shows the authoritative installed version and non-blocking update status. Display Size applies immediately and is stored only in that browser profile, so it survives application and Pi restarts without changing Chromium zoom or the hardware resolution.

The application opens in **Jukebox** mode. Standard displays four panels with 32 randomly mixed codes from A1 through D8. Large and Extra Large use three panels with 18 larger codes from A1 through C6. Panel letters retain their established colours and identity while visible. Choose a letter and then a number: the first selection starts immediately when nothing is current, while later selections append to the persistent queue. Swipe left or use **NEXT ›** to move every panel left and recycle the outgoing identity with newly randomized songs on the right. The transition resets invisibly after the panels finish moving, so it never travels backwards. Panels have no back history, and moving them never changes queued music. **Stop & Clear** requires confirmation and stops audio while clearing the complete queue.

Jukebox letter and number controls use one heavy mechanical click per press, and a successful queue acceptance adds one separate latch-and-relay clunk. When an idle Jukebox selection is ready to play, and between queued songs in the same Jukebox presentation, a quiet record-loading mechanism runs for approximately 900 ms before the single browser audio element starts the track at its beginning. Queuing another selection does not interrupt the current song or play the loading mechanism early. Library Play Now actions remain modern and immediate.

Open **Sounds** in the Jukebox header to enable or disable the effects, adjust the effects master and category levels (including the loading mechanism), preview each category, enable or disable the mechanical loading pause, or reset the controls. Turning all effects off also removes the theatrical delay; setting only the loading volume to zero retains a silent pause. These browser-local settings are independent from music volume and Raspberry Pi system volume. They are saved only in that browser's local storage and can safely fall back to defaults if storage or Web Audio is unavailable.

With at least eight catalogued tracks, each panel contains eight different songs. A catalogue of at least 32 tracks fills all visible positions uniquely. Smaller libraries are distributed through fresh shuffled cycles, so repeats occur across panels only as necessary; libraries with fewer than eight tracks repeat within a panel while avoiding immediately adjacent repeats where possible.

The modern Library, Queue, and Now Playing screens remain available. A Library track's **Actions** menu provides Play Now, Play Next, or Add to Queue. Album details provide Play Album and Add Album to Queue. A secondary **Manage Album** action leads to a permanent, explicitly confirmed deletion flow; it is never shown as a primary playback action. The Queue screen retains touch Up/Down reordering, removal, and its existing upcoming-only clear. The mini-player and Now Playing screen provide play/pause, queue-aware previous/next, seeking, volume, and mute. **Open Spectrum** on Now Playing enters the demand-driven final-output visualiser without replacing the player or queue.

Queue order and the current queue item persist in SQLite across browser refreshes and backend restarts. Restored audio remains paused and restarts from the beginning after one Play tap. Playback position is deliberately not saved, and restored audio never autoplays.

Useful backend addresses:

- Health check: <http://127.0.0.1:8000/api/health>
- Interactive API documentation: <http://127.0.0.1:8000/docs>

Queue endpoints include:

- `GET /api/queue` — complete current/upcoming snapshot
- `DELETE /api/queue` — stop and atomically clear current and upcoming items
- `POST /api/queue/tracks/{track_id}` — Add to Queue
- `POST /api/queue/tracks/{track_id}/next` — Play Next
- `POST /api/queue/tracks/{track_id}/play-now` — Play Now
- `POST /api/queue/albums/{album_id}` — Add Album to Queue
- `POST /api/queue/albums/{album_id}/play` — replace with and play an album
- `DELETE /api/queue/items/{queue_item_id}` — remove an upcoming item
- `DELETE /api/queue/upcoming` — clear upcoming items only
- `POST /api/queue/items/{queue_item_id}/move` — move an upcoming item up or down
- `POST /api/queue/advance` — atomically complete the expected current item

See [the API reference](docs/api.md) for request and response details.

## Scan the configured library

With the backend running, open another PowerShell window at the repository root.

Check whether the library is configured and available:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/library/scan/status | ConvertTo-Json -Depth 5
```

Start a scan:

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/library/scan | ConvertTo-Json
```

The request returns immediately because scanning happens in the background. Run the status command again until `running` is `false`. A second scan request made while one is active returns HTTP 409.

View catalogued albums:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/albums | ConvertTo-Json -Depth 5
```

Use the interactive API documentation to open a particular album or track. See [supported formats](docs/supported-formats.md) before interpreting format support as playback support.

Stop either development server by pressing `Ctrl+C` in its PowerShell window.

## CD ripping on Raspberry Pi

The CD workflow runs only when all Pi paths are configured and the external path is a real mounted filesystem. Add these values to the Pi's untracked `/home/admin/jukebox/.env`:

```dotenv
PI_JUKEBOX_ENVIRONMENT=production
PI_JUKEBOX_DATA_DIRECTORY=/home/admin/jukebox-data
PI_JUKEBOX_MUSIC_LIBRARY_PATH=/mnt/jukebox/Music
PI_JUKEBOX_OPTICAL_DRIVE_PATH=/dev/sr0
PI_JUKEBOX_EXTERNAL_STORAGE_PATH=/mnt/jukebox
PI_JUKEBOX_RIP_OUTPUT_PATH=/mnt/jukebox/Music
```

The backend reads the physical CD table of contents through the `python-discid` binding and MusicBrainz `libdiscid`. It keeps libdiscid's short FreeDB identifier for local job identity, but sends only the separate 28-character MusicBrainz Disc ID and TOC to MusicBrainz. The TOC allows fuzzy release matching for pressings whose exact Disc ID is not yet attached. Select a release card and tap **Rip to Library**. Each track moves through Waiting, Reading, Encoding, Tagging and Ready. Only a completely tagged FLAC is atomically moved into the library and indexed; temporary WAV/FLAC files stay under the runtime data directory. Completed tracks can be played while later tracks continue.

Cancellation retains Ready tracks and removes disposable staging files. When the same disc and release return, the CD screen offers **Resume Rip** after verifying each finalized FLAC against the persisted disc/release snapshot and tags. Resume creates a new durable attempt, keeps verified tracks untouched and extracts only missing tracks; the same recovery works after an application or Pi restart. An ambiguous or mismatched destination is shown as a conflict and is never overwritten. Fully completed albums remain complete rather than offering Resume. Artwork failure does not fail extraction.

See [Raspberry Pi deployment and hardware testing](docs/pi-deployment.md) for prerequisites, permissions, startup, cancellation and failure-condition checks.

## Real-time spectrum visualiser

The first integrated spectrum build observes the current default PipeWire sink
monitor, so local browser playback and Bluetooth receiver audio are analysed at
their shared digital path to the DAC. It resolves the sink at runtime and does
not change the default output or create another playback engine. On Windows or
when PipeWire capture is unavailable, only Spectrum reports unavailable and
ordinary playback remains unchanged.

Open **Now Playing**, then **Open Spectrum**. The backend runs capture and FFT
analysis only while this view is connected and sends bounded levels—not raw
PCM—to the browser. Horizontal swipes rotate between Spectrum, Golden Ratio and
Concentric Squares; Settings controls which appear and stores an independent
display sensitivity for each. See the [visualiser tuning and Pi acceptance
guide](docs/visualiser.md).

## Bluetooth receiver on Raspberry Pi

Bluetooth is disabled by default on Windows and on a Pi that has not completed
the one-time v0.6.0 privileged migration. On the audited Debian 13 Pi, an audio device
acts as the A2DP source and WirePlumber routes it through the existing DAC Pro
default sink. The FastAPI process never runs Bluetooth shell commands and gets
no sudo access: it communicates through a strict local socket with a dedicated,
hardened BlueZ D-Bus helper.

The touchscreen opens a two-minute pairing window, displays any confirmation
code, remembers only approved devices, and permits one connected device at a
time. Bluetooth activation pauses the existing browser audio without changing
the queue. Disconnecting a device never resumes old local audio automatically;
choosing local Library or Jukebox playback exits Bluetooth mode first.
Bluetooth metadata depends on the sender. Playback remains under the sender’s control.

Do not merely turn on the environment flag. Install and validate the fixed
service, helper account, socket permissions and WirePlumber fragment using the
two-phase [Bluetooth migration and hardware-test runbook](docs/bluetooth.md).
Until the real Pi passes pairing, routing, reboot and recovery tests, Bluetooth
remains a hardware-test candidate.

## External speaker status

External FLIRC/Edifier remote commands can also provide speaker status feedback
without changing jukebox audio. See [speaker status and Pi acceptance](docs/speaker-status.md)
for the mappings, tracked-state limitations and volume endpoint resyncs.

## Software updates

The backend checks once shortly after startup for the latest stable GitHub Release. The private repository is accessed only through the Raspberry Pi service account's authenticated GitHub CLI; credentials and release URLs are never returned to the browser. Offline checks remain unobtrusive and never delay startup.

The repository now includes the reviewed, opt-in installation workflow: deterministic ARM64 release assets, strict manifest and archive validation, isolated immutable versions, a narrowly privileged root helper, atomic activation, version-aware health checking, and automatic rollback. Installation remains disabled by default until the one-time Pi service migration is completed. See [Safe software updates](docs/software-updates.md) for the exact setup, release, physical acceptance, diagnostics, and recovery procedures.

## Run the checks

Run backend checks from the repository root:

```powershell
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m ruff format --check .
.venv\Scripts\python.exe -m pytest
```

Run frontend checks from the repository root:

```powershell
npm.cmd --prefix frontend run format:check
npm.cmd --prefix frontend run lint
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run test
npm.cmd --prefix frontend run build
```

## Current scope

The backend provides the incremental catalogue, secure media, authoritative queue, persistent CD diagnostics, hardware-safe background extraction, non-blocking release checks, a strict Bluetooth-helper boundary and demand-driven final-output spectrum analysis. The frontend retains one Chromium audio element and coordinates it with the external Bluetooth source; neither Bluetooth nor the visualiser adds a second local player or queue. Playback position and transient selector/Bluetooth presentation state are not saved. Visualiser tuning remains subject to physical display acceptance.

Bluetooth routing, pairing behavior, phone compatibility, RF reliability and visualiser DAC-monitor coverage still require the physical acceptance checks on the Raspberry Pi 5, Touch Display 2, DAC Pro, amplifier and speakers.

See [the architecture](docs/architecture.md), [database schema notes](docs/database-schema.md), and [the product specification](docs/product-specification.md) for the approved design and v0.1 boundaries.

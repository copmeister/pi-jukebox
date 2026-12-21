# Pi Jukebox external device API v1

For firmware authors, from application 0.6.22. A display, an independent microphone and a controller can each operate alone. There is no device-to-device dependency, broker, cloud account or requirement to subscribe to audio.

## Getting connected

1. On the touchscreen open **Settings → External devices → Manage devices → Enable LAN access**. Note the displayed URL and 24-character lowercase hexadecimal key. Use **Show key** to reveal it again. Access is off on first upgrade. The setting and shared random key survive reboot and updates in private jukebox data. **Replace key** invalidates all old clients. **Disable access** removes the key and shuts the listener.
2. Join the same trusted private IPv4 subnet. Browse DNS-SD `_pi-jukebox._tcp.local.` via mDNS (UDP 5353). Resolve the service's SRV host and port and its A record. TXT entries are `v=1`, `path=/v1/ws`, `auth=token`. Pick your own Pi if multiple instances appear. Prefer the advertised port. Fallback on the original installation is `raspberrypi.local:8765` or the literal IPv4 address shown in Settings. Guest/client isolation, routed VLANs and blocked multicast can prevent discovery. Numeric IP works without mDNS if TCP is reachable.
3. Open `http://raspberrypi.local:8765/` for the simulator. Enter the key and press Connect. The page runs locally, keeps the key in memory and uses the same endpoints as firmware. Never send keys in URLs, logs, screenshots or source control.
4. For firmware open a standard WebSocket at `ws://<host>:<port>/v1/ws`, **no subprotocol**. Omit Origin for native clients. Browsers must use the same HTTP origin as the simulator. No cookies or special handshake headers are needed. Use UTF-8 JSON objects, one per text message. Handle WebSocket fragmentation in the client library. Respond to standard WebSocket pings.
5. Within five seconds send the following, replacing the example token.

```json
{"type":"auth","v":1,"token":"0123456789abcdef01234567"}
```

Use only on a trusted, protected LAN. HTTP and WS are **unencrypted**, including the shared bearer key. An observer with network access could capture it. Do not port-forward or publish through a proxy. Each key holder can read state, fetch the current cover and control the player. The browser's local administration, library, update, pairing, deletion and media routes are unavailable on this port. No remote client can set a stream URL, execute a shell command, supply a filename, control hardware volume, pair a Bluetooth device or clear the queue.

## Architecture and endpoints

The existing Chromium kiosk owns the audio element, station catalogue and UI control methods. A loopback bridge samples that state only while clients are authenticated, including position while asleep. The server delivers snapshots and coalesced changes. The privileged Bluetooth helper stays behind its Unix socket. PipeWire mixes local playback and Bluetooth into the default output. A shared passive monitor analyses that mix on a separate thread. Neither commands nor network writes occur on the audio capture thread.

| Operation | Result |
| --- | --- |
| GET / | Self-contained HTML simulator, no credentials or state embedded |
| WS /v1/ws | Authentication, state, controls and optional numerical audio |
| GET /v1/artwork/{id} | Current cached artwork only. Supply `Authorization: Bearer <key>`. Use the relative path provided by playback against the same HTTP host and port while connected. 401 means no valid access, 404 means no longer current or missing. |

Fetch artwork once per changed reference. Decode by Content-Type using a bounded stream or skip if too large. Keep reading WS while fetching. Never follow a supplied external URL. Data from names and metadata must be treated as untrusted display text.

## Session, availability and subscriptions

The server sends `hello`, `subscribed`, then `snapshot`. Every server message includes `v:1` and `time_ms` (Unix epoch milliseconds on the Pi, use a 64-bit integer). This is send time except for ready audio frames, which carry capture-processing time. Use a local monotonic clock to interpolate between frames. Ignore unknown extra fields and future event types. Require a supported major version. All client messages after auth omit v.

```json
{"type":"hello","v":1,"time_ms":1800000000000,"bands":[8,16,32,64],"min_hz":45,"max_hz":16000,"floor_db":-62,"ceiling_db":-8,"max_rate":30}
{"type":"subscribed","v":1,"time_ms":1800000000001,"topics":["playback","queue","bluetooth","speaker"],"hz":10,"bands":16}
```

Each line in these examples is one message. To **replace** this client's subscription send any subset of the seven topic names, including an empty list. Integers only for hz (1–30, default 10) and bands (8, 16, 32 or 64, default 16). A new `subscribed` echoes the applied settings and a fresh snapshot follows. The initial subscription has no audio cost. No other client is affected.

```json
{"type":"subscribe","topics":["playback","bluetooth","levels","spectrum","beat"],"hz":20,"bands":32}
```

| Topic | Use |
| --- | --- |
| playback | Source, controls, transport, station list, track, progress, software gain |
| queue | Current local track ID, totals, first five upcoming selections |
| bluetooth | Receiver state and active device |
| speaker | Separate read-only estimate from the FLIRC remote |
| levels | Digital stereo and mix RMS and peak |
| spectrum | Normalised FFT band array |
| beat | Last onset, estimated tempo and confidence |

The requested rate is a ceiling for sampling changes, per stream. State and audio can each arrive in a tick. Session replies, snapshots and command results are immediate. Player sampling is up to 8 Hz, radio metadata normally refreshes every 15 seconds and Bluetooth polls about every 1.5 seconds while active, 5 seconds otherwise. Audio is limited by the monitor hop rate and scheduling. No unchanged state heartbeat is required. Optional `{"type":"ping"}` returns `{"type":"pong","v":1,"time_ms":1800000000000}`.

### Initial state and event handling

Example full default snapshot with a shortened station list for readability.

```json
{
  "v":1,"time_ms":1800000000100,"type":"snapshot",
  "data":{
    "online":true,
    "playback":{
      "source":"local","status":"playing",
      "title":"River","artist":"The Trio","album":"Water",
      "artwork":"/v1/artwork/42","duration":241.5,"position":24.2,
      "volume":0.55,"muted":false,"radio":null,
      "stations":[{"id":"classic-fm","name":"Classic FM"}],
      "sources":["local","radio","bluetooth"],
      "controls":["source","volume","volume_up","volume_down","mute","stop","toggle","pause","next","previous","seek"]
    },
    "queue":{"revision":7,"current":84,"count":1,"seconds":199,
      "upcoming":[{"track_id":95,"title":"Sun","artist":"The Trio"}]},
    "bluetooth":{"available":true,"state":"inactive","connected":false,"name":null},
    "speaker":{"source":"pi-jukebox","steps":27,"muted":false}
  }
}
```

Replace your entire cache with snapshot.data. Subsequent `state` events contain only changed **top-level categories**. Replace each received category in full, retain omitted categories and clear fields on null. Do not merge nested objects or arrays. Audio frames have a separate lifetime. For example, this changes the speaker estimate without affecting the browser volume.

```json
{"v":1,"type":"state","time_ms":1800000000200,"data":{"speaker":{"source":"tv","steps":28,"muted":false}}}
```

- `online` is always included in snapshots. If the kiosk disconnects, subscribed state categories become null and online becomes false. Disable controls. When the browser returns, new values arrive automatically. Independent audio monitoring can still operate.
- Source is `local`, `radio` or `bluetooth`. Local includes library, classic jukebox and previously ripped CDs. The existing CD feature imports discs and has no separate live CD player. A deck is a Bluetooth source. Its transport and volume cannot be inferred from its name. Status is idle, loading, playing, paused or error. Bluetooth idle means no active media transport. Device connection is separate.
- Title, artist, album, artwork, duration and position can each be null. Duration and position are seconds. Position is rounded to tenths for local playback. Bluetooth metadata depends on optional BlueZ MediaPlayer1 data and may lag or be absent. Radio provides `radio:{"id":"classic-fm","name":"Classic FM","text":"Live programme"}` or null. Text may be null. Live radio has no duration or seek. Use the station list sent by the Pi.
- Volume is browser gain 0–1, independent of muted. Both are null on Bluetooth. Speaker source is `tv`, `pi-jukebox` or null. Steps are a 0–50 estimate or null. Mute here is the remembered remote state. The remote drives the Edifier directly. Neither this estimate nor digital levels measure acoustic loudness.
- Queue may be null. Current is a local track ID or null. Count and seconds refer to the full upcoming queue. Preview strings are limited to 120 Unicode code points, with up to 160 for current track fields. Revision changes on mutations. Switching sources retains the local queue.
- Bluetooth state is unavailable, inactive, not_connected, pairing, connected, audio_playing or error. Connected can be null if unavailable. Name may be null. No addresses, pairing codes, trusted list or paths are transmitted.

## Commands

Check `playback.controls` immediately before sending. Use a distinct string ID matching `[A-Za-z0-9_.-]{1,40}` per request. Omit unspecified fields. Numeric inputs must be finite JSON numbers. Unknown fields and arbitrary commands are rejected. Keep one command in flight and coalesce encoder changes.

```json
{"type":"command","id":"b1","name":"toggle"}
{"type":"command","id":"b2","name":"volume","value":0.35}
{"type":"command","id":"b3","name":"seek","value":42.5}
{"type":"command","id":"b4","name":"source","value":"radio","station":"classic-fm"}
{"type":"command","id":"b5","name":"source","value":"bluetooth"}
{"type":"command","id":"b6","name":"source","value":"local"}
```

| Name | Semantics |
| --- | --- |
| play, pause, toggle | Resume or pause the current player. Radio resumes live. Play requires a selection. Browser autoplay rules can require a touchscreen gesture first. |
| stop | Local pauses and returns to zero, preserving selections. Radio exits to the paused local item or idle. |
| next, previous | Local only, as enabled by the queue and history. Previous restarts after three seconds, otherwise goes back. |
| seek | Local only. Value in seconds from zero through known duration, capped at 86400. |
| volume | Absolute value 0–1, unmutes like the touchscreen slider. |
| volume_up, volume_down | Step by 0.05 with clamping and unmute. |
| mute, unmute | Change the player mute state without losing gain. |
| source | Value from sources. Radio requires a station ID from stations. Local exits radio and Bluetooth without clearing the queue. Bluetooth activates the receiver, leaving pairing to the touchscreen. Only source is available during Bluetooth playback. |

```json
{"type":"ack","v":1,"id":"b2","time_ms":1800000002000}
{"type":"error","v":1,"id":"b3","code":"unsupported","time_ms":1800000002100}
```

An ack confirms dispatch to the kiosk, not eventual stream availability. Read subsequent state for the actual result. IDs correlate responses only. Never blindly replay toggles or skips after a timeout. Error codes include `invalid_request` (bad JSON, arguments or command), `unknown_message`, `unsupported`, `invalid_position`, `invalid_volume`, `invalid_source`, `invalid_station`, `busy`, `switch_failed`, `command_failed`, `player_offline`, `player_timeout` and `rate_limit`. An unidentifiable request has id null. Recheck controls and state on rejection. Busy means another operation is in flight.

## Audio frames

```json
{"type":"audio","v":1,"time_ms":1800000002500,"status":"ready",
 "levels":{"mix":{"rms":0.1,"peak":0.3,"rms_dbfs":-20,"peak_dbfs":-10.46},
 "left":{"rms":0.1,"peak":0.3,"rms_dbfs":-20,"peak_dbfs":-10.46},
 "right":{"rms":0.1,"peak":0.3,"rms_dbfs":-20,"peak_dbfs":-10.46}},
 "spectrum":[0.15,0.32,0.67,0.51,0.42,0.23,0.1,0.02],
 "beat":{"onset_ms":1800000002480,"bpm":120.1,"confidence":0.8}}
```

Only requested numerical groups appear. For starting, idle, unavailable or disabled, the audio event has status only in addition to the envelope. Clear meters and tempo, keep your metadata and controls running. No raw audio is sent. There can be long gaps during silence. Use an expiry timer of at least two requested frame intervals or one second, whichever is longer.

- Default monitor is stereo float at 48 kHz, 1024 samples per analysis hop. Digital full scale 1.0 is 0 dBFS. Each channel reports linear RMS and absolute peak clamped to [0,1], plus 20 log10 of the respective amplitude floored at −120 dBFS. A full-scale sine has RMS around −3.01 dBFS. Mix aggregates samples from both channels without phase cancellation. Missing channels can be null. Map a meter with `clamp((rms_dbfs+60)/60,0,1)`.
- Default FFT is 4096 samples per channel with a Hann window. For N bands use edges `f(i)=min_hz*(max_hz/min_hz)^(i/N)`, i from 0 through N. Index zero is bass. Use geometric centre for labels. Power is averaged across channels and integrated using fractional FFT-bin overlap. Convert to 10 log10 power then map floor_db through ceiling_db to [0,1] and clamp. Per-hop smoothing moves 72% toward a rising target or 32% toward a falling one. More bars do not improve the physical FFT resolution (about 11.72 Hz by default).
- Flash once on a **changed**, non-null onset_ms. This is the latest detected energy rise. Slow subscriptions may miss intermediate beats. A refractory period of 260 ms limits double triggers. BPM uses the last eight intervals with median-based outlier rejection, roughly 40–231 BPM. Confidence is the inlier fraction with a five-interval minimum denominator. Under 0.6, BPM is null. Two seconds without onsets clears the estimate. Speech, syncopation, weak transients and double/half tempo are common limitations. These are display hints, unsuitable as a timing master.
- An Atom with its own microphone can omit audio topics. If the speakers are on a separate TV input, the Pi cannot monitor that signal.

## Reliability and limits

Up to eight concurrent sockets including handshakes. Send at most 20 messages per second per client and at most 2048 bytes per incoming command or subscription. Use a bounded receive buffer for **larger server messages**, especially snapshots with Unicode tags. Allow at least 16 KiB and handle oversized metadata by skipping the frame or reconnecting with a larger buffer. Do not assume field order. Process the latest frame and drop stale work. Never block socket reads while drawing or decoding images. Server send timeout is two seconds. Slow clients can be disconnected.

On disconnect clear pending commands and stale state. Rejoin Wi-Fi, rediscover after address changes, reconnect with jittered backoff (1, 2, 4, 8, then 15 seconds), authenticate and resubscribe. Never assume a session survives a network interruption. A fresh snapshot is authoritative. Code 4401 means authentication failed or the key changed. Stop and check credentials. 4429 indicates excess rate, 1009 oversized input and 1013 temporary backpressure. HTTP handshake refusal can indicate disabled access, wrong origin, different subnet or exhausted slots. The listener follows interface changes within roughly 12 seconds. A private Wi-Fi interface is preferred over Ethernet.

## Working Python client

Use Python 3.11+ with `python -m pip install "websockets>=14,<18"`. Save the following as `display.py` and run `python display.py raspberrypi.local`. Optionally add a port, then a supported no-argument command, for example `python display.py raspberrypi.local 8765 pause`. It sends that command once, on the first suitable snapshot. Omit it for passive operation.

```python
import asyncio
import getpass
import json
import random
import sys

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake


async def main():
    host = sys.argv[1] if len(sys.argv) > 1 else "raspberrypi.local"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8765
    command = sys.argv[3] if len(sys.argv) > 3 else None
    token = getpass.getpass("Device key: ").strip()
    delay = 1
    while True:
        state = {}
        try:
            async with connect(f"ws://{host}:{port}/v1/ws", open_timeout=6) as ws:
                await ws.send(json.dumps(dict(type="auth", v=1, token=token)))
                async for raw in ws:
                    msg = json.loads(raw)
                    kind = msg["type"]
                    if kind == "hello":
                        delay = 1
                        await ws.send(
                            json.dumps(
                                dict(
                                    type="subscribe",
                                    topics=["playback", "bluetooth", "levels", "beat"],
                                    hz=5,
                                    bands=16,
                                )
                            )
                        )
                    elif kind in ("snapshot", "state"):
                        if kind == "snapshot":
                            state.clear()
                        state.update(msg["data"])
                        p = state.get("playback") or {}
                        print(p.get("source"), p.get("title"), p.get("position"))
                        if command and command in p.get("controls", []):
                            request = dict(type="command", name=command, id="once")
                            command = None
                            await ws.send(json.dumps(request))
                    elif kind == "audio" and msg["status"] == "ready":
                        print(msg["levels"]["mix"]["rms_dbfs"], msg["beat"]["bpm"])
                    else:
                        print(msg)
        except ConnectionClosed as exc:
            if exc.rcvd and exc.rcvd.code == 4401:
                raise SystemExit("Check the device key")
        except (OSError, TimeoutError, InvalidHandshake):
            pass
        await asyncio.sleep(delay + random.random())
        delay = min(15, 2 * delay)


asyncio.run(main())
```

## Arduino ESP32 starter

Use a recent Arduino-ESP32 3.x core with [ESPmDNS](https://github.com/espressif/arduino-esp32/blob/master/libraries/ESPmDNS/src/ESPmDNS.h) supporting `MDNS.address(i)`, [WebSockets by Links2004](https://github.com/Links2004/arduinoWebSockets/blob/master/src/WebSocketsClient.cpp) and ArduinoJson 7. Older cores may name the IPv4 accessor `MDNS.IP(i)`. Set the WebSockets library build flag `WEBSOCKETS_MAX_DATA_SIZE=16384` if required. Provision credentials privately and give each board a unique host name. This minimal example assumes one Pi and uses serial input `t` as a button. It also supports a fixed IPv4 address by setting fallback to the address in Settings. Confirm discovery on your network before building permanent firmware.

```cpp
#include <WiFi.h>
#include <ESPmDNS.h>
#include <WebSocketsClient.h>
#include <ArduinoJson.h>

const char *ssid = "YOUR_WIFI";
const char *password = "YOUR_PASSWORD";
const char *key = "YOUR_24_CHARACTER_KEY";
const char *fallback = ""; // optional numeric IP
WebSocketsClient ws;
bool active = false, ready = false, canToggle = false;
unsigned long requestId = 0;

void event(WStype_t type, uint8_t *payload, size_t length) {
  if (type == WStype_DISCONNECTED) {
    ready = canToggle = false;
    return;
  }
  if (type == WStype_CONNECTED) {
    JsonDocument auth;
    auth["type"] = "auth";
    auth["v"] = 1;
    auth["token"] = key;
    String frame;
    serializeJson(auth, frame);
    ws.sendTXT(frame);
    return;
  }
  if (type != WStype_TEXT) return;
  JsonDocument msg;
  if (deserializeJson(msg, payload, length)) return;
  const char *kind = msg["type"] | "";
  if (!strcmp(kind, "hello")) {
    ready = true;
    ws.sendTXT(R"({"type":"subscribe","topics":["playback","spectrum"],"hz":10,"bands":16})");
  } else if (!strcmp(kind, "state") || !strcmp(kind, "snapshot")) {
    JsonVariant data = msg["data"];
    if (!strcmp(kind, "snapshot") || data["online"] == false)
      canToggle = false;
    if (!data["playback"].isNull()) {
      JsonVariant p = data["playback"];
      canToggle = false;
      for (JsonVariant c : p["controls"].as<JsonArray>())
        if (c == "toggle") canToggle = true;
      Serial.println(p["title"] | "No title");
    }
  } else if (!strcmp(kind, "audio") && msg["status"] == "ready") {
    float bass = msg["spectrum"][0] | 0.0f;
    Serial.printf("Bass %.2f\n", bass);
  } else if (!strcmp(kind, "error") || !strcmp(kind, "ack")) {
    Serial.println(msg["code"] | "Accepted");
  }
}

void setup() {
  Serial.begin(115200);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(ssid, password);
  while (WiFi.status() != WL_CONNECTED) delay(250);
  MDNS.begin("jukebox-display-1");
  ws.onEvent(event);
  ws.setReconnectInterval(4000);
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) {
    if (active) ws.disconnect();
    active = ready = canToggle = false;
    delay(100);
    return;
  }
  if (!active) {
    int n = MDNS.queryService("pi-jukebox", "tcp");
    if (n > 0) ws.begin(MDNS.address(0), MDNS.port(0), "/v1/ws", "");
    else if (*fallback) ws.begin(fallback, 8765, "/v1/ws", "");
    else { delay(3000); return; }
    ws.setExtraHeaders(""); // remove the library's default file origin
    active = true;
  }
  ws.loop();
  if (Serial.available() && Serial.read() == 't' && ready && canToggle) {
    String frame = String("{\"type\":\"command\",\"name\":\"toggle\",\"id\":\"") +
                   String(++requestId) + "\"}";
    ws.sendTXT(frame);
  }
  delay(1);
}
```

This starter reconnects to the same address on socket loss and resolves again after a Wi-Fi loss. For a permanent controller add backoff and re-resolution on repeated socket failure, stop retries on bad credentials, debounce inputs and track pending IDs. Never print the authentication frame. Use a hardware-specific drawing task consuming a one-frame buffer. The example has not been compiled or tested on a physical ESP32.

## Acceptance checks

1. On the Pi start local music. On another computer connect the simulator. Verify art, source, artist, duration and progress. Compare seek, pause, previous, next, mute and stop against the touchscreen. Confirm the local queue survives stop and a source change.
2. Select radio. Check the station name and metadata when available. Confirm no seek. Switch to Bluetooth. Pair on the touchscreen and stream audio. Expect name and levels, with no local media controls. Repeat with an imported CD and turntable. Check the sound at the DAC separately.
3. Run the Python client and a second browser together. Select 8 bands at 5 Hz on one and 64 at 30 Hz on the other. Toggle Analyse off, inspect messages and confirm independent behaviour. Disable analysis server-side only if needed with `PI_JUKEBOX_EXTERNAL_ANALYSIS_ENABLED=false` in the service environment and restart the app. Metadata and controls should remain available.
4. Disconnect, reconnect, restart a client and interrupt Wi-Fi. Verify snapshots replace stale state. Try an incorrect key, a malformed message and an unsupported command. Replace the key and verify old sessions lose access. Disable LAN access when finished.
5. If discovery fails, try the numeric URL, confirm both devices share a subnet, check wireless client isolation and use the simulator message inspector. If audio is idle while music plays, check that the sound reaches the default PipeWire sink. No analysis can see a separate analogue path or reconstruct the actual speaker position.

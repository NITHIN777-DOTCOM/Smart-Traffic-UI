# Hardware API: UI ↔ Pi runner ↔ ESP32

The contract between this UI, the Raspberry Pi edge runner and the ESP32 signal controller.

- **Existing** parts are read from the PPO repo (`smart_traffic_ppo` at commit `dfd7c5e`, read-only).
  Every value cites `file:line`.
- Parts that the repo does not define are marked **proposed**. They are what the UI's
  `ApiDataSource` (`src/data/api/ApiDataSource.ts`) expects from a real Pi; nothing has run
  against a real Pi yet.
- The Hardware page (`/node/:id/hardware`) simulates both layers with `src/hardware/sim.ts`, using
  the protocol constants in `src/hardware/protocol.ts`. Its unit tests are in
  `src/hardware/sim.test.ts` (`npm test`).

Paths below are relative to `smart_traffic_ppo/`.

## 1. Layers

```
cameras ──frames──▶ Raspberry Pi: intersection_runner.py ──USB serial──▶ ESP32: esp32_4head_traffic.ino ──GPIO──▶ 4 R/Y/G heads
                    (perception → state → policy →                       (validate → apply → watchdog)
                     governor → SignalProgram → fail-safe)
                         ▲
                         │ HTTP + WebSocket (proposed)
                        UI
```

The safety layer is local to the node and always active. The signal program owns minimum green,
yellow and all-red. The runner drives all-red on a sustained feed failure, a policy or validation
failure, or a hardware-acknowledgement failure (paper.tex:357-359).

## 2. Existing transport A: USB serial, four-head controller (used by the runner)

This is the transport the edge runner uses when `signal_output.enabled: true`
(intersection_runner.py:160-168; intersection.yaml:18-22).

| Setting | Value | Source |
|---|---|---|
| Link | USB serial, CP210x/CH340 auto-discovery under `/dev/serial/by-id/` | esp32_client.py:30-34 |
| Baud | 115200 | esp32_client.py:14; intersection.yaml:21; esp32_4head_traffic.ino:8 |
| Ack read timeout | 0.2 s | esp32_client.py:15; intersection.yaml:22 |
| Wait after opening the port | 1.5 s (the board resets on open; boot text is discarded) | esp32_client.py:16, 21-25, 63-65 |
| DTR/RTS | held low before opening | esp32_client.py:55-61 |
| Frame rate | one frame per control tick, every 5 s | intersection.yaml:7; intersection_runner.py:129, 440, 516-519 |
| ESP32 watchdog | all-red if no frame for 15 s | esp32_4head_traffic.ino:9-11, 118-119 |

### 2.1 Mask encoding

The mask has 12 bits: 3 bits per head, with heads in the order **North, East, South, West**
(signal_program.py:13, 30-39; esp32_4head_traffic.ino:12-14).

`bit = head_index × 3 + {red: 0, yellow: 1, green: 2}`. A malformed aspect map encodes as all-red
(signal_program.py:38).

| State | Aspects (N, E, S, W) | Mask |
|---|---|---|
| All red | R R R R | `585` (`0x249`, esp32_4head_traffic.ino:15) |
| J1 West + East green (EW-through) | R G R G | `2145` |
| J1 South green (NS-*) | R R G R | `777` |
| J1 West only (EW-protected) | R R R G | `2121` |
| J1 West yellow | R R R Y | `1097` |
| J1 West + East yellow | R Y R Y | `1105` |

J1 is a T-junction, so the North head has no road and is always red.

### 2.2 Messages

| # | Direction | Payload | Purpose | Expected reply | Timeout / on failure | Source |
|---|---|---|---|---|---|---|
| S1 | ESP32 → Pi | `READY 4head_lcd_v1` | boot banner, sent after the firmware applies all-red | none (the Pi discards it) | — | esp32_4head_traffic.ino:109; esp32_client.py:65 |
| S2 | Pi → ESP32 | `<mask>\n`, ASCII decimal 0–4095, e.g. `2145\n` | set all four heads | `OK <mask>` exactly echoing the mask | no valid reply within 0.2 s → the Pi logs it, closes the port and returns `False` | esp32_client.py:86-108 |
| S3 | ESP32 → Pi | `OK <mask>` | mask validated and applied to the LEDs | — | — | esp32_4head_traffic.ino:102 |
| S4 | ESP32 → Pi | `REJ <mask> invalid_head` / `REJ <mask> ns_ew_conflict` / `REJ <raw> out_of_range` | rejected; the ESP32 has applied **all-red** | — | the Pi treats it as a failed send | esp32_4head_traffic.ino:77-85, 95-101; esp32_client.py:101-102 |
| S5 | ESP32 → (Pi) | `REJ 0 watchdog` | no frame for 15 s, so the ESP32 forced all-red | — | normally unheard: the link is what failed | esp32_4head_traffic.ino:118-119 |

Validation on the ESP32: each head must have exactly one lamp lit, and North/South may not show
yellow or green while East/West does (esp32_4head_traffic.ino:77-85). The Pi also refuses masks
outside 0–4095 before sending (esp32_client.py:88-90).

### 2.3 What the runner does with the ack

`_push_signal_output()` sends the safe aspects each tick. If `send_mask` returns `False`, it calls
`SignalProgram.fail_safe()`: all-red, nothing pending, timers reset (intersection_runner.py:322-333;
signal_program.py:93-100). The next tick calls `connect()` again, which reopens the port
(esp32_client.py:45-76, 91-92). The client itself does not retry. The "retry" is the next 5 s
tick, and the ESP32's 15 s watchdog covers three missed ticks (esp32_4head_traffic.ino:9-10).

Note: frames go out only once per tick. With a 5 s tick and a 3 s yellow + 2 s all-red
clearance, `advance()` can pass through both clearance states between two ticks, so the LEDs may
show yellow for a whole tick and never show the all-red interval itself (signal_program.py:122-134,
136-165; intersection_runner.py:342, 440). The Hardware page shows this when you choose "Once per
5 s control tick". Its default, **proposed**, also pushes a frame whenever the aspects change, so
the LEDs follow the 3 s / 2 s timing exactly; the 5 s frame stays as the keep-alive.

## 3. Existing transport B: Wi-Fi TCP, two-head prototype (not used by the runner)

This is the earlier prototype driven by `traffic_light_bridge.py`. It stays in the repo but is
not part of the edge runner.

| Setting | Value | Source |
|---|---|---|
| Link | TCP, ESP32 is a single-client server on port 8888 | esp32_wifi_controller.ino:31-34, 101-107; esp32_wifi_client.py:11 |
| Connect timeout | 5.0 s; reconnect after 2.0 s | esp32_wifi_client.py:11-12, 37-44 |
| Payload | `<mask>\n`, decimal 0–63 (6 bits: S1 R/G/B = 0x01/0x02/0x04, S2 R/G/B = 0x08/0x10/0x20) | esp32_wifi_controller.ino:15-18, 46-57; traffic_light_bridge.py:60-61 |
| Mapping | NS green → `S1_GREEN \| S2_RED` (18); EW green → `S1_RED \| S2_GREEN` (17) | traffic_light_bridge.py:64-72 |
| Ack | **none**: fire-and-forget | esp32_wifi_client.py:26-35 |
| Yellow | not sent | traffic_light_bridge.py:33-41 |
| Fail-safe | outputs off at boot only; no watchdog and no all-red on disconnect ("flagged here, not built") | esp32_wifi_controller.ino:75, 96-100 |

Because this transport has no ack and no watchdog, the UI does not model it. A real deployment
should use transport A.

## 4. Runner rules the UI simulates

| Rule | Behaviour | Source |
|---|---|---|
| Start | push all-red and verify it before control begins | intersection_runner.py:281-282 |
| Tick | every 5 s: read cameras → decide (phase-end cadence) → push one frame | intersection_runner.py:335-440, 516-519; intersection.yaml:7, 17 |
| Camera read fails | reuse that road's last detections and count consecutive failures; reset on the next good read | intersection_runner.py:366, 372-378 |
| Sustained feed failure | 3 consecutive failures on any road → `RuntimeError("safe_all_red_feed_failure:<roads>")` → fail-safe until the feed returns | intersection_runner.py:130-132, 398-408 |
| Policy / validation error | any exception while deciding → `fail_safe()`, standing decision cleared; the next tick decides afresh | intersection_runner.py:435-439 |
| Ack failure | `fail_safe()` for that tick; each later tick decides, pushes and fails again until an `OK` comes back | intersection_runner.py:328-332 |
| Recovery | after a fail-safe the program sits in all-red; the next request goes green once 2 s of all-red have elapsed | signal_program.py:131-133, 154-156; traffic.yaml:7 |
| Timing | yellow 3 s, all-red 2 s, min green 15 s, max green 60 s | traffic.yaml:2-7 |

## 5. UI ↔ Pi endpoints (proposed)

These match `ApiDataSource`. JSON over HTTP, plus one WebSocket.

| Endpoint | Body / reply | Purpose |
|---|---|---|
| `GET /api/status` | `DeviceStatus`: `{ piOnline, ip, esp32, cameras, camerasLabel, lastSwitch, failsafe: { active, applicable, reason } }` | device tiles, header chip |
| `GET /api/mode` | `{ "mode": "ppo" \| "lqf" \| "round_robin" }` | current controller |
| `POST /api/mode` | request `{ "mode": "lqf" }` → reply `{ "mode": "lqf" }`, **sent once the clearance has run** | switch controller |
| `GET /api/mode/history` | `ModeChange[]` | recent switches |
| `GET /api/modes` | `{ "ppo": true, "lqf": true, "round_robin": true }` | which controllers the Pi has |
| `GET /api/metrics?range=clip\|session` | `Metrics` | dashboard |
| `WS /ws/decisions` | one `Decision` JSON per message | Live Junction, dashboard |
| `WS /ws/hardware` (new) | events, below | Hardware page with a real Pi |

`/ws/hardware` events, one JSON object per message (proposed):

```json
{ "type": "frame",    "t": 125.0, "mask": 2145, "aspects": { "North": "red", "East": "green", "South": "red", "West": "green" } }
{ "type": "ack",      "t": 125.0, "reply": "OK 2145" }
{ "type": "ack_timeout", "t": 130.2, "mask": 2145, "timeoutS": 0.2 }
{ "type": "failsafe", "t": 130.2, "active": true, "reason": "esp32_ack_timeout" }
{ "type": "camera",   "t": 135.0, "arm": "south", "ok": false, "consecutiveFailures": 2 }
{ "type": "mode",     "t": 140.0, "mode": "lqf", "pending": true, "effectiveAt": 145.0 }
```

The `reason` values match the runner's: `esp32_ack_timeout`, `safe_all_red_feed_failure:<roads>`,
`policy_failure: <error>`, `esp32_rejected:<reason>`.

**Mode switch (proposed).** The runner picks its controller at start-up and has no run-time switch
(intersection_runner.py:172-212, 311-320). The proposal: the Pi queues the new controller, lets the
current green run into yellow (3 s) and all-red (2 s), or waits for a clearance already under way,
then makes the new controller's first decision and replies to `POST /api/mode`.

## 6. Sequences

### 6.1 Normal phase change

```mermaid
sequenceDiagram
  participant C as Cameras
  participant P as Pi runner
  participant E as ESP32
  participant U as UI
  loop every 5 s tick
    C->>P: frames (one per road)
    P->>P: state → policy → governor → SignalProgram.request()
    P->>E: "2145\n" (W+E green)
    E-->>P: "OK 2145"
    P-->>U: ws decisions / hardware frame+ack (proposed)
  end
  Note over P: green runs out → yellow 3 s → all-red 2 s (inside SignalProgram)
  Note over P,E: frames go out only at ticks: the next tick carries whatever the program shows then
  P->>E: "777\n" (S green)
  E-->>P: "OK 777"
```

With the proposed "push on change", the Pi also sends `1105\n` (W+E yellow) when yellow starts
and `585\n` when all-red starts (section 2.3).

### 6.2 Mode switch (proposed)

```mermaid
sequenceDiagram
  participant U as UI
  participant P as Pi runner
  participant E as ESP32
  U->>P: POST /api/mode {"mode":"lqf"}
  alt a green is running
    P->>E: yellow mask (e.g. "1105\n")
    E-->>P: "OK 1105"
    P->>E: "585\n" after 3 s
    E-->>P: "OK 585"
  else already in yellow/all-red
    P->>P: wait for that clearance to end
  end
  P->>P: LQF makes the first decision
  P->>E: new green mask
  E-->>P: "OK <mask>"
  P-->>U: {"mode":"lqf"}
```

### 6.3 Ack timeout → fail-safe all-red

```mermaid
sequenceDiagram
  participant P as Pi runner
  participant E as ESP32
  P->>E: "2145\n"
  Note over E: link lost: frame never arrives
  P->>P: no "OK 2145" within 0.2 s → close port
  P->>P: SignalProgram.fail_safe() → all-red (software)
  Note over E: still showing the last applied mask
  loop each 5 s tick
    P->>P: reopen port, wait 1.5 s
    P->>E: decided mask
    P->>P: no ack → fail_safe() again
  end
  Note over E: 15 s without a frame → watchdog: LEDs all-red, prints "REJ 0 watchdog"
```

### 6.4 Camera feed lost

```mermaid
sequenceDiagram
  participant C as South camera
  participant P as Pi runner
  participant E as ESP32
  C--xP: read fails (tick 1): reuse last detections, count 1/3
  C--xP: read fails (tick 2): count 2/3
  C--xP: read fails (tick 3): count 3/3
  P->>P: safe_all_red_feed_failure:south → fail_safe()
  P->>E: "585\n"
  E-->>P: "OK 585"
  loop while the feed is down
    P->>E: "585\n" each tick
    E-->>P: "OK 585"
  end
```

### 6.5 Recovery

```mermaid
sequenceDiagram
  participant C as Cameras
  participant P as Pi runner
  participant E as ESP32
  C->>P: frames again → failure count reset to 0
  P->>P: no degraded roads, decision point (all-red, nothing pending)
  P->>P: request phase; all-red has lasted ≥ 2 s → green starts now
  P->>E: green mask
  E-->>P: "OK <mask>"
  Note over P,E: after an ack timeout, recovery is the first tick whose frame gets "OK"
```

## 7. What the simulation does not cover

- The Wi-Fi prototype (no ack and no watchdog to show).
- The governor's rules and the legality mask. The Hardware page follows the recorded decisions,
  which already include them.
- Topology reload (SIGHUP, intersection_runner.py:291-304) and the dashboard LCD text
  (esp32_4head_traffic.ino:43-62).

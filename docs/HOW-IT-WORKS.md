# Clamp — how it works (current, 2026-12-20 12:50 SGT)

Clamp is a desk-companion robot: an SO-101 arm that watches you work, roasts you in Singlish when you
slack off, and does what you ask by voice (water, medication props, general tasks). One personality,
two behaviours: **WATCH** (proactive comedy) and **HELP** (voice → real task). This is the single
current description; older notes in `docs/team/DECISIONS.md` are history.

## Architecture

```mermaid
flowchart LR
  subgraph Laptop["Felix's Mac"]
    subgraph Browser["Chrome · 127.0.0.1:3000"]
      CAM[Webcam] --> MP[MediaPipe face tracking<br/>head down / away / yawn]
      CAM --> COMP[Canvas: YOU · SCREEN · CLAMP'S EYE<br/>1536×432 @ 2 fps]
      SCR[Screen share] --> COMP
      MIC[Mic] --> RTC
      COMP --> RTC[WebRTC to OpenAI]
      BARK[Pre-decoded voice clips] --> SPK[Speaker]
    end
    subgraph App["App server (Node) · :3000"]
      SIG[macOS signals helper<br/>front app · tab title · idle] --> DIR
      DIR[Director<br/>state machine + cooldowns]
      TOOLS[Tool executor<br/>robot_task · log_taken · set_reminder]
      LOG[(Session log<br/>.cache/sessions)]
    end
    ROB[Robot service · :8799<br/>warm RUA client, precompiled gestures,<br/>RUA agent loop for tasks]
    GATE[DéjàUndo safety server · :8080<br/>Mabel's auditor + memory]
  end
  MP -- vision events /api/buddy --> DIR
  DIR -- bark id, instant --> BARK
  DIR -- gesture --> ROB
  DIR -- context + 'roast now' (sideband) --> LIVE
  RTC <--> LIVE[OpenAI gpt-live-1.2<br/>voice + video brain]
  LIVE -- function calls --> TOOLS
  TOOLS -- medication check first --> GATE
  TOOLS -- task --> ROB
  ROB -- jobs --> RUA[Hebbian RUA Cloud<br/>api.hebbianrobotics.com, SIN]
  RUA --> PI[Shared Raspberry Pi<br/>controller] --> ARM[SO-101 arm<br/>host11-robot2-arm1]
  RUA --> WCAM[Wrist camera<br/>host10_arm12_wrist] --> ROB
  ROB -- /camera.jpg --> COMP
```

## What happens when you slack off (WATCH)

1. Signal: MediaPipe (head down 1.5 s, face gone 2.5 s, yawn) or the macOS helper (YouTube/X/Reddit tab 2 s).
2. Director decides in < 1 ms and, in the same tick: plays a pre-recorded Singlish clip in the browser
   (~0 ms), sends a gesture to the robot service (accepted ~100 ms over the cloud; visible motion
   ~200–500 ms), and tells gpt-live what happened plus "roast now" with today's counts.
3. gpt-live speaks a specific roast ~1–2 s later, escalating per slip (gentle → sarcastic → meltdown →
   incident report). Repeats at most every 30 s. You can talk back.

## What happens when you ask for something (HELP) — being built 12:42–13:05

1. You say "Clamp, pass me box A" / "remind me to drink water".
2. gpt-live calls a tool: `robot_task`, `log_taken` or `set_reminder` (contract §6).
3. Medication props go to Mabel's auditor first (`POST :8080/api/simulate`); BLOCK = no motion,
   Clamp says why. Fails closed if the auditor is down.
4. The robot service runs RUA's own agent loop (`gpt-6.1-terra` + cameras) to do the task, slowly,
   handing items to a fixed HANDOFF spot. Roasts pause during the task and 60 s after.

## Models

| Role | Model |
| --- | --- |
| Voice, video, conversation | `gpt-live-1.2` |
| Backend reasoning / robot agent loop | `gpt-6.1-terra` |
| Pre-recorded clips (47+) | `gpt-realtime-2.1-mini` (voice `marin`, Singaporean accent) |

## Start the demo (order matters)

Prereqs once: `rua auth login` + `rua select 945a9ed8-bf27-4790-9c84-63fead891cc2`; `app/.env` has
`OPENAI_API_KEY`; Node 24.15 (`fnm use 24.15.0`); `uv`.

```sh
# 1. Mabel's safety server (worktree of mabel/med-safety-arm)
cd ~/Projects/_worktrees/hebbian-robotics-v1/mabel-med-safety-arm
env -u SUPABASE_URL -u SUPABASE_KEY -u OPENAI_API_KEY uv run --frozen gatekeep-server   # :8080

# 2. Robot service → REAL arm (a human must be at the arm)
cd ~/Projects/hebbian-robotics-v1
RUA_TARGET=cloud RUA_CLOUD_MOTION_SUPERVISED=yes RUA_ARM=host11-robot2-arm1 \
GESTURE_PAN_OFFSET_DEG=-48 GESTURE_SPEED_SCALE=0.35 GESTURE_DENY=table_slap ARMCAM=cloud \
uv run --project ~/Projects/rua --locked python robot/service.py                         # :8799
#    Sim instead: ./sim/start-server.sh ; ./sim/start-mujoco.sh ; then run robot/service.py with no env

# 3. App
cd app && npm run dev                                                                      # :3000

# 4. Chrome → http://127.0.0.1:3000 (exact host) → allow cam+mic → "Wake Clamp" → share screen
```

Health checks: `curl :8799/health` (target, warm, armcam) · `rua state` (arm `holding`?) ·
`GET :3000/api/latency` (hops) · `curl :8080/api/health`.

## Known issues (12:50)

- **Shared Pi controller drops** (11:02, 11:43, 11:55, 12:24, 12:39). The arm returns **disabled**, so
  gestures fail silently. Fix now: `rua connect && rua enable host11-robot2-arm1 --expected-revision host11-robot2-arm1=<rev>`.
  Auto re-enable (supervised) is being added to the robot service.
- **Wrist camera** (`host10_*`, on the other team's host) drops in and out; the panel shows "arm cam offline".
- `table_slap` is off until the real table height is checked; face-follow off (`BUDDY_LOOK=0`).
- Disabling the arm drives it to an unknown rest pose: support the arm first.
- Supabase: Mabel is the single writer (her rule); Clamp's cloud writes are off.

## Tuning (app/.env, restart app)

`DEMO=1` short thresholds · `BUDDY_EXIT_MS=1500` · `BUDDY_SLEEPY_IDLE_S=90` · `BUDDY_RENAG_MS=30000` ·
`BUDDY_SPEECH_EAGERNESS=medium` · `BUDDY_LOOK=0`. Robot: `GESTURE_SPEED_SCALE`, `GESTURE_PAN_OFFSET_DEG`, `GESTURE_DENY`.

> For the combined submission, use [Clamp Cue desk mode](../README.md#open-clamp-cue). The hardware configuration below is a separate operator workflow.

# Clamp Cue — how it works (current, 2026-12-20 14:45 SGT)

Clamp is a desk-companion robot: an SO-101 arm that watches you work, roasts you in Singlish when you
slack off, and does what you ask by voice (water, medication props, general tasks). One personality,
two behaviours: **WATCH** (proactive comedy) and **HELP** (voice → real task). This is the single
current description; older notes in `docs/team/DECISIONS.md` are history.

## Architecture

```mermaid
flowchart LR
  subgraph Browser["Chrome · 127.0.0.1:3000"]
    CAM[Webcam] --> MP[MediaPipe face tracking]
    CAM --> COMP[Canvas composite 1536×432<br/>YOU · SCREEN · CLAMP'S EYE<br/>2 fps; DRIVE WINDOW: eye = 2/3, 5 fps for 20 s after arm tools]
    SCR[Screen share] --> COMP
    MIC[Mic] --> RTC[WebRTC]
    COMP --> RTC
    BARK[Pre-decoded clips] --> SPK[Speaker]
  end
  subgraph App["App server (Node) · :3000"]
    DIR[Director<br/>state machine + cooldowns]
    FP[FAST PATH<br/>transcript keywords → arm<br/>left/right/up/down/grab/let go/home/wave/stop]
    TOOLS[Tool executor<br/>gesture · nudge · go_home · robot_task · stop_robot · log_taken · set_reminder<br/>de-dupes calls the fast path already did]
    LOG[(Session log + hop timings<br/>scripts/hops.mjs)]
  end
  RTC <--> LIVE[gpt-live-1.2<br/>voice + video]
  LIVE -- transcript deltas --> FP
  LIVE -- delegation --> BE[Backend gpt-6-luna<br/>reasoning none · priority tier]
  BE -- function call --> TOOLS
  MP -- vision events --> DIR
  SIG[macOS signals helper] --> DIR
  DIR -- bark id --> BARK
  DIR -- 'roast now' sideband --> LIVE
  FP -- nudge/gesture/stop --> ROB
  TOOLS -- meds first --> GATE[Prop safety checker on port 8080]
  TOOLS --> ROB[Robot service :8799<br/>precompiled gestures · /nudge receding horizon · /home<br/>task agent: gpt-6.1-terra + pick_and_place + look_survey]
  ROB --> RUA[RUA Cloud SIN] --> PI[Shared Pi] --> ARM[SO-101 host11-robot2-arm1]
  RUA -. cameras .-> CAMS["host10_arm12_wrist (OTHER team's arm!)<br/>overview 1280×720 (shows our table)"]
  CAMS -. jpeg .-> ROB
  ROB -- /camera.jpg --> COMP
```

## What happens when you slack off (WATCH)

1. Signal: MediaPipe (head down 1.5 s, face gone 2.5 s, yawn) or the macOS helper (YouTube/X/Reddit tab 2 s).
2. Director decides in < 1 ms and, in the same tick: plays a pre-recorded Singlish clip in the browser
   (~0 ms), sends a gesture to the robot service (accepted ~100 ms over the cloud; visible motion
   ~200–500 ms), and tells gpt-live what happened plus "roast now" with today's counts.
3. gpt-live speaks a specific roast ~1–2 s later, escalating per slip (gentle → sarcastic → meltdown →
   incident report). Repeats at most every 30 s. You can talk back.

## What happens when you ask for something (HELP) — live since 13:00 on the real arm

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

# First run only, from the repository root: python3 robot/controller_auth.py init
# Private terminal: python3 robot/controller_auth.py operator (browser username operator)
# 2. Robot service → REAL arm (a human must be at the arm)
cd ~/Projects/hebbian-robotics-v1
RUA_TARGET=cloud RUA_CLOUD_MOTION_SUPERVISED=yes RUA_CLOUD_AUTO_REENABLE=yes RUA_ARM=host11-robot2-arm1 \
GESTURE_PAN_OFFSET_DEG=-48 GESTURE_SPEED_SCALE=0.6 GESTURE_DENY=table_slap \
TASK_MAX_JOINT_SPEED=1.5 NUDGE_MAX_JOINT_SPEED=1.2 TASK_REASONING_EFFORT=none TASK_MAX_TURNS=16 \
TASK_CAMERAS=overview ARMCAM=cloud ARMCAM_CAMERA=overview TASK_DIRECT_SPOTS=yes \
uv run --project ~/Projects/rua --locked python robot/service.py                         # :8799
#    Sim instead: ./sim/start-server.sh ; ./sim/start-mujoco.sh ;
#    ROBOT_PORT=8797 ARMCAM=off uv run --project ~/Projects/rua --locked python robot/service.py
#    and start the app with ROBOT_URL=http://127.0.0.1:8797 ; watch it in the RUA viewer (:8793)

# 3. App
cd app && npm run dev                                                                      # :3000

# 4. Chrome → http://127.0.0.1:3000 (exact host) → allow cam+mic → "Wake Clamp" → share screen
# 5. Optional click panel (also for OpenAI Skydive computer use): python3 robot/panel.py → http://127.0.0.1:8800
```

Health checks: `python3 robot/controller_auth.py health` (target, warm, armcam) · `rua state` (arm `holding`?) ·
`GET :3000/api/latency` (hops) · `curl :8080/api/health`.

## Voice tools (gpt-live-1.2 → backend gpt-6.1-terra → app server)

| Tool | What | Speed |
| --- | --- | --- |
| `gesture {name}` | wave, nod_yes, shake_no, point_at_user, celebrate, look_around, sigh_droop, menacing_lean, idle_breathe | instant (~0.1 s accept, ~0.4 s motion) |
| `robot_task {instruction, item}` | object tasks via RUA's agent loop; meds → Mabel's auditor first (fail closed) | sim 12–25 s via pick_and_place + auto-finish (13:10 real run was 119 s before) |
| `nudge {dx_mm,dy_mm,dz_mm,yaw_deg,grip}` / `go_home {}` | LIVE DRIVE (Skydive-style): gpt-live nudges ≤50 mm/axis while watching CLAMP'S EYE; user frame (+dx toward user, +dy user's left, +dz up) | accept 0.2–0.6 s real arm (13:28 test) |
| `stop_robot {}` | stop now; also fired by the server itself on "stop/berhenti/freeze/cancel/enough" during a task | ~0.1–0.7 s |
| `log_taken {item}` / `set_reminder {kind, minutes}` | Mabel log / water·medication·stretch reminders | — |

Operator pause (no roasts/gestures, tasks still OK): `curl -X POST -H 'Origin: http://127.0.0.1:3000' -H 'Content-Type: application/json' -d '{"seconds":180}' http://127.0.0.1:3000/api/director/pause`

## Latency now (13:36 real-arm test, session log hops)

| Path | Before (13:02) | Now |
| --- | --- | --- |
| "wave" speech end → tool start | 3.86 s | **0.48 s** (delegation 145 ms + luna 332 ms) |
| tool → arm accepted | 0.1 s | 0.1 s |
| fast-path keyword → arm (no delegation) | — | not yet measured live |
| cup task | 119 s, 12 turns | 35 s, 2–3 turns (but grasp missed: wrong camera, see below) |

## Known issues (13:45)

- **TASK CAMERA IS WRONG ARM:** `host10_arm12_wrist` is the other team's wrist camera (host10). Our arm has no
  wrist cam. `rua camera list` → `host10_arm12_wrist`, `overview`. `overview` sees our table (oblique). Fix in
  progress: use `overview` + table-plane calibration (pixel → mm).

- **Arm went limp (all 6 motors lost torque)** → interlock `recovery_approval_required`; RUA blocks motion.
  Check the 12 V supply, support the arm, then `rua approve-recovery host11-robot2-arm1` (or viewer button).
- **Shared Pi controller drops** (6× by 12:46). The robot service now re-enables the arm after a drop
  (`RUA_CLOUD_AUTO_REENABLE=yes`); manual fallback: `rua connect && rua enable host11-robot2-arm1 --expected-revision host11-robot2-arm1=<rev>`.
- **Task agent is slow** (13:10 cup run 119 s). Live mitigation: reasoning `none`, fewer bigger moves.
  Pick-and-place skill in progress. Details + numbers: `docs/RESEARCH.md`.
- **Wrist camera** (`host10_*`, on the other team's host) drops in and out; the panel shows "arm cam offline".
- `table_slap` is off until the real table height is checked; face-follow off (`BUDDY_LOOK=0`).
- Disabling the arm drives it to an unknown rest pose: support the arm first.
- Supabase: Mabel is the single writer (her rule); Clamp's cloud writes are off.

## Tuning (app/.env, restart app)

`DEMO=1` short thresholds · `BUDDY_EXIT_MS=1500` · `BUDDY_SLEEPY_IDLE_S=90` · `BUDDY_RENAG_MS=30000` ·
`BUDDY_SPEECH_EAGERNESS=medium` · `BUDDY_LOOK=0`. Robot: `GESTURE_SPEED_SCALE`, `GESTURE_PAN_OFFSET_DEG`, `GESTURE_DENY`,
`TASK_REASONING_EFFORT` (none/low/medium), `TASK_MAX_TURNS`, `TASK_MAX_JOINT_SPEED`, `TASK_CAMERAS`, `TASK_HANDOFF_XYZ`.

See also: `docs/RESEARCH.md` (all measured facts), `docs/LATENCY.md` (latency budget + 10× plan),
`docs/CONTRACT.md` (interfaces), `docs/team/` (coordination).

## Fiducial table plane: VLM says WHAT, classical CV says WHERE (added 14:10, not wired in yet)

`robot/fiducials.py` gives METRIC prop positions in the robot frame from the handheld `overview` camera. It
re-calibrates on every frame, so a moving camera does not matter (unlike `calibrate_overview.py`).

```mermaid
flowchart LR
  F[overview frame] --> D[find C1..C4 fiducials]
  S[taught spots C1..C4] --> Hm
  D --> Hm[homography px to table mm + refit on known square size]
  Hm --> Cam[camera centre from H]
  F --> P[prop fiducial px]
  P --> M[map to mm + parallax fix for prop height]
  Cam --> M
  M --> O[xyz_mm, z = table + height/2]
```

- Fiducials, auto-detected: ArUco `DICT_4X4_50` (ids 0-3 = C1-C4, 10 = `box_a`, 11 = `snack`; print with
  `--make-markers DIR`, A4 at 100 %, 40 mm) or Post-its (corners yellow, prop Post-it pink/blue on the prop's TOP).
  Avoid orange: the wooden table is HSV hue 18-19.
- Marker dictionaries are tried in order: 4X4_50, 5X5_100, 6X6_250, APRILTAG_36h11, 25h9, 16h5 (12 ms per frame
  for all six). The result lists every marker as `{dict, id, px}`. The corners are ids 0-3 of the first
  dictionary that shows 3 or more of them (`corner_dict`).
- Markers on a VERTICAL face (side of a cup or box): give the prop `mount: side`, `size_mm` (printed square), and
  `radius_mm` (cup) or `depth_mm` (box). The marker's pose comes from its 4 corners (PnP with the camera recovered
  from the table homography). For a cup, its corners lie on a chord `2r sin(s/2r)` that sits `r cos(s/2r)` in
  front of the axis. ASSUMES the square is upright and the face is vertical: `face_tilt_deg` and `edge_tilt_deg`
  report how far off it is. Synthetic test, box side: centre error mean 3.6 mm, max 18 mm.
- The marker taped on the cup (14:10 frames) decodes in NO OpenCV dictionary (all 21 tried, including AprilTag,
  inverted and 2x upscaled). Its light cells are hand-cut and not on a grid, and it bends round the cup.
  `square: dark` finds such a square anyway (black quad with 1-8 light cells, which must land on the table near
  the corners). It found the cup square in both live frames, plus one off-table false positive that the table
  filter removes. Default prop `cup` uses it (60 mm, r 38 mm, 110 mm tall: guesses, measure them). Synthetic
  hand-made square on a box side: mean 3.2 mm, max 14 mm.
- One corner hidden behind a prop is fine: the known marker size still fixes the perspective (3 centres + 12 corners).
  If the size check fails, `ok` is false instead of a guess.
- Synthetic test (`robot/test_fiducials.py`, random pinhole poses, props 0-80 mm tall), prop XY error:
  ArUco mean 0.4 mm / max 1.5 mm; Post-its mean 1.4 / max 5.4; low camera (18-35 degrees) on wood: ArUco mean 1.1 / max 5.2
  (25/25 located), Post-its mean 2.7 / max 8.5 (18/25 located, 7 refused). Without the height fix the error is 45-130 mm.
- The prop height matters: a wrong height is a matching XY error in an oblique view, roughly mm for mm.

Setup at the table: put 4 fiducials flat in the camera's view around the pick/handoff area as an IRREGULAR
quadrilateral (not a rectangle). Then for each one, move the gripper tip over its centre and
the signed-in panel's teach control for C1 (then C2, C3, C4). Check with:

```bash
W="uv run --no-project --with opencv-contrib-python-headless --with numpy python"
$W robot/fiducials.py --camera overview --spots http://127.0.0.1:8799/spots --height box_a=50
# prints JSON; debug.jpg = top-down metric view with a 50 mm grid, annotated.jpg = frame (shows people: trash after)
$W robot/test_fiducials.py
```

Use from the robot service: the rua env has no OpenCV, so call it as a subprocess (about 0.1 s warm):
`... fiducials.py --image - --spots '<spots json>' --quiet --height box_a=50 < frame.jpg` gives one JSON line.
`rectify(jpeg, H_px_to_mm)` + `rect_px_to_mm(col, row)` give a top-down mm image that a VLM can point in.

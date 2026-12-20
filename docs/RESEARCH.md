# Research log — measured facts so nobody redoes them (2026-12-20)

All numbers measured from the venue Mac (Lorong AI, Singapore) unless marked "published".
Sources are linked; re-measure only if something changed.

## Event (luma.com/8lkh4gy4)
- Physical AI Hackathon by Hebbian Robotics & OpenAI, 09:00–19:00 SGT. Must use **Hebbian RUA SDK + OpenAI models**.
- Submit by **17:00 hard stop**: one-liner (team background), LinkedIn + X post with the 1-min video, **1-min public YouTube video**, GitHub link.
- Judging: innovation/creativity, reliability, X factor, style ("did the room gasp?"). Top 5 pitch 18:00 (3 min + 2 min Q&A).
- Sponsors / perks per person: OpenAI $100 API + $100 Codex credits; Supabase $25. Prizes: OpenAI credits $20k/$8k/$2k, Supabase credits, ChatGPT Pro.
- Judges include 2 OpenAI (engineer, forward-deployed engineer), 1 Supabase, 2 Hebbian MTS.

## OpenAI models (docs checked 11:42; key has access to all below)
| Series | Models | Use here |
| --- | --- | --- |
| GPT-6 text+vision | `gpt-6.3-astra` ($8/$40 per M), `gpt-6.2-sol` ($2/$10), `gpt-6.1-terra` ($1/$5, visual reasoning + computer use), `gpt-6-luna` ($0.10/$0.50) | backend + task agent = terra |
| Live voice | `gpt-live-1.2` (full duplex, live video; $0.07/min with video, $0.05 audio, $0.02 standby) | Clamp's voice/brain |
| Realtime | `gpt-realtime-2.1` ($32/$64 per M audio), `-mini` ($10/$20 per M audio) | `-mini` renders barks |
| TTS | none standalone: `gpt-4o-mini-tts`/`tts-1` shut down 2027-01-06 → replacement `gpt-realtime-2.1-mini` | |
| Transcription | `gpt-transcribe` ($0.0045/min), `gpt-live-transcribe`, `gpt-realtime-whisper` | built into Live |
| Decisions | `POST /v1/decisions` on `gpt-6-luna` | see below |
Docs: https://developers.openai.com/api/docs/models · /deprecations · /pricing

**Live vs Realtime:** Live = listens while talking, takes live video, delegates tools to a backend model, billed per minute.
Realtime = turn-based, calls tools itself, images as single frames, billed per token.

## Latency (see docs/LATENCY.md for the full budget)
- OpenAI API origin ~260 ms RTT from SG (Cloudflare SIN edge; jp./us. hosts no gain). RUA Cloud is SIN edge: warm `GET /state` p50 38 ms.
- **Decisions API** (10 calls each): predicate p50 281 / p95 385 ms; choice 292 / 380; both in one call 306 / 326. Network floor 127–177 ms; ~160 ms server. No `service_tier`. → never on the trigger→gesture path.
- **gpt-6.1-terra per call** (300-token reply): reasoning default 5–7 s, `low` ~4.3 s, **`none` ~2.6 s**.
- gpt-live-1.2: nudge → first roast words 1.77 s; session create 2.8 s.
- Real arm via RUA Cloud: command accepted p50 ~110 ms, first visible motion p50 425 ms (accel cap 5 rad/s², jerk 80 rad/s³). Sim accept 3–4 ms.
- Other labs (published only): Google `gemini-decision-1` ~325 ms independent; Haiku 5.5 0.7–1.1 s; Groq/Cerebras 0.5–1.5 s. Nobody beats ~280 ms from SG.
- Native Live decision triggers exist: session `triggers: [{type:"decisions", event_type:"session.input_transcript.delta", decisions:{questions:[…]}}]` → `decision.event` (https://developers.openai.com/api/docs/guides/decisions-voice). Not built yet.

## Task agent (RUA agent loop) — why it was slow
Cup run 13:10 on the real arm: 119 s, hit 12 turns. **85.5 s model time (7.1 s/turn), 33 s motion.**
Wasted turns: task_progress, observe_robot, 4× preview_pose, 3 moves "limited before reaching the target"
(outside comfortable reach). It did close the gripper on the cup. Fixes in 5c9a6fe: reasoning effort env
(`TASK_REASONING_EFFORT=none` live), "fewer bigger moves" rules, 16 turns. Next: a `pick_and_place` skill
(look once → one move sequence; target ~15 s) + survey-pose prefetch (robot agent building).
Learned policies (RUA ONNX adapter, LeRobot-trained) = 30 Hz, but need demonstrations → not today.

## RUA facts worth knowing
- RUA has **no classic CV**: the VLM reads camera frames; motion goals are mm in the robot frame (+X fwd, +Y left, +Z up, table Z=0); `preview_pose` checks reachability.
- Extra cameras: `rua camera invite <label>` → private URL to stream a phone/webcam (registered `table_overhead`, link expires ~1 h).
- Classic CV option if needed: fixed overhead camera + ArUco markers (table corners + props) → pixel→mm homography (~45 min).
- Cloud sessions **require recording** (`record=True`); raw HTTP needs `X-Rua-Client-Version: 0.3.0`.
- Real arm: inside the robot it is `host11-robot2-arm1` (`rua arms robots` shows the account name `host11-robot12-arm1` — not a rename).
- `rua select` makes the CLI default the REAL arm; sim needs `--api-url http://127.0.0.1:8792` after the subcommand.
- RUA's `docs/simulation.md` (v0.3.0) is stale; use this repo's `sim/`.

## Real-arm incidents (12:24–13:01) and fixes
- Controller dropped 6× (11:02, 11:43, 11:55, 12:24, 12:39, 12:46). Trace (11:55): 50 Hz loop healthy, 0 feedback faults,
  temps ≤47 °C, one 10.7 V dip; process stopped externally → shared Pi / other team restarting / USB/power.
- 12:46–13:01: **all 6 motors lost torque** → interlock `recovery_approval_required`. Fix: support the arm, check 12 V,
  then `rua approve-recovery host11-robot2-arm1` (or viewer button). Robot service auto re-enables after drops
  (`RUA_CLOUD_AUTO_REENABLE=yes`).

## Sponsors — leverage
- Hebbian: RUA server/cloud, prepared gestures, RUA agent loop for tasks, session recordings (free footage), viewer for the pitch.
- OpenAI: gpt-live-1.2, realtime-2.1-mini, gpt-6.1-terra; Decisions (planned); Codex credits for teammates.
- Supabase: team project `vtokouswglowudgwbyzd` (Mabel owns; single-writer rule → Clamp cloud writes OFF).

## Team (as of 12:50)
- Mabel (`mabel/med-safety-arm`): DéjàUndo auditor :8080 (`POST /api/simulate`), Desk Buddy integration, feeding assist (KAYA_DIP_AND_FEED, mouth detector). Edit freeze 16:00.
- Michael: RUA skills (10:16), on the real arm.
- Branches `main` and `felix/desk-buddy` have **unrelated histories** → integration merge needed (agree with Mabel).

## Voice→tool hop (measured from session log 2026-12-20, before fix)
User speech end → tool START: gesture wave **3.86 s** (tool itself 0.13 s); stop_robot 1.8–2.2 s; robot_task 1.9–2.9 s + 2.5 s TASK_WAIT. → the Live→Responses delegation (gpt-6.1-terra) is ~90% of voice→arm latency. Fix track: direct/fast tool routing (docs/research/live-fastpath.md), TASK_WAIT 2500→300 ms, per-hop logging (`node app/scripts/hops.mjs`).

## 13:36 real-arm test after latency fixes
- "wave": speech end → delegation 145 ms → tool 477 ms total (was 3.86 s). Fixes: backend gpt-6-luna + reasoning none + priority tier (protocol.ts), TASK_WAIT 300 ms. Direct API bench (no voice): luna/none 1.8–2.2 s, terra/none 2.2–2.5 s per tool call; priority tier ~no gain.
- Cup task 35 s / 2–3 turns (was 119 s) but both attempts: "gripper closed fully without detecting the cup". Root cause: TASK camera `host10_arm12_wrist` belongs to the other team's arm; our arm has no wrist cam. Only other camera: `overview` 1280×720 (oblique view of our table). Wrist frames are 320×240.
- gpt-live cannot call tools directly; always delegates (client / responses / decisions). See docs/research/live-fastpath.md.

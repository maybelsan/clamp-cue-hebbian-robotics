# Decisions (append-only, newest at bottom)

Format: `HH:MM SGT · who · decision · why`

- 10:56 · felix · OpenAI `gpt-live-1.2` is the brain (talks back, takes live video); Gemini out · event rule: OpenAI models + RUA SDK required
- 11:00 · felix · Base the app on `openai/openai-live-console` (MIT), vendored in `app/` · has WebRTC + server sideband + key handling already
- 11:05 · felix · Instant reaction never waits on an LLM: local director → pre-rendered bark + warm-connection gesture; gpt-live roast follows · reaction target < 200 ms, worst case < 500 ms
- 11:05 · felix · Perception runs on the laptop (webcam + screen + front app); the arm only receives gesture commands · arm is remote on RUA Cloud
- 11:09 · felix · Team coordination via `docs/team/` (one update file per person) · teammates use different agents that can't message each other
- 11:15 · felix (agent RESEARCH) · Measured from venue Mac: OpenAI origin ~260 ms RTT (US; SG/JP hosts no gain); api.hebbianrobotics.com warm 27–104 ms (likely Asia). → No cloud hop on the trigger path; keep-alive everywhere (saves 30–60 ms/call)
- 11:15 · felix · OpenAI Decisions API (POST /v1/decisions, gpt-6-luna, GA Oct) is NOT on the reaction path: US/EU-only processing, est. 350–450 ms from SG (unverified). Possible later: Live `session.triggers` → decision.event for gestures driven by what the user says (docs: /api/docs/guides/decisions-voice)
- 11:15 · felix · Robot: one RUA interactive job held open at boot (job.update per gesture), no CLI spawn per command
- 11:15 · felix · Live: speak-now = `session.instructions.append` "Immediately say…"; speech_eagerness high; no wake_policy/idle timeout; Instant Connect at page load. Live 1.2 first audio ~0.7–1.3 s (third-party benchmarks), so barks cover that gap
- 11:20 · felix (agent ROBOT) · Robot service = one long-lived RuaClient, all 9 gestures + 25 look cells precompiled at boot (23 ms); /gesture accept p50 4 ms. Visible motion starts ~200–250 ms later: arm profile caps accel 5 rad/s² / jerk 80 rad/s³ (compiler rejects higher). → Bark at t0 carries the "instant" feel; arm follows
- 11:20 · felix · RUA Cloud is on Cloudflare SIN edge: warm GET /state p50 38 ms. The ~250 ms CLI reads were process spawn + TLS, not distance. Raw HTTP needs header `X-Rua-Client-Version: 0.3.0`
- 11:20 · felix · Cloud motion gated: robot service refuses `RUA_TARGET=cloud` unless `RUA_CLOUD_MOTION_SUPERVISED=yes` (human at the arm). Cloud arm read as mode=faulted at 11:18
- 11:25 · felix · Code freeze for live testing. Demo tuning is env-only (restart app server): `DEMO=0` long thresholds · `BUDDY_SLEEPY_IDLE_S=90` stops "sleepy" firing while presenting · `BUDDY_COOLDOWN_MS` / `BUDDY_RENAG_MS` if roasts feel spammy · A/B paths off by default: `BUDDY_NUDGE_PATH=datachannel`, `BUDDY_INSTANT_CONNECT=1` (unverified; test last). Compare at `GET /api/latency`
- 11:25 · felix · Post-demo idea: OpenAI Decisions triggers on the user's transcript → gestures when the user talks back
- 11:42 · felix · Latest models (verified access 11:42): backend `gpt-5.4-mini` → `gpt-6.1-terra` (fast visual reasoning + precise computer use); bark TTS `gpt-4o-mini-tts` (deprecated, shutdown 2027-01-06) → `gpt-realtime-2.1-mini` (OpenAI's named replacement); voice stays `gpt-live-1.2`
- 11:42 · felix · PROPOSAL (teammate comment): arm does general tasks via its camera, meds/pills as the flagship use case. Two modes: WATCH (sassy roasts) and HELP (silent competence: ≤1 short ack, no jokes, no Singlish, roasts + vision triggers paused during a task, one-line result). Medication rules deterministic (Supabase dose count), never decided by the LLM; no jokes about health. Needs: real arm unfaulted + wrist camera streaming (both down at 11:40)
- 11:58 · felix · HELP mode = SAME Clamp personality (Singlish roasting) but actually does the task; supersedes the 11:42 "silent" proposal. Tasks run through RUA's own agent loop (agent_task + OpenAIRobotTools, gpt-6.1-terra), not a custom planner
- 11:58 · felix · Supabase is Mabel's (branch mabel/med-safety-arm: tables episodic_memory, safety_rules, audit_logs). Clamp should WRITE its events into her episodic_memory, not a new schema. Ask Mabel: table columns + key
- 11:58 · felix · Model notes for Mabel's code: voice.py uses gpt-4o-mini-tts (shutdown 2027-01-06 → gpt-realtime-2.1-mini; Clamp's renderer in app/server/barks.ts can be reused), robot_bridge.py uses gpt-4o-mini → gpt-6.1-terra
- 11:58 · felix · Test 11:37 transcript: Clamp interrupted mid-sentence and repeated "Incident report… nth slip" every ~10 s. Now: renag 30 s, speech_eagerness medium. Proactive roast nudge→speech 0.45–2.4 s (median ~1.7 s); bark covers the first second
- 12:50 · felix (agent RESEARCH) · Decisions API measured from SG: p50 281 ms predicate / 292 choice / 306 both-in-one (floor = 127–177 ms network + ~160 ms server). No regional or priority speedup. Google gemini-decision-1 ~325 ms independent; others ≥ 0.5 s. → No cloud call on trigger→gesture. Plan: (a) "talking to Clamp?" local (head yaw + speaking + name), Decisions only when unsure; (b) talk-back gestures from a local keyword map, native Live `triggers` (decision.event) as override; (c) speculative roast via Responses gpt-6-luna (first token ~425 ms) started at dwell start
- 13:05 · felix · Operator: workspace is clear and supervised → task agent is decisive (search for unseen objects, retry), only hard rule = never aim at/push a person. Simple motions use the instant `gesture` tool; `robot_task` only for objects. Stop only on explicit stop words
- 13:15 · felix · Task speed: reasoning effort `none` (terra 2.6 s/call vs 5–7 s default), fewer bigger moves; next = pick_and_place skill. All measured research consolidated in docs/RESEARCH.md

## Combined submission

Use `npm run desk` with the local rehearsal. Sign the exact JSON body with the private operator secret. Only the rehearsal processes these requests. A simulated verdict never dispatches motion. Keep hardware launches separate.

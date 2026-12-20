# Desk Buddy — shared contract (pinned 2026-12-20 11:10 SGT)

Goal: the robot reacts to the user in **< 200 ms** from the moment a trigger condition is met
(target), **< 500 ms** worst case. Reaction = arm gesture starts + a pre-rendered voice "bark"
starts playing. The gpt-live-1.2 roast (context-aware, spoken) follows within ~1–2 s, and the
user can talk back.

## Processes

| Process | Port | Owner | Notes |
| --- | --- | --- | --- |
| RUA sim server + MuJoCo | 8792 | running | `RUA_API_URL=http://127.0.0.1:8792` |
| RUA Cloud (real arm) | https://api.hebbianrobotics.com | — | robot `945a9ed8-bf27-4790-9c84-63fead891cc2`. NEVER move it from agents. |
| Robot service `robot/` | 127.0.0.1:8799 | agent ROBOT | persistent warm RUA connection, precompiled gestures |
| App server `app/` (Node) | 127.0.0.1:3000 | agent DIRECTOR (server) / BROWSER (client) | OpenAI gpt-live-1.2 sample base |
| Native signals helper | stdout JSON lines | agent DIRECTOR | `app/native/buddy-signals.swift` |

## 1. Robot service HTTP API (127.0.0.1:8799, HTTP/1.1 keep-alive, JSON)

Every request requires the private controller Bearer credential, including health,
camera and stop. Use the server-side robot client or Python controller_auth helpers.
Browser requests go through the signed-in console or panel. See [operator setup](../robot/README.md#operator-sign-in).

Target chosen at startup: `RUA_TARGET=sim` (default) or `cloud`.

- `GET /health` → `{"ok":true,"target":"sim","warm":true,"gestures":["..."]}`
- `POST /gesture` `{"name":"point_at_user","t0":<epoch ms float, optional>}` →
  returns as soon as RUA **accepted** the job (do not wait for completion):
  `{"ok":true,"name":"...","accepted_ms":<float>,"run_id":"..."}`.
  A new gesture preempts/cancels the running one (latest wins). Unknown name → 400.
- `POST /look` `{"x":-1..1,"y":-1..1}` best-effort face-follow; coalesced (only the latest
  matters), ignored while a gesture runs. May be a no-op in v1.
- `POST /stop` → stop motion and hold.

Gesture names (fixed set):
`idle_breathe`, `look_around`, `point_at_user`, `menacing_lean`, `table_slap`, `celebrate`,
`sigh_droop`, `shake_no`, `nod_yes`.
All gestures stay inside joint limits (wrist_flex |deg| < 95), never lunge toward the user's
face, and `table_slap` is a soft tap on the table surface in front of the base.

## 2. Browser ⇄ app server: WebSocket `GET /api/buddy` (always open from page load)

Separate from the sample's per-session `/api/events` socket. JSON text frames, ≤ 1024 bytes.

Client → server:
- `{"type":"vision","t":<epoch ms>,"face":true,"headDown":false,"yawn":false,"lookingAway":false,"faceX":0.1,"faceY":-0.2}`
  Sent immediately whenever any boolean changes, otherwise at most 5 Hz.
- `{"type":"ping","t":<epoch ms>}` → server replies `{"type":"pong","t":<same>,"st":<server epoch ms>}`

Server → client:
- `{"type":"bark","id":"<clip id>","state":"<state>","text":"...","t":<server epoch ms>}` → client
  plays the preloaded AudioBuffer **immediately**.
- `{"type":"director","state":"<state>","detail":"...","t":<server epoch ms>}` (UI + debug).
- `{"type":"latency","hop":"<name>","ms":<float>}` (UI latency HUD).

Director states: `working`, `distracted_app`, `phone`, `away`, `sleepy`, `back_to_work`.

## 3. Barks (agent PERSONA)

Server module `app/server/barks.ts`:
```ts
export interface Bark { id: string; state: string; text: string; file: string } // file = abs path
export interface BarkManifest { format: 'mp3' | 'wav' | 'pcm'; barks: Bark[] }
export async function prepareBarks(): Promise<BarkManifest>; // pre-render via OpenAI TTS, disk cache by text hash in app/.cache/barks/
export function getManifest(): BarkManifest | undefined;
export function pickBark(state: string): Bark | undefined;   // no immediate repeats
export function barkFilePath(id: string): string | undefined;
```
HTTP routes (added by DIRECTOR in http.ts): `GET /api/barks` → manifest without `file` paths;
`GET /barks/<id>` → audio bytes, long cache headers.

Client module `app/client/barks.ts`:
```ts
export async function preloadBarks(): Promise<number>; // fetch /api/barks + decode all into AudioBuffers
export function unlockAudio(): void;                   // call from first user click (autoplay policy)
export function playBark(id: string): number;          // returns performance.now() at start; stops any playing bark
```

## 4. Persona (agent PERSONA) — `app/server/persona.ts`
```ts
export const BUDDY_FRONTEND_INSTRUCTIONS: string; // gpt-live-1.2 personality: funny, short, roasts, talks back
export const BUDDY_BACKEND_INSTRUCTIONS: string;
export interface Situation { state: string; app?: string; title?: string; idleSec?: number; secondsInState: number; streak?: number }
export function contextNote(s: Situation): string;  // for session.thinking.append (quiet context)
export function roastNudge(s: Situation): string;   // for session.instructions.append (speak now, 1 sentence)
```

## 5. Native signals helper (agent DIRECTOR) — JSON lines on stdout
`{"type":"front","app":"Safari","bundle":"com.apple.Safari","t":...}` (event-driven on app switch)
`{"type":"title","app":"Google Chrome","title":"YouTube - lofi","t":...}` (browsers, ≤ 1 Hz, on change)
`{"type":"idle","sec":12.3,"t":...}` (≤ 4 Hz, on change > 0.5 s)

## Invariants (everyone)
- Edit only files you own. Need a change elsewhere → write it in your report.
- No git commits/pushes. No new files in `~`.
- The `rua` CLI default points at the REAL cloud arm. Always use `--api-url http://127.0.0.1:8792`
  / `RUA_API_URL` for the sim. Never connect/enable/run jobs on the cloud arm.
- Do not start gpt-live sessions (billing; one active session at a time — orchestrator tests).
- npm: `~/.npmrc` has `min-release-age=5`; never override it; `--save-exact`. Only BROWSER edits
  `app/package.json` / lockfile.
- Node: `eval "$(fnm env --shell zsh)"; fnm use 24.15.0` inside `app/`.
- Never run `npm run format` (rewrites everyone's files). Use `npx prettier --write <your files>`.
- API key lives only in `app/.env` (server). Never print or log it; never put it in client code.
- Log hop timestamps (epoch ms) so latency can be measured end to end.

## 6. HELP mode — voice → real tasks (pinned 12:42 SGT)

Team direction (12:40): Clamp = comic desk companion that ALSO does anything you ask by voice
(drink water, medication, general tasks). Same Singlish personality while helping: one quip, then do it.

Flow: user speaks → gpt-live-1.2 (Responses delegation, backend `gpt-6.1-terra`) calls function tools
executed by the app server (DIRECTOR):
- `robot_task({instruction: string, item?: string})` → if `item` matches MED_*/ALLERGY_X: first
  `POST http://127.0.0.1:8080/api/simulate {"item": item, "action": "deliver_item"}` (Mabel's
  prop safety auditor). If verdict ≠ ALLOW → return `{ok:false, verdict, reason, roast_line}`, NO motion.
  If Mabel's server is down → refuse medication tasks (fail closed). Otherwise → robot service
  `POST /task {"instruction": "...", "t0": <ms>}` → `{ok, summary, run_ms, steps}`.
- `log_taken({item})` → Mabel `POST /api/simulate {"item", "action": "taken"}`.
- `set_reminder({kind: "water" | "medication" | "stretch", minutes})` → DIRECTOR timer → bark + gesture.
Director pauses all roast triggers while a task runs and for 60 s after (HELP gate).

Robot service (ROBOT) `POST /task {instruction}`: runs RUA's own agent loop (hebbian_rua agent_task +
OpenAIRobotTools, model `gpt-6.1-terra`, cameras available on the target), speed-capped, one task at a
time, cancels on `POST /stop`. Returns when the RUA task ends. Never moves toward a person's face;
hand-offs go to a fixed HANDOFF spot on the table. `GET /task` → current task status.

LIVE DRIVE (added 13:45 SGT): fast direct control while gpt-live watches CLAMP'S EYE (arm camera panel).
- Tool `nudge({dx_mm, dy_mm, dz_mm, yaw_deg, grip: "open"|"close"|"none"})` → robot `POST /nudge`
  (same body; `grip` omitted for none) → `{ok, run_id, accepted_ms, from_mm, target_mm, clamped, previous_nudge?}`.
  User frame: +dx toward the user, +dy the user's left, +dz up (rotated by `GESTURE_PAN_OFFSET_DEG`;
  `NUDGE_FRAME=base` for raw base frame). One small Cartesian move from the current tool pose, ≤ 50 mm per
  axis, yaw ≤ 45°, reach-clamped (r 100–290 mm, z 15–260 mm), speed-capped (`NUDGE_MAX_JOINT_SPEED`,
  0.8 rad/s). Returns at RUA acceptance, not at motion end; the next call reports `previous_nudge` outcome
  (`GET /nudge` = last one). Latest call preempts. 409 while a task runs; 503 when the arm is offline.
  Face-follow `/look` pauses for 15 s after a nudge.
- Tool `go_home({})` → robot `POST /home` → resting pose (same as gestures' end pose).
- Use `nudge` for "a bit left / up / grab it / let go"; `robot_task` only for full multi-step jobs.

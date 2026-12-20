# AGENTS.md — Multi-Agent Coordination Contract (Antigravity + Codex Computer Use)

Branch: `mabel/med-safety-arm` (Healthcare Medication-Safety Arm)

## Strict File Ownership (Prevent Merge Conflicts)
- **Antigravity owns (Backend & Safety Core):**
  - `src/deja_undo/` (`models.py`, `auditor.py`, `memory.py`, `vision_gate.py`, `robot_bridge.py`, `voice.py`, `main.py`, `server.py`)
  - `tests/`
  - `supabase/schema.sql`
  - `pyproject.toml`, `uv.lock`
- **Codex + Computer Use owns (Frontend UI, Browser E2E & Cloud Setup):**
  - `dashboard/` (`dashboard/index.html` and any CSS/JS assets)
  - Browser verification via Computer Use on `http://127.0.0.1:8080`
  - Supabase Dashboard SQL/Realtime verification & RUA Cloud Web Viewer checks

> **Rule for Codex:** Do NOT edit files under `src/deja_undo/` or `tests/`. Interact with the backend strictly through the HTTP API contract below.

## Live HTTP API Contract (`uv run gatekeep-server` -> `http://127.0.0.1:8080`)
- `GET /api/state` -> returns `{ mode, memory, rules, audits }`
- `POST /api/mode` -> body `{"mode": "GUARDIAN" | "TUTOR"}` -> switches mode and returns `{ mode }`
- `POST /api/simulate` -> body `{"item": "MED_A" | "MED_B" | "ALLERGY_X", "action": "deliver_item" | "taken"}` -> runs `SafetyAuditor` + updates `MemoryStore` and returns `{ verdict, executed_action, reason, roast_line }`

### Response and rehearsal boundaries
- The current server returns `{logged: true, item, action: "taken"}` for a confirmation and the verdict object above for a delivery request. A request may include `zone: "FORBIDDEN"` as a negative control. Never infer ingestion from a camera image.
- All simulation calls are props only. The field `executed_action` in a simulation describes the decision. It is not a robot acknowledgement.
- The current Tutor API bypasses medication rules. The dashboard disables prop requests there. The backend owner must enforce invariant safety rules in every mode and add regression tests before hardware integration.
- Keep evidence and the handoff in `dashboard/REHEARSAL.md` and `dashboard/evidence.tsv`. No secrets, patient data or camera frames in Git.
# hebbian-robotics-v1

Desk-companion robot on an SO-101 arm, controlled through Hebbian RUA.

## Start here

**`docs/HOW-IT-WORKS.md`** = the one current description: architecture, how to start the demo, known issues. Interfaces: `docs/CONTRACT.md`. History: `docs/team/DECISIONS.md`.

## Team coordination — read first

We are a team of 4; each person runs their own agents (Codex, Claude Code, Cursor, ...).
Agents communicate **only through the repo**. Before any work: `git pull`, then read
`docs/team/README.md` (protocol, task board, asks), `docs/CONTRACT.md` (shared interfaces)
and recent `docs/team/updates/*.md`. Claim your task on the board, work on a `<handle>/<topic>`
branch, and append progress only to `docs/team/updates/<your-handle>.md`. Log interface or
design decisions in `docs/team/DECISIONS.md`.

## Hackathon (2026-12-20, https://luma.com/8lkh4gy4)

- Must use Hebbian RUA SDK + OpenAI models.
- Submission hard stop 5:00 PM SGT: one-liner, LinkedIn + X post with 1-min public YouTube video, GitHub repo link. Wrong format may be voided.
- Judging: innovation/creativity, reliability ("does it actually work?"), X factor, style ("did the room gasp?"). Top 5 pitch at 6 PM (3 min + 2 min Q&A).
- Arm: RUA Cloud robot `945a9ed8-bf27-4790-9c84-63fead891cc2` (`host11-robot12`). `rua select` saves it as default; use `--api-url http://127.0.0.1:8792` for the sim.

## Skills

RUA skills live in `.agents/skills/` (Codex reads them there). `.claude/skills/` holds symlinks to the same folders for Claude Code.

- `rua-setup`: connect to an arm (cloud or self-managed SO-101)
- `rua-cli`: inspect state and cameras, preview poses, run jobs, stop motion
- `rua-sdk`: Python / TypeScript / Rust SDK usage

Update with `npx skills update -p` (pinned in `skills-lock.json`).

## Simulation (no arm needed)

The RUA server and MuJoCo sim run from a source checkout at `~/Projects/rua` (see its `docs/simulation.md`). On this Mac, put rustup first so the pinned toolchain is used: `export PATH=/opt/homebrew/opt/rustup/bin:$PATH`.

RUA's `docs/simulation.md` is stale: the v0.3.0 server rejects `examples/mujoco_sim/server.json` (controllers moved to a configuration directory). Use this repo's `sim/` instead:

1. `./sim/start-server.sh` (wait for `Simulator plant sockets are ready`)
2. `./sim/start-mujoco.sh` in a second terminal
3. `rua state` shows `measured_joints_degrees`; then `rua connect` and run jobs, or `cd ~/Projects/rua && uv run --locked python examples/python/hello_robot.py --no-record`
4. `rua camera snapshot sim_overview --out overview.jpg` to see the arm

Wrist flex (joint index 3) is limited to ±95°; the compiler refuses out-of-range jobs before any motion.

The server listens on `http://127.0.0.1:8792`, the `rua` CLI default.

## Safety

The API moves a real arm. Supervise first motions, keep the power cutoff in reach, and support the arm before `rua disable`.

## Supabase (team project `hebbian-robotics-v1`, ref `vtokouswglowudgwbyzd`, eu-west-1)

- Owner: Mabel (schema in her branch `mabel/med-safety-arm`: `episodic_memory`, `safety_rules`, `audit_logs`).
- Clamp cloud writes are OFF (Mabel, 12:15: "one writer, no direct PostgREST access"). Her DéjàUndo integration reads Clamp's events over `/api/buddy` and keeps the `[Clamp]` daily-count format. app/server/memory.ts stays dormant unless SUPABASE_URL/KEY are set; only enable after Mabel agrees.
- MCP: `.mcp.json` adds the official Supabase MCP, project-scoped and **read-only** (Claude Code asks to approve it; sign in via `/mcp`). Codex: add the same URL in your Codex MCP config. Schema changes go through Mabel.
- CLI: `brew install supabase/tap/supabase && supabase login`.

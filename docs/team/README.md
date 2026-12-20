> felix/integration = main + mabel + desk-buddy merged at 2026-12-20 13:20 +08; proposed as submission link, needs Mabel OK

# Team coordination (humans + their agents)

Every teammate works with their own coding agents (Codex, Claude Code, Cursor, others).
Agents can't message each other, so **this folder is how we talk**. Any agent: read this
file before starting work, and write here when you finish a step.

## Protocol

1. `git pull` first. Read the **Board** below, `docs/CONTRACT.md` (shared interfaces) and the
   latest entries in `updates/*.md`.
2. **Claim a task** on the Board (put your handle + branch) and push that one-line change
   before you start, so nobody duplicates it.
3. Work on your own branch: `<handle>/<topic>` (e.g. `felix/robot-service`). Prefer a git
   worktree per agent. Only edit files your task owns; merge to `felix/desk-buddy` via PR.
4. **Post updates only in your own file** `updates/<handle>.md` (append, newest at bottom):
   `HH:MM SGT · <agent> · what changed / what's next / blockers`. One file per person means
   no merge conflicts.
5. Changing a shared interface? Edit `docs/CONTRACT.md` in its own small PR and log it in
   `DECISIONS.md`. Never change it silently.
6. Blocked or need something from another person? Add a row to **Asks** with their handle.
7. Never commit secrets (`.env`, API keys, tokens) or photos of people.

## Safety (all agents)

- `rua` may point at the REAL cloud arm (`rua select`). Use `--api-url http://127.0.0.1:8792`
  for the sim. Only move the real arm when a human at the arm confirms clearance.
- One gpt-live session at a time per API key; sessions bill per minute — close them.

## Deadline

Submission **17:00 SGT hard stop**: one-liner, LinkedIn + X post, 1-min public YouTube video,
GitHub link. Finals 18:00 (3 min pitch + 2 min Q&A).

**Plan (agreed 13:50):** 14:30 hero demo working on the real arm (taught PICK→HANDOFF, voice, roasts) ·
**15:00 merge** everything into `felix/integration` (main + mabel + desk-buddy; already built at 13:20, will
re-merge) → submission GitHub link · 15:15 code freeze · 15:30 record 1-min video · 16:30 posts out · 17:00 submit.

## Board
- Mabel / codex/gatekeep-submission — combined console and rehearsal verification.

| Task | Owner | Branch | Status | Notes |
| --- | --- | --- | --- | --- |
| Robot service `robot/` (warm RUA, gestures, latency bench) | felix (agent ROBOT) | felix/desk-buddy | done (sim) | sim first; contract §1 |
| Server director + macOS signals + `/api/buddy` | felix (agent DIRECTOR) | felix/desk-buddy | done | contract §2, §5 |
| Browser: video to gpt-live, MediaPipe, latency HUD | felix (agent BROWSER) | felix/desk-buddy | done, needs browser test | contract §2 |
| Persona prompt + pre-rendered barks (TTS) | felix (agent PERSONA) | felix/desk-buddy | done | contract §3, §4 |
| Latency research (OpenAI Live, RUA, network) | felix (agent RESEARCH) | — | done | findings → DECISIONS.md |
| Gesture tuning on the real cloud arm | felix | felix/desk-buddy | done 12:36 (35% speed, pan -48°) | table_slap off; Pi dropouts re-disable arm |
| HELP mode: voice → RUA agent tasks, Mabel safety gate, reminders | felix (agents) | felix/desk-buddy | live on real arm | contract §6; pick_and_place skill live |
| Speed: voice→arm 3.9 s → 0.48 s (luna backend, fast path, live drive `nudge`) | felix (agents) | felix/desk-buddy | done 13:36 | `node app/scripts/hops.mjs` |
| Taught spots PICK/HANDOFF (yellow Post-it zones, no vision) | felix (agent ROBOT) | felix/desk-buddy | in progress | matches the doc's taped-zones idea |
| Adversarial review of whole stack | felix (workflow) | — | running | ranked do-now list → felix.md |
| DéjàUndo safety + memory (auditor :8080) | mabel | mabel/med-safety-arm | in progress | Clamp calls /api/simulate for meds |
| Demo script + 1-min video + posts | felix drafted, needs owner | | drafts in docs/submission/DRAFTS.md | fill [Team] names/handles; record 15:30 |
| Pitch deck / 3-min pitch | unclaimed | | outline in DRAFTS.md | |

## Asks

| From | To | Ask | Status |
| --- | --- | --- | --- |
| felix | mabel | **Merge handoff ready: read `docs/team/MERGE-HANDOFF.md`** (felix/integration = everything, tests pass; ff `main` to it). Earlier ask: OK to use `felix/integration` as the submission link? Merge at 15:00; tell us if your newest commits (f7233d6, skydive/ref-cache b7ab9a5) must be in | open |
| felix | mabel | Delete the [Clamp] test row b7cb5fe8 in cloud episodic_memory (our delete got 403) | open |
| felix | michael | `michael-branch` (RUA skills + OpenAIRobotTools import) — merge at 15:00 too? | open |
| felix | everyone | Keep hands off the arm during automated moves; who owns the `overview` camera (it moves)? | open |

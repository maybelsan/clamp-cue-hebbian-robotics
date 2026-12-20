# Merge handoff for Mabel's agent (from Felix, 2026-12-20 14:45 SGT)

Mabel owns the final merge. This file tells her agent exactly what Felix's side is and how to land it.
Everything of Felix's is pushed; nothing is pending locally.

## TL;DR

`felix/integration` (pushed, `fb4eece` or newer) **already is** `main` + `mabel/med-safety-arm` +
`skydive/ref-cache-20261220` + `felix/desk-buddy`, merged with no conflicts. Mabel's pytest suite passes on it
(13/13). Fastest path:

```sh
git fetch origin
git switch main && git merge --ff-only origin/felix/integration   # or: open a PR felix/integration -> main
git push origin main
```

If Mabel pushed new commits after 14:40 to her branches, merge those into `main` afterwards (or into
`felix/integration` first). `michael-branch` (RUA skills + a one-line `OpenAIRobotTools` import) is **not**
included; we already vendor the same skills, so merging it is optional.

## Branch map

```mermaid
flowchart LR
  main[main 136145a] --> INT[felix/integration]
  MAB[mabel/med-safety-arm f7233d6] --> INT
  SKY[skydive/ref-cache-20261220 b7ab9a5] --> INT
  DB[felix/desk-buddy] --> INT
  MICH[michael-branch] -. not merged .-> INT
```

`main` and `felix/desk-buddy` started with unrelated histories; the first integration merge used
`--allow-unrelated-histories`. Two add/add conflicts were resolved by keeping both sides:

- `.gitignore`: union of both, duplicates dropped.
- `AGENTS.md` (`CLAUDE.md` is a symlink to it): Mabel's multi-agent contract first, then Felix's sections.

## What Felix's side adds (top-level folders)

| Path | What | Owner |
| --- | --- | --- |
| `app/` | Clamp: gpt-live-1.2 voice + video app (Node 24.15), director, fast path, tools | Felix |
| `robot/` | Robot service :8799 (RUA Cloud), gestures, task agent, taught spots, keep-out zones, fiducial vision, click panel :8800 | Felix |
| `sim/` | Working RUA + MuJoCo sim config (RUA's own sim doc is stale) | Felix |
| `docs/` | `HOW-IT-WORKS.md` (start here), `CONTRACT.md`, `RESEARCH.md`, `LATENCY.md`, `research/`, `review/`, `submission/DRAFTS.md`, `team/` | Felix |
| `.agents/skills/`, `.claude/skills/` | RUA skills (rua-cli, rua-sdk, rua-setup) | shared |

Mabel's folders (`src/`, `tests/`, `integration/`, `dashboard/`, `supabase/`, `assets/`, `pyproject.toml`) are
untouched by Felix's side.

## How to verify after merging (≈3 min)

```sh
# Mabel's suite (robot/conftest.py keeps pytest away from our standalone CV scripts)
env -u OPENAI_API_KEY -u SUPABASE_URL -u SUPABASE_KEY uv run --frozen pytest -q        # expect 13 passed
# Felix's Python compiles
python3 -m py_compile robot/*.py
# Clamp app typecheck (needs Node 24.15 and an install)
cd app && npm ci && npm run typecheck && node --experimental-strip-types scripts/fastpath-test.mjs \
  && node --experimental-strip-types scripts/director-policy-test.mjs
# Fiducial tests (optional; pulls opencv into a throwaway env)
uv run --no-project --with opencv-contrib-python-headless --with numpy python robot/test_fiducials.py
```

## Do not commit

- `app/.env` (OpenAI key), any `.env`, `.claude/settings.local.json`.
- `app/.cache/` (session transcripts with speech + window titles; barks cache).
- Camera frames: `robot/overview_ref.jpg` and anything from `rua camera snapshot` (they show people).
  `robot/.gitignore` already excludes the reference frame.
- `robot/spots.json` IS meant to be committed (taught arm positions, keyed by `cloud`/`sim`).

## Runtime notes for whoever runs the demo from `main`

Start order and exact env: `docs/HOW-IT-WORKS.md` → "Start the demo". Mabel's auditor (:8080) must run
for medication items; Clamp fails closed without it. Clamp's Supabase writes stay OFF (Mabel's
single-writer rule). The real arm is `host11-robot2-arm1` via RUA Cloud robot `945a9ed8…`.

## Submission bits waiting on the team

- `docs/submission/DRAFTS.md`: one-liner, 1-min video script, LinkedIn + X posts, pitch, judge Q&A.
  Fill `[Team]` names/handles; replace old timings with the recorded take's numbers.
- GitHub link to submit: the repo URL on `main` once merged.

# Clamp Cue integration handoff

The current branch is `design/clamp-cue-reintegration`. The original Felix integration is retired. The earlier coordination logs are historical. Use the [workspace guide](../WORKSPACE.md) to rehearse.

| Source | What to look for |
| --- | --- |
| Mabel · `f0743b0` and Skydive · `b7ab9a5` | Guardian/Tutor, prop rules, local memory, snack references, simulator and pitch |
| Felix · `0bf18ab` | Clamp voice, console, focus signals, RUA service, vision and taught positions |
| Michael · `d5222f2` and DéjàUndo · `78e6279` | RUA skills and examples kept separate from Python imports |
| Controller changes through `afcc403` | Per-request authentication and credential rotation |
| Submission and story through `f916329` | Signed desk checks, public game link, workday script and updated pitch |
| Workspace through `e882c60` | Operator workspace, opt-in app cues, film and embedded desk |

The last three rows were replayed without inheriting the previous integration merges. For a short judging run, choose **Guided demo** in simulator mode. **Start Demo** archives the previous local rehearsal. The operator confirms the empty prop by hand. The simulated arm stops at the tray.

## Earlier technical notes from Felix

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
(cd app && npm ci && npm run check)
node --test dashboard/check-embed.mjs app/scripts/{fastpath,director-policy,focus-helper,desk-isolation}-test.mjs
# Fiducial tests (optional; pulls opencv into a throwaway env)
uv run --no-project --with opencv-contrib-python-headless --with numpy python robot/test_fiducials.py
```

## Do not commit

- `app/.env` (OpenAI key), any `.env`, `.claude/settings.local.json`.
- `app/.cache/` (session transcripts with speech + window titles; barks cache).
- Camera frames: `robot/overview_ref.jpg` and anything from `rua camera snapshot` (they show people).
  `robot/.gitignore` already excludes the reference frame.
- `robot/spots.json` IS meant to be committed (taught arm positions, keyed by `cloud`/`sim`).

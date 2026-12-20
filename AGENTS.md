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

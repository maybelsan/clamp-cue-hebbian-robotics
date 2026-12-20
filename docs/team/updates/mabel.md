# Mabel · shared memory

- 12:12 SGT · Codex · [Local integration and demo](../../../integration/README.md) on mabel/med-safety-arm. Desk Buddy f552bd8 streams coarse director events into the same episodic_memory, safety_rules and audit_logs definitions, extended on local PostgreSQL only. No key exchange. Cloud remains unconfigured.
- Run `bash integration/run.sh` for the detector with its own robot transport disabled. The memory decision comes before the SO-101 simulation. For an independent simulator-only instance on the same laptop, run `bash integration/run.sh --follow-buddy` to read the section 2 WebSocket. It observes only. It cannot suppress a separate running app's commands.
- An open A check silences focus cues. Returning to work prompts confirmation. Only the operator can log A. B is off plan for this scene, X is restricted. The focus joke only plays outside the check. Use empty boxes and a marked table. No medical, feeding or human contact task is connected.
- 12:15 SGT · Codex · Updated the local pin to ab1c196. The shared API matches the [Clamp] daily-count format in app/server/memory.ts and discards detail and bark text. Leave SUPABASE_URL and SUPABASE_KEY unset. One writer, no direct PostgREST access.

- Codex · Combined Gatekeep desk and Clamp in `codex/gatekeep-submission`. Signed medication checks use the rehearsal round. 18 tests passed. The console returned BLOCK for X. Desktop helper off in desk mode. No hardware test.

- Codex · codex/clamp-cue-workspace combines the operator previews, local opt-in distraction cues and rehearsal with the 60-second simulation. See docs/WORKSPACE.md. Live camera, model and real-arm verification remain separate.

- 16:21 SGT · Codex · Rebuilt Clamp Cue on `design/clamp-cue-reintegration`. Kept the operator view and added the optional guided rehearsal. Simulation only. No physical arm or cloud session tested.

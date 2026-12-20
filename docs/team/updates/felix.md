# felix — updates

- 10:30 SGT · Claude Code · RUA built from source (~/Projects/rua), sim running (server :8792 + MuJoCo), browser viewer :8793. Signed in to RUA Cloud; real arm `host11-robot12` assigned, disabled, state read ~250 ms.
- 11:02 SGT · Claude Code · `app/` = openai-live-console on gpt-live-1.2; API key works (`npm run doctor`).
- 11:08 SGT · Claude Code · Pushed baseline to `felix/desk-buddy`. 5 agents building robot service / director / browser / persona / research per `docs/CONTRACT.md`. Next: verify + integrate, push `app/` + `robot/` (~11:35).
- 11:18 SGT · Claude Code · All 4 builders done + verified centrally (typecheck/build/format). E2E on sim: trigger → decide 0.2 ms → robot accept ~4–40 ms → arm visibly moving ~200–250 ms (accel-limited). app/ pushed (0bc21bb); robot/ pushed now. Next: Felix tests live voice in Chrome; real arm needs a human at it (currently faulted).
- 11:47 SGT · Claude Code · Comedy pass 2 + 3-panel video (YOU|SCREEN|CLAMP'S EYE) live (6746248). Backend → gpt-6.1-terra; barks moving to gpt-realtime-2.1-mini. Proposal for HELP mode + general tasks in DECISIONS.md — teammates: comment in your updates file. Blockers: real arm faulted, cloud wrist cam not streaming (Hebbian side), Supabase project needed.

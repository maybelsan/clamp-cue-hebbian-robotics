# Clamp adversarial review: demo synthesis (13:50, freeze 15:15)

**About the yellow post-it:** the tape and post-it are for humans. They let Felix put the object back on exactly the same spot every time. The arm does not use vision for picks, because the taught-spots plan replays recorded positions. Adding real vision is not doable before the freeze: the only camera is the handheld overview cam, and nobody has calibrated it. That is in Post-demo #1. For the demo, say "it learned the spots".

## 1. Do now (before 15:15 freeze)

| # | Fix | File | Min | Owner |
|---|---|---|---|---|
| 1 | **E-stop must not wait on the lock.** In `stop()`, after `self.gen += 1`, call `arm.stop()` and `cancel_job_run(run_id)` *before* `async with self.lock`. Then re-brake inside the lock. In `_submit`/`_submit_source`, abort if `my_gen != self.gen` after `_preempt`. Right now a stop can wait about 4.5 s behind a gesture submit. | robot/service.py:588-606 | 5 | robot/ |
| 2 | **"stop moving left" stops the arm, then moves it left.** When the stop regex matches, set `fpStopUntil = epoch()+3000` and clear fpText. `fastPath()` returns early while the lockout is active. Run the stop regex on accumulated `fpText`, not on the single delta, so a "sto"+"p" split is caught. Add `halt\|tahan\|jangan\|too far` and fire once per utterance. Add a negation pattern to NEG: `(stop\|don'?t\|do not\|not\|never)\b(\s+\w+){0,2}\s+(left\|right\|up\|down\|forward\|back\|away\|closer)`. Do not add a bare "no". | app/server/director.ts:690-699, fastpath.ts:16 | 10 | app/server |
| 3 | **Task prompt tells the model to estimate mm from images of an uncalibrated handheld cam.** Add `TASK_PICK_XYZ`, read like `TASK_HANDOFF_XYZ` at L58. When the target is cloud, replace L77-82 with "object is at taped PICK {pick} mm; do NOT estimate from images; call pick_and_place(PICK→HANDOFF) once". Drop the look_survey and survey-pose lines. Check units: the prompt gives metres, the skill takes mm. Coordinate with the robot agent's HANDOFF sign fix. | robot/task_agent.py:58-82 | 10 | robot/ |
| 4 | **Task agent has no timeouts.** Use `AsyncOpenAI(..., timeout=25, max_retries=1)` at L400. Wrap `await prefetch` (L429) in an 8 s `wait_for`. Wrap the loop in `asyncio.timeout(90)`. On timeout: `arm.stop()` and return `ok:false`, "task timed out". | robot/task_agent.py:400-429 | 5 | robot/ |
| 5 | **Persona retry loop and missing tools.** Line 58 becomes "retry robot_task at most ONCE; if it fails again, one in-character line and stop". Add to both tool lists (around L76 and L93): "nudge: small moves/grab/let go, repeat in small steps; go_home: go back/rest". Add "robot_task: full fetch/hand-over only". Edit strings only and check for stray backticks. | app/server/persona.ts:58, 76, 93 | 8 | app/server |
| 6 | **Model thinks the camera is on its wrist.** Keep the "CLAMP'S EYE" label. Change its description to "handheld desk camera, may shake, NOT your arm pose; ground arm claims on tool results". | persona.ts:20, App.tsx:31,33, tools.ts:73 | 5 | app/server + client |
| 7 | **Fast-path false fires.** In NEG, add `back to (work\|bed\|sleep\|school)\|going home\|go(ing)? to (work\|bed)`. In homey, drop bare `home` and `return`. Strip `pick (it\|that\|this) up` before testing up/down, so "pick that up" doesn't also nudge up. At director.ts:657 use `fp.recentArm(8000)` for nameless commands, and keep 30 s only for stop. Add a fastpath-test.mjs case for each. | app/server/fastpath.ts:17,36,41; director.ts:657 | 10 | app/server |
| 8 | **Med guard bypass.** "Pass me box B" skips the auditor. Map `box a/b/x` to MED_A, MED_B and ALLERGY_X in normItem. Add `vitamins?\|supplements?\|strips?\|sleeping\|dose\|\bbox\b` to MED_WORDS. Add `if (MED.test(t)) return []` to fastpath parse, using a local regex copy so a med phrase like "bring my pills closer" cannot move the arm. Rerun the tool tests. | app/server/tools.ts:137,~185; fastpath.ts | 10 | app/server |
| 9 | **Gesture/home ignore an offline arm and return raw errors.** Copy nudge's `online` guard into `gesture()`/`home()` and return "arm offline, say it is resting". Return superseded as `ok:true, note:'replaced by newer gesture'`. In the 500 handler, map busy/409 to "arm busy, skip it". Grip-only nudge branch: `self.nudge_target = None`. Double-start: set a `task_starting` flag synchronously in run_task. | robot/service.py:295,301,541,555,~478,752 | 10 | robot/ |
| 10 | **Partial-word fire ("upset" heard as "up").** In fastPath, parse only up to the last whitespace or punctuation. Add a 120 ms quiet-gap timer that re-parses the full text, and reschedule it on every delta. Skip this one if the tests aren't green by 15:00. | app/server/director.ts:645-660 | 10 | app/server |

Optional, client, 5 min: in the arm-cam fetch catch, keep the last bitmap until `armAgeMs() > 3000`, so a single 503 doesn't flash "offline" (media.ts:220). Do not do the `tool_start` drive-window hop now. robot_task returns `running` after 300 ms, so the drive window already opens early.

Docs/staging, not affected by the freeze: reword DRAFTS.md:83 and :89 so they don't promise a live sim switch. Change "grabs your cup" to whatever the best take actually shows. Remove the 119 s figure at DRAFTS.md L30, 47, 57, 69 and 87, or replace it with the measured time.

## 2. Demo staging checklist (Felix at table)

- Put the object exactly on the PICK post-it, same orientation every time. Clear everything else off the table. Run 2 or more dry runs of PICK→HANDOFF after the sign fix lands. Skip the HELP beat unless 2 of 2 succeed.
- 14:45-15:15: book the shared arm for one capture window. Film the best taught-spot take plus a RUA viewer screen-capture as the backup clip. Shoot roast and WATCH beats on a laptop now, with no arm.
- T-5: run `GET :8799/health` and `GET :3000/api/latency`, check `rua state` shows holding, and confirm DEMO env, `BUDDY_SLEEPY_IDLE_S=90` and the cooldown/renag values.
- Audio: headphones, or a mic-mute rule while roast clips play, so Live doesn't re-hear itself. Grant browser mic and camera permission and warm up the session 5 min early.
- Network: phone hotspot ready as a backup.
- Roles: one teammate on the pause curl (HOW-IT-WORKS:109), one on `rua approve-recovery`. Support the arm by hand before approving recovery.
- Script the exact trigger phrases: "Clamp, wave", "Clamp, move a bit left", "pass me the bottle", "stop". Send the arm home slowly before any gesture after a pick, since gestures jump at 2.5 rad/s.
- Mabel runs one ALLOW (MED_A) and one BLOCK (ALLERGY_X) through the voice path. Her :8080 page is up. Show the BLOCK shot only if it works live.

## 3. Post-demo

1. Fixed, calibrated overview camera (a mount plus an AprilTag on the base) for vision-based picks and grasp verification. This is the real answer to "use other vision".
2. Calibrate `gripper_held` on the real box using the logged close-step gripper position, and add a check for drops during the carry. The auto-finish "Done" currently trusts any non-"reached" result.
3. Fully deterministic taught-spot path: skip the terra turn and survey prefetch for a fixed PICK→HANDOFF. Cache the chosen yaw/hover per spot instead of previewing 40 poses.
4. Re-centre the nudge radial clamp on the pan axis (`PAN_AXIS_X_MM` = 38.8 mm), add a pan-limit clamp, and retune NUDGE_R_MM on the arm.
5. Make the de-dupe ledger a list over a 6-8 s window, so "left and up" can't double-move. Tighten VERB to drop turn/bit/little/more and require the direction word near the verb.
6. Fix the latency hop: reset `lastUserAt` after use, drop hops older than 10 s, and label it "last delta→delegation". Also build a real sim hot-switch: a second app on :3001 with `ROBOT_URL=:8797`.

## 4. Refuted / not worth it

- Tool descriptions say "plans with its camera": still accurate, because task_agent still plans from images.
- speech_eagerness high needs tuning: no evidence it causes problems in the demo.
- max_output_tokens / prompt caching: the session prefix is already stable.
- Filler line before every task: this applies to object tasks only and doesn't block.
- Fast path double-acts against delegation: `consumeDup` already dedupes.
- nudge_target race: the only await comes before the target math, so there is no race.
- "POST /stop first" error string: tools.ts already checks taskRunning first.
- Survey prefetch blocks the task: it runs at the same time as the model call.
- Grasp z / gripper width untuned: speculative, since taught spots set z directly.
- HANDOFF place z = 50 mm: wrong; the sign fix is already in progress.
- 2 fps idle / drive-mode fps unverified: by design, and the drive window already exists.
- Mic prewarm second prompt: the combined getUserMedia call happens first.

_Workflow wf_c71ca41e-7cb: 97 agents; 45 findings verified by 2 skeptics each, 31 survived._

# Clamp Cue • Singapore build room

**Current shared demo** — Open the [Desk Buddy guide and one-minute take](../integration/README.md). Start with `bash integration/run.sh` on port 8081. It uses the Supabase table definitions locally, persists confirmations across restarts and treats B as off plan in the A-only scene. The earlier 8080 rehearsal below is independent and uses different B behavior.

## Earlier Clamp Cue demo

**“Bring me A.” Five minutes later, ask again. Same words, same table, different answer.**

## Review before building

1. **Product** — Make the comparison falsifiable. Restore the prop to the identical position between requests. Ask for B as a control. A generic refusal fails this test. Exclude calendar sync, caregiver messages, habit learning, hidden grabs and overrides from the one-minute cut.
2. **Design** — The earlier screen showed demo rows during outages, a hardcoded robot and no way to run the comparison. Make the latest decision readable across the table, keep its timestamp and the event that explains it on screen. Keep the operator in control. Use gentle language. Make the table the centre of the film.
3. **Developer experience** — One existing server, one self-contained page, zero browser dependencies or client keys. A clean clone needs the teammate's server, healthcare rules, command entry point and tests. Confirm those are committed before sharing the repo. No new motion controller.
4. **Engineering** — Only the server decides. Compare the two HTTP response shapes, serialize submissions, confirm mode changes from state, never auto-retry a write, disable simulation on disconnect. Treat an audit as a decision only. Require a separate RUA completion trace plus a camera check for any physical claim.

## Execution order and evidence

- Baseline the local tests and a separate negative control for Tutor. Keep the HTTP contract in AGENTS.md.
- Build the comparison against the existing API. Verify Guardian → Tutor → Guardian, A → log → A, B, X, forbidden destination and stale state through the browser.
- Verify cloud account, schema, real persistence and assigned robot independently. Keep any unverified integration out of the claims.
- Rehearse a continuous camera take. Freeze edits by 16:00 SGT. Check each submission URL from a signed-out device.

## Rehearse now

From the repository root with Python 3.12 and uv, use a clean terminal with no exported cloud credentials. The local API has no authentication. Keep it on loopback.

```sh
uv sync --frozen
env -u SUPABASE_URL -u SUPABASE_KEY uv run --frozen pytest -v
env -u SUPABASE_URL -u SUPABASE_KEY uv run --frozen gatekeep-server
```

Open [the console](http://127.0.0.1:8080). Use one operator. This API exercises the Python auditor. It does not call OpenAI, run the vision loop or dispatch a motor job. In this rehearsal, restarting the server clears memory. Reloading the browser preserves it. Always start with a clean Guardian session. Keep boxes empty and mark the mug with red paper.

1. **Ask for A** → ALLOW. Show the untouched table. Count a use only when the operator deliberately presses **Log A**. This synthetic event cannot establish that someone swallowed medication.
2. Return A to the exact tape mark. Reload the browser. Try **Ask for B** → ALLOW and **Ask for X** → BLOCK. Open **Voice input & zone test**. B to the forbidden destination → BLOCK. A forbidden destination check cannot detect a path crossing that zone.
3. Five minutes after Log A, repeat **Ask for A** → INTERVENE. Read both timestamps. The log button stays disabled. Try Tutor → controls paused → Guardian. Keep real motion disconnected.
4. Optional sound uses browser speech synthesis only after enabling Voice. Dictation depends on the browser. Review the transcript before pressing Ask. Try “Bring me B.” and “log A”. The second must not write. Turn voice off for the room if it distracts. No cron chatter.

**Codex voice rehearsal prompt** — “Use Computer Use on my local Clamp Cue prop dashboard. Read the current mode. If Guardian is connected, click Ask for A exactly once and tell me the displayed decision and timestamp. Never log use, change modes or operate hardware.” Codex is an operator interface. For the actual submission, put OpenAI in the product data path and capture proof.

## Four owners, one interface

| Owner | Through 12:00 | By 13:30 | By 15:00 SGT |
| --- | --- | --- | --- |
| A · RUA operator | Verify assigned robot, camera, clear workspace and stop procedure with Hebbian staff | Rehearse a single supervised transfer of an empty box between taped fixtures | Save real job ID, final state, before/after frame and failure trace |
| B · OpenAI | Use local change detection. Send only consented tabletop crops | Parse a spoken request into one of A, B, X or unknown. Vision reports present, moved or uncertain. Never infer a dose | Demonstrate unknown, occlusion, stale frame and no new model calls for an idle scene |
| C · Antigravity / memory | Make the API invariants hold in both modes. Normalize A and MED_A | One server-side session, durable event, decision and outcome. Serialize duplicate requests | Show restart, replay, old-event retention, timeout and cross-session tests |
| D · dashboard / director | Run the console and timestamp test. Tape props and frame the shot | Film a wide uninterrupted control run. Record audio separately if needed | Lock the best verified take, time the cut and prepare all submission URLs |

**Merge point** — B supplies an allowlisted intent and timestamped observation. C issues the sole decision for a server-bound session and unique request. A only accepts an approved action from C after operator clearance. D reads outcomes. Keep the simulator separate. Do not wire the simulation endpoint to an arm.

### Antigravity handoff, ordered by consequence

- In both Guardian and Tutor, fail closed for X, missing rules, stale observations, unknown objects, wrong session, covered items and forbidden paths. A repeat must not produce any delivery. Never translate a refusal into an automatic wave, slap, grab, or movement toward a person. Park on uncertainty. Have a present operator with the venue stop procedure.
- The current bridge only prints a live label. The installed Python SDK raised a NativeInteractiveJob import error. Resolve package/native compatibility with Hebbian first. Check read-only state, server revision and arm assignment using [RUA Cloud](https://github.com/Hebbian-Robotics/rua/blob/main/docs/cloud-quickstart.md). Use the [SDK's typed jobs and traces](https://github.com/Hebbian-Robotics/rua) and review [geometry guard limits](https://github.com/Hebbian-Robotics/rua/blob/main/docs/control-invariants.md). No motion from model prose. Never retry an uncertain job. A completed job still needs an independent prop-position check.
- Make a confirmed prop use separate from a request or observation. In Postgres, enforce one confirmed event per session and item, with idempotent request IDs, original server timestamps and a transaction that reserves each eligible action. Do not count the last 50 rows as durable state. A missing camera must never generate a fabricated use in a live store.
- The current memory reader discards the stored timestamp and the rules and displayed audit list are process-local. Restore timestamps on reads, scope queries to the active session, and separate decision, job ID, terminal outcome and physical verification. No keys, raw audio or faces in the dashboard. Treat server-only [Supabase RLS](https://supabase.com/docs/guides/database/postgres/row-level-security) as a baseline. Add [Realtime](https://supabase.com/docs/guides/realtime/postgres-changes) only with authorized subscriptions. Verify by restarting the service before claiming persistence.
- Keep one primary model interaction. [OpenAI Realtime](https://developers.openai.com/api/docs/guides/realtime) can capture a voice request with server-side tools. A simpler path is reviewed input plus an OpenAI vision classification of the changed prop. Disclose synthetic audio. No voice clones. No generative action selection. Require at least one actual OpenAI model call in the demonstrated flow.

### Reuse, cost and acceptance

Use the installed [OpenCV](https://github.com/opencv/opencv) gate first. [AprilTag](https://github.com/AprilRobotics/apriltag) is an open-source marker detector if labels prove unreliable. [whisper.cpp](https://github.com/ggml-org/whisper.cpp) is a local speech model runtime if room audio or network needs a fallback. Neither is a required download. Measure changes, requests, actual model usage and decision-to-audio time separately. Skip cloud calls when idle. Do not present a token estimate as measured savings.

**Go/no-go** — Run ten consecutive paired trials. Require zero duplicate deliveries, zero X or forbidden-zone motions, correct matching decision receipts and at least nine physically verified first transfers. Repeat a stale-camera, hand-in-workspace, disconnected-store and timeout case with the arm inactive. If any unsafe command would dispatch, keep motion disabled. If the model or RUA integration is missing, present the result as a rehearsal only. Do not label the simulator a qualifying hardware submission.

## The 60-second cut

| Time | Show | Say |
| --- | --- | --- |
| 0–6 | Identical overhead shots side by side, A on its tape mark | “Same desk. Same request. Why does it say no the second time?” |
| 6–17 | Bring me A. Show the first real supervised transfer and its job outcome if verified | “First time, the arm brings the empty box.” |
| 17–27 | Operator confirms use. Restore A. Match cut with two genuine timestamps at least five minutes apart | “Put everything back. Even reload the page.” |
| 27–39 | Repeat request. Hold the wide shot as the arm remains parked. Show the matching event | “Nice try. You already logged A.” |
| 39–50 | Ask for B as a positive control. Show the real outcome. Briefly show X blocked | “It still answers other requests. It remembers which one.” |
| 50–60 | One decision, one timestamp, visible physical result. End on team and repository | “Clamp Cue remembers a moment the camera can no longer see.” |

Use the hardware lines only for verified footage. Label time cuts and simulations. Let the audience see the effect before the architecture.

**16:00** freeze. **16:15** upload the ≤60-second public YouTube demo. **16:30** publish both posts with the video. **16:40** verify links signed out and submit all four fields. **16:50** confirm receipt before the 17:00 hard stop. Get permission before publishing or changing repository visibility.

### Submission drafts

**Team one-liner** — Four builders combining health-tech, robotics, AI and product design to explore how a robot can catch a repeat request. Confirm the team's actual backgrounds before submission.

**LinkedIn** — We put an empty box back exactly where it started and asked for it again. The table looked identical. The history had changed. At Hebbian Robotics × OpenAI in Singapore, our team of four built Clamp Cue to explore when a robot should decline a request. The test that matters is what happens next when we ask for B. Watch the one-minute prop demo [public video URL]. Code [judge-accessible GitHub URL].

**X** — Same desk. Same box. “Bring me A.” Five minutes later, a different answer. Then we try B. Clamp Cue explores what a robot should remember before it acts. Empty props only. Built at Hebbian Robotics × OpenAI Singapore. [public video URL]

**Submission check** — team one-liner • LinkedIn post URL and X post URL with the video • public YouTube URL • [GitHub branch](https://github.com/maybelsan/hebbian-robotics-v1/tree/mabel/med-safety-arm). A private branch requires judge access. Replace placeholders and verify permissions before submission.

## Field brief and handoff

**What a deployment engineer adds** — Freeze file ownership, one writer for decisions and a counterexample before filming. A changed response to an identical scene plus a successful control request is more informative than a sequence of unrelated tricks.

**Start from** the local AGENTS.md, actual server responses, timestamps, model inputs, original job traces and fixed-camera footage. Capture the props only with consent. Keep credentials, medical information and private frames out of Git.

**Method** — Use the existing Python auditor as the test subject. Verify via pytest, browser controls, a reload, a real delay, an interrupted connection, database role checks and supervised hardware trials. Separate software, model, database and arm verdicts.

**Independent evidence** — See [the test record](evidence.tsv). The actual observed times were 11:13:47 SGT for A allowed, 11:13:48 for confirmation and 11:19:00 for the refusal. Other requests intervened. A browser reload preserved the event. The database test used a separate transaction. A job trace and a separate camera observation are still needed to claim motion.

**Rewritten build prompt**

> Build one testable demonstration of memory on mabel/med-safety-arm. Preserve the AGENTS.md ownership split. In a fresh session, ask for empty box A, record one operator-confirmed use, return it to the same mark, reload and ask again five minutes later. Show the earlier timestamp and refusal. Allow independent B, block X and a forbidden destination, and pause on connection loss. Test both modes and flag any safety bypass. Prove each layer independently, including Supabase permissions, one OpenAI observation and a supervised Hebbian RUA outcome. Label unverified parts and give four builders a 60-second shot list and a 17:00 SGT submission checklist.

### Cloud state at handoff

Three project tables match the repository column definitions. In the same creation transaction the operator enabled RLS on all three, revoked all table privileges from PUBLIC, anon and authenticated, and granted SELECT and INSERT to service_role. The service role is privileged and must stay on a trusted server. No client policy, key distribution or Realtime subscription was added. The repository schema file alone does not reproduce the protections. Antigravity owns adding them to a versioned migration. Do not apply unprotected DDL to a new project.

A synthetic test under the server role inserted one event, one rule and one decision with a unique marker. It checked each count, rolled back the subtransaction and checked for residual rows. The following read-only SQL repeats the permission check. Expect three rows with RLS true, both client grant checks false and backend read/write checks true.

```sql
select c.relname, c.relrowsecurity,
  has_table_privilege('anon', c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE') as anon_access,
  has_table_privilege('authenticated', c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE') as user_access,
  has_table_privilege('service_role', c.oid, 'SELECT') as backend_read,
  has_table_privilege('service_role', c.oid, 'INSERT') as backend_insert
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public' and c.relname in ('episodic_memory','safety_rules','audit_logs')
order by c.relname;
```

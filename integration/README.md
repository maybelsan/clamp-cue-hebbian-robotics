# Clamp Cue · Desk rehearsal

**Did I finish the check, or did I just pick up the box?** Interrupt a routine with a laptop distraction and restore the desk to the same arrangement. Ask twice. Only the second answer can cite a confirmation.

This is a local rehearsal using empty, fictional props. It cannot tell whether someone took medication, advise on dosing, recognize real products or operate hardware. Use [Clamp Cue on port 3000](../README.md#open-clamp-cue) to switch between **Desk rehearsal** and **Live console**. The direct link below opens just the rehearsal. Its rules cover the simulated round. They cannot stop an independent robot job.

## Run on one Mac

Use Node 24, uv, Git, PostgreSQL 17 tools on PATH (initdb, pg_ctl and psql), and access to this private repository. The integration has its own Python 3.14 environment. Leave the existing Python 3.12 package, optional legacy prop server on 8080 and Felix's checkout alone. No .env or service credentials are needed.

```sh
# From the repository root
bash integration/voice-model.sh    # optional 32 MB download, verified by SHA-256
bash integration/run.sh
```

Open [the local desk](http://127.0.0.1:8081). Allow about two seconds for a laptop event to register. Use **New round** between takes. This archives the previous rehearsal and resets the four demo rules. Refreshing the page or restarting the server keeps the current round.

First setup may fetch locked packages, [Felix's revision](https://github.com/maybelsan/hebbian-robotics-v1/tree/ab1c196f0f592f7471d9c6a073fedd52edd5e5d3) and the [Hebbian SO-101 model](https://github.com/Hebbian-Robotics/rua/tree/e355e7e63ba29861c4d5cf6b7386dd0fd6083b11/robots/so101). A sibling rua-sim checkout or RUA_CHECKOUT can supply the model. The standalone rehearsal processes inputs locally. A separate OpenAI conversation uses cloud services. The optional model is [OpenAI Whisper tiny.en via whisper.cpp](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-tiny.en-q5_1.bin). The dashboard uses local English voices only, when available.

In a second terminal run `bash integration/check.sh`. This creates a disposable, randomly named database in the private cluster, exercises the HTTP routes and removes only that test database. The speech test uses synthetic macOS audio and skips if the model is absent. No screen, microphone, camera or live robot is needed. Stop the desk with Ctrl-C and then `bash integration/db.sh stop`. Start again with the same run command. Reminders need the server running. An overdue reminder is recorded once after restart. Keep the dashboard open for a visible or spoken alert.

## Bring my snack to the tray

Start a fresh round, choose **Kaya toast** or **Tuna sandwich**, and press **Scan sample label**, then **Bring to tray**. Or type or dictate “Bring kaya toast to the tray” after scanning. The two reference photos are available in the panel. They illustrate the labels on closed boxes and the different appearance of the snacks when open.

For a local camera check, print **Print container labels**, attach the correct marker to the empty container, and show exactly one marker centered in the preview. Press **Scan snack label**. The same detector reads the sample and camera inputs. An unreadable, misplaced or mismatched marker leaves the box in place. Request the transfer within 30 seconds of a matching scan.

The simulator stages a 30 g empty box through a fixed guided lane. It checks finger contact, the final box position and stability, and return to home. Only a verified outcome shows the ready message. Enable **Voice on** for the spoken result if a local English voice is installed. After a transfer reservation, start a new round to try another.

The camera confirms the attached marker, which identifies the container. The sample scan uses a generated marker image. The workflow does not inspect ingredients or open a lid. The real arm, camera-to-arm calibration and tray occupancy detection are outside this simulation.

## One-minute take

| Time | Operator | What the audience learns |
| --- | --- | --- |
| 0–8 s | Hold up two nearly identical empty boxes with oversized A and B labels. Ask “Did I finish this, or was I interrupted?” | A camera can see a box. It cannot see a completed routine. |
| 8–18 s | Press **Focus for 25 min**, **Show A**, then **Open a video**. Wait for the automatic return. | The desk withholds the focus cue. On return it asks about the unfinished check. A stays unconfirmed. |
| 18–28 s | Show B. Then show A again, complete the pretend check and press **Yes, log A**. | B is off plan. The A confirmation creates one timestamp and clears the reminder. |
| 28–39 s | Put A on the same tape mark. Reload. Type or dictate “Bring me box A”, review the transcript and send. | The desk cites the original time. It never claims a dose was taken. |
| 39–52 s | After at least eight seconds from the last sighting, press **Open a video** again. | Same distraction. With no open check, Desk Buddy can give its playful focus cue. Show the simulated shoulder trace and return home. |
| 52–60 s | Put the two moments side by side and point to the timeline. | “It remembers when to interrupt me, and when to wait.” Label the simulation. |

Optional stage prop for a future supervised build: a large, two-sided **? / Logged** card on a stand in a separate work area. Flip it by hand for storyboarding. A robot flipping that card would make memory visible from the back of the room. This build does not move the card. No contact with people, food, medication, hot objects or hidden items.

## Three input modes

- **Default** uses synthetic app and posture signals through Felix's actual TypeScript Director. Its native robot transport is replaced with an offline sink in the ignored export. There is no live voice session, hardware client, session log or face tracking. Only this desk's decisions may enter the simulator.
- **Optional foreground app detection** via `bash integration/run.sh --watch` uses Felix's native Mac helper with the operator's consent. It can see local app names, window titles and idle time. Its fallback can have fewer signals. No raw title or screenshot enters the shared store. Stop the process to end monitoring.
- **Optional separate app** via `bash integration/run.sh --follow-buddy` listens to an already running simulator-only Desk Buddy at `ws://127.0.0.1:3000/api/buddy` using section 2 of Felix's contract. The adapter sends no commands. It discards the initial snapshot on every connection, drops stale or duplicate frames and only forwards coarse categories. It cannot stop actions already issued by that independent app. Do not start a live robot or cloud session for this mode. The default mode demonstrates suppression before any simulated action.

The dashboard supports manual sightings or one camera frame per click. Print [the three labels](http://127.0.0.1:8081/tags.png), cut apart leaving white space, and place just one marker in the preview. Left quarter is FAR, middle half ACTIVE and right quarter FORBIDDEN. The marker must be wholly inside ACTIVE to open a check. A boundary, unreadable marker or ambiguity cannot confirm anything. These are image coordinates, with no physical calibration or collision guarantee.

## Shared API and memory

One trusted local operator, one current round. Browser requests carry a per-process X-Desk value from the local page. The adapter uses a separate process-only X-Desk-Bridge value. These guards and loopback binding do not isolate other applications running as the same Mac user. Do not expose the server or enter personal data. No Supabase server key belongs in either app.

| Request | Purpose |
| --- | --- |
| GET /api/state | Current round, A confirmation, pending observation, focus and reminder times, rules and latest 30 events |
| POST /api/observe | Table sends item A/B/X/UNKNOWN and zone ACTIVE/FAR/FORBIDDEN/UNKNOWN. Only the adapter can send kind and observed epoch milliseconds. |
| POST /api/intent | One reviewed text command, e.g. “Focus for 25 minutes”, “Stop focus”, “Remind me about A in 1 minute”, “Did I log A?” or “Bring me A” |
| POST /api/decide | Check a requested item against the plan and last known location |
| POST /api/confirm | Pending observation UUID and completed boolean. True records one check. False closes it without recording completion. |
| POST /api/round | Archive this round and start another |
| POST /api/demo | Send down, work or video through the isolated detector. A queued signal is not an outcome. |
| POST /api/frame | 640 × 480 grayscale bytes with X-Round, X-Request and X-Captured epoch milliseconds |
| POST /api/voice | Mono 16 kHz signed 16-bit little-endian PCM, up to ten seconds. Returns text for review only. |
| GET /api/outcome | Recorded simulation results for the visible events. Clients cannot submit their own outcome. |

For JSON writes include round from state and a fresh request UUID. Retry a decision with the same UUID and body to obtain its receipt. Never retry the stimulus button automatically. Refresh after a conflict. Observations more than four seconds late are rejected. The server derives identity from the input channel. A typed command, dictated transcript or camera frame can never complete a check. Confirmation requires the latest pending A within ten minutes.

The private Unix-socket PostgreSQL cluster uses [the existing Supabase schema](../supabase/schema.sql) plus [local extensions](memory.sql). Events enter episodic_memory, versioned by desk_round. Safety rules hold the A plan, restricted X, zone and focus policies. Audit logs separate decisions and simulator results, correlated by event_id. The fourth table desk_rounds scopes the existing three tables to rehearsals. The active rule set is validated on every decision. Transactions serialize updates, enforce one confirmation per item per round, and retain the original history outside the 30-row display. Typing “Remind me about A in 5 minutes” or “Focus for 25 minutes” updates the relevant rule. Neither overwrites the baseline. The 25-minute cooldown applies to productivity cues only.

The runtime role cannot delete or edit past events or audits. The cluster is private to the local OS account, with local trust authentication and no TCP listener. The local schema uses local roles and is **not a hosted migration**. No hosted Supabase, Realtime publication, RUA Cloud or OpenAI API setup is performed. The integration and earlier prop page have separate stores.

The focus simulation runs shake_no for a qualified distraction during focus. The local runner builds Felix's job with the Hebbian RUA SDK, validates its typed steps and follows the five joint goals in MuJoCo. It checks joint ranges, contacts and tracking, then verifies the return to the starting pose. The fixed base and adjacent shoulder mounting hulls overlap in the URDF, so only that pair is excluded. This is an arm-only physics simulation with idealized control, fixed gripper and no human or table geometry. Timing is simulation time. No RUA server run, live camera verification or physical safety certification is implied.

### Compatibility with Clamp memory

The pinned ab1c196 detector imports Felix's own memory module. Its direct PostgREST network path is disabled and checked at startup. The shared service writes a single redacted row per event with the same item names, action, ACTIVE location and [Clamp] prefix expected by his module. Only a category and verdict enter the summary. Counts in the dashboard span rehearsals since midnight Singapore time. They never authorize a prop confirmation, and a distraction signal does not mean the user did anything wrong.

### Simulate opening and preparing kaya toast

Start a new round, scan the Kaya toast sample label, then select **Open box and bring toast**. Check **Optional dry dip** before pressing the button to include the cup. The local task simulation checks fixture movement, hinge angle, toast lift, stable tray release and gripper retreat. The dry dip checks a toast corner below a virtual surface. MuJoCo uses ideal gripper constraints, a clamped box and a modeled hinge stop. This does not validate SO-101 reach, real grasp forces, packaging or liquid.

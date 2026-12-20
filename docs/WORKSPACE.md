# Clamp Cue operator workspace

**For the judges**, use the [one-minute script](submission/CLAMP-CUE.md). **For visitors**, [John’s stare-down game](https://clamp.johntan.blog/) runs separately. Quick play needs no camera. The game has no connection to the operator’s arm or memory.

## Run on one Mac

Use a trusted local account, Git, Node 24.15+ (24.x), npm, uv and PostgreSQL 17 with `initdb`, `pg_ctl` and `psql` on PATH. Start both terminals at the repository root. The first run downloads dependencies and a pinned SO-101 model. Leave hardware disconnected.

**Terminal 1** starts the local memory, rules and simulation service.

```sh
bash integration/run.sh
```

Open [the direct rehearsal](http://127.0.0.1:8081/) for the shortest path. The default inputs are simulated. No cloud keys, microphone, webcam or operator login are required for this page.

**Terminal 2** adds the combined [operator console](http://127.0.0.1:3000/). Keep the password off screen while presenting.

```sh
python3 robot/controller_auth.py init      # once per account, skip if initialized
python3 robot/controller_auth.py operator  # private terminal only
cd app && npm ci && npm run desk
```

Use Chrome, the exact loopback address above and username `operator`. Keep both terminals open. If the workspace loads but the desk is blank, open port 8081 directly and check Terminal 1. If port 3000 refuses connections, check Terminal 2. Never expose these ports publicly.

## Guided demo

Choose **Guided demo** in simulator mode or open [the presentation](http://127.0.0.1:3000/?demo=1). The workspace remains the default. **Start Demo** archives the previous round and uses the same local database as the desk. Run one presentation at a time. The script waits for your confirmation of the empty prop and checks the simulated tray result before showing success. **← Workspace** returns to the controls. If the desk cannot load, the console offers the captioned film.

Desk startup ignores Supabase credentials and uses only cached voice clips. **Wake Clamp** still uses the configured OpenAI account. Check the UI without hardware or keys with `node --test dashboard/check-embed.mjs app/scripts/desk-isolation-test.mjs` from the repository root after installing app dependencies.

## What comes together

| Capability | Where to try it | Boundary |
| --- | --- | --- |
| Focus and interruption timing | Start focus, show A, open a video, wait for the return prompt. | The rehearsal uses a pinned copy of Felix’s distraction detector with physical output disabled. In `npm run desk`, **Watch active app** opts into local app and browser title checks. Only coarse cues are relayed while focus is active. The desk replays each distraction as a short simulation, with an automatic return after about five seconds. |
| Mabel’s memory and prop rules | Show B, then A. Confirm A, reload and ask for A again. Check the timestamp. | In desk mode, Clamp’s signed prop requests reach the same local round. Confirmation requires a pending A. Seeing a box cannot verify ingestion. No rehearsal response authorizes arm motion. |
| Live conversation | Choose **Share screen**, **Enable camera & mic**, then **Wake Clamp**. | Requires `OPENAI_API_KEY` in `app/.env` and a restart. Audio and shared video go to OpenAI. Share only a clean demo window. Console reminders and rehearsal reminders use separate schedulers. |
| Snack choice | Start a fresh snack round. Choose dry dip, show tuna first, then swap to kaya. | The label identifies the container. Lid, mock toast, dip and tray use a simulation with a fixed box and ideal grasp. |
| RUA and vision | See [Michael’s tool example](rua-tool-loop-example.md), [the robot service](../robot/README.md) and [architecture](HOW-IT-WORKS.md). | The desk command targets simulator port 8797. It does not start a controller. Marker tracking, taught spots and robot gestures require separate setup. No verified physical food delivery or mouth feeding. |

The standalone Guardian/Tutor prototype on port 8080 is a separate implementation. The desk uses local PostgreSQL. Similar event names in Supabase do not imply cloud synchronization. Do not put a service key in the browser.

## Check and close

Run `bash integration/check.sh` from the root in another terminal for the disposable-database checks. For the browser rehearsal, repeat the A request after refreshing and verify the saved time. Keep the simulation label visible. A successful simulation does not validate a physical lift.

End live sessions and screen sharing, stop both servers with Ctrl-C, then run `bash integration/db.sh stop` from the root. For the optional local dictation model and detailed controls, see the [rehearsal guide](../integration/README.md).

# Clamp Cue

![Clamp Cue — Pick up where you left off.](docs/images/clamp-cue.svg)

**Clamp Cue is the platform for Clamp, our SO-101 desk robot.** When a call interrupts a task, Clamp can remind you what you confirmed and what’s still open.

We designed Clamp Cue with remote workers, people with disabilities and people in high-pressure roles such as investment banking in mind. You can type a request or use voice. For people with limited reach, the simulation shows how an arm could bring a lightweight container to a nearby tray.

Built for the Hebbian Robotics × OpenAI Physical AI Hackathon in Singapore.

[Play Clamp’s 20-second stare-down](https://clamp.johntan.blog/) · [Open Clamp Cue](#open-clamp-cue) · [Pitch deck](slides/index.html) · [Run the one-minute demo](integration/README.md) · [Explore the architecture](docs/HOW-IT-WORKS.md) · [Set up the SO-101](robot/README.md)

## “Did I finish that, or did I just pick up the box?”

You pick up box A. A video distracts you. Five minutes later, the box is back in the same spot. A camera can see the label. What evidence does the robot have that you finished the check?

In Clamp Cue’s simulation, **only your confirmation counts**. Ask twice and watch the decision change.

| What you do | How Clamp responds |
| --- | --- |
| Ask for A at the start of a round | Recognizes A as the scheduled prop. |
| Show A, then open a video | Holds the usual focus cue and asks about the unfinished check when you return. |
| Show B instead | Flags the mismatch and leaves A unconfirmed. |
| Show A again, choose **Yes, log A**, then reload | Remembers the time you confirmed the check. |
| Ask for A again | Cites the earlier confirmation and stops the repeat request. |

The interesting decision is **when to interrupt**. The same distraction can wait while you finish a check, then earn a playful focus cue once you’re done.

**For visitors** — Open [clamp.johntan.blog](https://clamp.johntan.blog/) and choose **Quick play** to try the virtual arm without a camera.

**For operators** — The console and desk rehearsal run on your Mac. **Public demo ↗** opens the game in a separate tab. A 127.0.0.1 link only reaches the device that opens it.

## Open Clamp Cue

On macOS, install Git, Node.js 24, [uv](https://docs.astral.sh/uv/) and PostgreSQL 17. Make sure `initdb`, `pg_ctl` and `psql` are on your PATH. From the repository root, run

```sh
bash integration/run.sh
```

Leave that running. In a second terminal at the repository root, set up the [operator login](robot/README.md#operator-sign-in) and launch the combined app.

```sh
python3 robot/controller_auth.py init      # first run only, skip if already initialized
python3 robot/controller_auth.py operator  # private terminal only, keep off the projector
cd app && npm ci && npm run desk
```

Open [Clamp Cue](http://127.0.0.1:3000/) in Chrome and sign in as `operator` with the password from the private terminal. The two views share one window.

- **Desk rehearsal** loads the [local simulation](http://127.0.0.1:8081/). Use this for the one-minute demo.
- **Live console** offers webcam cues, microphone conversation and optional screen sharing. Voice requires `OPENAI_API_KEY` in `app/.env` before startup. Shared media goes to OpenAI. The desk launch keeps the background desktop helper off and targets the simulator on port 8797. Leave the physical controller off.

In desk mode, Clamp’s medication tools use the same local round as the rehearsal. Show A before confirming. A repeat, a wrong box or a restricted prop gets a reason. No rehearsal result authorizes movement. Voice reminders and live focus cues remain separate from the rehearsal timeline.

For the slides, open `slides/index.html` locally and use the arrow keys. The interactive examples illustrate expected decisions.

## Try the simulation

In **Desk rehearsal**, choose **New round**, then **Ask for A** and **Focus for 25 min**. Use **Show A** and **Open a video** to stage the interruption. Wait about five seconds for the return cue. Finish the sequence above and check **Shared memory**.

The first run needs network access to fetch dependencies and the SO-101 model. The local rehearsal uses PostgreSQL and simulated inputs. It needs no robot, webcam, microphone or cloud keys. The Python package retains the original memory prototype name, `deja_undo`.

**Want an audience vote?** Ask “Kaya toast, plain or dip?” In **Bring my snack to the tray**, choose the audience’s answer. This starts a fresh round. Click **Show tuna first** and watch the mismatch stop the transfer. Then click **Swap to kaya and serve**. The label identifies the container. It cannot verify its contents.

## How the pieces fit

| Component | What it does |
| --- | --- |
| [Clamp console](app/) | Uses OpenAI models for voice interaction and task planning. WATCH reacts to desk activity. HELP handles spoken requests. |
| [Clamp Cue rules](src/deja_undo/) | Checks requests against explicit rules for fictional props, including repeat requests and restricted items. |
| [Memory](supabase/schema.sql) | Defines the Supabase tables for events, rules and audit records. The [rehearsal](integration/) uses a local database. |
| [Robot service](robot/) | Uses [Hebbian RUA](https://github.com/Hebbian-Robotics/rua) for SO-101 gestures and motion jobs. The controller authenticates every request. |

### Before connecting hardware

The rehearsal on port 8081 cannot move the arm. The live console and controller are separate processes. Complete [operator sign-in](robot/README.md#operator-sign-in) before starting them. Review the [live setup](docs/HOW-IT-WORKS.md) with the person supervising the arm. The rehearsal rules do not govern every live motion path.

Use empty props. A logged check does not establish medication use. The prototype does not give dosing advice. The snack sequence is simulated, and reliable physical cup pickup remains unverified.

## Verify the demo

With the rehearsal running, open another terminal at the repository root.

```sh
bash integration/check.sh
```

The suite uses a disposable database. It exercises repeated requests, interruptions, reminders, restart recovery, label mismatches and simulated tray delivery. The optional speech test requires the [local voice model](integration/README.md).

[Controller tests](robot/README.md#operator-sign-in) · [Service contracts](docs/CONTRACT.md) · [Timing notes](docs/LATENCY.md)

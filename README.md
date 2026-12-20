# Clamp Cue

![Clamp Cue — Pick up where you left off.](docs/images/clamp-cue.svg)

**Clamp Cue is the productivity platform. Clamp is the Singlish-speaking robot on your desk.**

You open YouTube for a two-minute break. Twenty minutes later, your next call is starting, your kaya toast is out of reach, and you can’t remember whether you finished your morning medication check.

We built Clamp Cue to help you get those minutes back. Clamp can give you a friendly nudge, remember where you left off and, in simulation, bring a snack within reach.

Built for the Hebbian Robotics × OpenAI Physical AI Hackathon in Singapore.

[Play Clamp’s 20-second stare-down](https://clamp.johntan.blog/) · [Open Clamp Cue](#open-clamp-cue) · [Pitch deck](https://www.canva.com/design/DAHeO_72q48/P5wCqc4eQfJp1K11j4tutg/edit) · [Download the 60-second simulation](app/public/Clamp-Cue.mp4) · [Rehearsal guide](integration/README.md) · [Explore the architecture](docs/HOW-IT-WORKS.md) · [Set up the SO-101](robot/README.md)

## A workday with Clamp

| What happens at your desk | How Clamp responds | Try it |
| --- | --- | --- |
| **Doomscrolling.** “I was only going to watch one video.” | A sustained distraction can trigger a Singlish reminder and a gesture from the SO-101. | [Live setup](docs/HOW-IT-WORKS.md) or **Focus for 25 min → Open a video** in rehearsal |
| **Medication reminder.** “Remind me about A in five minutes.” | Clamp Cue schedules a reminder. If you show B when A is on the plan, it flags the mismatch. | **Ask Clamp → Remind me in 1 min → Show B** with empty props |
| **An interrupted check.** “Did I already log A?” | Clamp Cue distinguishes seeing a box from confirming a check. A repeat request brings back the time you confirmed it. | **Show A → Yes, log A → reload → Ask for A** |
| **Lunch during a call.** “My hands are full. Can you bring my kaya toast?” | The simulator rejects the tuna label, opens the kaya box lid, lifts the mock toast, optionally dips it and places it on a nearby tray. | **Snack demo → Dry dip → Show tuna first → Swap to kaya and serve** |

### When should a robot interrupt?

Try the same distraction twice. In the rehearsal, show A and open a video before confirming. Clamp saves the joke for later. When you return, it asks about the unfinished check. Confirm A, wait at least eight seconds after the last sighting, then open a video again during focus time. Now the focus cue can play.

**What the laptop sees.** In the live setup, the macOS helper can recognise foreground apps and tab titles such as YouTube or Reddit. The webcam supplies cues such as looking down. Optional screen sharing gives the OpenAI agent visual context. These are clues, and a work video can look like a distraction. The desk rehearsal uses simulated signals by default.

**What a medication check means.** A, B and X are fictional props. A is scheduled, B is off plan and X is restricted. Only your confirmation records a completed check. Clamp Cue cannot identify real pills, verify ingestion or recommend a dose.

**What’s within reach.** We designed the tray scenario for people with limited reach, remote workers and people in high-pressure jobs such as investment banking. The [simulation](integration/lid.py) uses a fixed box, an ideal grasp and a dry dip. Picking up food and bringing it directly to someone’s mouth is a future assistive-feeding goal. This prototype stops at the tray.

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

Open [Clamp Cue](http://127.0.0.1:3000/) in Chrome and sign in as `operator`. The [combined workspace](docs/WORKSPACE.md) keeps the live controls and simulated desk side by side. Choose **Watch 1 min** for the captioned simulation film.

1. Choose **Focus → Focus for 25 min** in Desk memory. For an offline test, use **Open a video** in that panel.
2. For real Mac activity cues, choose **Watch active app** and optionally **Speak reminders locally**. Switch to YouTube, Reddit or X in a supported browser for about seven seconds. Grant access to read browser titles if prompted. **Stop watching** ends the helper. It uses app and title matches, so it can mistake a work video for a distraction.
3. **Share screen** previews a window independently. **Enable camera & mic** starts camera cues and checks the arm feed. **Wake Clamp** needs an OpenAI key in `app/.env` and sends conversation media to OpenAI. Use a clean demo window.
4. Try **Box check**, **Ask Clamp**, **History** or **Lunch** while the previews stay mounted. The desk command targets simulator port 8797. The public game is separate.

In desk mode, Clamp’s medication tools use the same local round as the rehearsal. Show A before confirming. A repeat, a wrong box or a restricted prop gets a reason. No rehearsal result authorizes movement. Voice reminders and live focus cues remain separate from the rehearsal timeline.

The **Pitch deck** link opens the team’s Canva presentation. For an offline backup, open `slides/index.html` locally and use the arrow keys.

## Try the simulation

For a guided run, choose **[Guided demo](http://127.0.0.1:3000/?demo=1)** in simulator mode. **Start Demo** archives the previous local round. Wait for the focus cue and wrong-box check. Choose **Yes, log A** only after the mock check. Watch the repeat request stop and the simulated lunch arrive, then select **← Workspace**. You can also [open the guided rehearsal directly](http://127.0.0.1:8081/#tour) after starting Terminal 1.

In **Desk memory**, choose **New round**, then **Ask for A** and **Focus for 25 min**. Use **Show A** and **Open a video** to stage the interruption. Wait about five seconds for the return cue. Show B, then show A again and choose **Yes, log A**. Reload, ask for A again and check **Shared memory**.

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

## Meet the team

Four entrepreneurial students (and one fresh grad) exploring Singapore’s tech and startup scene brought together robotics, computer vision, conversational AI and product design to build Clamp Cue and Clamp.

[Felix](https://www.linkedin.com/in/felixisaac/) · [Michael](https://www.linkedin.com/in/michael-chew-wei-tai/) · [Mabel](https://www.linkedin.com/in/maybelsan/) · [John](https://www.linkedin.com/in/jjy-tan/)

We built SO-101 gesture controls with Hebbian RUA, connected camera cues to OpenAI voice responses, added memory and task checks, and created a [browser challenge](https://clamp.johntan.blog/) anyone can try.

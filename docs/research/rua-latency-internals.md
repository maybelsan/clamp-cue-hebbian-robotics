# RUA latency internals: where the time goes, and what to change (2026-12-20)

Read-only research. Source: `~/Projects/rua` @ `e355e7e6`, SO-101 servo crate `~/.cargo/git/checkouts/so101-b8d9708728ef0c2a/cebc667`.
Measured: 60 of our recent real-arm job runs (last ~4 h) read back from RUA Cloud with `search_history` + `inspect_run`
(read only: no motion, no POST to :8799/:3000). Every step record has `accepted_unix_nano` and `finished_unix_nano`,
so the per-step numbers below are measured, not estimated.

## TL;DR

- **The jaw is the bottleneck, not the network.** 18 of 22 `set_gripper` steps took **2.4–5.1 s (p50 4.07 s)**, at both
  requested speeds we tried (1.5 and 2.5 rad/s). A move step that carries `gripper_opening` waits for the jaw too. In
  pick_and_place (`790e3306`, 17.8 s of steps) the two jaw steps take **10.1 s (57 %)**.
- **The cloud adds about 55 ms between steps** (p50 55, p90 89 ms, n=76). 9 steps cost about 0.5 s. That is small.
- **Arm moves fit `t ≈ d/v + v/a + ~0.3 s settle`.** A 1.1 rad move at 0.8 rad/s predicts 1.83 s and measured 1.79 s.
  Short moves (about 0.2 rad, about 0.7 s) are limited by acceleration and settling, so a higher speed does not help them.
- **The servo layer is already tuned:** 1 Mbps, return delay 0, servo accel 254. A firmware-level bypass gains nothing.
- The real profile ceilings (from `effective_motion_limits` and compile `targets`) are **2.5 rad/s, 5 rad/s², 80 rad/s³**,
  the same as the repo profile. We run below the speed ceiling: tasks 0.8, gestures 2.5×0.6 = 1.5, nudges 0.8.

## 1. Hop chain for one job

```mermaid
sequenceDiagram
  participant S as service.py (SDK)
  participant C as RUA Cloud server
  participant P as Pi controller (50 Hz)
  participant M as STS3215 bus (1 Mbps)
  S->>C: start_compiled_job_execution (precompiled, await_first_admission=false)
  C-->>S: run id (accept 95-290 ms incl. preempt)
  loop each step
    C->>C: prepare step: snapshot + IK lowering, persist dispatch intent
    C->>P: admit step over gRPC Attach stream (Pi dialled out)
    P->>M: per cycle: reference -> goal_position write, feedback read
    P->>P: Settling: error <= 0.05 rad for 0.15 s (timeout 2 s)
    P-->>C: completion event
    C->>C: persist receipts, StepFinished, wait for Holding (<=1 s)
  end
  C-->>S: state push (SDK cache) + wait_for_job_run
```

| Hop | Fixed wait / rule | Evidence |
| --- | --- | --- |
| Submit | Returns before controller admission (`await_first_admission` false) | `server-core/src/runtime/jobs.rs:245-280`; our trace `submission.request` |
| Per step on the server | prepare → persist dispatch intent → controller handoff → persist receipts → await completion → StepFinished → `for_holding` (1 s deadline) | `server-core/src/runtime/executor.rs:246-337`, `:142-172`, `:175-240`, `:677-698`, `:700-730` |
| Cloud ↔ Pi link | The controller dials out over gRPC `Attach`. It has no inbound API | `controller-cloud/controller.proto:7`, `docs/controller.md:196-206` |
| Control rate | 50 Hz, 0.2 s loop deadline | `robots/so101/profiles/so101-common.toml:27` |
| Tracking trip | lag ≤ speed × 0.11 s + 0.1 rad | `so101-common.toml:37-38` |
| Step end (move) | Settling: error ≤ 0.05 rad held for 0.15 s, else stopped_short after 2 s | `so101-common.toml:40-46`, `controller/src/corner_path.rs:754-768` |
| Step end (jaw) | Within 0.03 rad of target, or contact after the jaw is still for ≥ 0.2 s | `controller/src/gripper.rs:94-97`, `:129-155`; `so101-common.toml:75-77` |
| Jaw force | RAM `torque_limit` = force_fraction × 1000 = **100 (10 %)** | so101 `runtime/src/driver/servos.rs:460-462`, `:661-662`; `so101-common.toml:75` |
| Live (interactive) | Pose targets only (server IK per update), 100 ms heartbeat, `stream_goal_timeout` expiry | `server-core/src/runtime/interactive.rs:365-373`, `contracts/src/server/server_api.rs:163-175` |

Accept → first motion (measured p50 about 250 ms) is roughly 20–40 ms cloud→Pi + ≤20 ms cycle phase + about 87 ms jerk-limited start
to the 0.5° threshold ((6·0.0087/80)^⅓) + about 80 ms servo delay ("measured 4-cycle servo delay",
`so101-policy-settings.toml`) + 0–100 ms state-sampling quantisation in our watcher (`robot/service.py:350-368`).
This breakdown is inferred and was not traced cycle by cycle.

## 2. Knobs

**Client-settable per move** (`hebbian_rua/client/contract/server_api.py:4400-4450`, `compiler/src/lib.rs:237-254, 431-439`):
- `max_joint_speed`: clamped to the 2.5 ceiling. We use 0.8 to 1.5. **This is our main client-side speed lever.**
- `max_joint_acceleration` / `max_joint_jerk`: can only be **lowered**. A value above 5 or 80 is refused.
- `waypoints` (+ `gripper_opening` per waypoint), `at_seconds` (a minimum duration, not a speed-up).
- `JobGripper.max_joint_speed`: has no visible effect. The jaw is force-limited (inference: 10 % torque, about 0.4 rad/s observed).
- Interactive job (`start_interactive_job`): pose targets only, speed fixed per job.

**Profile-side** (served by the server to the controller, `docs/controller.md:114-123`; the operator changes it, not the Pi host):
force_fraction 0.1, settle dwell 0.15 / tolerance 0.05, accel 5 / jerk 80, 50 Hz. What raising each would give:
- force_fraction 0.1 → 0.3: jaw strokes take about 1.5 s instead of about 4–5 s. Saves about 6 s per pick_and_place (estimate).
- accel 5 → 10: about 0.1–0.2 s off each short move.
- dwell 0.15 → 0.08: about 70 ms per step.
- 100 Hz: about 10 ms.

## 3. Per-step settle and blending

Yes, every `JobStep` settles fully (0.15 s dwell inside 0.05 rad) before the server dispatches the next one, so each step
pays about 0.3 s (dwell + servo lag + about 55 ms dispatch) plus its own start and stop ramps.

`JobMove.waypoints` already gives a **single Ruckig multi-waypoint trajectory** that does not stop at waypoints
(`controller/src/corner_path/continuous.rs`). It has two constraints:
- It plans at **half** the accel and jerk limits (`continuous.rs:66-67`).
- It rejects a waypoint only when **every** joint's velocity is zero there (`continuous.rs:113-120`), and reports the
  rejection at preparation time as `stop_required_waypoint_indices` (`docs/control-model.md:180-190`).

Our `build_job` splits every `via` into its own settling step (`robot/service.py:83-101`). That is more conservative than
RUA requires. Only pure reversals, where all moving joints turn at the same point (wave, nod, shake), must split.

## 4. Bypass options, ranked

| Option | Speed-up | Risk / rules | Needs |
| --- | --- | --- | --- |
| (c) Profile change by the operator (force_fraction, accel, dwell) | **Biggest:** pick_and_place about 18 s → about 7 s with the client fixes | Low. Same SDK. It changes the other team's arm too if they share the profile | Hebbian or the organiser editing the cloud controller config. No SSH to the Pi |
| (b) Our own `hebbian-rua-server` with the Pi controller re-paired to it | About −50 ms/step, about −40 ms accept, about −30 ms first motion. Job time ×1.03 | High. It takes the controller (and any sibling arm) off RUA Cloud and needs a pairing code (`docs/controller.md:134-160`). Arguably still "RUA SDK" | Shell on the shared Pi, plus the other team's consent |
| (a) Connect to the Pi on LAN directly | Not possible | The controller has no inbound API. It only dials a server | Reduces to (b) |
| (d) Servo registers / baud | About 0 | Already 1 Mbps (`driver/serial.rs:11`), return delay 0, servo accel 254 (`runtime/src/servo_registers.rs:29-37`), P 16/32 | USB access. Not worth it |

**Best bypass: none for the hackathon. Ask the operator for (c)**, mainly force_fraction. That is the only lever larger than 1.3×.

## 5. Top 5 client-side changes today

| # | Change | Where | Estimated gain |
| --- | --- | --- | --- |
| 1 | **Get the jaw off the critical path.** Remove `grip` from gestures (celebrate, wave, point). In pick_and_place, open partially (for example 0.5 instead of 1.0, sized to the object). Fold the first "open" into the hover move's `gripper_opening` so it overlaps the move. Skip it when the jaw is already open | `robot/gestures.py`, `robot/task_agent.py:273-283` | Gestures with grip: about 12.6 → about 6.5 s (**about 2×**). pick_and_place jaw: 10 s → about 5 s |
| 2 | **Raise speeds to about 2.0 rad/s:** `TASK_MAX_JOINT_SPEED` 0.8→2.0, `GESTURE_SPEED_SCALE` 0.6→1.0 (gestures at FAST=2.5), `NUDGE_MAX_JOINT_SPEED` 0.8→1.5. The tracking trip allows 0.1 + 0.11·v rad | env on `robot/service.py` | Long moves 1.8→1.25 s and 2.6→1.6 s. pick_and_place −1.5 s. Short moves unchanged |
| 3 | **Use waypoints, split only where RUA says.** Send `via` as `JobWaypoint`s. On `stop_required_waypoint_indices`, split only those. For the carry, make lift-hover → place-hover one continuous move | `robot/service.py:83-101`, `task_agent.py` | About 0.3 s per removed step. pick_and_place −0.4 s. Gestures: test in sim, because continuous moves use half accel |
| 4 | **Keep reversal gestures continuous with a drift.** Add a small monotonic drift on another joint (for example pan +2° per via) so the arm never fully stops at a reversal, which the waypoint solver accepts | `robot/gestures.py` | wave/shake/nod: about −0.3 s per via (5 vias in wave ≈ −1.5 s). Inferred; check in sim |
| 5 | **Measure first motion honestly.** Use `sampled_unix_nano` and a 0.2° threshold instead of 0.5° on the 10 Hz cache, then judge the anticipation pose from LATENCY.md against that | `robot/service.py:350-368` | Shows about 50–100 ms of the "425 ms" is our sampling, not the arm |

All five together (inference from the measured step times): pick_and_place about 18 s → about 9–10 s (**about 1.9×**),
and gestures with grip about 2×. First-motion latency stays close to its floor (about 0.25 s after accept) without bypass (b).

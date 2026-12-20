# robot/ — Desk Buddy gesture service

Contract section 1 (`docs/CONTRACT.md`): `127.0.0.1:8799`, HTTP/1.1 keep-alive, JSON.

## Operator sign-in

On the computer running the robot service, use a dedicated, trusted OS account for
the service, app and optional panel. Before the first start, run these commands
from the repository root in a private terminal.

```sh
python3 robot/controller_auth.py init
python3 robot/controller_auth.py operator
```

The first command creates ~/.clamp-control/credentials.json once (directory 0700,
file 0600). The second displays only the operator password. Sign in as
`operator` at the exact loopback addresses for the console and panel, using a
private browser window. Close all private windows when finished. Never paste
the password or the file into chat or a URL. Keep the services on loopback.
Anyone with access to this OS account can read the file. Use a dedicated laptop
with no other untrusted users or processes. Do not put these ports behind a tunnel.

Start the controller before any clients. Use `python3 robot/controller_auth.py health`
to check it. Existing processes require a supervised restart before the changes
take effect. Keep the independent physical stop accessible. All HTTP calls,
including software stop, require authorization. To rotate, park and secure the arm,
stop all services, move the old file into protected storage, initialize again,
restart all clients and sign in again. Never rotate during an active run.

Run `python robot/check_auth.py` with the RUA Python environment and installed app
dependencies for isolated loopback tests. These use synthetic credentials and a
stub motion handler. They do not enable hardware.

## Run

```sh
uv run --project ~/Projects/rua --locked python robot/service.py      # sim (default)
```

Ready when the log prints `warm:` (~0.1 s after start). `RUA_TARGET=cloud` exists but refuses to
start unless `RUA_CLOUD_MOTION_SUPERVISED=yes` (real arm, person next to it). Never set it from an agent.

Endpoints: `GET /health`, `POST /gesture {"name","t0"}`, `POST /look {"x","y"}`, `POST /stop`,
plus `GET /metrics` (hop timestamps of the last 20 gestures, epoch ms).

Gestures: `idle_breathe look_around point_at_user menacing_lean table_slap celebrate sigh_droop shake_no nod_yes`
(joint space, `robot/gestures.py`; all end at HOME `[0,-64,20,85,-92]`).

## Fast path (and why)

- One `RuaClient` for the life of the process (native Rust client: one keep-alive HTTP conn + one SSE state stream).
  Session (`record=False`) and enable happen once at startup.
- Every gesture plus a 5x5 `/look` grid is compiled at startup (`compile_job`, 34 artifacts in ~23 ms).
  `POST /gesture` = one `start_compiled_job_execution` round trip, returns at admission.
- Latest wins: a new gesture cancels the running run, then submits (retries while the arm is still busy).
- Interactive job tested (`interactive_probe.py`) and rejected: open 53-57 ms, each `update` 18-26 ms
  (compiled submit is 3-7 ms), same motion ramp (commanded 0.17° at +83 ms, measured >0.5° at ~200-280 ms)
  because the same jerk/accel ceilings apply. It takes Cartesian targets only (IK); an oriented
  sideways pose was refused with 409 "Not reachable exactly" (5-DOF arm), and the job dies with the connection.
- Every 20 s a keepalive call keeps the connection warm, re-joins the session if it ended (RUA ends idle
  sessions after 30 min) and, on sim only, re-enables a disabled/faulted arm. Evicted artifacts are recompiled on 404.
- RUA refuses pass-through waypoints that reverse direction, so every shake/nod swing is its own settling step.

## Measured (sim, 2026-12-20, `robot/bench.py`, `robot/trace_start.py`)

| Hop | Number |
| --- | --- |
| `/health` keep-alive RTT | 0.14 ms p50 |
| `POST /gesture` accept (client RTT) | p50 4.2, p90 5.5, max 75.4 ms (n=18) |
| `POST /gesture` accept when preempting a running gesture | ~42 ms p50, 59 ms max |
| Controller command accepted after request | +4 to +13 ms |
| Commanded reference starts moving | before the +48 ms state sample |
| Measured joint > 0.5° | ~200-250 ms (fast gestures), state stream is 10 Hz so ±100 ms |
| `POST /stop` | 43-115 ms |

Bottleneck is physics, not software: the SO-101 profile caps acceleration at 5 rad/s² and jerk at 80 rad/s³
(the compiler rejects higher: "exceeds the arm profile ceiling of 5"). A jerk-limited start moves only
~0.8° in the first 100 ms, and the MuJoCo plant trails the reference by ~100 ms (profile `following_lag_seconds` 0.11).

Cloud, read only (`python3 robot/bench.py --cloud-read`): `api.hebbianrobotics.com` is behind Cloudflare,
served from the Singapore edge (`CF-Ray ...-SIN`, ping 7-21 ms). Warm keep-alive `GET /state` p50 38 ms,
min 32 ms. A cold TCP+TLS connect costs 63-125 ms, so keep the connection warm. Not a US relay.
Raw HTTP clients must send `X-Rua-Client-Version: 0.3.0`.

## Files

- `service.py` service · `gestures.py` gesture table · `bench.py` latency bench
- `trace_start.py` commanded-vs-measured trace for one gesture · `interactive_probe.py` interactive-job latency (sim only) · `probe.py` move to poses, print tool xyz (sim only)

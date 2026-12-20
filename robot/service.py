"""Desk Buddy robot service: 127.0.0.1:8799, contract section 1.

Fast path: one warm RuaClient (native Rust client, one keep-alive HTTP connection +
one SSE state stream), session + enable once at startup, every gesture compiled at
startup, POST /gesture = one start_compiled_job_execution round trip.
Preempt = cancel running run, then submit (retried while the arm is still busy).

Run: uv run --project ~/Projects/rua --locked python robot/service.py
"""

import asyncio
import json
import logging
import math
import os
import socket
import time

TARGET = os.environ.get("RUA_TARGET", "sim")
SIM_URL = "http://127.0.0.1:8792"
CLOUD_URL = "https://api.hebbianrobotics.com"
CLOUD_ROBOT = "945a9ed8-bf27-4790-9c84-63fead891cc2"
PORT = int(os.environ.get("ROBOT_PORT", "8799"))
MOVE_THRESHOLD_RAD = math.radians(0.5)  # "visibly moving"

if TARGET == "cloud":
    # Real arm with a person next to it. Refuse unless a human explicitly arms it.
    if os.environ.get("RUA_CLOUD_MOTION_SUPERVISED") != "yes":
        raise SystemExit("RUA_TARGET=cloud needs RUA_CLOUD_MOTION_SUPERVISED=yes (human at the arm)")
    os.environ["RUA_API_URL"] = CLOUD_URL
else:
    TARGET = "sim"
    os.environ["RUA_API_URL"] = SIM_URL

from hebbian_rua import RuaClient  # noqa: E402
from hebbian_rua.client.contract.server_api import (  # noqa: E402
    Job,
    JobCompiled,
    JobJointsGoal,
    JobGripper,
    JobMove,
    JobPoseGoal,
    JobStep,
    JobWaypoint,
)
from hebbian_rua.client.contract.server_api import ApproachDirection, GraspOrientation  # noqa: E402

import keepout  # noqa: E402
from gestures import GESTURES, HOME, look_pose  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("robot")
ARM = os.environ.get("RUA_ARM", "arm")
# Real-arm adaptation (all default to sim behaviour):
PAN_OFFSET = float(os.environ.get("GESTURE_PAN_OFFSET_DEG", "0"))  # rotate every pose so "forward" faces the user
SPEED_SCALE = float(os.environ.get("GESTURE_SPEED_SCALE", "1"))  # e.g. 0.35 for first supervised real runs
# Cloud only: re-enable the arm after a controller drop brings it back disabled. Off by default;
# only honoured together with RUA_CLOUD_MOTION_SUPERVISED=yes (enforced at startup above).
AUTO_REENABLE = TARGET == "cloud" and os.environ.get("RUA_CLOUD_AUTO_REENABLE") == "yes"
# LIVE DRIVE (/nudge): small relative Cartesian moves driven by the live voice model.
NUDGE_MAX_MM = 50.0  # per call, per axis
NUDGE_R_MM = tuple(float(v) for v in os.environ.get("NUDGE_R_MM", "90,260").split(","))  # radius about the PAN axis
NUDGE_SETTLE_RAD_S = float(os.environ.get("NUDGE_SETTLE_RAD_S", "0.5"))  # start the next nudge below this joint speed
NUDGE_SWING_DEG = float(os.environ.get("NUDGE_SWING_DEG", "60"))  # max azimuth away from the user direction (keeps pan within ~±110 deg)
NUDGE_Z_MM = (15.0, 260.0)
NUDGE_SPEED = float(os.environ.get("NUDGE_MAX_JOINT_SPEED", "0.8"))  # rad/s
NUDGE_FRAME = os.environ.get("NUDGE_FRAME", "user")  # "user" (default) or "base"
PAN_AXIS_X_MM = float(os.environ.get("PAN_AXIS_X_MM", "38.8"))
NUDGE_LOOK_HOLD_S = 15.0
# "batch" (default) = one pose job per nudge; a new nudge cancels the running one and chains from its
# TARGET (receding horizon). Sim, 6 nudges at 3 Hz: batch 0/28 stalled samples, full 90 mm; "live" (one RUA
# interactive job, each nudge = target update) stalled 6-8/28 samples and once fell 15 mm short, so it is opt-in.
NUDGE_MODE = os.environ.get("NUDGE_MODE", "batch")
LIVE_IDLE_S = float(os.environ.get("NUDGE_LIVE_IDLE_S", "4"))  # release the arm after this long without nudges  # face-follow stays off this long after a nudge so it doesn't undo it
GESTURE_DENY = {g for g in os.environ.get("GESTURE_DENY", "").split(",") if g}  # e.g. table_slap until table height is checked


def now_ms() -> float:
    return time.time() * 1000.0


def rad(ds):
    return [math.radians(d) for d in ds]


def build_job(steps) -> Job:
    # RUA requires a step end (stop) at every reversal, so each `via` point becomes
    # its own settling step. Pass-through waypoints are only valid without reversal.
    out = []
    for s in steps:
        for i, j in enumerate([*s["via"], s["goal"]]):
            j = [j[0] + PAN_OFFSET, *j[1:]]
            out.append(
                JobStep(
                    arms={
                        ARM: JobMove(
                            goal=JobJointsGoal(joints=rad(j)),
                            max_joint_speed=float(s["speed"]) * SPEED_SCALE,
                            gripper_opening=s["grip"] if i == 0 else None,
                        )
                    }
                )
            )
    return Job(steps=out)


SPOTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "spots.json")


def load_spots(all_targets: bool = False) -> dict:
    """spots.json = {"cloud": {NAME: spot}, "sim": {...}}: sim and real-arm spots never mix."""
    try:
        with open(SPOTS_FILE) as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    return data if all_targets else data.get(TARGET, {})


def save_spot(name: str, spot: dict) -> None:
    data = load_spots(all_targets=True)
    data.setdefault(TARGET, {})[name] = spot
    tmp = SPOTS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, SPOTS_FILE)


async def prewarm_fiducials():
    """Resolve the OpenCV uv env robot/fiducials.py runs in, so the first pick_object locate isn't a cold resolve."""
    t = time.perf_counter()
    try:
        proc = await asyncio.create_subprocess_exec(
            "uv", "run", "--no-project", "--with", "opencv-contrib-python-headless", "--with", "numpy", "python", "-c",
            "import cv2, numpy; print(cv2.__version__)", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), 300)
        log.info("fiducials env warm (opencv %s) in %.1f s", out.decode().strip() or "?", time.perf_counter() - t)
    except Exception as e:
        log.warning("fiducials env pre-warm failed: %s", str(e)[:160])


def cloud_token() -> str:
    """A fresh RUA Cloud access token. `rua auth token` refreshes it from the CLI's saved sign-in (the 14:55
    incident was the saved access token expiring under a long-running service); fall back to the file."""
    import subprocess

    try:
        out = subprocess.run(["rua", "auth", "token", "--api-url", CLOUD_URL], capture_output=True, text=True, timeout=15)
        if out.returncode == 0:
            tok = json.loads(out.stdout).get("access_token")
            if tok:
                return tok
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    path = os.path.expanduser("~/.config/rua/cloud-session.json")
    with open(path) as f:
        return json.load(f)["access_token"]


def is_auth_error(e: BaseException) -> bool:
    msg = str(e)
    return getattr(e, "status", None) in (401, 403) or "HTTP 401" in msg or "Sign in to access" in msg


class Superseded(Exception):
    """A newer command (or /stop) arrived while this one waited for the arm."""


class Robot:
    def __init__(self):
        self.client: RuaClient | None = None
        self.compiled: dict[str, str] = {}
        self.look_compiled: dict[tuple[int, int], str] = {}
        self.warm = False
        self.lock = asyncio.Lock()  # serialises submissions (latest-wins via generation)
        self.gen = 0
        self.run_id: str | None = None
        self.run_kind: str | None = None  # "gesture" | "look"
        self.look_cell: tuple[int, int] | None = None
        self.look_pending: tuple[int, int] | None = None
        self.look_event = asyncio.Event()
        self.last: dict = {}
        self.history: list[dict] = []
        self.sources: dict[str, Job] = {}  # compilation id -> source, to recompile if evicted
        self.task: asyncio.Task | None = None  # HELP mode agent task (one at a time)
        self.arm_health: dict = {"mode": None, "fault": None, "online": False}
        self.controller_dropped = False
        self.task_status: dict = {"state": "idle"}
        self.task_starting = False
        self._reauth_lock = asyncio.Lock()
        self._reauth_task: asyncio.Task | None = None
        self._reauth_at = 0.0
        self.home_cid: str | None = None
        self.look_hold_until = 0.0
        self.last_nudge: dict = {}
        self.live = None  # native interactive job while live-driving
        self.live_last = 0.0  # time.time() of the last live update
        self.nudge_target: tuple[float, list[float], list[float], float] | None = None  # (t, xyz_mm, approach, yaw)
        self.nudge_z: tuple[float, float] | None = None  # (t, last commanded height mm)
        self.preview_tools = None

    async def start(self):
        if TARGET == "cloud":
            self.client = RuaClient(CLOUD_URL, robot=CLOUD_ROBOT, bearer_token=cloud_token())
        else:
            self.client = RuaClient(SIM_URL)
        c = self.client
        await c.connect_to_robot("desk-buddy-robot-service", record=(TARGET == "cloud"))  # RUA Cloud requires recording
        arm = c.arm(ARM)
        try:
            st = await arm.state()
            if str(st.mode) not in ("holding", "moving", "ArmMode.holding", "ArmMode.moving"):
                r = await arm.enable()
                log.info("enable -> completed=%s", getattr(r, "completed", r))
        except Exception as e:  # controller offline at boot: start anyway, _arm_watch recovers
            self.controller_dropped = True
            log.warning("!!! arm not ready at startup (%s); continuing, arm watch will re-enable when it returns !!!", e)
        t = time.perf_counter()
        for name, steps in GESTURES.items():
            if name in GESTURE_DENY:
                log.info("gesture %s disabled by GESTURE_DENY", name)
                continue
            job = build_job(steps)
            out = await c.compile_job(job)
            if not isinstance(out, JobCompiled):
                raise SystemExit(f"gesture {name} rejected: {out}")
            self.compiled[name] = out.artifact.compilation_id
            self.sources[out.artifact.compilation_id] = job
        for ix in range(-2, 3):
            for iy in range(-2, 3):
                job = build_job([{"goal": look_pose(ix, iy), "via": [], "speed": 1.5, "grip": None}])
                out = await c.compile_job(job)
                if isinstance(out, JobCompiled):
                    self.look_compiled[(ix, iy)] = out.artifact.compilation_id
                    self.sources[out.artifact.compilation_id] = job
        job = build_job([{"goal": HOME, "via": [], "speed": 1.0, "grip": None}])
        out = await c.compile_job(job)
        if isinstance(out, JobCompiled):
            self.home_cid = out.artifact.compilation_id
            self.sources[self.home_cid] = job
        try:  # warm the pose-compile path nudges use (first cloud nudge measured 639 ms cold)
            st0 = await c.arm(ARM).state()
            o = st0.tool.orientation
            await c.compile_job(Job(steps=[JobStep(arms={ARM: JobMove(goal=JobPoseGoal(
                position=list(st0.tool.position),
                orientation=GraspOrientation(approach=ApproachDirection(list(o.approach)), jaw_yaw_radians=o.jaw_yaw_radians)),
                max_joint_speed=NUDGE_SPEED)})]))
        except Exception as e:
            log.info("nudge warm-up compile skipped: %s", str(e)[:120])
        log.info("compiled %d gestures + %d look cells in %.0f ms", len(self.compiled), len(self.look_compiled), (time.perf_counter() - t) * 1000)
        # Warm the submit path (TLS/conn/stream already up): one state read.
        await c.state()
        self.warm = True
        asyncio.create_task(self._look_loop())
        asyncio.create_task(self._keepalive())
        asyncio.create_task(self._arm_watch())
        asyncio.create_task(prewarm_fiducials())

    def request_reauth(self, why: str) -> None:
        if TARGET == "cloud" and (self._reauth_task is None or self._reauth_task.done()):
            self._reauth_task = asyncio.create_task(self.reauth(why))

    async def reauth(self, why: str) -> bool:
        """Rebuild the RUA Cloud client from the CLI's saved sign-in after a 401, with backoff; re-join the session
        and re-warm. Compiled gestures live on the server, so they stay valid."""
        if TARGET != "cloud":
            return False
        async with self._reauth_lock:
            if time.time() - self._reauth_at < 5:  # someone else just did it
                return True
            delay = 1.0
            for attempt in range(1, 8):
                try:
                    token = await asyncio.to_thread(cloud_token)
                    new = RuaClient(CLOUD_URL, robot=CLOUD_ROBOT, bearer_token=token)
                    await new.connect_to_robot("desk-buddy-robot-service", record=True)
                    await new.state()  # re-warm: event stream + first state frame
                    old, self.client = self.client, new
                    self.preview_tools = None  # bound to the old client
                    self._reauth_at = time.time()
                    try:
                        await old.close()
                    except Exception:
                        pass
                    log.warning("re-authenticated with RUA Cloud after %s (attempt %d)", why, attempt)
                    return True
                except Exception as e:
                    log.warning("re-auth attempt %d failed (%s); retry in %.0fs", attempt, str(e)[:120], delay)
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 30.0)
            log.error("!!! RUA Cloud re-authentication failed: run `rua auth login`")
            return False

    async def _keepalive(self):
        """Every 20 s: one HTTP call keeps the pooled connection (TLS on cloud) warm, and the
        session alive (RUA ends a session after 30 min without use). Re-joins if it ended."""
        while True:
            await asyncio.sleep(20)
            c = self.client  # may have been rebuilt by reauth()
            try:
                sess = await c.get_session()
                state = getattr(getattr(sess, "phase", None), "state", None)
                if sess is None or str(state).endswith("ended"):
                    await c.connect_to_robot("desk-buddy-robot-service", record=(TARGET == "cloud"))  # RUA Cloud requires recording
                    log.info("session re-joined")
            except Exception as e:
                log.warning("keepalive: %s", e)
                if is_auth_error(e):
                    await self.reauth("keepalive")

    async def _arm_watch(self):
        """Every 2 s: publish arm health for /health, and recover after a controller drop.

        sim: re-enable a disabled/faulted arm. cloud: only with RUA_CLOUD_AUTO_REENABLE=yes
        (+ RUA_CLOUD_MOTION_SUPERVISED=yes, checked at startup), and only when the arm is
        `disabled` AFTER we saw the controller drop (error / disconnected / reconnected);
        a deliberate disable or a fault is never overridden.
        """
        while True:
            await asyncio.sleep(2)
            c = self.client  # may have been rebuilt by reauth()
            try:
                async with asyncio.timeout(3):
                    st = await c.arm(ARM).state()
                mode = str(getattr(st.mode, "value", st.mode))
                online = mode not in ("disconnected", "reconnected", "faulted")
                self.arm_health = {"mode": mode, "fault": st.fault, "online": online and mode != "disabled", "checked_ms": round(now_ms())}
                if mode in ("disconnected", "reconnected"):
                    if not self.controller_dropped:
                        log.warning("!!! ARM CONTROLLER DROPPED: mode=%s", mode)
                    self.controller_dropped = True
                if TARGET == "sim" and mode in ("disabled", "faulted"):
                    r = await c.arm(ARM).enable()
                    log.info("sim arm was %s, re-enabled: %s", mode, getattr(r, "completed", r))
                elif TARGET == "cloud" and mode == "disabled" and self.controller_dropped and AUTO_REENABLE:
                    log.warning("!!! CLOUD ARM came back DISABLED after a controller drop: AUTO RE-ENABLE (revision %s) !!!", st.revision)
                    r = await c.arm(ARM).enable(expected_revision=st.revision)
                    ok = bool(getattr(r, "completed", False))
                    log.warning("!!! CLOUD ARM re-enable %s: %s", "OK" if ok else "FAILED", str(r)[:200])
                    if ok:
                        self.controller_dropped = False
                elif mode in ("holding", "moving"):
                    self.controller_dropped = False
            except Exception as e:  # e.g. 409 "Waiting for the assigned controller to connect"
                if is_auth_error(e):  # our token expired, not the arm: rebuild the client in the background
                    self.request_reauth("arm watch")
                    self.arm_health = {"mode": "reauthenticating", "fault": str(e)[:200], "online": False, "checked_ms": round(now_ms())}
                    continue
                if not self.controller_dropped:
                    log.warning("!!! ARM CONTROLLER UNREACHABLE: %s", str(e)[:200])
                self.controller_dropped = True
                self.arm_health = {"mode": "offline", "fault": str(e)[:200], "online": False, "checked_ms": round(now_ms())}

    async def _live_close(self):
        m, self.live = self.live, None
        if m is not None:
            try:
                await m.finish()  # brake + hold, release the arm
            except Exception as e:
                log.debug("live finish: %s", e)
            if self.run_kind == "nudge":
                self.run_id, self.run_kind = None, None

    async def _preempt(self):
        """Free the arm for a new job: end a live job, cancel the running run and wait for its terminal
        outcome on the stream. One cancel request (not awaited) + one start, instead of the old
        cancel -> start -> busy -> retry loop (5-7 start round trips on sim, each ~40 ms on RUA Cloud)."""
        await self._live_close()
        prev = self.run_id
        if prev is None:
            return
        c = self.client
        cancel = asyncio.create_task(c.cancel_job_run(prev))
        cancel.add_done_callback(lambda t: None if t.cancelled() else t.exception())
        try:
            await asyncio.wait_for(c.wait_for_job_run(prev), 1.5)
        except Exception as e:
            log.debug("preempt wait %s: %s", prev, e)

    async def _submit(self, cid: str, purpose: str) -> str:
        """Cancel current run (if any) and submit compiled job. Returns run id."""
        c = self.client
        g = self.gen
        self.nudge_z = self.nudge_target = None  # gestures/home/look move the arm: nudges re-anchor on the measured pose
        await self._preempt()
        deadline = time.perf_counter() + 3.0
        while True:
            if g != self.gen:  # a /stop or newer command arrived while we waited: never start stale motion
                raise Superseded()
            try:
                h = await c.start_compiled_job_execution(cid, purpose=purpose)
                return h.id
            except Exception as e:
                msg = str(e).lower()
                if getattr(e, "status", None) == 404 and cid in self.sources and time.perf_counter() < deadline:
                    out = await c.compile_job(self.sources[cid])  # artifact evicted: recompile once
                    if isinstance(out, JobCompiled):
                        self.sources[out.artifact.compilation_id] = self.sources[cid]
                        cid = out.artifact.compilation_id
                        continue
                if ("busy" in msg or "reserved" in msg or "conflict" in msg or "409" in msg) and time.perf_counter() < deadline:
                    await asyncio.sleep(0.02)
                    continue
                raise

    def offline(self) -> str | None:
        """Reason the arm can't move right now (controller drop, fault, disabled), else None."""
        if self.arm_health.get("mode") is not None and not self.arm_health.get("online", True):
            return f"arm offline ({self.arm_health.get('mode')}), say it is resting"
        return None

    async def gesture(self, name: str, t0: float | None) -> dict:
        t_recv = now_ms()
        if (why := self.offline()) is not None:
            return {"ok": False, "name": name, "offline": True, "error": why}
        self.gen += 1
        my_gen = self.gen
        async with self.lock:
            if my_gen != self.gen:  # a newer gesture arrived while we waited: latest wins
                return {"ok": True, "name": name, "superseded": True, "note": "replaced by newer gesture"}
            baseline = await self._joints()
            t_submit = now_ms()
            try:
                run_id = await self._submit(self.compiled[name], name)
            except Superseded:
                return {"ok": True, "name": name, "superseded": True, "note": "replaced by newer command"}
            t_acc = now_ms()
            self.run_id, self.run_kind = run_id, "gesture"
        rec = {
            "name": name,
            "run_id": run_id,
            "t0": t0,
            "t_recv": t_recv,
            "t_submit": t_submit,
            "t_accepted": t_acc,
            "accepted_ms": t_acc - t_recv,
            "t0_to_accepted_ms": (t_acc - t0) if t0 else None,
        }
        self.last = rec
        self.history.append(rec)
        del self.history[:-50]
        asyncio.create_task(self._watch(run_id, baseline, rec))
        log.info("gesture %s accepted %.1f ms run=%s", name, rec["accepted_ms"], run_id)
        return {"ok": True, "name": name, "accepted_ms": round(rec["accepted_ms"], 2), "run_id": run_id}

    async def _joints(self):
        s = await self.client.state()
        return list(s.arms[0].measured_joints)

    async def _watch(self, run_id: str, baseline, rec: dict):
        """Record first measurable joint change (warm SSE state stream) and completion."""
        c = self.client
        try:
            async with asyncio.timeout(3.0):
                while True:
                    cursor = c.change_stamp()
                    s = await c.state()
                    a = s.arms[0]
                    if max(abs(m - b) for m, b in zip(a.measured_joints, baseline)) > MOVE_THRESHOLD_RAD:
                        t_move = now_ms()
                        rec["t_first_motion"] = t_move
                        rec["first_motion_ms"] = t_move - rec["t_recv"]
                        sampled = getattr(a, "sampled_unix_nano", None)
                        if sampled:
                            rec["sample_first_motion_ms"] = int(getattr(sampled, "root", sampled)) / 1e6 - rec["t_recv"]
                        log.info("gesture %s first motion %.1f ms after recv", rec["name"], rec["first_motion_ms"])
                        break
                    await c.wait_for_change(cursor)
        except TimeoutError:
            rec["first_motion_ms"] = None
        try:
            r = await c.wait_for_job_run(run_id)
            rec["outcome"] = str(r.phase.state) if hasattr(r.phase, "state") else str(r.phase)
            rec["done_ms"] = now_ms() - rec["t_recv"]
        except Exception as e:
            rec["outcome"] = f"error {e}"
        if self.run_id == run_id:
            self.run_id, self.run_kind = None, None

    async def look(self, x: float, y: float):
        ix = max(-2, min(2, round(x * 2)))
        iy = max(-2, min(2, round(y * 2)))
        self.look_pending = (ix, iy)
        self.look_event.set()

    async def _look_loop(self):
        while True:
            await self.look_event.wait()
            self.look_event.clear()
            cell, self.look_pending = self.look_pending, None
            if cell is None or cell == self.look_cell or cell not in self.look_compiled:
                continue
            if self.run_kind in ("gesture", "task", "nudge") or time.time() < self.look_hold_until:
                continue  # ignored while a gesture/task/nudge runs, and shortly after a nudge
            async with self.lock:
                if self.run_kind in ("gesture", "task", "nudge"):
                    continue
                try:
                    rid = await self._submit(self.look_compiled[cell], "look")
                    self.run_id, self.run_kind, self.look_cell = rid, "look", cell
                    asyncio.create_task(self._clear_when_done(rid))
                except Exception as e:
                    log.warning("look failed: %s", e)
            await asyncio.sleep(0.15)  # coalesce: at most ~6 look moves/s

    async def _clear_when_done(self, rid):
        try:
            await self.client.wait_for_job_run(rid)
        finally:
            if self.run_id == rid:
                self.run_id, self.run_kind = None, None

    async def _submit_source(self, job: Job, purpose: str) -> str:
        """Like _submit, for a one-off job compiled on submission (nudges)."""
        c = self.client
        g = self.gen
        preempted = self.run_id is not None
        await self._preempt()
        if preempted:
            # A cancelled move reports its outcome while the joints still coast; starting the next move then trips
            # "Feedback tracking error" (sim: every other nudge at 0.3 s spacing). Wait until it has slowed down.
            end = time.perf_counter() + 0.4
            while time.perf_counter() < end:
                cur = c.change_stamp()
                vel = (await c.arm(ARM).state()).measured_joint_velocities or []
                if max((abs(v) for v in vel), default=0.0) < NUDGE_SETTLE_RAD_S:
                    break
                try:
                    await asyncio.wait_for(c.wait_for_change(cur), 0.15)
                except TimeoutError:
                    pass
        deadline = time.perf_counter() + 3.0
        while True:
            if g != self.gen:
                raise Superseded()
            try:
                return (await c.start_job_execution(job, purpose=purpose)).id
            except Exception as e:
                msg = str(e).lower()
                if ("busy" in msg or "reserved" in msg or "conflict" in msg or "409" in msg) and time.perf_counter() < deadline:
                    await asyncio.sleep(0.005)
                    continue
                raise

    async def nudge(self, a: dict) -> tuple[int, dict]:
        """LIVE DRIVE: one small move relative to the current tool pose. Returns at RUA acceptance."""
        t_recv = now_ms()
        if self.run_kind == "task":
            return 409, {"ok": False, "error": "a task is running; POST /stop first"}
        if not self.arm_health.get("online", True) and self.arm_health.get("mode") is not None:
            return 503, {"ok": False, "offline": True, "error": self.offline() or "arm offline"}

        def num(k, lim):
            v = float(a.get(k) or 0.0)
            return max(-lim, min(lim, v))

        u = [num("dx_mm", NUDGE_MAX_MM), num("dy_mm", NUDGE_MAX_MM), num("dz_mm", NUDGE_MAX_MM)]
        if NUDGE_FRAME == "user":
            # User frame: +dx toward the user, +dy the user's left, +dz up. The arm's "forward" faces the
            # user after GESTURE_PAN_OFFSET_DEG, and the user's left is the arm's right.
            # Measured on sim AND the real arm: Cartesian azimuth about the pan axis = -(pan joint), so the
            # gesture "forward" (pan joint = PAN_OFFSET) points at azimuth -PAN_OFFSET (+48 deg on the real arm).
            fx, fy = u[0], -u[1]
            a_ = math.radians(-PAN_OFFSET)
            d = [fx * math.cos(a_) - fy * math.sin(a_), fx * math.sin(a_) + fy * math.cos(a_), u[2]]
        else:  # base frame: +x forward from the base, +y the arm's left
            d = u
        dyaw = math.radians(num("yaw_deg", 45.0))
        grip = {"open": 1.0, "close": 0.0}.get(str(a.get("grip") or "").lower())
        st = await self.client.arm(ARM).state()  # cached: the SDK keeps the 10 Hz pushed state (0.1 ms)
        tool = st.tool
        p0 = [v * 1000.0 for v in tool.position]
        ap0, yaw0 = list(tool.orientation.approach), tool.orientation.jaw_yaw_radians
        nt = self.nudge_target
        if nt is not None and self.run_kind == "nudge" and time.time() - nt[0] < 3.0:
            # Receding horizon: chain from the last commanded target, not the lagging measured pose.
            p0, ap0, yaw0 = list(nt[1]), list(nt[2]), nt[3]
        ax = PAN_AXIS_X_MM  # pan axis sits 38.8 mm in front of the base origin (robot description)
        az_user = math.radians(-PAN_OFFSET)  # Cartesian azimuth = -(pan joint)
        swing = math.radians(NUDGE_SWING_DEG)
        # Height: a move without dz keeps the last COMMANDED height, never a height read back after a limited move
        # (14:15 real-arm bug: sideways nudges took z 79 -> 260 mm when a limited move left the arm high).
        za = self.nudge_z
        z_base = za[1] if (abs(d[2]) < 0.5 and za is not None and time.time() - za[0] < 120) else p0[2]
        z = min(max(z_base + d[2], NUDGE_Z_MM[0]), NUDGE_Z_MM[1])
        az0 = math.atan2(p0[1], p0[0] - ax)

        def lateral(scale):
            x_, y_ = p0[0] + d[0] * scale, p0[1] + d[1] * scale
            r_, a_ = math.hypot(x_ - ax, y_), math.atan2(y_, x_ - ax)
            r_ = min(max(r_, NUDGE_R_MM[0]), NUDGE_R_MM[1])
            da = math.atan2(math.sin(a_ - az_user), math.cos(a_ - az_user))
            a_ = az_user + max(-swing, min(swing, da))
            return ax + r_ * math.cos(a_), r_ * math.sin(a_), a_

        x, y, a1 = lateral(1.0)
        clamped = math.hypot(x - (p0[0] + d[0]), y - (p0[1] + d[1])) > 0.5 or abs(z - (z_base + d[2])) > 0.5
        moving = any(abs(v) > 0.5 for v in d) or abs(dyaw) > 1e-3
        if moving:
            # Keep the tool's orientation relative to the arm: rotate approach + jaw yaw with the pan change.
            def orient(a_):
                dth = a_ - az0
                ap_ = [ap0[0] * math.cos(dth) - ap0[1] * math.sin(dth), ap0[0] * math.sin(dth) + ap0[1] * math.cos(dth), ap0[2]]
                return ap_, yaw0 + dth + dyaw

            # Only submit a pose RUA can reach EXACTLY (a "limited" pose move runs to whatever the solver found,
            # which on the real arm was 180 mm higher). Shorten the lateral part instead of changing height.
            scales = [1.0, 0.75, 0.5, 0.25] + ([0.0] if abs(d[2]) > 0.5 or abs(dyaw) > 1e-3 else [])
            cands = []
            spots = load_spots()
            blocked = None
            for sc in scales:
                cx, cy, ca = lateral(sc)
                why = keepout.violation(cx, cy, spots, PAN_OFFSET, from_xy=(p0[0], p0[1]))
                if why:  # keep-out: shrink the step like the reach shrink, refuse only if nothing is left
                    blocked = blocked or why
                    continue
                cap, cyaw = orient(ca)
                cands.append((sc, cx, cy, cap, cyaw))
            if not cands:
                return 200, {"ok": False, "keep_out": True, "error": blocked, "from_mm": [round(v) for v in p0]}
            reach = await self._reachable([((cx, cy, z), cap, cyaw) for _, cx, cy, cap, cyaw in cands])
            pick = next((c for c, ok in zip(cands, reach) if ok), None)
            if pick is None:
                return 200, {"ok": False, "limit": True, "error": "can't reach further that way at this height; try up/down or the other way",
                             "from_mm": [round(v) for v in p0]}
            sc, x, y, ap, yaw = pick
            if sc < 1.0:
                clamped = True
            goal = JobPoseGoal(
                position=[x / 1000.0, y / 1000.0, z / 1000.0],
                orientation=GraspOrientation(approach=ApproachDirection(ap), jaw_yaw_radians=yaw),
            )
            action = JobMove(goal=goal, max_joint_speed=NUDGE_SPEED, gripper_opening=grip)
        elif grip is not None:
            action = JobGripper(gripper_opening=grip)
            self.nudge_target = None  # grip-only: the next move chains from the measured pose
        else:
            return 400, {"ok": False, "error": "nothing to do: give dx_mm/dy_mm/dz_mm/yaw_deg or grip"}
        if moving:
            self.nudge_target = (time.time(), [x, y, z], ap, yaw)
            self.nudge_z = (time.time(), z)
        if NUDGE_MODE == "live" and moving and grip is None:
            out = await self._live_nudge(goal, t_recv)
            if out is not None:
                self.look_hold_until = time.time() + NUDGE_LOOK_HOLD_S
                out.update({"from_mm": [round(v) for v in p0], "target_mm": [round(x), round(y), round(z)], "clamped": clamped})
                return 200, out
            # live update failed: fall through to a batch job
        job = Job(steps=[JobStep(arms={ARM: action})])
        self.gen += 1
        async with self.lock:
            try:
                run_id = await self._submit_source(job, "nudge")
            except Superseded:
                return 200, {"ok": True, "superseded": True, "note": "replaced by newer command"}
            self.run_id, self.run_kind = run_id, "nudge"
        self.look_hold_until = time.time() + NUDGE_LOOK_HOLD_S
        prev = self.last_nudge.get("outcome")
        rec = {"run_id": run_id, "t_recv": t_recv, "accepted_ms": round(now_ms() - t_recv, 1)}
        self.last_nudge = rec
        asyncio.create_task(self._nudge_done(run_id, rec))
        out = {
            "ok": True,
            "run_id": run_id,
            "accepted_ms": rec["accepted_ms"],
            "from_mm": [round(v) for v in p0],
            "target_mm": [round(x), round(y), round(z)],
            "clamped": clamped,
        }
        if prev:
            out["previous_nudge"] = prev
        return 200, out

    async def _live_nudge(self, goal: JobPoseGoal, t_recv: float) -> dict | None:
        """Send the target to the open interactive job (open it first if needed). None = use batch."""
        target = {"position": list(goal.position), "orientation": goal.orientation.model_dump(mode="json")}
        self.gen += 1
        async with self.lock:
            opened = False
            try:
                if self.live is None:
                    await self._preempt()
                    st = await self.client.arm(ARM).state()
                    self.live = await self.client._native.start_interactive_job(ARM, st.revision, NUDGE_SPEED, [])
                    self.run_id, self.run_kind = self.live.id, "nudge"
                    opened = True
                    asyncio.create_task(self._live_idle_watch(self.live))
                await self.live.update(target)
            except Exception as e:
                log.warning("live nudge failed (%s); falling back to a batch job", str(e)[:160])
                await self._live_close()
                return None
            self.live_last = time.time()
        acc = round(now_ms() - t_recv, 1)
        self.last_nudge = {"run_id": self.run_id, "t_recv": t_recv, "accepted_ms": acc, "outcome": "live target sent"}
        return {"ok": True, "run_id": self.run_id, "accepted_ms": acc, "mode": "live", "opened_job": opened}

    async def _live_idle_watch(self, motion):
        """Finish the live job after LIVE_IDLE_S without nudges so gestures/look get the arm back."""
        while self.live is motion:
            await asyncio.sleep(0.5)
            if self.live is motion and time.time() - self.live_last > LIVE_IDLE_S:
                async with self.lock:
                    if self.live is motion:
                        await self._live_close()
                        log.info("live drive idle %.0fs: released the arm", LIVE_IDLE_S)

    async def _reachable(self, cands: list) -> list[bool]:
        """RUA preview (no motion, one round trip): is each (xyz_mm, approach, jaw_yaw_rad) reachable exactly?"""
        from hebbian_rua import RobotToolCall, RobotTools

        if self.preview_tools is None:
            self.preview_tools = RobotTools(self.client, ARM)
        poses = [
            {"pose": {"position_mm": [round(v, 1) for v in p], "orientation": {"approach": [round(v, 4) for v in ap], "jaw_yaw_degrees": round(math.degrees(yw), 2)}}}
            for p, ap, yw in cands
        ]
        try:
            r = (await self.preview_tools.execute([RobotToolCall("nudge-preview", "preview_pose", {"poses": poses})]))[0]
            data = r.data if isinstance(r.data, dict) else json.loads(r.text)
            return [bool(x.get("answer", {}).get("projection", {}).get("outcome", {}).get("within_tolerance")) for x in data["results"]]
        except Exception as e:  # preview unavailable: allow only the shortest move rather than guessing
            log.warning("nudge preview failed: %s", str(e)[:160])
            return [False] * (len(cands) - 1) + [True]

    async def _nudge_done(self, run_id: str, rec: dict):
        try:
            r = await self.client.wait_for_job_run(run_id)
            phase = r.phase
            rec["outcome"] = str(getattr(phase, "state", phase))
            fail = getattr(phase, "failure", None)
            if fail is not None:
                rec["outcome"] += f": {str(getattr(fail, 'detail', fail))[:160]}"
        except Exception as e:
            rec["outcome"] = f"error {str(e)[:120]}"
        if self.run_id == run_id:
            self.run_id, self.run_kind = None, None

    async def teach(self, name: str) -> tuple[int, dict]:
        """Record the current MEASURED tool pose as a named spot (robot/spots.json)."""
        import re

        name = name.strip().upper()
        if not re.fullmatch(r"[A-Z0-9_-]{1,32}", name):
            return 400, {"ok": False, "error": "name must be 1-32 of A-Z 0-9 _ -"}
        st = await self.client.arm(ARM).state()
        tool = st.tool
        o = tool.orientation
        spot = {
            "xyz_mm": [round(v * 1000.0, 1) for v in tool.position],
            "approach": [round(v, 4) for v in o.approach],
            "jaw_yaw_radians": round(o.jaw_yaw_radians, 4),
            "joints_deg": [round(math.degrees(v), 1) for v in st.measured_joints],
            "target": TARGET,
            "arm": ARM,
            "taught_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        save_spot(name, spot)
        log.info("taught spot %s at %s mm (mode %s)", name, spot["xyz_mm"], st.mode)
        warn = {} if str(getattr(st.mode, "value", st.mode)) == "holding" else {"warning": f"arm was {st.mode} while teaching"}
        return 200, {"ok": True, "name": name, **spot, **warn}

    async def home(self) -> tuple[int, dict]:
        if self.run_kind == "task":
            return 409, {"ok": False, "error": "a task is running; POST /stop first"}
        if self.home_cid is None:
            return 503, {"ok": False, "error": "home pose not compiled"}
        if (why := self.offline()) is not None:
            return 503, {"ok": False, "offline": True, "error": why}
        t = now_ms()
        self.gen += 1
        async with self.lock:
            try:
                run_id = await self._submit(self.home_cid, "home")
            except Superseded:
                return 200, {"ok": True, "superseded": True, "note": "replaced by newer command"}
            self.run_id, self.run_kind = run_id, "gesture"
        asyncio.create_task(self._clear_when_done(run_id))
        self.look_hold_until = 0.0
        return 200, {"ok": True, "run_id": run_id, "accepted_ms": round(now_ms() - t, 1)}

    async def run_task(self, instruction: str, t0: float | None, item: str | None = None) -> tuple[int, dict]:
        """HELP mode: one RUA agent task at a time; returns when it ends (or /stop cancels it)."""
        if self.task_starting or (self.task is not None and not self.task.done()):
            return 409, {"ok": False, "error": "a task is already running", "task": self.task_status}
        if (why := self.offline()) is not None:
            return 503, {"ok": False, "offline": True, "summary": why, "steps": []}
        self.task_starting = True  # set before the first await: a second /task can't slip in
        try:
            return await self._run_task(instruction, t0, item)
        finally:
            self.task_starting = False

    async def _run_task(self, instruction: str, t0: float | None, item: str | None) -> tuple[int, dict]:
        import task_agent  # lazy: gestures never depend on the agent stack

        t_recv = now_ms()
        self.gen += 1
        async with self.lock:  # take the arm from any gesture/look/live drive
            await self._preempt()
            self.run_id, self.run_kind, self.look_cell = None, "task", None
            self.nudge_z = self.nudge_target = None
        cameras = [c for c in os.environ.get("TASK_CAMERAS", "").split(",") if c] or (
            # host10_arm12_wrist is the OTHER team's arm camera (13:40 finding); ours exposes only `overview`.
            ["overview"] if TARGET == "cloud" else ["sim_overview", "sim_wrist"]
        )
        self.task_status = {"state": "running", "instruction": instruction, "t_recv": t_recv, "t0": t0}
        self.task = asyncio.create_task(
            task_agent.run_task(self.client, ARM, cameras, instruction, pan_offset_deg=PAN_OFFSET, allow_enable=(TARGET == "sim"), item=item)
        )
        try:
            result = await self.task
        except asyncio.CancelledError:
            result = {"ok": False, "outcome": "cancelled", "summary": "stopped by /stop", "run_ms": round(now_ms() - t_recv), "steps": []}
        except Exception as e:
            log.exception("task failed")
            result = {"ok": False, "outcome": "error", "summary": f"{type(e).__name__}: {str(e)[:300]}", "run_ms": round(now_ms() - t_recv), "steps": []}
        finally:
            if self.run_kind == "task":
                self.run_kind = None
        self.task_status = {"state": "done", "instruction": instruction, "t_recv": t_recv, "t0": t0, **result}
        log.info("task %r -> ok=%s %s ms: %s", instruction[:60], result.get("ok"), result.get("run_ms"), str(result.get("summary"))[:120])
        return 200, result

    async def stop(self) -> dict:
        """E-STOP. Brakes FIRST, without the submit lock (a gesture submit can hold it for seconds), then
        tears down the task/live job, then re-brakes under the lock in case a submit was mid-flight."""
        t = now_ms()
        self.gen += 1  # any submit waiting in _submit/_submit_source now aborts (Superseded)
        self.nudge_z = self.nudge_target = None
        c = self.client
        prev = self.run_id
        cancel = c.cancel_job_run(prev) if prev else asyncio.sleep(0)
        r, _ = await asyncio.gather(c.arm(ARM).stop(), cancel, return_exceptions=True)
        t_brake = now_ms() - t
        m, self.live = self.live, None
        if m is not None:
            asyncio.create_task(m.finish())
        if self.task is not None and not self.task.done():
            self.task.cancel()  # agent_task cancels the task's RUA jobs on CancelledError
            try:
                await asyncio.wait_for(asyncio.shield(self.task), 3.0)
            except BaseException:
                pass
        async with self.lock:
            late = self.run_id if self.run_id != prev else None
            rr, _ = await asyncio.gather(
                c.arm(ARM).stop(), c.cancel_job_run(late) if late else asyncio.sleep(0), return_exceptions=True
            )
            self.run_id, self.run_kind, self.look_cell = None, None, None
        if isinstance(r, BaseException) and isinstance(rr, BaseException):
            raise r
        ok_r = rr if not isinstance(rr, BaseException) else r
        return {"ok": True, "brake_ms": round(t_brake, 2), "stop_ms": round(now_ms() - t, 2), "result": str(getattr(ok_r, "outcome", ""))[:80]}


ROBOT = Robot()

ARMCAM = os.environ.get("ARMCAM", "cloud")  # cloud | sim | off
# Cloud default is `overview` (table + cup); host10_arm12_wrist belongs to another team's arm.
CAM_NAMES = {"cloud": os.environ.get("ARMCAM_CAMERA", "overview"), "sim": os.environ.get("ARMCAM_CAMERA", "sim_wrist")}
CAM_MAX_AGE_S = 5.0


class ArmCam:
    """Latest arm-camera JPEG in memory, refreshed ~2 fps by one warm client.

    cloud: a SEPARATE read-only client. It only calls camera_jpeg; it never connects to the
    robot, enables, or moves anything (motion stays on the sim client above).
    """

    def __init__(self, source: str):
        self.source = source
        self.name = CAM_NAMES.get(source)
        self.client: RuaClient | None = None
        self.jpeg: bytes | None = None
        self.t_frame = 0.0  # time.time() when the frame arrived
        self.fetch_ms: list[float] = []
        self.error: str | None = None

    def _make_client(self):
        if self.source == "cloud":
            self.client = RuaClient(CLOUD_URL, robot=CLOUD_ROBOT, bearer_token=cloud_token())
        else:
            self.client = RuaClient(SIM_URL)

    def stats(self) -> dict:
        xs = sorted(self.fetch_ms[-40:])
        return {
            "source": self.source,
            "camera": self.name,
            "ok": self.jpeg is not None and time.time() - self.t_frame < CAM_MAX_AGE_S,
            "age_ms": round((time.time() - self.t_frame) * 1000) if self.jpeg else None,
            "fetch_ms_p50": round(xs[len(xs) // 2], 1) if xs else None,
            "fetch_ms_max": round(xs[-1], 1) if xs else None,
            "error": self.error,
        }

    async def run(self):
        if self.name is None:
            return
        backoff = 0.5
        while True:
            t = time.perf_counter()
            try:
                if self.client is None:
                    self._make_client()
                frame = await self.client.camera_jpeg(self.name)
                ms_ = (time.perf_counter() - t) * 1000
                self.jpeg, self.t_frame, self.error = frame.jpeg, time.time(), None
                self.fetch_ms.append(ms_)
                del self.fetch_ms[:-200]
                if len(self.fetch_ms) % 40 == 1:
                    log.info("armcam %s: %s", self.source, self.stats())
                backoff = 0.5
                await asyncio.sleep(max(0.0, 0.5 - ms_ / 1000))  # ~2 fps
            except Exception as e:
                self.error = f"{type(e).__name__}: {str(e)[:160]}"
                if getattr(e, "status", None) in (401, 403):
                    self.client = None  # re-read the CLI token file on next try
                log.warning("armcam %s fetch failed (retry in %.1fs): %s", self.source, backoff, self.error)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 5.0)


ARMCAM_LOOP = ArmCam(ARMCAM)


def jpeg_response() -> bytes:
    cam = ARMCAM_LOOP
    if cam.jpeg is None or time.time() - cam.t_frame >= CAM_MAX_AGE_S:
        return response(503, {"ok": False, "error": cam.error or f"no arm camera frame (ARMCAM={cam.source})"})
    age = (time.time() - cam.t_frame) * 1000
    head = (
        f"HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: {len(cam.jpeg)}\r\n"
        f"Cache-Control: no-store\r\nX-Frame-Age-Ms: {age:.0f}\r\nAccess-Control-Allow-Origin: *\r\n"
        "Access-Control-Expose-Headers: X-Frame-Age-Ms\r\nConnection: keep-alive\r\n\r\n"
    )
    return head.encode() + cam.jpeg


def response(status: int, body: dict) -> bytes:
    data = json.dumps(body).encode()
    reason = {200: "OK", 400: "Bad Request", 404: "Not Found", 500: "Internal Server Error", 409: "Conflict", 503: "Service Unavailable"}[status]
    head = (
        f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\n"
        "Connection: keep-alive\r\nAccess-Control-Allow-Origin: *\r\n"
        "Access-Control-Allow-Headers: content-type\r\nAccess-Control-Allow-Methods: GET, POST, OPTIONS\r\n\r\n"
    )
    return head.encode() + data


async def route(method: str, path: str, body: bytes) -> bytes:
    path = path.split("?", 1)[0]
    if method == "OPTIONS":
        return response(200, {"ok": True})
    if method == "GET" and path == "/health":
        return response(200, {"ok": True, "target": TARGET, "warm": ROBOT.warm, "gestures": list(GESTURES), "armcam": ARMCAM_LOOP.stats(), "arm": ROBOT.arm_health})
    if method == "GET" and path == "/camera.jpg":
        return jpeg_response()
    if method == "GET" and path == "/metrics":
        return response(200, {"last": ROBOT.last, "history": ROBOT.history[-20:]})
    if not ROBOT.warm:
        return response(503, {"ok": False, "error": "warming up"})
    try:
        payload = json.loads(body or b"{}")
    except ValueError:
        return response(400, {"ok": False, "error": "bad json"})
    try:
        if method == "GET" and path == "/task":
            return response(200, ROBOT.task_status)
        if method == "POST" and path == "/task":
            instruction = str(payload.get("instruction") or "").strip()
            if not instruction:
                return response(400, {"ok": False, "error": "instruction required"})
            item = payload.get("item")
            code, out = await ROBOT.run_task(instruction[:2000], payload.get("t0"), str(item)[:40] if item else None)
            return response(code, out)
        if method == "POST" and path == "/gesture" and (ROBOT.run_kind == "task" or ROBOT.task_starting):
            return response(409, {"ok": False, "error": "a task is running; POST /stop first"})
        if method == "POST" and path == "/gesture":
            name = payload.get("name")
            if name not in ROBOT.compiled:
                return response(400, {"ok": False, "error": f"unknown gesture {name!r}", "gestures": list(GESTURES)})
            out = await ROBOT.gesture(name, payload.get("t0"))
            return response(503 if out.get("offline") else 200, out)
        if method == "POST" and path == "/nudge":
            code, out = await ROBOT.nudge(payload)
            return response(code, out)
        if method == "GET" and path == "/nudge":
            return response(200, ROBOT.last_nudge)
        if method == "POST" and path == "/teach":
            code, out = await ROBOT.teach(str(payload.get("name") or ""))
            return response(code, out)
        if method == "GET" and path == "/spots":
            return response(200, {"spots": load_spots(), "target": TARGET})
        if method == "POST" and path == "/home":
            code, out = await ROBOT.home()
            return response(code, out)
        if method == "POST" and path == "/look":
            await ROBOT.look(float(payload.get("x", 0)), float(payload.get("y", 0)))
            return response(200, {"ok": True})
        if method == "POST" and path == "/stop":
            return response(200, await ROBOT.stop())
    except Exception as e:
        msg = str(e)
        if is_auth_error(e):
            ROBOT.request_reauth("command")
            return response(503, {"ok": False, "error": "robot service is re-signing in to RUA Cloud, try again in a few seconds"})
        if any(k in msg.lower() for k in ("busy", "reserved", "409", "conflict")):
            log.warning("request busy: %s", msg[:160])
            return response(409, {"ok": False, "error": "arm busy, skip it"})
        log.exception("request failed")
        return response(500, {"ok": False, "error": msg[:300]})
    return response(404, {"ok": False, "error": "not found"})


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    sock = writer.get_extra_info("socket")
    if sock is not None:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    try:
        while True:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            method, path, _ = lines[0].split(" ", 2)
            length = 0
            close = False
            for ln in lines[1:]:
                k, _, v = ln.partition(":")
                k = k.strip().lower()
                if k == "content-length":
                    length = int(v.strip())
                elif k == "connection" and v.strip().lower() == "close":
                    close = True
            body = await reader.readexactly(length) if length else b""
            writer.write(await route(method, path, body))
            await writer.drain()
            if close:
                break
    except (asyncio.IncompleteReadError, ConnectionError, ValueError):
        pass
    finally:
        writer.close()


async def main():
    server = await asyncio.start_server(handle, "127.0.0.1", PORT)
    log.info("listening on 127.0.0.1:%d target=%s (warming)", PORT, TARGET)
    asyncio.create_task(ARMCAM_LOOP.run())
    await ROBOT.start()
    log.info("warm: %s", list(ROBOT.compiled))
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())

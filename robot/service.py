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
    JobMove,
    JobStep,
    JobWaypoint,
)

from gestures import GESTURES, look_pose  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("robot")
ARM = os.environ.get("RUA_ARM", "arm")
# Real-arm adaptation (all default to sim behaviour):
PAN_OFFSET = float(os.environ.get("GESTURE_PAN_OFFSET_DEG", "0"))  # rotate every pose so "forward" faces the user
SPEED_SCALE = float(os.environ.get("GESTURE_SPEED_SCALE", "1"))  # e.g. 0.35 for first supervised real runs
# Cloud only: re-enable the arm after a controller drop brings it back disabled. Off by default;
# only honoured together with RUA_CLOUD_MOTION_SUPERVISED=yes (enforced at startup above).
AUTO_REENABLE = TARGET == "cloud" and os.environ.get("RUA_CLOUD_AUTO_REENABLE") == "yes"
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


def cloud_token() -> str:
    path = os.path.expanduser("~/.config/rua/cloud-session.json")
    with open(path) as f:
        return json.load(f)["access_token"]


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
        log.info("compiled %d gestures + %d look cells in %.0f ms", len(self.compiled), len(self.look_compiled), (time.perf_counter() - t) * 1000)
        # Warm the submit path (TLS/conn/stream already up): one state read.
        await c.state()
        self.warm = True
        asyncio.create_task(self._look_loop())
        asyncio.create_task(self._keepalive())
        asyncio.create_task(self._arm_watch())

    async def _keepalive(self):
        """Every 20 s: one HTTP call keeps the pooled connection (TLS on cloud) warm, and the
        session alive (RUA ends a session after 30 min without use). Re-joins if it ended."""
        c = self.client
        while True:
            await asyncio.sleep(20)
            try:
                sess = await c.get_session()
                state = getattr(getattr(sess, "phase", None), "state", None)
                if sess is None or str(state).endswith("ended"):
                    await c.connect_to_robot("desk-buddy-robot-service", record=(TARGET == "cloud"))  # RUA Cloud requires recording
                    log.info("session re-joined")
            except Exception as e:
                log.warning("keepalive: %s", e)

    async def _arm_watch(self):
        """Every 2 s: publish arm health for /health, and recover after a controller drop.

        sim: re-enable a disabled/faulted arm. cloud: only with RUA_CLOUD_AUTO_REENABLE=yes
        (+ RUA_CLOUD_MOTION_SUPERVISED=yes, checked at startup), and only when the arm is
        `disabled` AFTER we saw the controller drop (error / disconnected / reconnected);
        a deliberate disable or a fault is never overridden.
        """
        c = self.client
        while True:
            await asyncio.sleep(2)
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
                if not self.controller_dropped:
                    log.warning("!!! ARM CONTROLLER UNREACHABLE: %s", str(e)[:200])
                self.controller_dropped = True
                self.arm_health = {"mode": "offline", "fault": str(e)[:200], "online": False, "checked_ms": round(now_ms())}

    async def _submit(self, cid: str, purpose: str) -> str:
        """Cancel current run (if any) and submit compiled job. Returns run id."""
        c = self.client
        prev = self.run_id
        if prev is not None:
            try:
                await c.cancel_job_run(prev)
            except Exception as e:  # already finished etc.
                log.debug("cancel %s: %s", prev, e)
        deadline = time.perf_counter() + 3.0
        while True:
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
                    await asyncio.sleep(0.005)
                    continue
                raise

    async def gesture(self, name: str, t0: float | None) -> dict:
        t_recv = now_ms()
        self.gen += 1
        my_gen = self.gen
        async with self.lock:
            if my_gen != self.gen:  # a newer gesture arrived while we waited: latest wins
                return {"ok": False, "name": name, "superseded": True}
            baseline = await self._joints()
            t_submit = now_ms()
            run_id = await self._submit(self.compiled[name], name)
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
            if self.run_kind in ("gesture", "task"):
                continue  # ignored while a gesture runs
            async with self.lock:
                if self.run_kind in ("gesture", "task"):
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

    async def run_task(self, instruction: str, t0: float | None) -> tuple[int, dict]:
        """HELP mode: one RUA agent task at a time; returns when it ends (or /stop cancels it)."""
        if self.task is not None and not self.task.done():
            return 409, {"ok": False, "error": "a task is already running", "task": self.task_status}
        import task_agent  # lazy: gestures never depend on the agent stack

        t_recv = now_ms()
        self.gen += 1
        async with self.lock:  # take the arm from any gesture/look
            if self.run_id:
                try:
                    await self.client.cancel_job_run(self.run_id)
                except Exception:
                    pass
            self.run_id, self.run_kind, self.look_cell = None, "task", None
        cameras = [c for c in os.environ.get("TASK_CAMERAS", "").split(",") if c] or (
            ["host10_arm12_wrist"] if TARGET == "cloud" else ["sim_overview", "sim_wrist"]
        )
        self.task_status = {"state": "running", "instruction": instruction, "t_recv": t_recv, "t0": t0}
        self.task = asyncio.create_task(
            task_agent.run_task(self.client, ARM, cameras, instruction, pan_offset_deg=PAN_OFFSET, allow_enable=(TARGET == "sim"))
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
        t = now_ms()
        self.gen += 1
        if self.task is not None and not self.task.done():
            self.task.cancel()  # agent_task cancels the task's RUA jobs on CancelledError
            try:
                await asyncio.wait_for(asyncio.shield(self.task), 3.0)
            except BaseException:
                pass
        async with self.lock:
            if self.run_id:
                try:
                    await self.client.cancel_job_run(self.run_id)
                except Exception:
                    pass
            r = await self.client.arm(ARM).stop()
            self.run_id, self.run_kind, self.look_cell = None, None, None
        return {"ok": True, "stop_ms": round(now_ms() - t, 2), "result": str(getattr(r, "outcome", ""))[:80]}


ROBOT = Robot()

ARMCAM = os.environ.get("ARMCAM", "cloud")  # cloud | sim | off
CAM_NAMES = {"cloud": "host10_arm12_wrist", "sim": "sim_wrist"}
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
            code, out = await ROBOT.run_task(instruction[:2000], payload.get("t0"))
            return response(code, out)
        if method == "POST" and path == "/gesture" and ROBOT.run_kind == "task":
            return response(409, {"ok": False, "error": "a task is running; POST /stop first"})
        if method == "POST" and path == "/gesture":
            name = payload.get("name")
            if name not in ROBOT.compiled:
                return response(400, {"ok": False, "error": f"unknown gesture {name!r}", "gestures": list(GESTURES)})
            return response(200, await ROBOT.gesture(name, payload.get("t0")))
        if method == "POST" and path == "/look":
            await ROBOT.look(float(payload.get("x", 0)), float(payload.get("y", 0)))
            return response(200, {"ok": True})
        if method == "POST" and path == "/stop":
            return response(200, await ROBOT.stop())
    except Exception as e:
        log.exception("request failed")
        return response(500, {"ok": False, "error": str(e)[:300]})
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

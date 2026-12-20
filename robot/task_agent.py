"""HELP mode (contract section 6): POST /task runs RUA's own agent loop on the service's client.

Loop = run_openai from ~/Projects/rua/examples/python/agent_quickstart.py (AgentRobotTools,
OpenAIRobotTools, agent_task), with a turn cap, a joint-speed cap, a safety prompt and a
fail-fast arm check. Imported lazily by service.py so gestures never depend on it.
"""

import asyncio
import base64
import json
import math
import os
import re
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from uuid import uuid4

sys.path.insert(0, os.path.expanduser("~/Projects/rua/examples/python"))

from agent_quickstart import (  # noqa: E402  (RUA's reference agent loop pieces)
    AgentRobotTools,
    FinishArguments,
    must_stop_after_tools,
    next_observation_revisions,
)
from hebbian_rua import RobotToolCall, RobotToolResult, RobotToolSpec, TaskOutcome, agent_task, filter_job_actions  # noqa: E402
from hebbian_rua.client.contract.server_api import ArmMode, JobJointsGoal, JobMove  # noqa: E402
from hebbian_rua.client.llm.openai import OpenAIRobotTools  # noqa: E402

import keepout  # noqa: E402
import overview_map as om  # noqa: E402  (robot/; no-op without robot/overview_calib.json)

MODEL = os.environ.get("TASK_MODEL", "gpt-6.1-terra")
MAX_TURNS = int(os.environ.get("TASK_MAX_TURNS", "16"))
# Default deliberation made each turn ~7 s (13:10 run: 85 s of 119 s was model time). Low effort is ~2-3x faster.
REASONING_EFFORT = os.environ.get("TASK_REASONING_EFFORT", "low")
PREFETCH = os.environ.get("TASK_PREFETCH_SURVEY", "yes") == "yes"  # survey-pose move in parallel with model turn 1
# Skip the last model turn when pick_and_place completed and the gripper closed on something (contact).
AUTO_FINISH = os.environ.get("TASK_AUTO_FINISH", "yes") == "yes"
GRIP_OPEN = float(os.environ.get("TASK_GRIP_OPEN", "0.6"))  # partial open: the jaw is force-limited and slow
GRIP_RELEASE = float(os.environ.get("TASK_GRIP_RELEASE", "0.45"))  # just enough to let go
PP_CONTINUOUS = os.environ.get("TASK_PP_CONTINUOUS", "no") == "yes"  # sim: split 9.7-10.6 s beats continuous carry 11.0-11.9 s (half accel)
SPEED_CAP = float(os.environ.get("TASK_MAX_JOINT_SPEED", "0.8"))  # rad/s, profile max 2.5
ENV_FILE = os.path.expanduser("~/Projects/hebbian-robotics-v1/app/.env")
OFFLINE_MODES = {ArmMode.disconnected, ArmMode.reconnected, ArmMode.faulted}


def openai_key() -> str:
    key = os.environ.get("OPENAI_API_KEY")
    if key:
        return key
    with open(ENV_FILE) as f:
        for line in f:
            k, _, v = line.strip().partition("=")
            if k.strip() == "OPENAI_API_KEY" and v.strip():
                return v.strip().strip('"').strip("'")
    raise RuntimeError("OPENAI_API_KEY not found in app/.env")


SPOTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "spots.json")
# "pass me the box" & co. go straight to pick_and_place(PICK -> HANDOFF), no model turn.
DIRECT_SPOTS = os.environ.get("TASK_DIRECT_SPOTS", "no") == "yes"
DIRECT_RETURN = re.compile(r"\b(put|place|take|bring)\b.*\bback\b", re.I)
# Only the prop that lives on the PICK spot takes the direct route (never a generic "box": the app fails closed
# on that, and med boxes go through Mabel's auditor before /task). Item codes come from the app's robot_task.
PICK_ITEMS = {i.strip().upper() for i in os.environ.get("TASK_PICK_ITEMS", "MED_A,SNACK").split(",") if i.strip()}
PICK_WORDS = re.compile(r"\b(pick[ _-]?spot|snack)\b", re.I)
TASK_TIMEOUT_S = float(os.environ.get("TASK_TIMEOUT_S", "90"))


def load_spots(pan_offset_deg: float = 0.0) -> dict[str, dict]:
    """Taught spots for this target (robot/spots.json), plus a default HANDOFF if none was taught."""
    try:
        with open(SPOTS_FILE) as f:
            spots = dict(json.load(f).get(os.environ.get("RUA_TARGET", "sim"), {}))
    except (OSError, ValueError):
        spots = {}
    if "HANDOFF" not in spots:
        spots["HANDOFF"] = {"xyz_mm": [v * 1000.0 for v in handoff_xyz(pan_offset_deg)], "default": True}
    if "PICK" not in spots and os.environ.get("TASK_PICK_XYZ"):  # metres, like TASK_HANDOFF_XYZ
        spots["PICK"] = {"xyz_mm": [float(v) * 1000.0 for v in os.environ["TASK_PICK_XYZ"].split(",")], "env": True}
    return spots


HERE = os.path.dirname(os.path.abspath(__file__))
# robot/fiducials.py needs OpenCV, which the RUA env lacks: run it in its own uv env (pre-warmed by service.py).
FIDUCIAL_CMD = ["uv", "run", "--no-project", "--with", "opencv-contrib-python-headless", "--with", "numpy", "python"]
LOCATE_MIN_CONF = float(os.environ.get("TASK_LOCATE_MIN_CONF", "0.5"))
OBJECTS = ("box_a", "snack", "cup")
ITEM_OBJECT = {"MED_A": "box_a", "BOX_A": "box_a", "SNACK": "snack", "CUP": "cup"}
# Marked props for the top-down view: box_a/snack ArUco on top, the cup's AprilTag 16h5 id 12 on its side.
TOPDOWN_PROPS = os.environ.get("TOPDOWN_PROPS", "box_a,snack,cup=APRILTAG_16h5:12/side")
TOPDOWN = os.environ.get("TASK_TOPDOWN", "yes") == "yes"


async def topdown_view(jpeg: bytes, spots: dict, heights: dict | None = None) -> dict:
    """Overview JPEG -> robot/topdown.py (OpenCV env): per-frame table homography, marked props, rectified view."""
    t = time.perf_counter()
    cmd = [*FIDUCIAL_CMD, os.path.join(HERE, "topdown.py"), "--spots",
           json.dumps({n: {"xyz_mm": v["xyz_mm"]} for n, v in spots.items()}), "--props", TOPDOWN_PROPS]
    for k, v in (heights or {}).items():
        cmd += ["--height", f"{k}={v}"]
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(jpeg), 20.0)
        except TimeoutError:
            proc.kill()
            return {"ok": False, "error": "top-down view timed out", "ms": round((time.perf_counter() - t) * 1000)}
        res = json.loads(out.decode() or "{}")
        if not res:
            res = {"ok": False, "error": err.decode()[-200:]}
    except Exception as e:
        res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}
    res["ms"] = round((time.perf_counter() - t) * 1000)
    return res


async def rectify_messages(robot, messages: list, spots: dict, steps: list | None = None) -> list:
    """Swap the overview image in model input for the rectified top-down view (+ how to point in it)."""
    cam = robot.overview_camera
    for m in messages:
        content = m.get("content") if isinstance(m, dict) else None
        if not isinstance(content, list):
            continue
        i = 0
        while i < len(content):
            item = content[i]
            if item.get("type") == "input_text" and str(item.get("text", "")).strip() == f"Camera: {cam}" and i + 1 < len(content):
                img = content[i + 1]
                url = img.get("image_url", "") if img.get("type") == "input_image" else ""
                if url.startswith("data:image/jpeg;base64,"):
                    td = await topdown_view(base64.b64decode(url.split(",", 1)[1]), spots)
                    if steps is not None:
                        steps.append({"tool": "topdown", "ok": td.get("ok"), "ms": td.get("ms"),
                                      "objects": {k: v.get("xyz_mm") for k, v in (td.get("objects") or {}).items()},
                                      "warnings": td.get("warnings") or td.get("error")})
                    if td.get("rect_jpeg_b64"):
                        td["_t"] = time.time()
                        robot.topdown = td
                        r = td["rect"]
                        img["image_url"] = "data:image/jpeg;base64," + td.pop("rect_jpeg_b64")
                        found = ", ".join(f"{k} at ({v['xyz_mm'][0]:.0f}, {v['xyz_mm'][1]:.0f}) mm" for k, v in (td.get("objects") or {}).items())
                        item["text"] = (
                            f"Camera: {cam} RECTIFIED TOP-DOWN TABLE VIEW, {r['ppm']:g} px per mm. UP = +X (away from the "
                            f"arm base), LEFT = +Y; white grid every 50 mm labelled x.. / y.. in robot mm. Point at things "
                            f"with [col, row] pixels in THIS image. Marked props found: {found or 'none'}."
                            + ("" if td.get("ok") else f" (low-confidence fit: {td.get('warnings')})")
                        )
                    else:
                        item["text"] = f"Camera: {cam} (raw frame; top-down view unavailable: {td.get('warnings') or td.get('error')})"
                i += 2
                continue
            i += 1
    return messages


def rect_to_mm(rect: dict, col: float, row: float) -> list[float]:
    """Pixel in the rectified view -> table mm (same map as fiducials.rect_px_to_mm)."""
    return [rect["x_range"][1] - row / rect["ppm"], rect["y_range"][1] - col / rect["ppm"]]


def lift_xy(p0: list[float], cam: dict | None, height_mm: float) -> list[float]:
    """The view is a TABLE-plane map: a pixel on an object's top face (height h) maps to where its camera ray hits
    the table. Walk that ray back up to height h (needs the camera centre from the homography)."""
    if not cam or not cam.get("C_mm") or not height_mm or cam["C_mm"][2] <= height_mm:
        return list(p0)
    cx, cy, cz = cam["C_mm"]
    u = 1 - height_mm / cz
    return [cx + u * (p0[0] - cx), cy + u * (p0[1] - cy)]


def has_corner_spots(spots: dict) -> bool:
    return sum(f"C{k}" in spots for k in range(0, 10)) >= 3  # marker id k <-> spot Ck; 3+ corners


async def locate_object(client, camera: str | None, spots: dict, obj: str, height_mm: float | None) -> dict:
    """Overview frame -> fiducials.py -> {ok, objects:{obj:{xyz_mm, confidence}}, ...}. Never raises."""
    if camera is None or not has_corner_spots(spots):
        return {"ok": False, "skipped": "no C1..C4 spots or no overview camera"}
    t = time.perf_counter()
    try:
        jpeg = (await client.camera_jpeg(camera)).jpeg
        res = await topdown_view(jpeg, spots, {obj: height_mm} if height_mm else None)
        res.pop("rect_jpeg_b64", None)
        res["ms"] = round((time.perf_counter() - t) * 1000)
        return res
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}", "ms": round((time.perf_counter() - t) * 1000)}


def direct_route(instruction: str, spots: dict, item: str | None = None) -> dict | None:
    """Fixed demo routes for the PICK-spot prop, decided without a model turn."""
    if "PICK" not in spots:
        return None
    it = (item or "").strip().upper().replace(" ", "_")
    if not (it in PICK_ITEMS or PICK_WORDS.search(instruction) or PICK_WORDS.search(it.replace("_", " "))):
        return None
    if DIRECT_RETURN.search(instruction):
        return {"pick_spot": "HANDOFF", "place_spot": "PICK"}
    route = {"pick_spot": "PICK", "place_spot": "HANDOFF"}
    obj = ITEM_OBJECT.get(it) or ("snack" if re.search(r"\bsnack\b", instruction, re.I) else
                                  "box_a" if re.search(r"\bbox\s*a\b", instruction, re.I) else None)
    if obj and has_corner_spots(spots):
        route["pick_object"] = obj  # located on the overview if possible, else PICK
    return route


def spots_prompt(spots: dict) -> str:
    if not spots:
        return ""
    marked = (
        "MARKED PROPS (box_a, snack) are measured from the table fiducials: for those call pick_and_place with "
        "pick_object='box_a' or 'snack' (it falls back to the PICK spot if the prop can't be seen). "
        if has_corner_spots(spots)
        else ""
    )
    listed = ", ".join(f"{n} at ({s['xyz_mm'][0]:.0f}, {s['xyz_mm'][1]:.0f}) mm" for n, s in sorted(spots.items()))
    return (
        f"TAUGHT TABLE SPOTS (base frame): {listed}. If the user means the prop on the PICK spot, call "
        "pick_and_place with pick_spot='PICK' (no need to locate it in the image); hand-overs go to "
        "place_spot='HANDOFF'; 'put it back' = pick_spot='HANDOFF', place_spot='PICK'. "
        + marked
    )


def handoff_xyz(pan_offset_deg: float) -> list[float]:
    """Fixed HANDOFF spot on the table in front of the user (base frame, metres)."""
    raw = os.environ.get("TASK_HANDOFF_XYZ")
    if raw:
        return [float(v) for v in raw.split(",")]
    r, z = 0.20, 0.05
    # The user sits along the gesture "forward" direction. Cartesian azimuth about the pan axis (38.8 mm in
    # front of the base origin) = -(pan joint), measured on sim and the real arm.
    a = math.radians(-pan_offset_deg)
    return [round(0.0388 + r * math.cos(a), 3), round(r * math.sin(a), 3), z]


TOPDOWN_FAST_PATH = (
    "FAST PATH (top-down view): the overview image is a RECTIFIED, METRIC TOP-DOWN view of the table (grid in robot "
    "mm). For ANY object, call pick_and_place ONCE with pick_rect_px=[col, row] at the centre of the object's TOP face, "
    "object_height_mm (your best guess), and place_rect_px=[col, row] where it should go (where the user points or "
    "says), or place_spot='HANDOFF' to hand it to the person. Use pick_object (exact) ONLY for a prop the view text "
    "lists under 'Marked props found'; otherwise point. Use pick_spot='PICK' only if the object is not visible. Then finish. "
)


def safety_prompt(handoff: list[float], pan_offset_deg: float, spots: dict | None = None, topdown: bool = False) -> str:
    # Operator decision 13:05 SGT: the workspace is clear and supervised; be decisive, not cautious.
    return (
        "You are Clamp, a desk-companion SO-101 arm helping a person at their desk (cups, bottles, boxes, small light items). "
        "The workspace around the arm is CLEAR and a human operator is supervising, so act decisively: do the task, "
        "do not refuse because of uncertainty, and do not ask for permission. "
        "SPEED MATTERS: every turn costs seconds, so use as FEW turns as possible. Arm state and camera images are already "
        "in each observation: do NOT call observe_robot or task_progress. Do NOT call preview_pose unless a previous move "
        "came back 'limited'. Put MANY steps in ONE run_job (e.g. open gripper, move above the object, descend, close, "
        "lift, move over the target, descend, open, lift away) instead of one small move per turn. Stay well inside the "
        "arm's reach (about 0.10-0.25 m from the base, 0.03-0.20 m high) so moves are not limited. "
        + (
            TOPDOWN_FAST_PATH
            if topdown
            else "FAST PATH: the object sits on the taped PICK spot. Do NOT estimate positions from the images (the camera "
            "is a handheld desk camera, not calibrated). Call pick_and_place ONCE with pick_spot='PICK' and "
            "place_spot='HANDOFF' (or the spots the user names), then finish. Use run_job only for tasks that are not "
            "pick-and-place. "
            if spots and "PICK" in spots
            else "FAST PATH, use it for ANY move/fetch/hand-over-an-object task: look at the images you already have (the arm "
            "starts in a survey pose looking at the table), estimate the object's position in mm in the base frame, then call "
            "pick_and_place ONCE (it does open, approach, descend, grasp, lift, carry, descend, release, lift in one job and "
            "clamps targets to the reachable box). Then finish. Only if you cannot see the object, call look_survey once "
            "(left/centre/right wrist-camera views), then pick_and_place. Use run_job only for tasks that are not "
            "pick-and-place. If a grasp visibly missed, call pick_and_place once more with a corrected position. "
        )
        + 
        f"5) To hand something to the person, put it at the HANDOFF spot {handoff} m (base frame, +X forward, +Y left, +Z up; "
        f"the person sits at about {-pan_offset_deg:.0f} degrees azimuth from +X; positive = toward +Y). "
        "ONLY HARD RULE: never aim the gripper at a person's face or body and never push into a person. "
        "Finish as soon as the task is done, with one short sentence a person can hear."
    )


HOME_J = [0.0, -64.0, 20.0, 85.0, -92.0]  # wrist camera sees the table in front (sim-checked)
SURVEY_PANS = (35.0, 0.0, -35.0)  # left, centre, right of the user direction
SAFE_R_MM = (120.0, 270.0)  # radial reach box for down-approach grasps (sim preview grid)
SAFE_Z_MM = (15.0, 150.0)
HOVERS_MM = (60.0, 45.0, 30.0)  # above pick/place; down approach is only reachable low on the SO-101
YAWS = (90.0, 45.0, 135.0, 0.0, 180.0)

SKILLS = [
    RobotToolSpec(
        name="pick_and_place",
        description=(
            "Move one object in ONE job: open gripper, hover above pick, descend, close, lift, hover above place, "
            "descend, open, lift. Positions in mm, base frame (+X forward, +Y left, +Z up); z = height of the grasp "
            "point (about half the object's height, min 15). Targets are clamped to the reachable box and the best "
            "reachable top-down jaw yaw is chosen automatically. Returns the job outcome; images follow."
        ),
        parameters_schema={
            "type": "object",
            "properties": {
                "pick_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                "place_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                "pick_px": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
                            "description": "Instead of pick_mm: the object's centre in OVERVIEW image pixels [u, v] (read the yellow ruler). Needs the calibrated overview."},
                "place_px": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
                             "description": "Instead of place_mm: the drop spot in OVERVIEW image pixels."},
                "object_height_mm": {"type": "number", "description": "Object height, used with *_px/*_spot (grasp at half height)."},
                "pick_spot": {"type": "string", "description": "Instead of pick_mm: a taught spot name, e.g. PICK."},
                "pick_rect_px": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
                                 "description": "Instead of pick_mm: [col, row] in the TOP-DOWN view at the centre of the object's TOP face. Give object_height_mm."},
                "place_rect_px": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
                                  "description": "Instead of place_mm: [col, row] in the TOP-DOWN view where the object should go (e.g. where the user points)."},
                "pick_object": {"type": "string", "enum": list(OBJECTS),
                                "description": "Instead of pick_mm/pick_spot: a marked prop; its position is measured from "
                                "the table fiducials (falls back to the PICK spot if it can't be seen)."},
                "place_spot": {"type": "string", "description": "Instead of place_mm: a taught spot name, e.g. HANDOFF."},
                "approach": {"type": "string", "enum": ["down"], "default": "down"},
                "jaw_yaw_degrees": {"type": "number", "description": "Optional preferred jaw yaw; default 90."},
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    RobotToolSpec(
        name="look_survey",
        description="Sweep the wrist camera left, centre, right over the table in one job and return the three images.",
        parameters_schema={"type": "object", "properties": {}, "additionalProperties": False},
    ),
]


CLOSE_STEP = 3  # index of the close-gripper step in the pick_and_place job below


def gripper_held(data, close_step: int) -> str | None:
    """Gripper completion kind at the close step if it closed on something and the job completed, else None.

    Sim (no object) reports kind "reached"; RUA marks contact as a completed step with another kind.
    """
    try:
        if data.get("phase", {}).get("state") != "completed" and not (data.get("phase", {}).get("failure") or {}).get("stop_required_waypoint_indices"):
            return None
        rec = data["steps"][close_step][0]["record"]
        kind = rec["phase"]["completion"]["gripper"]["kind"]
        return None if kind == "reached" else str(kind)
    except (AttributeError, KeyError, IndexError, TypeError):
        return None


def clamp_mm(p) -> tuple[list[float], bool]:
    x, y, z = (float(v) for v in p)
    r = math.hypot(x, y) or 1.0
    rc = min(max(r, SAFE_R_MM[0]), SAFE_R_MM[1])
    zc = min(max(z, SAFE_Z_MM[0]), SAFE_Z_MM[1])
    out = [round(x * rc / r, 1), round(y * rc / r, 1), round(zc, 1)]
    return out, (abs(rc - r) > 0.5 or abs(zc - z) > 0.5)


class CappedTools(AgentRobotTools):
    """Speed-capped RUA tools + two skills (pick_and_place, look_survey) + a compact step log."""

    steps: list[dict] | None = None
    _pp_steps_continuous: list[dict] = []
    _pp_steps_split: list[dict] = []
    _pp_held: str | None = None
    pan_offset_deg: float = 0.0
    survey_camera: str | None = None
    overview_camera: str | None = None
    topdown: dict | None = None  # last rectified view: {rect, camera, objects, ...}
    _locate_note: str | None = None

    @property
    def tools(self) -> list[RobotToolSpec]:
        return [*super().tools, *SKILLS]

    async def _preview(self, poses: list[dict]) -> list[bool]:
        r = (await AgentRobotTools.execute(self, [RobotToolCall("skill-preview", "preview_pose", {"poses": poses})]))[0]
        data = r.data if isinstance(r.data, dict) else json.loads(r.text)
        return [bool(x.get("answer", {}).get("projection", {}).get("outcome", {}).get("within_tolerance")) for x in data["results"]]

    async def _plan_pick_and_place(self, call: RobotToolCall) -> tuple[RobotToolCall | None, str]:
        a = call.arguments if isinstance(call.arguments, dict) else {}
        cal = om.load()
        zg = max(15.0, float(a.get("object_height_mm") or 40.0) / 2)

        spots = load_spots(self.pan_offset_deg)
        located = None
        self._locate_note = None
        if a.get("pick_object") in OBJECTS:
            obj = a["pick_object"]
            td = self.topdown
            if td is not None and time.time() - td.get("_t", 0) < 30:
                # The model just saw this frame: use its detections (no second snapshot). Not found there means
                # the model should point at the object instead of us guessing the PICK spot.
                o = (td.get("objects") or {}).get(obj)
                loc = {"ok": td.get("ok"), "objects": td.get("objects") or {}, "ms": 0, "warnings": td.get("warnings")}
                if not (o and o.get("confidence", 0) >= LOCATE_MIN_CONF):
                    raise ValueError(f"{obj}'s marker is not visible in the top-down view; point at the object with pick_rect_px instead")
            else:
                loc = await locate_object(self.server, self.overview_camera, spots, obj, a.get("object_height_mm"))
                o = (loc.get("objects") or {}).get(obj)
            if self.steps is not None:
                self.steps.append({"tool": "locate", "object": obj, "ok": loc.get("ok"), "found": o, "ms": loc.get("ms"),
                                   "warnings": loc.get("warnings") or loc.get("error") or loc.get("skipped")})
            if loc.get("ok") and o and o.get("confidence", 0) >= LOCATE_MIN_CONF:
                located = o["xyz_mm"]
                a = {**a, "pick_mm": [located[0], located[1], max(15.0, located[2])]}
                a.pop("pick_spot", None)
            elif "PICK" in spots:
                self._locate_note = f"{obj} not seen on the overview, ask the user to put it on PICK; used the PICK spot."
                a = {**a, "pick_spot": "PICK"}
            else:
                raise ValueError(f"{obj} not seen on the overview and no PICK spot taught; ask the user to put it on PICK")
        pick_spot = spots.get(str(a.get("pick_spot") or "").upper())
        if a.get("object_height_mm") is None and pick_spot and pick_spot["xyz_mm"][2] <= 60:
            zg = max(15.0, pick_spot["xyz_mm"][2])  # PICK taught at grasp height: use it

        def target(mm_key, px_key):
            rect_key = mm_key.replace("_mm", "_rect_px")
            if a.get(rect_key) is not None:
                td = self.topdown
                if not td or not td.get("rect"):
                    raise ValueError(f"{rect_key} needs the top-down view (C1..C4 fiducials visible); none this turn")
                p0 = rect_to_mm(td["rect"], *a[rect_key][:2])
                if mm_key == "pick_mm":  # the model pointed at the object's top face: undo the height parallax
                    p0 = lift_xy(p0, td.get("camera"), float(a.get("object_height_mm") or 40.0))
                return [p0[0], p0[1], zg]
            spot_key = mm_key.replace("_mm", "_spot")
            if a.get(spot_key):
                sp = spots.get(str(a[spot_key]).upper())
                if sp is None:
                    raise ValueError(f"unknown spot {a[spot_key]!r}; taught: {sorted(spots)}")
                return [sp["xyz_mm"][0], sp["xyz_mm"][1], zg]  # spots give XY on the table; z = grasp height
            if a.get(px_key) is not None:
                if cal is None:
                    raise ValueError(f"{px_key} needs the overview calibration; give {mm_key} instead")
                x, y = om.px_to_mm(cal, *a[px_key][:2])
                return [x, y, zg]
            return a[mm_key]

        if located is not None:  # z from the fiducial (table + height/2), not the default grasp height
            pick, c1 = clamp_mm(a["pick_mm"])
        else:
            pick, c1 = clamp_mm(target("pick_mm", "pick_px"))
        place, c2 = clamp_mm(target("place_mm", "place_px"))
        # Keep-out: KEEP*/LAPTOP*/PERSON* cylinders always; the user-side limit is waived only for taught spots
        # (a supervising human placed HANDOFF there on purpose).
        for pt, key in ((pick, "pick_spot"), (place, "place_spot")):
            why = keepout.violation(pt[0], pt[1], spots, self.pan_offset_deg, exempt_user_side=bool(a.get(key)) and located is None)
            if why:
                raise ValueError(why)
        pref = a.get("jaw_yaw_degrees")
        yaws = ([float(pref)] if isinstance(pref, (int, float)) else []) + [y for y in YAWS if y != pref]

        def down(p, z, yaw):
            return {"position_mm": [p[0], p[1], z], "orientation": {"approach": "down", "jaw_yaw_degrees": yaw}}

        poses, index = [], []
        for yaw in yaws:
            for name, p in (("pick", pick), ("place", place)):
                for h in (0.0, *HOVERS_MM):
                    index.append((yaw, name, h))
                    poses.append({"pose": down(p, p[2] + h, yaw)})
        ok = dict(zip(index, await self._preview(poses)))
        for yaw in yaws:
            if ok[(yaw, "pick", 0.0)] and ok[(yaw, "place", 0.0)]:
                break
        else:
            return None, f"pick {pick} or place {place} is not reachable top-down at any jaw yaw; move the target nearer (r 120-270 mm, low z)"

        def hover(name, p):
            for h in HOVERS_MM:
                if ok[(yaw, name, h)]:
                    return {"goal": down(p, p[2] + h, yaw)}, h
            return {"goal": {"position_mm": [p[0], p[1], p[2] + HOVERS_MM[0]]}}, -HOVERS_MM[0]  # free orientation

        hp, hpz = hover("pick", pick)
        hq, hqz = hover("place", place)
        # The jaw is the slow resource (real arm: 2.4-5.1 s per stroke, force-limited), so: open only part way,
        # skip the open when the jaw is already open, and start it WITH the first move instead of before it.
        try:
            jaw = float((await self.server.arm(self.arm).state()).gripper_opening or 0.0)
        except Exception:
            jaw = 0.0
        open_kw = {} if jaw >= GRIP_OPEN - 0.05 else {"gripper_opening": GRIP_OPEN}
        grasp, drop = {"goal": down(pick, pick[2], yaw)}, {"goal": down(place, place[2], yaw)}
        # Continuous variant: one Ruckig path per move, no settle at the hovers (RUA rejects a waypoint only
        # where every joint stops; the job is then re-sent split, see execute()).
        # Measured on sim: a continuous approach (start -> hover -> grasp) is SLOWER (half accel, 12.6 vs 10.6 s)
        # and often needs a stop at the hover anyway, so only the carry (lift -> over -> down) is continuous.
        self._pp_steps_continuous = [
            {**hp, **open_kw},
            grasp,
            {"gripper_opening": 0.0},
            {**drop, "waypoints": [{"at": hp["goal"]}, {"at": hq["goal"]}]},
            {"gripper_opening": GRIP_RELEASE},
            hq,
        ]
        self._pp_steps_split = [
            {**hp, **open_kw},
            grasp,
            {"gripper_opening": 0.0},
            hp,
            hq,
            drop,
            {"gripper_opening": GRIP_RELEASE},
            hq,
        ]
        steps = self._pp_steps_continuous if PP_CONTINUOUS else self._pp_steps_split
        note = (
            f"pick_and_place plan: pick {pick} place {place} mm, jaw yaw {yaw:.0f}, hover +{abs(hpz):.0f}/+{abs(hqz):.0f} mm"
            + (" (free-orientation hover)" if min(hpz, hqz) < 0 else "")
            + (" [targets clamped to reachable box]" if (c1 or c2) else "")
            + (f" [{a.get('pick_object')} located by table fiducials at {[round(v) for v in located]} mm]" if located else "")
            + (f" NOTE: {self._locate_note}" if self._locate_note else "")
        )
        job = RobotToolCall(call.call_id, "run_job", _cap_speed({"purpose": "pick and place", "steps": steps}))
        return job, note

    @staticmethod
    def _close_index(steps: list[dict]) -> int:
        return next(i for i, st in enumerate(steps) if st.get("gripper_opening") == 0.0 and "goal" not in st)

    async def _look_survey(self, call: RobotToolCall) -> RobotToolResult:
        cams: dict[str, bytes] = {}
        if self.survey_camera is None:  # fixed overview camera only: a sweep shows nothing new
            text = "No arm camera on this robot: the overview image in the observation is the whole view. Decide from it."
            return RobotToolResult(call, text, is_error=False, data={"survey": []})
        arm = self.server.arm(self.arm)
        for label, d in zip(("left", "centre", "right"), SURVEY_PANS):
            j = [HOME_J[0] + self.pan_offset_deg + d, *HOME_J[1:]]
            await arm.run_job([JobMove(goal=JobJointsGoal(joints=[math.radians(v) for v in j]), max_joint_speed=SPEED_CAP)], purpose=f"survey {label}")
            if self.survey_camera:
                try:
                    cams[f"survey_{label}"] = (await self.server.camera_jpeg(self.survey_camera)).jpeg
                except Exception as e:  # flaky cloud camera: keep going
                    cams.pop(f"survey_{label}", None)
                    print(f"survey camera {label}: {e}", file=sys.stderr)
        text = f"Survey done ({', '.join(cams) or 'no images: camera unavailable'}). The arm now looks right of centre."
        return RobotToolResult(call, text, is_error=not cams, data={"survey": list(cams)}, cameras=cams)

    async def execute(self, calls: Sequence[RobotToolCall], wrap=None, *, expected_revision=None, expected_revisions=None):
        t = time.perf_counter()
        spots_ko = load_spots(self.pan_offset_deg)
        for c in calls:
            if c.name == "run_job":
                bad = next((w for p in keepout.positions_in(c.arguments) if (w := keepout.violation(p[0], p[1], spots_ko, self.pan_offset_deg))), None)
                if bad:
                    return [RobotToolResult(cc, bad, is_error=True, data=bad) for cc in calls]
        if not any(c.name in ("pick_and_place", "look_survey") for c in calls):
            capped = [replace(c, arguments=_cap_speed(c.arguments)) if c.name == "run_job" else c for c in calls]
            results = await super().execute(capped, wrap, expected_revision=expected_revision, expected_revisions=expected_revisions)
        else:
            results = []
            for c in calls:  # skills run one at a time, in call order
                if c.name == "look_survey":
                    results.append(await self._look_survey(c))
                elif c.name == "pick_and_place":
                    try:
                        job, note = await self._plan_pick_and_place(c)
                    except Exception as e:
                        job, note = None, (str(e) if ("too close" in str(e) or "point at" in str(e)) else f"pick_and_place arguments invalid: {e}")
                    if job is None:
                        results.append(RobotToolResult(c, note, is_error=True, data=note))
                        continue
                    t_job = time.perf_counter()
                    r = (await super().execute([job], wrap))[0]
                    steps_used = job.arguments["steps"]
                    held = gripper_held(r.data, self._close_index(steps_used)) if r.data else None
                    fail = (r.data or {}).get("phase", {}).get("failure") or {} if isinstance(r.data, dict) else {}
                    if fail.get("stop_required_waypoint_indices") is not None:
                        # RUA wants a stop at a waypoint of step k. Steps before k already ran; continue from k with
                        # every remaining waypoint turned into its own settling step.
                        k = int(fail.get("step", 0))
                        rest = []
                        for st in steps_used[k:]:
                            for w in st.get("waypoints", []):
                                rest.append({"goal": w["at"]})
                            rest.append({key: v for key, v in st.items() if key != "waypoints"})
                        note += f" (step {k} re-sent split: RUA required a stop at waypoint {fail['stop_required_waypoint_indices']})"
                        job = replace(job, arguments=_cap_speed({"purpose": "pick and place (continued)", "steps": rest}))
                        r2 = (await super().execute([job], wrap))[0]
                        if held is None:  # the close step was in the continued part
                            ci = self._close_index(rest) if any(st.get("gripper_opening") == 0.0 and "goal" not in st for st in rest) else None
                            held = gripper_held(r2.data, ci) if ci is not None else None
                        r = r2
                    if self.steps is not None:
                        self.steps.append({"tool": "pick_and_place_job", "ms": round((time.perf_counter() - t_job) * 1000), "note": note[-120:]})
                    results.append(replace(r, call=c, text=f"{note}\n{r.text}"))
                    if (r.data or {}).get("phase", {}).get("state") != "completed":
                        held = None
                    self._pp_held = held
                    if AUTO_FINISH and held and len(calls) == 1:
                        # RUA completes a gripper step on contact; a completed job with contact = object carried.
                        self.finish = FinishArguments(outcome="succeeded", reason="Done, moved it for you.")
                        if self.steps is not None:
                            self.steps.append({"tool": "auto_finish", "gripper": held, "ms": 0})
                else:
                    c2 = replace(c, arguments=_cap_speed(c.arguments)) if c.name == "run_job" else c
                    results.extend(await super().execute([c2], wrap))
        ms = (time.perf_counter() - t) * 1000
        if self.steps is not None:
            for r in results:
                self.steps.append(
                    {
                        "tool": r.call.name,
                        "args": json.dumps(r.call.arguments)[:400],
                        "result": (r.text or "")[:300],
                        "error": bool(r.is_error),
                        "ms": round(ms),
                    }
                )
        return results


SPEED_KEY = "max_joint_speed_degrees_per_second"  # the tool schema's only speed field (model units)
SPEED_CAP_DEG = math.degrees(SPEED_CAP)


def _cap_speed(obj):
    if isinstance(obj, dict):
        out = {k: _cap_speed(v) for k, v in obj.items()}
        if isinstance(out.get(SPEED_KEY), (int, float)):
            out[SPEED_KEY] = min(float(out[SPEED_KEY]), SPEED_CAP_DEG)
        elif "goal" in out:  # a move step without a speed: cap it
            out[SPEED_KEY] = round(SPEED_CAP_DEG, 1)
        return out
    if isinstance(obj, list):
        return [_cap_speed(v) for v in obj]
    return obj


async def arm_ready(client, arm: str, allow_enable: bool) -> str | None:
    """None if the arm can take a task, else a clear reason. Fails fast (2 s)."""
    try:
        async with asyncio.timeout(2.0):
            st = await client.arm(arm).state()
    except TimeoutError:
        return "arm offline: no state within 2 s"
    except Exception as e:  # e.g. HTTP 409 "Waiting for the assigned controller to connect"
        return f"arm offline: {str(e)[:200]}"
    if st.mode in OFFLINE_MODES:
        return f"arm offline: mode {st.mode.value}"
    if st.mode == ArmMode.disabled:
        if not allow_enable:
            return "arm is disabled (motors off); enable it under supervision first"
        r = await client.arm(arm).enable()
        if not getattr(r, "completed", False):
            return f"could not enable the arm: {str(r)[:200]}"
    return None


async def run_task(client, arm: str, cameras: list[str], instruction: str, *, pan_offset_deg: float, allow_enable: bool, item: str | None = None) -> dict:
    """Whole task capped at TASK_TIMEOUT_S: on timeout the task's jobs are cancelled, the arm stops, ok:false."""
    t = time.perf_counter()
    try:
        async with asyncio.timeout(TASK_TIMEOUT_S):
            return await _run_task(client, arm, cameras, instruction, pan_offset_deg=pan_offset_deg, allow_enable=allow_enable, item=item)
    except TimeoutError:
        try:
            await client.arm(arm).stop()
        except Exception as e:
            print(f"timeout stop failed: {e}", file=sys.stderr)
        return {"ok": False, "outcome": "timeout", "summary": f"task timed out after {TASK_TIMEOUT_S:.0f} s; the arm stopped",
                "run_ms": round((time.perf_counter() - t) * 1000), "steps": []}


async def _run_task(client, arm: str, cameras: list[str], instruction: str, *, pan_offset_deg: float, allow_enable: bool, item: str | None = None) -> dict:
    """Run one agent task to completion. Raises CancelledError on /stop (jobs get cancelled)."""
    from openai import AsyncOpenAI

    t_start = time.perf_counter()
    steps: list[dict] = []
    reason = await arm_ready(client, arm, allow_enable)
    if reason:
        return {"ok": False, "summary": reason, "run_ms": round((time.perf_counter() - t_start) * 1000), "steps": steps, "offline": True}
    handoff = handoff_xyz(pan_offset_deg)
    finish = None
    text_out = ""
    turns = 0
    async with agent_task(client, instruction, report_error=lambda m: print(m, file=sys.stderr)) as lifecycle:
        robot = lifecycle.robot_tools(
            CappedTools(client, arm, optional_cameras=cameras).map_tools(filter_job_actions(lambda a: a != "joints"))
        )
        robot.task = lifecycle
        robot.steps = steps
        robot.pan_offset_deg = pan_offset_deg
        robot.survey_camera = next((c for c in cameras if "wrist" in c), None)  # sweeping only helps an arm camera
        robot.overview_camera = next((c for c in cameras if "wrist" not in c), None)
        spots = load_spots(pan_offset_deg)
        topdown_on = TOPDOWN and robot.overview_camera is not None and has_corner_spots(spots)

        direct = direct_route(instruction, spots, item) if DIRECT_SPOTS else None
        if direct is not None:  # hero path: taught spots, no vision, no model turn
            res = (await robot.execute([RobotToolCall(f"direct-{uuid4().hex[:8]}", "pick_and_place", direct)]))[0]
            data = res.data if isinstance(res.data, dict) else {}
            done = data.get("phase", {}).get("state") == "completed"
            held = getattr(robot, "_pp_held", None)
            run_ms = round((time.perf_counter() - t_start) * 1000)
            summary = (
                ("Here you go." if direct["place_spot"] == "HANDOFF" else "Put it back.")
                + ("" if held or not done else " (I didn't feel anything in the gripper, check it.)")
                if done
                else (res.text[:200] if "too close" in res.text else f"Couldn't finish the move: {res.text[:200]}")
            )
            lifecycle.outcome = TaskOutcome("succeeded" if done else "failed")
            lifecycle.detail = summary
            return {"ok": done, "outcome": "succeeded" if done else "failed", "summary": summary, "run_ms": run_ms,
                    "turns": 0, "direct": direct, "held": held, "steps": steps}

        async def prefetch_survey_pose():
            """Move to the survey pose (wrist camera on the table) while the FIRST model call runs."""
            t = time.perf_counter()
            j = [HOME_J[0] + pan_offset_deg, *HOME_J[1:]]
            try:
                await client.arm(arm).run_job([JobMove(goal=JobJointsGoal(joints=[math.radians(v) for v in j]), max_joint_speed=SPEED_CAP)], purpose="survey pose")
            except Exception as e:
                print(f"survey prefetch: {e}", file=sys.stderr)
            steps.append({"tool": "prefetch_survey_pose", "ms": round((time.perf_counter() - t) * 1000)})

        cal = om.load() if (om.load() or {}).get("camera") in cameras else None
        drift = None
        if cal is not None:
            try:  # calibration is only valid while the overview camera has not moved
                drift = om.drift((await client.camera_jpeg(cal["camera"])).jpeg)
            except Exception as e:
                drift = {"error": str(e)[:120]}
            steps.append({"tool": "camera_drift", "result": drift, "ms": 0})
            if drift and drift.get("moved"):
                cal = None  # stale: fall back to mm estimates, and say so in the result
        t_pre = time.perf_counter()
        context = await robot.context()
        steps.append({"tool": "setup", "ms": round((time.perf_counter() - t_pre) * 1000)})
        prefetch: asyncio.Task | None = None
        instructions = (
            safety_prompt(handoff, pan_offset_deg, spots, topdown=topdown_on)
            + " Pose targets are in the server world frame (mm in tool arguments). The loop supplies arm state and camera "
            "images after every action batch. Call finish alone to report the outcome. "
            + (
                f"The {cal['camera']} image is CALIBRATED: a yellow pixel ruler on its edges and a cyan robot grid "
                "(labels are x,y in mm, 50 mm spacing). For pick_and_place PREFER pick_px/place_px: point at the "
                "object's centre and the drop spot in that image's pixels, and give object_height_mm. "
                if cal is not None
                else ""
            )
            + spots_prompt(spots)
            + "Robot context: " + json.dumps(context)
        )
        tools = OpenAIRobotTools(robot)
        pending = [{"role": "user", "content": instruction}]
        prev_id = None
        revisions: Mapping[str, int] | None = None
        cache_key = f"clamp-task-{uuid4()}"
        async with AsyncOpenAI(api_key=openai_key(), timeout=25, max_retries=1) as oai:
            while turns < MAX_TURNS:
                turns += 1
                if revisions is None or await robot.observation_is_stale(revisions):
                    obs = await tools.observe(wait_for_recovery=False)
                    if topdown_on:
                        await rectify_messages(robot, [obs.message], spots, steps)
                    else:
                        om.overlay_messages(cal, [obs.message])
                    pending.append(obs.message)
                    revisions = obs.revisions
                if turns == 1 and PREFETCH and robot.survey_camera is not None:  # survey pose only helps a wrist cam
                    # Arm rests at the survey pose after gestures, so turn-1 images usually already show the
                    # table; the move only re-centres it and overlaps the first model call (no added latency).
                    prefetch = asyncio.create_task(prefetch_survey_pose())
                t = time.perf_counter()
                response = await oai.responses.create(
                    model=MODEL,
                    instructions=instructions,
                    tools=tools.tools,
                    input=pending,
                    previous_response_id=prev_id,
                    store=True,
                    prompt_cache_key=cache_key,
                    reasoning={"effort": REASONING_EFFORT},
                )
                model_ms = round((time.perf_counter() - t) * 1000)
                if response.status != "completed":
                    raise RuntimeError(f"OpenAI response {response.status}: {response.incomplete_details or response.error}")
                steps.append({"tool": "model", "turn": turns, "ms": model_ms, "calls": [c.name for c in tools.tool_calls(response)]})
                if prefetch is not None:
                    t_wait = time.perf_counter()
                    try:  # never run model tools while our own prefetch move holds the arm
                        await asyncio.wait_for(prefetch, 8.0)
                    except TimeoutError:
                        steps.append({"tool": "prefetch_timeout", "ms": 8000})
                    prefetch = None
                    steps.append({"tool": "prefetch_wait_after_model", "ms": round((time.perf_counter() - t_wait) * 1000)})
                    # Our own move changed the arm; the targets the model chose are base-frame, not pose-relative.
                    st = await client.arm(arm).state()
                    revisions = {**(revisions or {}), arm: st.revision}
                turn = await tools.execute(response, expected_revisions=revisions, include_model_output=False)
                prev_id = response.id
                pending = (await rectify_messages(robot, list(turn.messages), spots, steps)) if topdown_on else om.overlay_messages(cal, list(turn.messages))
                text_out = response.output_text or text_out
                if robot.finish is not None:
                    finish = robot.finish
                    break
                if must_stop_after_tools(turn.results) or not turn.results:
                    break
                revisions = next_observation_revisions(revisions, turn.results)
        if finish is not None:
            lifecycle.outcome = TaskOutcome(finish.outcome)
            lifecycle.detail = finish.reason
    run_ms = round((time.perf_counter() - t_start) * 1000)
    if finish is not None:
        out = {"ok": finish.outcome == "succeeded", "outcome": finish.outcome, "summary": finish.reason, "run_ms": run_ms, "turns": turns, "steps": steps}
        if drift and drift.get("moved"):
            out["warning"] = f"overview camera moved since calibration (shift {drift.get('shift_px')} px): pixel picks disabled, re-run calibrate_overview.py"
        return out
    summary = text_out or ("turn limit reached" if turns >= MAX_TURNS else "stopped after a fault or uncertain outcome")
    return {"ok": False, "outcome": "unknown", "summary": summary[:400], "run_ms": run_ms, "turns": turns, "steps": steps}

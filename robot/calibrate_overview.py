"""Overview-camera calibration: table-plane homography robot XY (mm) <-> overview pixels.

  collect: move the tool to a grid of points at a fixed low height, snapshot the overview camera at each,
           record the MEASURED tool position, write points.json + images (with a labelled pixel grid).
  auto:    sim only: fill pixels by finding the white tool-point marker the MuJoCo scene draws.
  fit:     fit the homography from points.json (pixels filled in), report reprojection error, write
           robot/overview_calib.json (used by task_agent).

  uv run --project ~/Projects/rua --locked python robot/calibrate_overview.py collect --target sim
  uv run --project ~/Projects/rua --locked python robot/calibrate_overview.py auto  WORKDIR
  uv run --project ~/Projects/rua --locked python robot/calibrate_overview.py fit   WORKDIR

Cloud motion needs RUA_CLOUD_MOTION_SUPERVISED=yes AND --go (a human at the arm). Pause the director first
(POST /api/director/pause) so gestures don't fight the calibration moves.
"""

import argparse
import asyncio
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from hebbian_rua import RuaClient
from hebbian_rua.client.contract.server_api import GraspOrientation, Job, JobJointsGoal, JobMove, JobPoseGoal, JobStep, NamedApproach

SIM_URL = "http://127.0.0.1:8792"
CLOUD_URL = "https://api.hebbianrobotics.com"
CLOUD_ROBOT = "945a9ed8-bf27-4790-9c84-63fead891cc2"
HOME_J = [0.0, -64.0, 20.0, 85.0, -92.0]
OUT = Path(__file__).with_name("overview_calib.json")


def grid_points(pan_offset_deg: float, radii=(160.0, 230.0), angles=(-35.0, 0.0, 35.0)) -> list[list[float]]:
    pts = []
    for r in radii:
        for a in angles:
            t = math.radians(pan_offset_deg + a)
            pts.append([round(r * math.cos(t), 1), round(r * math.sin(t), 1)])
    return pts


def draw_px_grid(src: Path, dst: Path, step=50):
    im = Image.open(src).convert("RGB")
    d = ImageDraw.Draw(im)
    w, h = im.size
    for x in range(0, w, step):
        d.line([(x, 0), (x, h)], fill=(255, 0, 255) if x % 200 == 0 else (120, 0, 120), width=1)
        if x % 100 == 0:
            d.text((x + 2, 2), str(x), fill=(255, 255, 0))
    for y in range(0, h, step):
        d.line([(0, y), (w, y)], fill=(255, 0, 255) if y % 200 == 0 else (120, 0, 120), width=1)
        if y % 100 == 0:
            d.text((2, y + 2), str(y), fill=(255, 255, 0))
    im.save(dst, quality=90)


async def collect(args):
    cloud = args.target == "cloud"
    if cloud and not (os.environ.get("RUA_CLOUD_MOTION_SUPERVISED") == "yes" and args.go):
        raise SystemExit("cloud calibration moves the REAL arm: needs RUA_CLOUD_MOTION_SUPERVISED=yes and --go")
    work = Path(args.workdir or tempfile.mkdtemp(prefix="overview-calib-"))
    work.mkdir(parents=True, exist_ok=True)
    if cloud:
        tok = json.load(open(os.path.expanduser("~/.config/rua/cloud-session.json")))["access_token"]
        client = RuaClient(CLOUD_URL, robot=CLOUD_ROBOT, bearer_token=tok)
    else:
        client = RuaClient(SIM_URL)
    arm, cam, z = args.arm, args.camera, args.z_mm
    pts = json.loads(args.points) if args.points else grid_points(args.pan_offset)
    rows = []
    async with client as c:
        await c.connect_to_robot("overview-calibration", record=cloud)
        a = c.arm(arm)

        async def move_pose(x, y):
            goal = JobPoseGoal(position=[x / 1000, y / 1000, z / 1000], orientation=GraspOrientation(approach=NamedApproach.down, jaw_yaw_radians=math.pi / 2))
            return await a.run_job([JobMove(goal=goal, max_joint_speed=args.speed)], purpose="overview calibration point")

        async def home():
            j = [HOME_J[0] + args.pan_offset, *HOME_J[1:]]
            await a.run_job([JobMove(goal=JobJointsGoal(joints=[math.radians(v) for v in j]), max_joint_speed=args.speed)], purpose="calibration home")

        await home()
        (work / "home.jpg").write_bytes((await c.camera_jpeg(cam)).jpeg)
        for i, (x, y) in enumerate(pts):
            r = await move_pose(x, y)
            state = str(getattr(r.phase, "state", r.phase))
            await asyncio.sleep(0.4)  # settle + a fresh frame
            st = await a.state()
            meas = [round(v * 1000, 1) for v in st.tool.position]
            img = work / f"p{i}.jpg"
            img.write_bytes((await c.camera_jpeg(cam)).jpeg)
            draw_px_grid(img, work / f"p{i}_grid.jpg")
            rows.append({"i": i, "target_mm": [x, y, z], "measured_mm": meas, "outcome": state, "image": img.name, "px": None})
            print(f"p{i} target {[x, y, z]} measured {meas} {state}")
        await home()
    (work / "points.json").write_text(json.dumps({"camera": cam, "z_mm": z, "points": rows}, indent=1))
    print("workdir", work)


def _box(a: np.ndarray, r: int) -> np.ndarray:
    """Sum over a (2r+1)^2 window (integral image)."""
    c = np.pad(a.astype(np.int32), ((r + 1, r), (r + 1, r))).cumsum(0).cumsum(1)
    n = 2 * r + 1
    return c[n:, n:] - c[:-n, n:] - c[n:, :-n] + c[:-n, :-n]


def auto(work: Path):
    """Sim only: the MuJoCo scene draws a small white sphere at the tool point. Static white floor lines are
    removed by masking anything white in the arm-at-home frame; the densest remaining white cluster wins."""
    data = json.loads((work / "points.json").read_text())

    def white(path):
        im = np.asarray(Image.open(path).convert("RGB")).astype(int)
        return (im[:, :, 0] > 215) & (im[:, :, 1] > 215) & (im[:, :, 2] > 215)

    static = _box(white(work / "home.jpg"), 2) > 0
    for row in data["points"]:
        cand = white(work / row["image"]) & ~static
        dens = _box(cand, 4)
        if dens.max() < 8:
            print(f"p{row['i']}: no marker found (max density {dens.max()})")
            continue
        y, x = np.unravel_index(np.argmax(dens), dens.shape)
        ys, xs = np.nonzero(cand[max(0, y - 6) : y + 7, max(0, x - 6) : x + 7])
        row["px"] = [round(float(xs.mean() + max(0, x - 6)), 1), round(float(ys.mean() + max(0, y - 6)), 1)]
        print(f"p{row['i']}: px {row['px']} (density {dens.max()})")
    (work / "points.json").write_text(json.dumps(data, indent=1))


def homography(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Normalised DLT: src (N,2) -> dst (N,2)."""

    def norm(p):
        m, s = p.mean(0), np.sqrt(2) / max(1e-9, np.mean(np.linalg.norm(p - p.mean(0), axis=1)))
        return np.array([[s, 0, -s * m[0]], [0, s, -s * m[1]], [0, 0, 1]])

    ts, td = norm(src), norm(dst)
    sh = (ts @ np.c_[src, np.ones(len(src))].T).T
    dh = (td @ np.c_[dst, np.ones(len(dst))].T).T
    rows = []
    for (x, y, _), (u, v, _) in zip(sh, dh):
        rows.append([-x, -y, -1, 0, 0, 0, u * x, u * y, u])
        rows.append([0, 0, 0, -x, -y, -1, v * x, v * y, v])
    _, _, vt = np.linalg.svd(np.array(rows))
    h = vt[-1].reshape(3, 3)
    h = np.linalg.inv(td) @ h @ ts
    return h / h[2, 2]


def apply(h: np.ndarray, pts: np.ndarray) -> np.ndarray:
    q = (h @ np.c_[pts, np.ones(len(pts))].T).T
    return q[:, :2] / q[:, 2:3]


def fit(work: Path):
    data = json.loads((work / "points.json").read_text())
    good = [r for r in data["points"] if r.get("px")]
    if len(good) < 4:
        raise SystemExit(f"need >= 4 points with px, have {len(good)}")
    xy = np.array([r["measured_mm"][:2] for r in good], float)
    uv = np.array([r["px"] for r in good], float)
    h = homography(xy, uv)
    err = np.linalg.norm(apply(h, xy) - uv, axis=1)
    loo = []
    if len(good) >= 5:
        for k in range(len(good)):
            m = np.arange(len(good)) != k
            hk = homography(xy[m], uv[m])
            loo.append(float(np.linalg.norm(apply(hk, xy[k : k + 1]) - uv[k : k + 1])))
    out = {
        "camera": data["camera"],
        "z_plane_mm": data["z_mm"],
        "H_mm_to_px": h.tolist(),
        "H_px_to_mm": np.linalg.inv(h).tolist(),
        "rms_px": round(float(np.sqrt((err**2).mean())), 2),
        "max_px": round(float(err.max()), 2),
        "leave_one_out_px": [round(v, 1) for v in loo],
        "n_points": len(good),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps({k: v for k, v in out.items() if not k.startswith("H_")}))
    print("wrote", OUT)


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--target", choices=["sim", "cloud"], default="sim")
    c.add_argument("--go", action="store_true")
    c.add_argument("--arm", default=os.environ.get("RUA_ARM", "arm"))
    c.add_argument("--camera", default=None)
    c.add_argument("--z-mm", type=float, default=30.0)
    c.add_argument("--speed", type=float, default=0.35)
    c.add_argument("--pan-offset", type=float, default=float(os.environ.get("GESTURE_PAN_OFFSET_DEG", "0")))
    c.add_argument("--points", default=None, help='JSON list of [x_mm, y_mm]; default 2x3 grid around the user direction')
    c.add_argument("--workdir", default=None)
    for name in ("auto", "fit"):
        s = sub.add_parser(name)
        s.add_argument("workdir")
    args = p.parse_args()
    if args.cmd == "collect":
        args.camera = args.camera or ("overview" if args.target == "cloud" else "sim_overview")
        asyncio.run(collect(args))
    elif args.cmd == "auto":
        auto(Path(args.workdir))
    else:
        fit(Path(args.workdir))


if __name__ == "__main__":
    sys.exit(main())

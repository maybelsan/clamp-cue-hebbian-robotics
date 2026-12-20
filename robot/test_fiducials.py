#!/usr/bin/env python3
"""Synthetic tests for robot/fiducials.py (plain asserts, no pytest).

A pinhole camera at a random oblique pose renders a table with 4 corner fiducials at taught spots C1..C4 and one
raised prop (fiducial on its top face, height 0..80 mm). locate() must recover the prop within 5 mm.

  uv run --no-project --with opencv-contrib-python-headless --with numpy python robot/test_fiducials.py
"""

import math
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import fiducials as F  # noqa: E402

W, H = 1280, 720
CORNERS = {1: (140.0, 170.0), 2: (360.0, 140.0), 3: (330.0, -180.0), 4: (120.0, -130.0)}  # irregular on purpose
SPOTS = {"spots": {f"C{k}": {"xyz_mm": [x, y, 25.0]} for k, (x, y) in CORNERS.items()}, "target": "sim"}
XR, YR, S = (0.0, 450.0), (-300.0, 300.0), 3.0  # canvas mm range, px/mm
BGR = {"yellow": (90, 240, 250), "pink": (180, 80, 240), "blue": (200, 120, 40)}


def camera(rng, el_deg=(35, 70)):
    f = rng.uniform(800, 1100)
    K = np.array([[f, 0, W / 2], [0, f, H / 2], [0, 0, 1]])
    tgt = np.array([240.0, 0.0, 0.0]) + rng.uniform(-30, 30, 3) * [1, 1, 0]
    az, el, dist = rng.uniform(0, 2 * math.pi), math.radians(rng.uniform(*el_deg)), rng.uniform(700, 950)
    C = tgt + dist * np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)])
    z = (tgt - C) / np.linalg.norm(tgt - C)
    x = np.cross(z, [0, 0, 1.0])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    roll = math.radians(rng.uniform(-15, 15))
    x, y = math.cos(roll) * x + math.sin(roll) * y, -math.sin(roll) * x + math.cos(roll) * y
    R = np.array([x, y, z])
    return K, R, -R @ C


def plane_h(K, R, t, h):
    """table (X, Y) at height h mm -> image px."""
    return K @ np.column_stack([R[:, 0], R[:, 1], h * R[:, 2] + t])


def patch_aruco(mid, px=200):
    m = F.cv2.aruco.generateImageMarker(F.cv2.aruco.getPredefinedDictionary(F.ARUCO_DICT), mid, px, borderBits=1)
    q = px // 4  # white quiet zone (marker = 40 mm of a 60 mm patch)
    return cv2.cvtColor(cv2.copyMakeBorder(m, q, q, q, q, cv2.BORDER_CONSTANT, value=255), cv2.COLOR_GRAY2BGR), 60.0


def patch_color(name, px=200):
    return np.full((px, px, 3), BGR[name], np.uint8), (76.0 if name == "yellow" else 60.0)


def patch_to_mm(patch, size_mm, center, ang):
    """3x3: patch px -> table mm (patch centred at center, rotated ang)."""
    n = patch.shape[0]
    s = size_mm / n
    c, si = math.cos(ang), math.sin(ang)
    A = np.array([[c * s, si * s, 0], [si * s, -c * s, 0], [0, 0, 1]])  # paper seen from above: px->mm flips handedness
    A[:2, 2] = np.array(center) - A[:2, :2] @ [n / 2, n / 2]
    return A


def composite(dst, patch, M, size):
    warped = cv2.warpPerspective(patch, M, size, flags=cv2.INTER_LINEAR)
    mask = cv2.warpPerspective(np.full(patch.shape[:2], 255, np.uint8), M, size)
    dst[mask > 128] = warped[mask > 128]


def scene(seed, kind, el_deg=(35, 70), table=(150, 160, 170), prop_xy=None):
    rng = np.random.default_rng(seed)
    for _ in range(50):
        K, R, t = camera(rng, el_deg)
        H0 = plane_h(K, R, t, 0)
        pts = F.apply_h(H0, list(CORNERS.values()))
        if (pts[:, 0] > 60).all() and (pts[:, 0] < W - 60).all() and (pts[:, 1] > 60).all() and (pts[:, 1] < H - 60).all():
            break
    else:
        raise RuntimeError("no camera pose sees all corners")
    cw, ch = int((XR[1] - XR[0]) * S), int((YR[1] - YR[0]) * S)
    canvas = np.clip(np.array(table) + rng.normal(0, 8, (ch, cw, 3)), 0, 255).astype(np.uint8)
    mm2c = np.array([[S, 0, -XR[0] * S], [0, S, -YR[0] * S], [0, 0, 1]])  # canvas col = X, row = Y
    for k, xy in CORNERS.items():
        p, size = patch_aruco(k - 1) if kind == "aruco" else patch_color("yellow")
        composite(canvas, p, mm2c @ patch_to_mm(p, size, xy, rng.uniform(0, 2 * math.pi)), (cw, ch))
    img = cv2.warpPerspective(canvas, H0 @ np.linalg.inv(mm2c), (W, H), borderValue=(70, 75, 80))
    prop = np.array([rng.uniform(190, 300), rng.uniform(-70, 70)])
    hmm = float(rng.uniform(0, 80))
    if prop_xy is not None:
        prop = np.array(prop_xy, float)
    top, size = patch_aruco(10) if kind == "aruco" else patch_color("pink")
    Mtop = plane_h(K, R, t, hmm) @ patch_to_mm(top, size, prop, rng.uniform(0, 2 * math.pi))
    if hmm > 1:  # box body: a darker silhouette between table footprint and top face
        sq = np.array([[0, 0], [200, 0], [200, 200], [0, 200]], float)
        foot = F.apply_h(H0 @ patch_to_mm(top, size, prop, 0), sq)
        topq = F.apply_h(plane_h(K, R, t, hmm) @ patch_to_mm(top, size, prop, 0), sq)
        cv2.fillConvexPoly(img, cv2.convexHull(np.int32(np.r_[foot, topq])), (60, 90, 120))
    composite(img, top, Mtop, (W, H))
    img = cv2.GaussianBlur(img, (3, 3), 0.8)
    img = np.clip(img + rng.normal(0, 3, img.shape), 0, 255).astype(np.uint8)
    jpeg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()
    return jpeg, prop, hmm


def run(kind, n=25, max_mm=5.0, mean_mm=2.0, label="", max_refused=0.1, **kw):
    errs, flat_errs, occluded, three = [], [], 0, 0
    for seed in range(n):
        jpeg, prop, hmm = scene(seed, kind, **kw)
        r = F.locate(jpeg, SPOTS, [{"name": "box_a", "height_mm": hmm}], mode=kind, target="sim")
        three += len(r["corners_found"]) == 3
        if not r["ok"]:  # prop hides corners from this viewpoint: must be reported, not guessed
            assert r["warnings"], (kind, seed, r)
            occluded += 1
            continue
        assert r["ok"], (kind, seed, r["warnings"], r["corners_found"], r.get("homography_rms_mm"))
        o = r["objects"].get("box_a")
        assert o, (kind, seed, "box_a not found", r["warnings"])
        e = math.dist(o["xyz_mm"][:2], prop)
        assert abs(o["xyz_mm"][2] - hmm / 2) < 0.06
        r0 = F.locate(jpeg, SPOTS, [{"name": "box_a", "height_mm": 0}], mode=kind, target="sim")
        flat_errs.append(math.dist(r0["objects"]["box_a"]["xyz_mm"][:2], prop))
        errs.append(e)
        assert e < max_mm, (kind, seed, round(e, 2), o, prop, hmm, r["camera"])
    assert occluded <= int(n * max_refused), (kind, "too many scenes not located", occluded)
    assert np.mean(errs) < mean_mm, (kind, np.mean(errs))
    print(f"{kind}{label}: {len(errs)}/{n} scenes located ({three} with a corner hidden by the prop; {occluded} refused ok=False), prop xy error mean {np.mean(errs):.2f} mm, max {np.max(errs):.2f} mm "
          f"(without parallax fix: mean {np.mean(flat_errs):.1f}, max {np.max(flat_errs):.1f} mm)")
    return errs


def test_rectify():
    jpeg, _, _ = scene(3, "aruco")
    r = F.locate(jpeg, SPOTS, ["box_a"], debug=True, target="sim")
    img = cv2.imdecode(np.frombuffer(F.rectify(jpeg, r["H_px_to_mm"]), np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[:2] == (int(450 * 2), int(600 * 2)), img.shape
    assert r["debug_jpeg"][:2] == b"\xff\xd8" and r["annotated_jpeg"][:2] == b"\xff\xd8"
    # rect px of a known mm point maps back
    q = F.rect_matrix(F.X_RANGE, F.Y_RANGE, 2.0) @ [200, 50, 1]
    assert np.allclose(F.rect_px_to_mm(q[0], q[1]), [200, 50])
    print("rectify: ok")


def test_corner_spots():
    file_style = {"cloud": {"C1": {"xyz_mm": [1, 2, 3]}, "PICK": {"xyz_mm": [0, 0, 0]}}, "sim": {}}
    assert F.corner_spots(file_style, "cloud") == {1: (1.0, 2.0)}
    assert F.corner_spots(SPOTS) == {k: v for k, v in CORNERS.items()}
    assert not F.locate(scene(0, "aruco")[0], {"spots": {}}, ["box_a"])["ok"]
    print("spots parsing: ok")


if __name__ == "__main__":
    test_corner_spots()
    test_rectify()
    run("aruco")
    run("color", max_mm=8.0, mean_mm=2.5)  # Post-it centres/edges are softer than ArUco corners: 1-2/25 scenes 5-6 mm
    WOOD = (31, 114, 170)  # the demo table: HSV ~(18, 210, 170), next to yellow
    # stress: low handheld camera (tall props hide a far corner in ~half the views) on the wooden table
    run("aruco", max_mm=6.0, label=" low camera 18-35 deg, wood", el_deg=(18, 35), table=WOOD)
    run("color", max_mm=10.0, mean_mm=4.0, max_refused=0.4, label=" low camera 18-35 deg, wood", el_deg=(18, 35), table=WOOD)
    print("ALL PASS")

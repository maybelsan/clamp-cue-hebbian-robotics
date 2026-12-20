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


def patch_aruco(mid, px=200, dict_name="4X4_50"):
    d = F.cv2.aruco.getPredefinedDictionary(getattr(F.cv2.aruco, "DICT_" + dict_name))
    m = F.cv2.aruco.generateImageMarker(d, mid, px, borderBits=1)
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
        p, size = patch_aruco(k) if kind == "aruco" else patch_color("yellow")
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
        r = F.locate(jpeg, SPOTS, [{"name": "box_a", "height_mm": hmm}], mode=kind, target="sim", marker_mm=40.0)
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
        r0 = F.locate(jpeg, SPOTS, [{"name": "box_a", "height_mm": 0}], mode=kind, target="sim", marker_mm=40.0)
        flat_errs.append(math.dist(r0["objects"]["box_a"]["xyz_mm"][:2], prop))
        errs.append(e)
        assert e < max_mm, (kind, seed, round(e, 2), o, prop, hmm, r["camera"])
    assert occluded <= int(n * max_refused), (kind, "too many scenes not located", occluded)
    assert np.mean(errs) < mean_mm, (kind, np.mean(errs))
    print(f"{kind}{label}: {len(errs)}/{n} scenes located ({three} with a corner hidden by the prop; {occluded} refused ok=False), prop xy error mean {np.mean(errs):.2f} mm, max {np.max(errs):.2f} mm "
          f"(without parallax fix: mean {np.mean(flat_errs):.1f}, max {np.max(flat_errs):.1f} mm)")
    return errs


def patch_handmade(rng, px=200):
    """Black square with 3 random light cells: not a valid code in any dictionary (like the cup's)."""
    m = np.zeros((px, px), np.uint8)
    c = px // 6
    for _ in range(3):
        i, j = rng.integers(1, 4, 2)
        m[i * c + c // 4: (i + 1) * c + c // 2, j * c + c // 4: (j + 1) * c - c // 6] = 230
    q = px // 4
    return cv2.cvtColor(cv2.copyMakeBorder(m, q, q, q, q, cv2.BORDER_CONSTANT, value=255), cv2.COLOR_GRAY2BGR)


def scene_side(seed, corner_dict="APRILTAG_36h11", handmade=False, el_deg=(25, 60)):
    """Corners in another dictionary; prop = box with a marker on its camera-facing VERTICAL side."""
    rng = np.random.default_rng(1000 + seed)
    for _ in range(50):
        K, R, t = camera(rng, el_deg)
        H0 = plane_h(K, R, t, 0)
        pts = F.apply_h(H0, list(CORNERS.values()))
        if (pts[:, 0] > 60).all() and (pts[:, 0] < W - 60).all() and (pts[:, 1] > 60).all() and (pts[:, 1] < H - 60).all():
            break
    cw, ch = int((XR[1] - XR[0]) * S), int((YR[1] - YR[0]) * S)
    canvas = np.clip(np.array((31, 114, 170)) + rng.normal(0, 8, (ch, cw, 3)), 0, 255).astype(np.uint8)
    mm2c = np.array([[S, 0, -XR[0] * S], [0, S, -YR[0] * S], [0, 0, 1]])
    for k, xy in CORNERS.items():
        p, size = patch_aruco(k, dict_name=corner_dict)
        composite(canvas, p, mm2c @ patch_to_mm(p, size, xy, rng.uniform(0, 2 * math.pi)), (cw, ch))
    img = cv2.warpPerspective(canvas, H0 @ np.linalg.inv(mm2c), (W, H), borderValue=(70, 75, 80))
    C = -R.T @ t
    prop = np.array([rng.uniform(200, 290), rng.uniform(-60, 60)])
    yaw = rng.uniform(-0.5, 0.5)
    n = (C[:2] - prop) / np.linalg.norm(C[:2] - prop)
    n = np.array([[math.cos(yaw), -math.sin(yaw)], [math.sin(yaw), math.cos(yaw)]]) @ n
    n3, ez = np.array([n[0], n[1], 0.0]), np.array([0, 0, 1.0])
    u = np.cross(-n3, ez)
    depth, width, hb, s_mm, zb = rng.uniform(40, 90), rng.uniform(70, 100), rng.uniform(100, 140), 50.0, rng.uniform(15, 40)
    box = [np.r_[prop, 0] + a * n3 * depth / 2 + b * u * width / 2 + z * ez for a in (-1, 1) for b in (-1, 1) for z in (0, hb)]
    bp = np.array([(K @ (R @ P + t))[:2] / (K @ (R @ P + t))[2] for P in box])
    cv2.fillConvexPoly(img, cv2.convexHull(np.int32(bp)), (200, 205, 210))
    patch = patch_handmade(rng) if handmade else patch_aruco(12)[0]
    N, tot = patch.shape[0], s_mm * 1.5
    base = np.r_[prop, 0] + n3 * depth / 2
    G = K @ np.column_stack([R @ u, R @ ez, R @ base + t])
    A = np.array([[tot / N, 0, -tot / 2], [0, -tot / N, zb - s_mm * 0.25 + tot], [0, 0, 1]])
    composite(img, patch, G @ A, (W, H))
    img = np.clip(cv2.GaussianBlur(img, (3, 3), 0.8) + rng.normal(0, 3, img.shape), 0, 255).astype(np.uint8)
    spec = {"name": "box_side", "mount": "side", "size_mm": s_mm, "depth_mm": depth, "height_mm": hb}
    spec.update({"square": "dark"} if handmade else {"aruco": 12})
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes(), prop, spec, zb


def test_side(handmade, n=20, max_mm=20.0, mean_mm=5.0):
    errs, zerr = [], []
    for seed in range(n):
        jpeg, prop, spec, zb = scene_side(seed, handmade=handmade)
        r = F.locate(jpeg, SPOTS, [spec], target="sim", marker_mm=40.0)
        assert r["ok"] and r.get("corner_dict") == "APRILTAG_36h11", (seed, r["warnings"], r.get("corner_dict"), r["markers"])
        o = r["objects"].get("box_side")
        assert o, (seed, "side prop not found", r["markers"], r["warnings"])
        errs.append(math.dist(o["xyz_mm"][:2], prop))
        zerr.append(abs(o["marker_bottom_z_mm"] - zb))
        assert errs[-1] < max_mm, (seed, round(errs[-1], 2), o, prop)
    assert np.mean(errs) < mean_mm, np.mean(errs)
    print(f"side-mounted {'hand-made square' if handmade else 'ArUco 4x4 id 12'} on a box, corners in AprilTag 36h11: "
          f"{n}/{n}, centre xy error mean {np.mean(errs):.2f} mm, max {np.max(errs):.2f} mm; "
          f"marker bottom height error mean {np.mean(zerr):.1f} mm")


def test_prop_mapping():
    assert F.parse_prop("cup=apriltag36h11:3") == {"name": "cup", "aruco": 3, "dict": "APRILTAG_36h11"}
    assert F.parse_prop("cup=DICT_4X4_50:10/side") == {"name": "cup", "aruco": 10, "dict": "4X4_50", "mount": "side"}
    assert F.parse_prop("x=7x7_50:2")["dict"] == "7X7_50"  # outside the default list: added to detection
    assert F.parse_prop("cup=dark/side") == {"name": "cup", "square": "dark", "mount": "side"}
    assert F.parse_prop("cup=:3") == {"name": "cup", "aruco": 3}
    jpeg, prop, spec, _ = scene_side(0)  # corners AprilTag 36h11, prop = 4x4_50 id 12 on a box side
    sp = F.parse_prop("crate=4x4_50:12/side")
    sp.update(size_mm=spec["size_mm"], depth_mm=spec["depth_mm"], height_mm=spec["height_mm"])
    r = F.locate(jpeg, SPOTS, [sp], target="sim", dicts=("APRILTAG_36h11",), marker_mm=40.0)  # 4x4_50 via mapping
    o = r["objects"]["crate"]
    assert o["source"] == "4X4_50:12" and math.dist(o["xyz_mm"][:2], prop) < 5, o
    print("prop mapping (name=DICT:ID[/side]): ok")


def test_id_convention_unknown_size():
    """Hand-drawn corners: marker id k = spot Ck, size unknown (measured). 4 corners -> homography; only C1-C3 ->
    homography from the 3 markers' common square size, or (squares unusable) affine fallback, warned, confidence x0.6."""
    e4, e3, ea, sz = [], [], [], []
    for seed in range(15):
        jpeg, prop, hmm = scene(seed, "aruco", el_deg=(60, 85))  # camera now points down at the table
        r = F.locate(jpeg, SPOTS, [{"name": "box_a", "height_mm": hmm}], target="sim")  # marker_mm unknown
        if len(r["corners_found"]) == 4:
            assert r["ok"] and r["fit"] == "homography", r["warnings"]
            e4.append(math.dist(r["objects"]["box_a"]["xyz_mm"][:2], prop))
            sz.append(r["corner_marker_mm"])
        three = {"spots": {k: v for k, v in SPOTS["spots"].items() if k != "C4"}}
        r3 = F.locate(jpeg, three, [{"name": "box_a", "height_mm": hmm}], target="sim")
        assert r3["ok"] and r3["fit"] == "homography", r3["warnings"]
        e3.append(math.dist(r3["objects"]["box_a"]["xyz_mm"][:2], prop))
        # squares unusable (e.g. sloppy hand-drawn shapes): affine fallback
        orig = F.refine_with_squares
        F.refine_with_squares = lambda H, *a, **k: np.diag([1.0, 1.2, 1.0]) @ H  # distorted squares
        ra = F.locate(jpeg, three, [{"name": "box_a", "height_mm": hmm}], target="sim")
        F.refine_with_squares = orig
        assert ra["ok"] and ra["fit"] == "affine" and any("AFFINE" in w for w in ra["warnings"]), ra["warnings"]
        assert ra["objects"]["box_a"]["confidence"] <= 0.6, ra["objects"]["box_a"]
        ea.append(math.dist(ra["objects"]["box_a"]["xyz_mm"][:2], prop))
    assert e4 and max(e4) < 5.0, e4
    print(f"id k = Ck, hand-drawn (size unknown, measured {np.mean(sz):.1f} mm vs true 40), top-down camera 60-85 deg: "
          f"4 corners homography mean {np.mean(e4):.2f} / max {max(e4):.2f} mm; "
          f"3 corners (C4 untaught) mean {np.mean(e3):.2f} / max {max(e3):.2f} mm; "
          f"forced affine fallback mean {np.mean(ea):.1f} / max {max(ea):.1f} mm (warned, confidence <= 0.6)")
    assert max(e3) < 5.0, e3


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
    test_prop_mapping()
    test_id_convention_unknown_size()
    test_rectify()
    run("aruco")
    run("color", max_mm=8.0, mean_mm=2.5)  # Post-it centres/edges are softer than ArUco corners: 1-2/25 scenes 5-6 mm
    WOOD = (31, 114, 170)  # the demo table: HSV ~(18, 210, 170), next to yellow
    # stress: low handheld camera (tall props hide a far corner in ~half the views) on the wooden table
    run("aruco", max_mm=6.0, label=" low camera 18-35 deg, wood", el_deg=(18, 35), table=WOOD)
    run("color", max_mm=10.0, mean_mm=4.0, max_refused=0.4, label=" low camera 18-35 deg, wood", el_deg=(18, 35), table=WOOD)
    test_side(handmade=False)
    test_side(handmade=True)
    print("ALL PASS")

#!/usr/bin/env python3
"""Fiducial table-plane localisation: METRIC prop positions in the robot frame from the handheld overview camera.

The VLM decides WHAT to pick; this decides WHERE (mm, robot frame: +X forward, +Y left, +Z up, table Z=0).
Self-calibrating per frame, so a moving camera is fine:
  1. 4 fiducials lie flat on the table at TAUGHT spots C1..C4 (teach each by moving the gripper tool point over
     the fiducial's centre; only the taught X,Y are used, table = Z 0).
  2. Every frame: find them -> homography image px -> table plane mm.
  3. Find each prop's fiducial (ArUco id or coloured blob, on the prop's TOP face) -> map its pixel -> mm, with a
     parallax fix for the prop's height (camera centre recovered from the homography) -> z = table + height/2.
Fiducials are auto-detected: ArUco DICT_4X4_50 (marker id k = spot Ck, e.g. ids 1-3 = C1-C3; 10 = box_a, 11 = snack), else
coloured Post-its (corners yellow, props another colour).

  W="uv run --no-project --with opencv-contrib-python-headless --with numpy python"
  $W robot/fiducials.py --camera overview --spots http://127.0.0.1:8799/spots
  $W robot/fiducials.py --image frame.jpg --spots robot/spots.json --target cloud
  $W robot/fiducials.py --make-markers DIR        # printable A4 sheets, 40 mm markers, 300 dpi
  $W robot/test_fiducials.py                      # synthetic tests

Read-only: never moves the arm. Frames can show people: the CLI keeps them in a mktemp dir (delete after).
"""

import argparse
import itertools
import json
import math
import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

import cv2
import numpy as np

ARUCO_DICT = cv2.aruco.DICT_4X4_50  # the sheets --make-markers prints
# Tried in this order; corner marker id k = taught spot Ck, from the first dict that shows >= 3 of them. 16h5 is last: it false-fires.
ARUCO_DICTS = ("4X4_50", "5X5_100", "6X6_250", "APRILTAG_36h11", "APRILTAG_25h9", "APRILTAG_16h5")
MARKER_MM = 40.0  # printed black-square side of every ArUco marker
POSTIT_MM = 76.0  # standard square Post-it side (size check only)
DEFAULT_PROPS = {  # top-face fiducial of each prop; height = prop height (fiducial sits on top)
    "box_a": {"aruco": 10, "color": "pink", "height_mm": 50.0},
    "snack": {"aruco": 11, "color": "blue", "height_mm": 30.0},
    # marker on the SIDE of a paper cup. Decoded if it is a real ArUco/AprilTag (set aruco/dict); else the
    # largest black square with light cells in the frame. Sizes are guesses: measure them.
    "cup": {"square": "dark", "mount": "side", "size_mm": 60.0, "radius_mm": 38.0, "height_mm": 110.0},
}
COLORS = {  # OpenCV HSV, H 0..179
    "yellow": [((23, 90, 160), (34, 255, 255))],  # Post-it yellow; the wooden demo table is H 18-19, S ~200
    "orange": [((5, 120, 120), (17, 255, 255))],  # collides with the wooden table: avoid
    "pink": [((150, 60, 110), (179, 255, 255)), ((0, 60, 110), (3, 255, 255))],
    "red": [((0, 130, 90), (6, 255, 255)), ((172, 130, 90), (179, 255, 255))],
    "green": [((38, 70, 70), (85, 255, 255))],
    "blue": [((92, 90, 70), (128, 255, 255))],
}
X_RANGE, Y_RANGE = (0.0, 450.0), (-300.0, 300.0)  # default rectified view (mm)


# ---------------------------------------------------------------- geometry

def apply_h(H, pts):
    p = np.asarray(pts, float).reshape(-1, 2)
    q = (H @ np.c_[p, np.ones(len(p))].T).T
    return q[:, :2] / q[:, 2:3]


def quad_center(q):
    """Projective centre of a quad = intersection of its diagonals (exact under perspective, unlike the mean)."""
    q = np.asarray(q, float)
    l1 = np.cross([*q[0], 1], [*q[2], 1])
    l2 = np.cross([*q[1], 1], [*q[3], 1])
    x = np.cross(l1, l2)
    if abs(x[2]) < 1e-9:
        return q.mean(0)
    return x[:2] / x[2]


def fit_h(img_pts, tab_pts):
    """image px -> table mm. 4 pts exact, >4 least squares, 3 affine (degraded)."""
    img_pts, tab_pts = np.float64(img_pts), np.float64(tab_pts)
    n = len(img_pts)
    if n >= 4:
        H, _ = cv2.findHomography(img_pts, tab_pts, 0)
        return H
    if n == 3:
        return np.vstack([cv2.getAffineTransform(np.float32(img_pts), np.float32(tab_pts)), [0, 0, 1]])
    return None


def refine_with_squares(H, centers_img, centers_tab, quads_img, side_mm=None, iters=3):
    """Corner fiducials are squares of known (or common) size centred on the taught spots: snap each mapped quad to
    an exact square (Procrustes rotation) and refit H on centres + 4 corners each. The extra local-foreshortening
    constraints make the camera/focal estimate (and so the prop-height parallax fix) far less noise-sensitive."""
    quads = [np.asarray(q, float) for q in quads_img if q is not None and len(q) == 4]
    if len(quads) < 3:
        return H
    for _ in range(iters):
        img_pts, tab_pts = [np.asarray(centers_img, float)], [np.asarray(centers_tab, float)]
        mapped = [apply_h(H, q) for q in quads]
        sides = [math.sqrt(abs(cv2.contourArea(np.float32(m)))) for m in mapped]
        s = side_mm or float(np.median(sides))
        for q, m, c in zip(quads, mapped, [centers_tab[i] for i in range(len(quads))]):
            d = m - m.mean(0)
            sign = 1 if cv2.contourArea(np.float32(m), True) > 0 else -1
            tmpl = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]], float) * s / 2
            tmpl[:, 1] *= sign
            best = None
            for k in range(4):
                t = np.roll(tmpl, k, 0)
                th = math.atan2(np.sum(t[:, 0] * d[:, 1] - t[:, 1] * d[:, 0]), np.sum(t[:, 0] * d[:, 0] + t[:, 1] * d[:, 1]))
                Rm = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]])
                snap = (Rm @ t.T).T
                e = np.sum((snap - d) ** 2)
                if best is None or e < best[0]:
                    best = (e, snap)
            img_pts.append(q)
            tab_pts.append(np.asarray(c, float) + best[1])
        H2, _ = cv2.findHomography(np.vstack(img_pts), np.vstack(tab_pts), 0)
        if H2 is None:
            break
        H = H2
    return H


def jac_det(H, p):
    """Sign of the local Jacobian of H at p (orientation check)."""
    a, b, c = apply_h(H, [p, (p[0] + 1, p[1]), (p[0], p[1] + 1)])
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def focal_terms(H_t2i, w, h):
    """Two linear constraints on 1/f^2 from a table->image homography (square pixels, centred principal point)."""
    G = np.array([[1, 0, -w / 2], [0, 1, -h / 2], [0, 0, 1]], float) @ H_t2i
    G = G / np.linalg.norm(G)
    (h11, h12, _), (h21, h22, _), (h31, h32, _) = G
    return G, [(h11 * h12 + h21 * h22, h31 * h32), (h11 ** 2 + h21 ** 2 - h12 ** 2 - h22 ** 2, h31 ** 2 - h32 ** 2)]


def focal_inconsistency(H_t2i, w, h):
    """How badly the two focal-length constraints disagree (0 = a physically consistent pinhole camera)."""
    _, eqs = focal_terms(H_t2i, w, h)
    ws = [-b / a for a, b in eqs if abs(a) > 1e-12]
    if len(ws) < 2:
        return 5.0
    if ws[0] <= 0 or ws[1] <= 0:
        return 10.0
    return abs(math.log(ws[0] / ws[1]))


def camera_from_h(H_t2i, w, h, table_pts, focal_px=None):
    """Camera centre (table mm, z up) from the table->image homography. focal_px None = estimate it."""
    G, eqs = focal_terms(H_t2i, w, h)
    assumed = False
    if focal_px is None:
        den = sum(a * a for a, _ in eqs)
        w2 = -sum(a * b for a, b in eqs) / den if den > 0 else -1
        f = 1 / math.sqrt(w2) if w2 > 0 else None
        if f is None or not (0.3 * w < f < 4 * w):  # near fronto-parallel: f unobservable, assume a phone lens
            f, assumed = 0.75 * w, True
    else:
        f = float(focal_px)
    B = np.diag([1 / f, 1 / f, 1.0]) @ G
    lam = 2.0 / (np.linalg.norm(B[:, 0]) + np.linalg.norm(B[:, 1]))
    c = np.mean(table_pts, 0)
    if (B[2] @ [c[0], c[1], 1]) * lam < 0:  # table in front of the camera
        lam = -lam
    r1, r2, t = lam * B[:, 0], lam * B[:, 1], lam * B[:, 2]
    U, _, Vt = np.linalg.svd(np.column_stack([r1, r2, np.cross(r1, r2)]))
    R = U @ Vt
    C = -R.T @ t
    if C[2] <= 1:
        return None
    K = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1.0]])
    return {"f_px": round(f, 1), "f_assumed": assumed, "C_mm": [round(float(v), 1) for v in C], "_K": K, "_R": R, "_t": t}


def lift(p0, cam, height_mm):
    """Table-plane hit p0 of the ray through the fiducial -> the point at height_mm on that ray (parallax fix)."""
    if cam is None or not height_mm:
        return np.asarray(p0, float)
    C = np.asarray(cam["C_mm"], float)
    u = 1 - height_mm / C[2]
    return C[:2] + u * (np.asarray(p0, float) - C[:2])


# ---------------------------------------------------------------- detection

_DETECTORS = {}
STRICT_ONLY = {"APRILTAG_16h5"}  # weakest code: lenient error correction would accept clutter


def _detector(dn, lenient):
    key = (dn, lenient)
    if key not in _DETECTORS:
        params = cv2.aruco.DetectorParameters()
        params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
        if lenient:  # hand-drawn tags (live 15:05: middle table marker only decodes like this)
            params.errorCorrectionRate = 1.0
            params.adaptiveThreshWinSizeMax = 53
        _DETECTORS[key] = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, "DICT_" + dn)), params)
    return _DETECTORS[key]


def detect_markers(gray, dicts=ARUCO_DICTS, retries=True, passes=None):
    """{(dict_name, id): 4x2 corners} over several ArUco/AprilTag dictionaries. Passes, earliest wins per position:
    strict -> lenient (errorCorrectionRate 1.0, adaptiveThreshWinSizeMax 53; not for 16h5) -> CLAHE -> 2x upscale.
    Only DECODED markers count; rejected candidates (e.g. the logo on a USB stick) are never used.
    passes: optional dict filled with {(dict, id): pass name}."""
    imgs = [("raw", gray, 1.0)]
    if retries:
        imgs += [("clahe", cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray), 1.0),
                 ("up2x", cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC), 2.0)]
    out = {}
    for label, im, sc in imgs:
        for lenient in ((False, True) if retries else (False,)):
            for dn in dicts:
                if lenient and dn in STRICT_ONLY:
                    continue
                corners, ids, _ = _detector(dn, lenient).detectMarkers(im)
                if ids is None:
                    continue
                for c, i in zip(corners, ids.flatten()):
                    q = c.reshape(4, 2).astype(np.float64) / sc
                    if (dn, int(i)) in out or any(np.linalg.norm(quad_center(q) - quad_center(o)) < 5 for o in out.values()):
                        continue
                    out[(dn, int(i))] = q
                    if passes is not None:
                        passes[(dn, int(i))] = label + ("+lenient" if lenient else "")
    return out


def detect_aruco(gray, dicts=("4X4_50",)):
    """{id: corners} for one dictionary (back-compat helper)."""
    return {i: q for (d, i), q in detect_markers(gray, dicts).items()}


def find_marker(allm, spec, dicts):
    for dn in ([spec["dict"]] if spec.get("dict") else dicts):
        if (dn, spec["aruco"]) in allm:
            return dn, allm[(dn, spec["aruco"])]
    return None, None


def find_dark_squares(gray, min_area=600, max_area=90000):
    """Undecodable square fiducials (hand-made, or bent round a cup): black quads with 1-8 light cells inside."""
    th = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 51, 10)
    cnts, hier = cv2.findContours(th, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    if hier is None:
        return out
    hier = hier[0]
    for i, c in enumerate(cnts):
        if hier[i][3] != -1:
            continue
        a = cv2.contourArea(c)
        if not (min_area < a < max_area):
            continue
        hull = cv2.convexHull(c)
        q = cv2.approxPolyDP(hull, 0.04 * cv2.arcLength(hull, True), True).reshape(-1, 2)
        if len(q) != 4 or a / max(cv2.contourArea(hull), 1) < 0.8:
            continue
        holes, j = [], hier[i][2]
        while j != -1:
            ha = cv2.contourArea(cnts[j])
            if ha > 0.01 * a:
                holes.append(ha)
            j = hier[j][0]
        sides = np.linalg.norm(np.roll(q, -1, 0) - q, axis=1)
        if not (1 <= len(holes) <= 8) or sum(holes) > 0.6 * a or sides.max() > 2.5 * sides.min():
            continue
        qq = q.astype(np.float32).reshape(-1, 1, 2)
        cv2.cornerSubPix(gray, qq, (4, 4), (-1, -1), (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.01))
        out.append({"quad": qq.reshape(4, 2).astype(np.float64), "area": float(a), "holes": len(holes)})
    out.sort(key=lambda d: -d["area"])
    return out


def side_marker(H, cam, quad, size_mm, radius_mm=None, depth_mm=None, method="pnp"):
    """Marker on a VERTICAL face (side of a cup or box) -> object centre on the table.
    ASSUMES the marker's square is upright (two sides vertical: cylinder lines on a cup) and size_mm tall.
    Projected onto the table plane, its two vertical edges point straight at the camera; bottom vs top projection
    and the known height give the bottom edge's true height and XY. Centre = bottom-edge midpoint pushed away from
    the camera by sqrt(r^2 - (chord/2)^2) for a cylinder of radius r, or depth/2 for a box face."""
    if cam is None:
        return None
    P = apply_h(H, quad)
    C = np.asarray(cam["C_mm"], float)
    cxy, cz = C[:2], C[2]

    def ang(i, j):
        a, b = P[i] - cxy, P[j] - cxy
        return abs(math.atan2(a[0] * b[1] - a[1] * b[0], a @ b))

    edges = min((((0, 1), (2, 3)), ((1, 2), (3, 0))), key=lambda pr: ang(*pr[0]) + ang(*pr[1]))
    tilt = round(math.degrees(ang(*edges[0]) + ang(*edges[1])), 2)
    if method == "pnp":
        # pose of the marker from its 4 corners (camera K, R, t from the table homography). On a cup the printed
        # square bends round the cylinder: its corners span a chord 2r sin(s/2r) and sit r cos(s/2r) off the axis.
        q = np.asarray(quad, float)
        if edges[0] == (0, 1):
            q = np.roll(q, -1, 0)  # make 0-1 / 2-3 the horizontal edges
        if np.sum(q[:, 0] * np.roll(q[:, 1], -1) - np.roll(q[:, 0], -1) * q[:, 1]) < 0:
            q = q[[0, 3, 2, 1]]  # clockwise in the image, like ArUco
        wdt = 2 * radius_mm * math.sin(min(size_mm / (2 * radius_mm), math.pi / 2)) if radius_mm else size_mm
        obj = np.array([[-wdt / 2, size_mm / 2, 0], [wdt / 2, size_mm / 2, 0], [wdt / 2, -size_mm / 2, 0], [-wdt / 2, -size_mm / 2, 0]])
        ok, rvec, tvec = cv2.solvePnP(obj, q, cam["_K"], None, flags=cv2.SOLVEPNP_IPPE)
        if not ok:
            return None
        Rm = cv2.Rodrigues(rvec)[0]
        ctab = cam["_R"].T @ (tvec.ravel() - cam["_t"])
        ntab = cam["_R"].T @ Rm[:, 2]
        nh = ntab[:2] / max(np.linalg.norm(ntab[:2]), 1e-9)
        if nh @ (cxy - ctab[:2]) < 0:
            nh = -nh
        off = radius_mm * math.cos(min(size_mm / (2 * radius_mm), math.pi / 2)) if radius_mm else (depth_mm or 0.0) / 2
        return {"xy": ctab[:2] - off * nh, "marker_bottom_z_mm": round(float(ctab[2] - size_mm / 2), 1),
                "face_tilt_deg": round(math.degrees(math.asin(min(1.0, abs(float(ntab[2]))))), 1), "edge_tilt_deg": tilt}
    zbs, bottoms = [], []
    for i, j in edges:
        bi, ti = (i, j) if np.linalg.norm(P[i] - cxy) < np.linalg.norm(P[j] - cxy) else (j, i)
        b, t = np.linalg.norm(P[bi] - cxy), np.linalg.norm(P[ti] - cxy)
        if t - b < 1e-6:
            return None
        zbs.append(cz - t * size_mm / (t - b))
        bottoms.append(P[bi])
    zb = float(np.mean(zbs))
    B = [cxy + (1 - zb / cz) * (p - cxy) for p in bottoms]
    m = (B[0] + B[1]) / 2
    e = B[1] - B[0]
    chord = float(np.linalg.norm(e))
    n = np.array([-e[1], e[0]]) / max(chord, 1e-9)
    if n @ (cxy - m) < 0:
        n = -n  # face normal points at the camera; the object's centre is behind the face
    off = math.sqrt(max(radius_mm ** 2 - (chord / 2) ** 2, 0.0)) if radius_mm else (depth_mm or 0.0) / 2
    return {"xy": m - off * n, "marker_bottom_z_mm": round(zb, 1), "edge_z_spread_mm": round(abs(zbs[0] - zbs[1]), 1),
            "edge_tilt_deg": tilt}


def find_blobs(hsv, color, min_area=60, max_n=6, gray=None, compact=False):
    m = None
    for lo, hi in COLORS[color]:
        mm = cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8))
        m = mm if m is None else (m | mm)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    blobs = []
    for c in cnts:
        a = cv2.contourArea(c)
        if a < min_area:
            continue
        hull = cv2.convexHull(c)
        quad = cv2.approxPolyDP(hull, 0.04 * cv2.arcLength(hull, True), True).reshape(-1, 2)
        if compact and (len(quad) != 4 or a / max(cv2.contourArea(hull), 1) < 0.85):
            continue  # a flat Post-it is a solid quadrilateral in any perspective
        quad_pts = None
        if len(quad) == 4:
            quad_pts = quad.astype(np.float32).reshape(-1, 1, 2)
            if gray is not None:  # snap hull vertices to the true sub-pixel paper corners
                cv2.cornerSubPix(gray, quad_pts, (4, 4), (-1, -1),
                                 (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.01))
            quad_pts = quad_pts.reshape(4, 2).astype(np.float64)
            px = quad_center(quad_pts)
        else:
            mo = cv2.moments(c)
            px = np.array([mo["m10"] / mo["m00"], mo["m01"] / mo["m00"]])
        blobs.append({"px": px, "area": a, "contour": hull.reshape(-1, 2).astype(np.float64), "quad": quad_pts})
    blobs.sort(key=lambda b: -b["area"])
    return blobs[:max_n]


def shape_score(H, contours, size_mm=POSTIT_MM):
    """Mapped through the right H, every corner Post-it is an equal-size square of size_mm."""
    logs, sq = [], []
    for c in contours:
        m = np.float32(apply_h(H, c))
        a = cv2.contourArea(m)
        if a <= 1:
            return 10.0
        (_, _), (rw, rh), _ = cv2.minAreaRect(m)
        logs.append(math.log(math.sqrt(a)))
        sq.append(abs(math.log(max(rw, 1e-3) / max(rh, 1e-3))) + abs(math.log(a / max(rw * rh, 1e-3))))
    return float(np.std(logs) + np.mean(sq) + 0.5 * abs(np.mean(logs) - math.log(size_mm)))


def assign_corners(pts, cids, cxy, wh, prev_h=None, contours=None, postit_mm=POSTIT_MM):
    """Match unlabeled corner blobs to C1..Cn. prev_h (image->mm, e.g. last frame): nearest taught projection.
    Else brute force: keep assignments a camera above the table can produce (orientation-preserving over all
    corners), score by 'Post-its come out as equal 76 mm squares' + pinhole consistency. Returns (perm, margin)."""
    scored = []
    if len(pts) >= len(cids):
        cands = [(tuple(cids), perm) for perm in itertools.permutations(range(len(pts)), len(cids))]
    else:  # a corner is hidden: which corners are visible is unknown too
        cands = [(sub, perm) for sub in itertools.combinations(cids, len(pts))
                 for perm in itertools.permutations(range(len(pts)))]
    for sub, perm in cands:
        tab = np.array([cxy[k] for k in sub])
        img = np.array([pts[i] for i in perm])
        if prev_h is not None:
            score = float(np.mean(np.linalg.norm(apply_h(np.linalg.inv(prev_h), tab) - img, axis=1)))
        else:
            H = fit_h(img, tab)
            if H is None:
                continue
            Ht2i = np.linalg.inv(H)
            if any(jac_det(Ht2i, p) >= 0 for p in tab) or len({np.sign(Ht2i[2] @ [p[0], p[1], 1]) for p in tab}) > 1:
                continue  # mirrored / self-crossing: impossible for a camera above the table
            score = 0.2 * focal_inconsistency(Ht2i, *wh) if len(sub) >= 4 else 0.0
            if contours is not None:
                score += shape_score(H, [contours[i] for i in perm], postit_mm)
        scored.append((score, sub, perm))
    scored.sort(key=lambda s: s[0])
    if not scored:
        return None, None, 0.0
    best = scored[0]
    margin = (scored[1][0] - best[0]) if len(scored) > 1 else 10.0
    return best[1], best[2], margin


# ---------------------------------------------------------------- spots / props

def corner_spots(spots, target="cloud"):
    """{n: (x, y)} for spots named C1..Cn. Accepts GET /spots output, spots.json ({cloud:{}, sim:{}}) or {name: xyz}."""
    s = spots.get("spots", spots) if isinstance(spots, dict) else {}
    if target in s and isinstance(s[target], dict) and not any(k.upper().startswith("C") and k[1:].isdigit() for k in s):
        s = s[target]
    out = {}
    for name, v in s.items():
        n = name.upper()
        if len(n) >= 2 and n[0] == "C" and n[1:].isdigit():
            xyz = v.get("xyz_mm") if isinstance(v, dict) else v
            out[int(n[1:])] = (float(xyz[0]), float(xyz[1]))
    return dict(sorted(out.items()))


def canon_dict(name):
    """'apriltag36h11' / 'DICT_4X4_50' / '5x5_100' -> the ARUCO_DICTS spelling (or any cv2.aruco DICT_*)."""
    n = name.strip().upper().replace("-", "_")
    n = n[5:] if n.startswith("DICT_") else n
    if n.startswith("APRILTAG") and not n.startswith("APRILTAG_"):
        n = "APRILTAG_" + n[8:]
    for d in ARUCO_DICTS:
        if d.upper() == n:
            return d
    if hasattr(cv2.aruco, "DICT_" + n):
        return n
    raise ValueError(f"unknown marker dictionary {name!r}")


def parse_prop(tok):
    """CLI prop token -> spec. 'cup' (default spec) | 'cup=apriltag36h11:3' | 'cup=4x4_50:10/side' | 'cup=:3' (id in
    any dict) | 'cup=dark/side' (undecodable black square) | 'cup=color:pink'. '/side' = marker on a vertical face."""
    name, _, rhs = tok.partition("=")
    d = {"name": name.strip()}
    if not rhs:
        return d
    src, *flags = rhs.split("/")
    if src.lower() == "dark":
        d["square"] = "dark"
    elif src.lower().startswith("color:"):
        d["color"] = src.split(":", 1)[1]
    else:
        dn, _, i = src.rpartition(":")
        d["aruco"] = int(i)
        if dn:
            d["dict"] = canon_dict(dn)
    for f in flags:
        if f in ("side", "top"):
            d["mount"] = f
    return d


def prop_specs(props):
    out = {}
    for p in props or list(DEFAULT_PROPS):
        if isinstance(p, str):
            out[p] = dict(DEFAULT_PROPS.get(p, {}))
        else:
            spec = dict(DEFAULT_PROPS.get(p["name"], {}))
            spec.update({k: v for k, v in p.items() if k != "name"})
            out[p["name"]] = spec
    return out


# ---------------------------------------------------------------- main API

def decode(jpeg):
    if isinstance(jpeg, np.ndarray):
        return jpeg
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("not a decodable image")
    return img


def locate(jpeg_bytes, spots, props=None, *, mode="auto", corner_color="yellow", table_z_mm=0.0,
           prev_h=None, focal_px=None, debug=False, target="cloud", marker_mm=None, postit_mm=POSTIT_MM,
           dicts=ARUCO_DICTS):
    """Metric prop positions in the robot frame.

    spots: GET /spots json (needs C1..C4). props: names from DEFAULT_PROPS or dicts
    {name, aruco?, color?, height_mm}. mode: auto | aruco | color. prev_h: H_px_to_mm of a previous frame
    (colour mode corner matching). Returns {ok, mode, homography_rms_mm, corners_found, objects:{name:{px,
    xyz_mm, confidence, source}}, H_px_to_mm, camera, warnings, debug_jpeg?, annotated_jpeg?}.
    homography_rms_mm: with exactly 4 corners the fit is exact, so this is the RMS error of the corner fiducials'
    printed size measured through H (ArUco 40 mm sides / Post-it 76 mm) - it catches mis-taught spots."""
    img = decode(jpeg_bytes)
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    cxy = corner_spots(spots, target)
    specs = prop_specs(props)
    dicts = tuple(dicts) + tuple(sorted({sp["dict"] for sp in specs.values() if sp.get("dict")} - set(dicts)))
    res = {"ok": False, "mode": None, "homography_rms_mm": None, "corners_found": [], "objects": {},
           "warnings": [], "image_wh": [w, h]}
    if len(cxy) < 3:
        res["warnings"].append(f"need taught spots C1..C4, have {['C%d' % k for k in cxy]}")
        return res

    passes = {}
    allm = detect_markers(gray, dicts, passes=passes) if mode in ("auto", "aruco") else {}
    res["markers"] = [{"dict": d, "id": i, "px": [round(float(v), 1) for v in quad_center(q)], "pass": passes.get((d, i))}
                      for (d, i), q in allm.items()]
    markers = {}
    for dn in dicts:  # corners: marker id k <-> spot Ck, first dictionary that shows at least 3 of them
        m = {i: q for (d, i), q in allm.items() if d == dn}
        if sum(k in m for k in cxy) >= 3:
            markers, res["corner_dict"] = m, dn
            break
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    found = {k: quad_center(markers[k]) for k in cxy if k in markers}
    size_err, corner_quads, corner_quad_pts = [], {}, {}
    if len(found) >= 3 and mode in ("auto", "aruco"):
        res["mode"] = "aruco"
        for k in found:
            corner_quads[k] = markers[k]
    elif mode in ("auto", "color"):
        res["mode"] = "color"
        blobs = find_blobs(hsv, corner_color, gray=gray, compact=True)
        if len(blobs) < 3:
            res["warnings"].append(f"{len(blobs)} {corner_color} corner blobs, need 4 (3 at a pinch)")
            return res
        cids, perm, margin = assign_corners([b["px"] for b in blobs], list(cxy), cxy, (w, h), prev_h,
                                            [b["contour"] for b in blobs], postit_mm)
        if perm is None:
            res["warnings"].append("no consistent corner assignment")
            return res
        if prev_h is None and margin < 0.1:
            res["warnings"].append(f"corner labelling ambiguous (margin {margin:.3f}): use an irregular C1..C4 layout")
        found = {k: blobs[i]["px"] for k, i in zip(cids, perm)}
        corner_quads = {k: blobs[i]["contour"] for k, i in zip(cids, perm)}
        corner_quad_pts = {k: blobs[i]["quad"] for k, i in zip(cids, perm)}
        res["corner_margin"] = round(margin, 4)
    else:
        res["warnings"].append(f"mode {mode}: no corners")
        return res

    ks = sorted(found)
    res["corners_found"] = [f"C{k}" for k in ks]
    img_pts, tab_pts = np.array([found[k] for k in ks]), np.array([cxy[k] for k in ks])
    H = fit_h(img_pts, tab_pts)
    if H is None:
        return res
    # quads in the same order as ks (centres). 4+ corners: refit on centres + square corners (common size, measured
    # if marker_mm is None, e.g. hand-drawn). 3 corners: only a KNOWN square size (printed --marker-mm, Post-its)
    # pins the perspective (3 centres + 12 snapped corners); otherwise affine fallback.
    qs = [corner_quads[k] if res["mode"] == "aruco" else corner_quad_pts.get(k) for k in ks]
    known = marker_mm if res["mode"] == "aruco" else postit_mm
    refined = all(q is not None for q in qs)
    H_aff = H if len(ks) == 3 else None
    if refined:
        side = (marker_mm if res["mode"] == "aruco" else None) if len(ks) >= 4 else known
        H = refine_with_squares(H, img_pts, tab_pts, qs, side, iters=3 if len(ks) >= 4 else 8)

    def square_rms(Hc):  # 3 corners of unknown size: trust the squares only if they come out as equal squares
        sd = np.concatenate([np.linalg.norm(np.roll(apply_h(Hc, q), -1, 0) - apply_h(Hc, q), axis=1) for q in qs])
        return float(np.sqrt(np.mean((sd - np.median(sd)) ** 2)))
    if len(ks) == 3 and refined and known is None and square_rms(H) > 2.0:
        H, refined = H_aff, False
    affine = len(ks) == 3 and not refined
    res["fit"] = "affine" if affine else "homography"
    if len(ks) > 4:
        size_err += list(np.linalg.norm(apply_h(H, img_pts) - tab_pts, axis=1))
    sides = {k: np.linalg.norm(np.roll(apply_h(H, q), -1, 0) - apply_h(H, q), axis=1) for k, q in corner_quads.items()}
    ref = marker_mm or (float(np.median(np.concatenate(list(sides.values())))) if sides else None)
    if res["mode"] == "aruco" and sides:
        res["corner_marker_mm"] = round(float(np.mean(np.concatenate(list(sides.values())))), 1)
    for k, q in corner_quads.items():
        mq = apply_h(H, q)
        if res["mode"] == "aruco":
            size_err += list(sides[k] - ref)
        else:
            a = cv2.contourArea(np.float32(mq))
            size_err.append(math.sqrt(max(a, 0)) - postit_mm)
    rms = float(np.sqrt(np.mean(np.square(size_err)))) if size_err else None
    res["homography_rms_mm"] = round(rms, 2) if rms is not None else None
    Ht2i = np.linalg.inv(H)
    cam = camera_from_h(Ht2i, w, h, tab_pts, focal_px) if (len(ks) >= 4 or refined) else None
    res["camera"] = {k: v for k, v in cam.items() if not k.startswith("_")} if cam else None
    res["H_px_to_mm"] = H.tolist()
    if cam is None:
        res["warnings"].append("camera centre unknown: no parallax fix for prop height")
    elif cam["f_assumed"]:
        res["warnings"].append("focal length unobservable (camera ~straight down): assumed 0.75*width")

    used_quads = [q for q in corner_quads.values()]
    for name, spec in specs.items():
        hmm = float(spec.get("height_mm", 0.0))
        px, src, conf, q, extra = None, None, 0.0, None, {}
        if spec.get("aruco") is not None:
            dn, q = find_marker(allm, spec, dicts)
            if q is not None:
                src, conf = f"{dn}:{spec['aruco']}", 1.0
        if q is None and spec.get("square") == "dark":
            lo, hi = tab_pts.min(0) - 200, tab_pts.max(0) + 200  # must land on the table near the corners

            def on_table(c):
                v = H @ [c[0], c[1], 1]
                return v[2] * (H[2] @ [*img_pts.mean(0), 1]) > 0 and bool(np.all((v[:2] / v[2] > lo) & (v[:2] / v[2] < hi)))
            sq = [d for d in find_dark_squares(gray) if on_table(quad_center(d["quad"]))
                  and not any(np.linalg.norm(quad_center(d["quad"]) - quad_center(u)) < 10 for u in used_quads + list(allm.values()))]
            if sq:
                q, src, conf = sq[0]["quad"], f"dark_square({len(sq)} in frame)", 0.6 if len(sq) == 1 else 0.3
        if q is not None:
            used_quads.append(q)
            px = quad_center(q)
        elif spec.get("color") and spec["color"] != corner_color and mode in ("auto", "color"):
            bl = find_blobs(hsv, spec["color"], max_n=1, gray=gray)
            if bl:
                px, src = bl[0]["px"], f"color:{spec['color']}"
                conf = 0.8 if bl[0]["quad"] is not None else 0.5
        if px is None:
            continue
        if spec.get("mount") == "side" and q is not None:
            sm = side_marker(H, cam, q, float(spec.get("size_mm", marker_mm)), spec.get("radius_mm"), spec.get("depth_mm"),
                             spec.get("side_method", "pnp"))
            if sm is None:
                res["warnings"].append(f"{name}: side marker needs the camera centre")
                continue
            xy = sm.pop("xy")
            extra = {"mount": "side", **sm}
            if sm.get("face_tilt_deg", 0) > 15 or sm.get("edge_z_spread_mm", 0) > 10 or sm["edge_tilt_deg"] > 6:
                conf *= 0.5  # marker not upright / not on a vertical face / wrong size_mm
        else:
            xy = lift(apply_h(H, [px])[0], cam, hmm)
            if cam is None and hmm:
                conf *= 0.5
        if rms is not None and rms > 5:
            conf *= 0.5
        if affine:
            conf *= 0.6
        res["objects"][name] = {"px": [round(float(px[0]), 1), round(float(px[1]), 1)],
                                "xyz_mm": [round(float(xy[0]), 1), round(float(xy[1]), 1), round(table_z_mm + hmm / 2, 1)],
                                "confidence": round(conf, 2), "source": src, "height_mm": hmm, **extra}
    res["ok"] = ((len(ks) >= 4 and (rms is None or rms < 10)) or (len(ks) == 3 and refined and rms is not None and rms < 3)
                 or affine)
    if len(ks) == 3:
        missing = sorted(set(f"C{k}" for k in cxy) - set(res["corners_found"]))
        res["warnings"].append(
            f"3 corners{f' (missing {missing})' if missing else ''}: "
            + ("AFFINE fallback (marker squares not usable), ignores perspective and prop height: cm errors;"
               " confidence x0.6" if affine else
               f"perspective fitted from the markers' common square size{'' if res['ok'] else ', size check failed'}"))
    if debug:
        xs = [p[0] for p in tab_pts]
        ys = [p[1] for p in tab_pts]
        xr = (min(0.0, min(xs) - 60), max(xs) + 60)
        yr = (min(ys) - 60, max(ys) + 60)
        marks = {f"C{k}": cxy[k] for k in ks}
        marks.update({n: o["xyz_mm"][:2] for n, o in res["objects"].items()})
        res["debug_jpeg"] = rectify(img, H, x_range=xr, y_range=yr, marks=marks)
        res["annotated_jpeg"] = annotate(img, H, found, res["objects"], xr, yr)
    return res


# ---------------------------------------------------------------- views

def rect_matrix(x_range, y_range, ppm):
    """table mm -> rectified px. Top-down, robot looking up the image: up = +X (forward), left = +Y."""
    return np.array([[0, -ppm, y_range[1] * ppm], [-ppm, 0, x_range[1] * ppm], [0, 0, 1]], float)


def rect_px_to_mm(col, row, x_range=X_RANGE, y_range=Y_RANGE, ppm=2.0):
    """Pixel in a rectify() image -> robot-frame table mm (so a VLM can point in the metric view)."""
    return [x_range[1] - row / ppm, y_range[1] - col / ppm]


def rectify(jpeg, H_px_to_mm, x_range=X_RANGE, y_range=Y_RANGE, ppm=2.0, grid_mm=50, marks=None):
    """Top-down metric table image (JPEG bytes) with a labelled mm grid (+X up, +Y left, robot base at X=0)."""
    img = decode(jpeg)
    R = rect_matrix(x_range, y_range, ppm)
    W, Hh = int((y_range[1] - y_range[0]) * ppm), int((x_range[1] - x_range[0]) * ppm)
    out = cv2.warpPerspective(img, R @ np.asarray(H_px_to_mm, float), (W, Hh), borderValue=(40, 40, 40))

    def P(x, y):
        q = R @ [x, y, 1]
        return int(round(q[0])), int(round(q[1]))

    g0x, g0y = math.ceil(x_range[0] / grid_mm) * grid_mm, math.ceil(y_range[0] / grid_mm) * grid_mm
    for x in np.arange(g0x, x_range[1] + 1e-6, grid_mm):
        col = (0, 255, 255) if x == 0 else (255, 255, 255)
        cv2.line(out, P(x, y_range[0]), P(x, y_range[1]), col, 1)
        cv2.putText(out, f"x{int(x)}", (P(x, y_range[1])[0] + 2, P(x, y_range[1])[1] - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.35, col, 1)
    for y in np.arange(g0y, y_range[1] + 1e-6, grid_mm):
        col = (0, 255, 255) if y == 0 else (255, 255, 255)
        cv2.line(out, P(x_range[0], y), P(x_range[1], y), col, 1)
        cv2.putText(out, f"y{int(y)}", (P(x_range[1], y)[0] + 2, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.35, col, 1)
    for name, (x, y) in (marks or {}).items():
        c = (0, 200, 0) if name[:1] == "C" and name[1:].isdigit() else (0, 0, 255)
        cv2.drawMarker(out, P(x, y), c, cv2.MARKER_CROSS, 16, 2)
        cv2.putText(out, f"{name} ({x:.0f},{y:.0f})", (P(x, y)[0] + 6, P(x, y)[1] - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.45, c, 1)
    return cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()


def annotate(img, H, found, objects, xr, yr, grid_mm=50):
    """Original frame + detected corners/props + projected 50 mm table grid."""
    out = img.copy()
    Hi = np.linalg.inv(H)
    for x in np.arange(math.ceil(xr[0] / grid_mm) * grid_mm, xr[1] + 1e-6, grid_mm):
        a, b = apply_h(Hi, [(x, yr[0]), (x, yr[1])]).astype(int)
        cv2.line(out, tuple(a), tuple(b), (255, 255, 0), 1)
    for y in np.arange(math.ceil(yr[0] / grid_mm) * grid_mm, yr[1] + 1e-6, grid_mm):
        a, b = apply_h(Hi, [(xr[0], y), (xr[1], y)]).astype(int)
        cv2.line(out, tuple(a), tuple(b), (255, 255, 0), 1)
    for k, p in found.items():
        cv2.circle(out, tuple(np.int32(p)), 8, (0, 220, 0), 2)
        cv2.putText(out, f"C{k}", tuple(np.int32(p) + 8), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 220, 0), 2)
    for n, o in objects.items():
        p = tuple(np.int32(o["px"]))
        cv2.drawMarker(out, p, (0, 0, 255), cv2.MARKER_CROSS, 18, 2)
        x, y, z = o["xyz_mm"]
        cv2.putText(out, f"{n} ({x:.0f},{y:.0f},{z:.0f})", (p[0] + 8, p[1] - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
    return cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()


# ---------------------------------------------------------------- markers

def make_markers(out_dir, dpi=300, marker_mm=MARKER_MM):
    """A4 sheets: corners C1..C4 (ids 1-4) and props (ids 10-13), 40 mm markers + centre ticks + 100 mm scale bar."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    mm = dpi / 25.4
    d = cv2.aruco.getPredefinedDictionary(ARUCO_DICT)
    names = {1: "C1", 2: "C2", 3: "C3", 4: "C4", 10: "box_a", 11: "snack", 12: "spare", 13: "spare"}
    paths = []
    for sheet, ids in (("corners", [1, 2, 3, 4]), ("props", [10, 11, 12, 13])):
        page = np.full((int(297 * mm), int(210 * mm)), 255, np.uint8)
        side = int(round(marker_mm * mm))
        for j, mid in enumerate(ids):
            cx, cy = int((55 + (j % 2) * 100) * mm), int((70 + (j // 2) * 110) * mm)
            m = cv2.aruco.generateImageMarker(d, mid, side, borderBits=1)
            page[cy - side // 2: cy - side // 2 + side, cx - side // 2: cx - side // 2 + side] = m
            t = int(8 * mm)  # centre ticks outside the quiet zone: line the gripper up with them when teaching
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                p0 = (cx + dx * (side // 2 + int(6 * mm)), cy + dy * (side // 2 + int(6 * mm)))
                p1 = (p0[0] + dx * t, p0[1] + dy * t)
                cv2.line(page, p0, p1, 0, 3)
            cv2.putText(page, f"{names[mid]}  id {mid}  ({marker_mm:.0f} mm)", (cx - side // 2, cy + side // 2 + int(24 * mm)),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.6, 0, 3)
        y = int(280 * mm)
        cv2.line(page, (int(20 * mm), y), (int(120 * mm), y), 0, 6)
        cv2.putText(page, "100 mm - print at 100% / actual size; check with a ruler", (int(20 * mm), y - int(4 * mm)),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.4, 0, 3)
        p = out_dir / f"aruco_{sheet}_A4_{dpi}dpi.png"
        cv2.imwrite(str(p), page)
        paths.append(str(p))
    return paths


# ---------------------------------------------------------------- CLI

def load_spots(src):
    if src.lstrip().startswith("{"):
        return json.loads(src)
    if src.startswith("http"):
        from controller_auth import local_request
        status, data, _ = local_request(src)
        if status != 200:
            raise ValueError("Robot spots unavailable")
        return json.loads(data)
    return json.loads(Path(src).read_text())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--camera", help="RUA camera name (rua camera snapshot <name>)")
    ap.add_argument("--image", help="local frame instead of --camera ('-' = JPEG on stdin)")
    ap.add_argument("--spots", default="http://127.0.0.1:8799/spots", help="GET /spots URL, spots.json path or inline JSON")
    ap.add_argument("--dicts", default=",".join(ARUCO_DICTS), help="marker dictionaries to try, in order")
    ap.add_argument("--quiet", action="store_true", help="JSON only on stdout, write no debug images (for subprocess use)")
    ap.add_argument("--target", default="cloud", help="spots.json section when --spots is the file")
    ap.add_argument("--props", default=",".join(DEFAULT_PROPS),
                    help="comma list: name | name=DICT:ID[/side] (e.g. cup=apriltag36h11:3/side) | name=dark/side | name=color:pink")
    ap.add_argument("--size", action="append", default=[], help="name=mm printed marker side (side mount)")
    ap.add_argument("--radius", action="append", default=[], help="name=mm cup radius at the marker (side mount)")
    ap.add_argument("--mode", default="auto", choices=["auto", "aruco", "color"])
    ap.add_argument("--corner-color", default="yellow", choices=list(COLORS))
    ap.add_argument("--prop-color", action="append", default=[], help="name=colour, e.g. box_a=pink")
    ap.add_argument("--height", action="append", default=[], help="name=mm prop height, e.g. box_a=50")
    ap.add_argument("--focal-px", type=float)
    ap.add_argument("--marker-mm", type=float, default=None,
                    help="corner marker black-square side if known (printed sheets: 40); unset = measured (hand-drawn)")
    ap.add_argument("--postit-mm", type=float, default=POSTIT_MM, help="corner Post-it side (76 = 3 in)")
    ap.add_argument("--out", help="debug dir (default: fresh mktemp dir)")
    ap.add_argument("--make-markers", metavar="DIR")
    a = ap.parse_args()
    if a.make_markers:
        for p in make_markers(a.make_markers, marker_mm=a.marker_mm or MARKER_MM):
            print(p)
        return 0
    out = None if a.quiet else Path(a.out or tempfile.mkdtemp(prefix="fiducials_"))
    if out:
        out.mkdir(parents=True, exist_ok=True)
        os.chmod(out, 0o700)
    if a.image == "-":
        jpeg = sys.stdin.buffer.read()
    elif a.image:
        jpeg = Path(a.image).read_bytes()
    elif a.camera:
        tmp = Path(tempfile.mkdtemp(prefix="fiducials_frame_"))
        f = tmp / "frame.jpg"
        subprocess.run(["rua", "camera", "snapshot", a.camera, "--out", str(f)], check=True, capture_output=True)
        jpeg = f.read_bytes()
        if out:
            (out / "frame.jpg").write_bytes(jpeg)
        f.unlink()
        tmp.rmdir()
    else:
        ap.error("--camera or --image")
    props = []
    colors = dict(s.split("=", 1) for s in a.prop_color)
    heights = {k: float(v) for k, v in (s.split("=", 1) for s in a.height)}
    sizes = {k: float(v) for k, v in (s.split("=", 1) for s in a.size)}
    radii = {k: float(v) for k, v in (s.split("=", 1) for s in a.radius)}
    for tok in [p for p in a.props.split(",") if p]:
        d = parse_prop(tok)
        n = d["name"]
        if n in sizes:
            d["size_mm"] = sizes[n]
        if n in radii:
            d["radius_mm"] = radii[n]
        if n in colors:
            d["color"] = colors[n]
        if n in heights:
            d["height_mm"] = heights[n]
        props.append(d)
    r = locate(jpeg, load_spots(a.spots), props, mode=a.mode, corner_color=a.corner_color,
               focal_px=a.focal_px, debug=not a.quiet, target=a.target, marker_mm=a.marker_mm, postit_mm=a.postit_mm,
               dicts=tuple(d for d in a.dicts.split(",") if d))
    if a.quiet:
        print(json.dumps(r))
        return 0 if r["ok"] else 1
    for k in ("debug_jpeg", "annotated_jpeg"):
        if r.get(k):
            (out / f"{k[:-5]}.jpg").write_bytes(r.pop(k))
    (out / "result.json").write_text(json.dumps(r, indent=1))
    print(json.dumps(r, indent=1))
    print(f"debug: {out}/ (debug.jpg = rectified top-down + 50 mm grid, annotated.jpg = frame; can show people:"
          f" trash it when done)", file=sys.stderr)
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

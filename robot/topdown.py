"""Top-down metric table view for the task agent (runs in the OpenCV uv env, like fiducials.py).

stdin: one overview JPEG. stdout: one JSON line
  {ok, warnings, corners_found, objects:{name:{xyz_mm, confidence, ...}}, camera:{C_mm,...}|null,
   rect:{x_range, y_range, ppm}, rect_jpeg_b64}
The rectified image is fiducials.rectify(): +X (away from the base) is UP, +Y (robot's left) is LEFT, a labelled
50 mm grid, so a VLM can POINT at any object and rect pixel -> table mm is the fixed map in rect_px_to_mm().

  W="uv run --no-project --with opencv-contrib-python-headless --with numpy python"
  $W robot/topdown.py --spots '{"C1":{"xyz_mm":[..]},...}' --props 'box_a,snack,cup=APRILTAG_16h5:12/side' < frame.jpg
"""

import argparse
import base64
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fiducials as F  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spots", required=True, help="inline JSON {name: {xyz_mm}} with >= 3 of C1..C4")
    ap.add_argument("--props", default="box_a,snack,cup=APRILTAG_16h5:12/side")
    ap.add_argument("--height", action="append", default=[], help="name=mm")
    ap.add_argument("--xr", default="0,450")
    ap.add_argument("--yr", default="-300,300")
    ap.add_argument("--ppm", type=float, default=2.0)
    ap.add_argument("--target", default="cloud")
    a = ap.parse_args()
    jpeg = sys.stdin.buffer.read()
    xr = tuple(float(v) for v in a.xr.split(","))
    yr = tuple(float(v) for v in a.yr.split(","))
    heights = {k: float(v) for k, v in (s.split("=", 1) for s in a.height)}
    props = []
    for tok in [t for t in a.props.split(",") if t]:
        d = F.parse_prop(tok)
        if d["name"] in heights:
            d["height_mm"] = heights[d["name"]]
        props.append(d)
    spots = json.loads(a.spots)
    r = F.locate(jpeg, spots, props, debug=False, target=a.target)
    out = {k: r.get(k) for k in ("ok", "warnings", "corners_found", "objects", "homography_rms_mm", "mode")}
    out["camera"] = {"C_mm": r["camera"]["C_mm"]} if r.get("camera") and r["camera"].get("C_mm") else None
    out["rect"] = {"x_range": list(xr), "y_range": list(yr), "ppm": a.ppm}
    if r.get("H_px_to_mm") is not None:
        marks = {n: tuple(s["xyz_mm"][:2]) for n, s in spots.items() if n.upper().startswith("C")}
        marks.update({n: tuple(o["xyz_mm"][:2]) for n, o in (r.get("objects") or {}).items()})
        out["rect_jpeg_b64"] = base64.b64encode(F.rectify(jpeg, r["H_px_to_mm"], xr, yr, a.ppm, marks=marks)).decode()
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())

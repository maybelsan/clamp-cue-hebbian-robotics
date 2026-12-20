"""Use the overview-camera calibration (robot/overview_calib.json, written by calibrate_overview.py fit).

- px_to_mm / mm_to_px: table-plane homography (calibrated at z_plane_mm).
- overlay_messages: draw a pixel ruler + projected 50 mm robot grid on overview images sent to the model,
  so it can POINT in pixels (pick_px) and see robot coordinates.
- drift: compare the current overview frame with the calibration reference (phase correlation on a
  downscaled grey image); a shift means the camera moved and the calibration is stale.
Inactive (all no-ops) when no calibration file exists.
"""

import base64
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).parent
CALIB = HERE / "overview_calib.json"
REF = HERE / "overview_ref.jpg"  # git-ignored (robot/.gitignore): frames can show people


def load() -> dict | None:
    try:
        c = json.loads(CALIB.read_text())
        c["_H_px_to_mm"] = np.array(c["H_px_to_mm"])
        c["_H_mm_to_px"] = np.array(c["H_mm_to_px"])
        return c
    except (OSError, ValueError, KeyError):
        return None


def _apply(h: np.ndarray, p) -> list[float]:
    q = h @ np.array([p[0], p[1], 1.0])
    return [float(q[0] / q[2]), float(q[1] / q[2])]


def px_to_mm(c: dict, u: float, v: float) -> list[float]:
    return _apply(c["_H_px_to_mm"], (u, v))


def mm_to_px(c: dict, x: float, y: float) -> list[float]:
    return _apply(c["_H_mm_to_px"], (x, y))


def overlay_jpeg(c: dict, jpeg: bytes) -> bytes:
    im = Image.open(io.BytesIO(jpeg)).convert("RGB")
    d = ImageDraw.Draw(im)
    w, h = im.size
    for x in range(0, w, 100):  # pixel ruler on the borders, for pointing
        d.line([(x, 0), (x, 12)], fill=(255, 255, 0), width=2)
        d.text((x + 3, 12), str(x), fill=(255, 255, 0))
    for y in range(0, h, 100):
        d.line([(0, y), (12, y)], fill=(255, 255, 0), width=2)
        d.text((14, y - 5), str(y), fill=(255, 255, 0))
    xs = list(range(c.get("grid_x_mm", [0, 300])[0], c.get("grid_x_mm", [0, 300])[1] + 1, 50))
    ys = list(range(c.get("grid_y_mm", [-250, 250])[0], c.get("grid_y_mm", [-250, 250])[1] + 1, 50))

    def inside(p):
        return -w <= p[0] <= 2 * w and -h <= p[1] <= 2 * h

    for x in xs:
        pts = [mm_to_px(c, x, y) for y in ys]
        pts = [tuple(p) for p in pts if inside(p)]
        if len(pts) > 1:
            d.line(pts, fill=(0, 255, 255), width=1)
    for y in ys:
        pts = [mm_to_px(c, x, y) for x in xs]
        pts = [tuple(p) for p in pts if inside(p)]
        if len(pts) > 1:
            d.line(pts, fill=(0, 255, 255), width=1)
    for x in xs[::2]:
        for y in ys[::2]:
            u, v = mm_to_px(c, x, y)
            if 0 <= u < w and 0 <= v < h:
                d.text((u + 2, v + 2), f"{x},{y}", fill=(0, 255, 255))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def overlay_messages(c: dict | None, messages: list) -> list:
    """Rewrite input_image items that follow a 'Camera: <calibrated camera>' text item."""
    if c is None:
        return messages
    cam = c.get("camera")
    for m in messages:
        content = m.get("content") if isinstance(m, dict) else None
        if not isinstance(content, list):
            continue
        current = None
        for item in content:
            if item.get("type") == "input_text" and str(item.get("text", "")).startswith("Camera: "):
                current = item["text"][len("Camera: ") :].strip()
            elif item.get("type") == "input_image" and current == cam:
                url = item.get("image_url", "")
                if url.startswith("data:image/jpeg;base64,"):
                    try:
                        jpeg = overlay_jpeg(c, base64.b64decode(url.split(",", 1)[1]))
                        item["image_url"] = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
                    except Exception:
                        pass
                current = None
    return messages


def _grey(jpeg_or_path, size=(320, 180)) -> np.ndarray:
    im = Image.open(io.BytesIO(jpeg_or_path) if isinstance(jpeg_or_path, bytes) else jpeg_or_path)
    a = np.asarray(im.convert("L").resize(size), float)
    a = a - a.mean()
    return a / (a.std() + 1e-6)


def drift(jpeg: bytes) -> dict | None:
    """Camera shift vs the calibration reference, in reference pixels. None without a reference."""
    if not REF.exists():
        return None
    a, b = _grey(REF), _grey(jpeg)
    f = np.fft.fft2(a) * np.conj(np.fft.fft2(b))
    r = np.fft.ifft2(f / (np.abs(f) + 1e-9)).real
    dy, dx = np.unravel_index(np.argmax(r), r.shape)
    dy = dy - r.shape[0] if dy > r.shape[0] // 2 else dy
    dx = dx - r.shape[1] if dx > r.shape[1] // 2 else dx
    scale = Image.open(REF).size[0] / 320
    shift = float(np.hypot(dx, dy) * scale)
    return {"shift_px": round(shift, 1), "peak": round(float(r.max()), 3), "moved": bool(shift > 15 or r.max() < 0.05)}

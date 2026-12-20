"""Explicit, in-memory local inputs. Neither sensor confirms a completed check."""

import threading
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from memory import Invalid

MODEL = Path(__file__).resolve().parent / ".local/ggml-tiny.en-q5_1.bin"
DICT = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
TAGS = {1: "A", 2: "B", 3: "X"}
speech_lock = threading.Lock()


def sheet():
    canvas = np.full((480, 1200), 255, np.uint8)
    for i, item in TAGS.items():
        x = 400 * (i - 1)
        canvas[60:340, x + 60 : x + 340] = cv2.aruco.generateImageMarker(DICT, i, 280)
        cv2.putText(canvas, item, (x + 170, 435), cv2.FONT_HERSHEY_DUPLEX, 2.5, 0, 6)
    return cv2.imencode(".png", canvas)[1].tobytes()


def observe(pixels):
    if len(pixels) != 640 * 480:
        raise Invalid("Capture one 640 × 480 grayscale frame.")
    img = np.frombuffer(pixels, np.uint8).reshape(480, 640)
    points, ids, _ = cv2.aruco.ArucoDetector(DICT).detectMarkers(img)
    unknown = dict(kind="seen", item="UNKNOWN", zone="UNKNOWN")
    if ids is None or len(ids) != 1 or int(ids.flat[0]) not in TAGS:
        return unknown
    polygon = points[0].reshape(-1, 2)
    if cv2.contourArea(polygon) < 1600:
        return unknown
    left, right = polygon[:, 0].min(), polygon[:, 0].max()
    # Mark the whole right-hand strip off-limits, including boundary overlaps.
    zone = (
        "FORBIDDEN"
        if right >= 480
        else "FAR"
        if right < 160
        else "ACTIVE"
        if left >= 160
        else "UNKNOWN"
    )
    return dict(kind="seen", item=TAGS[int(ids.flat[0])], zone=zone)


@lru_cache(maxsize=1)
def recognizer():
    if not MODEL.is_file():
        raise Invalid("Offline speech model missing. Type your command.")
    from pywhispercpp.model import Model

    return Model(
        str(MODEL),
        language="en",
        print_progress=False,
        print_realtime=False,
        context_params={"use_gpu": False},
        no_context=True,
    )


def transcribe(raw):
    if len(raw) % 2 or not 8000 <= len(raw) <= 320000:
        raise Invalid("Speak for a quarter second to ten seconds.")
    samples = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768
    if np.max(np.abs(samples)) < 0.02:
        raise Invalid("Too quiet. Try again or type the command.")
    with speech_lock:
        parts = recognizer().transcribe(np.pad(samples, (4800, 8000)))
        return " ".join(p.text.strip() for p in parts)[:100]

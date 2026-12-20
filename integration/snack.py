"""Explicit snack labels. A tag identifies the container, with no claim about contents."""

import cv2
import numpy as np

from sensors import DICT

ITEMS = {4: "KAYA_TOAST", 5: "TUNA_SANDWICH"}
NAMES = {"KAYA_TOAST": "Kaya toast", "TUNA_SANDWICH": "Tuna sandwich"}


def marker_frame(item):
    image = np.full((480, 640), 255, np.uint8)
    marker = next(code for code, label in ITEMS.items() if label == item)
    image[185:295, 265:375] = cv2.aruco.generateImageMarker(DICT, marker, 110)
    return image.tobytes()


def identify(frame):
    if len(frame) != 640 * 480:
        return "UNKNOWN"
    image = np.frombuffer(frame, np.uint8).reshape(480, 640)
    corners, ids, _ = cv2.aruco.ArucoDetector(DICT).detectMarkers(image)
    if ids is None or len(ids) != 1:
        return "UNKNOWN"
    # The center region represents the staging slot in the simulated camera view.
    pts = corners[0].reshape(-1, 2)
    if (
        cv2.contourArea(pts) < 1600
        or (pts.min(axis=0) < [240, 155]).any()
        or (pts.max(axis=0) > [400, 325]).any()
    ):
        return "UNKNOWN"
    return ITEMS.get(int(ids.flat[0]), "UNKNOWN")


def labels():
    sheet = np.full((290, 600), 255, np.uint8)
    for index, (marker, item) in enumerate(ITEMS.items()):
        left = index * 300
        sheet[20:220, left + 50 : left + 250] = cv2.aruco.generateImageMarker(
            DICT, marker, 200
        )
        cv2.putText(
            sheet, NAMES[item], (left + 30, 263), cv2.FONT_HERSHEY_SIMPLEX, 0.8, 0, 2
        )
    return cv2.imencode(".png", sheet)[1].tobytes()

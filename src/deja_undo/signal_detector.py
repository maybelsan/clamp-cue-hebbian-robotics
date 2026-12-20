"""Zero-token local mouth-open / ready signal detector (MediaPipe + OpenCV fallback)."""

from __future__ import annotations

import time
from dataclasses import dataclass
import cv2
import numpy as np


@dataclass
class SignalReading:
    face_detected: bool
    mouth_open_ratio: float
    signal_confirmed: bool
    offset_y_mm: float
    offset_z_mm: float


class MouthSignalDetector:
    """Detects a debounced mouth-open signal locally at 0 OpenAI token cost.

    Uses MediaPipe FaceMesh when installed, otherwise falls back to OpenCV's
    built-in Haar face detector + mouth ROI contrast ratio.
    """

    def __init__(
        self,
        *,
        open_threshold: float = 0.30,
        hold_seconds: float = 0.6,
        mm_per_norm_offset: float = 80.0,
    ) -> None:
        self.open_threshold = open_threshold
        self.hold_seconds = hold_seconds
        self.mm_per_norm_offset = mm_per_norm_offset
        self._open_since: float | None = None
        self._triggered_this_open: bool = False

        self._face_mesh = None
        self._haar = None
        try:
            import mediapipe as mp  # type: ignore

            self._face_mesh = mp.solutions.face_mesh.FaceMesh(
                max_num_faces=1,
                refine_landmarks=True,
                min_detection_confidence=0.5,
                min_tracking_confidence=0.5,
            )
        except Exception:
            cascade_cls = getattr(cv2, "CascadeClassifier", None)
            if cascade_cls is not None and hasattr(cv2, "data"):
                cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
                self._haar = cascade_cls(cascade_path)

    def _update_debounce(self, is_open: bool, now: float) -> bool:
        if not is_open:
            self._open_since = None
            self._triggered_this_open = False
            return False
        if self._open_since is None:
            self._open_since = now
            return False
        if not self._triggered_this_open and (now - self._open_since) >= self.hold_seconds:
            self._triggered_this_open = True
            return True
        return False

    def evaluate_ratio(
        self,
        *,
        face_detected: bool,
        mouth_open_ratio: float,
        norm_dx: float = 0.0,
        norm_dy: float = 0.0,
        now: float | None = None,
    ) -> SignalReading:
        """Pure-geometry debounce step (useful for unit tests and MediaPipe/OpenCV alike)."""
        ts = time.monotonic() if now is None else now
        if not face_detected:
            self._update_debounce(False, ts)
            return SignalReading(False, 0.0, False, 0.0, 0.0)

        confirmed = self._update_debounce(mouth_open_ratio >= self.open_threshold, ts)
        offset_y_mm = float(np.clip(-norm_dx * self.mm_per_norm_offset, -25.0, 25.0))
        offset_z_mm = float(np.clip(-norm_dy * self.mm_per_norm_offset, -25.0, 25.0))
        return SignalReading(True, mouth_open_ratio, confirmed, offset_y_mm, offset_z_mm)

    def process_frame(self, frame_bgr: np.ndarray, *, now: float | None = None) -> SignalReading:
        """Analyze one BGR frame locally with 0 cloud tokens."""
        ts = time.monotonic() if now is None else now
        h, w = frame_bgr.shape[:2]

        if self._face_mesh is not None:
            rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            res = self._face_mesh.process(rgb)
            if not res.multi_face_landmarks:
                return self.evaluate_ratio(face_detected=False, mouth_open_ratio=0.0, now=ts)
            lm = res.multi_face_landmarks[0].landmark
            top = np.array([lm[13].x * w, lm[13].y * h])
            bot = np.array([lm[14].x * w, lm[14].y * h])
            left = np.array([lm[78].x * w, lm[78].y * h])
            right = np.array([lm[308].x * w, lm[308].y * h])
            horiz = max(float(np.linalg.norm(left - right)), 1e-6)
            ratio = float(np.linalg.norm(top - bot)) / horiz
            cx = (lm[13].x + lm[14].x) / 2.0 - 0.5
            cy = (lm[13].y + lm[14].y) / 2.0 - 0.5
            return self.evaluate_ratio(
                face_detected=True,
                mouth_open_ratio=ratio,
                norm_dx=cx,
                norm_dy=cy,
                now=ts,
            )

        if self._haar is None:
            return self.evaluate_ratio(face_detected=False, mouth_open_ratio=0.0, now=ts)

        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        faces = self._haar.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(60, 60))
        if len(faces) == 0:
            return self.evaluate_ratio(face_detected=False, mouth_open_ratio=0.0, now=ts)

        x, y, fw, fh = max(faces, key=lambda b: b[2] * b[3])
        mouth_roi = gray[y + int(fh * 0.62) : y + int(fh * 0.90), x + int(fw * 0.28) : x + int(fw * 0.72)]
        dark_ratio = float(np.mean(mouth_roi < 60)) if mouth_roi.size else 0.0
        cx = ((x + fw * 0.5) / max(w, 1)) - 0.5
        cy = ((y + fh * 0.75) / max(h, 1)) - 0.5
        return self.evaluate_ratio(
            face_detected=True,
            mouth_open_ratio=dark_ratio,
            norm_dx=cx,
            norm_dy=cy,
            now=ts,
        )

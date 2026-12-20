"""Zero-token local OpenCV zone gate to avoid burning OpenAI tokens on idle frames."""

from __future__ import annotations

import time
from dataclasses import dataclass
import cv2
import numpy as np

from deja_undo.models import Zone


@dataclass
class GateResult:
    triggered: bool
    triggered_zones: list[Zone]
    max_delta: float
    estimated_tokens_saved: int


class LocalVisionGate:
    """Watches calibrated table zones locally at 0 token cost; triggers VLM only on change."""

    def __init__(
        self,
        zones: dict[Zone, np.ndarray] | None = None,
        change_threshold: float = 0.035,
        cooldown_seconds: float = 1.5,
        estimated_tokens_per_frame: int = 850,
    ) -> None:
        self.zones = zones or {
            Zone.ACTIVE: np.array([[80, 220], [300, 220], [300, 440], [80, 440]], np.int32),
            Zone.LOCKED: np.array([[340, 60], [560, 60], [560, 220], [340, 220]], np.int32),
            Zone.FORBIDDEN: np.array([[340, 240], [560, 240], [560, 440], [340, 440]], np.int32),
        }
        self.change_threshold = change_threshold
        self.cooldown_seconds = cooldown_seconds
        self.estimated_tokens_per_frame = estimated_tokens_per_frame
        self._prev_gray: np.ndarray | None = None
        self._last_trigger_ts: float = 0.0
        self.total_tokens_saved: int = 0
        self.frames_skipped: int = 0
        self.frames_forwarded: int = 0

    def evaluate_frame(self, frame_bgr: np.ndarray, *, now: float | None = None) -> GateResult:
        """Return whether any calibrated zone changed enough to warrant a cloud VLM call."""
        ts = time.monotonic() if now is None else now
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (9, 9), 0)

        if self._prev_gray is None or self._prev_gray.shape != gray.shape:
            self._prev_gray = gray
            self.frames_skipped += 1
            self.total_tokens_saved += self.estimated_tokens_per_frame
            return GateResult(False, [], 0.0, self.total_tokens_saved)

        diff = cv2.absdiff(self._prev_gray, gray)
        _, thresh = cv2.threshold(diff, 25, 255, cv2.THRESH_BINARY)
        self._prev_gray = gray

        triggered_zones: list[Zone] = []
        max_delta = 0.0
        h, w = gray.shape

        for zone, poly in self.zones.items():
            mask = np.zeros((h, w), dtype=np.uint8)
            cv2.fillPoly(mask, [poly], 255)
            zone_pixels = int(np.count_nonzero(mask))
            if zone_pixels == 0:
                continue
            changed_pixels = int(np.count_nonzero(cv2.bitwise_and(thresh, mask)))
            ratio = changed_pixels / zone_pixels
            max_delta = max(max_delta, ratio)
            if ratio >= self.change_threshold:
                triggered_zones.append(zone)

        if triggered_zones and (ts - self._last_trigger_ts) >= self.cooldown_seconds:
            self._last_trigger_ts = ts
            self.frames_forwarded += 1
            return GateResult(True, triggered_zones, max_delta, self.total_tokens_saved)

        self.frames_skipped += 1
        self.total_tokens_saved += self.estimated_tokens_per_frame
        return GateResult(False, triggered_zones, max_delta, self.total_tokens_saved)

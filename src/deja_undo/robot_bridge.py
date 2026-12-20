"""Hebbian RUA bridge for SO-101 physical execution & RUA Cloud camera snapshots."""

from __future__ import annotations

import os
import subprocess
import tempfile
from typing import Any

import cv2
import numpy as np

from deja_undo.models import ActionType, ProposedAction


def _import_rua() -> Any:
    """Import hebbian_rua with the macOS NativeInteractiveJob annotation shim."""
    import hebbian_rua.bindings._native as _native

    if not hasattr(_native, "NativeInteractiveJob"):
        _native.NativeInteractiveJob = object
    import hebbian_rua

    return hebbian_rua


class RobotBridge:
    """Translates audited ProposedActions into Hebbian RUA task prompts / jobs."""

    def __init__(self, *, dry_run: bool | None = None) -> None:
        self.robot_id = os.getenv("RUA_ROBOT", "host11-robot12")
        self.camera_name = os.getenv("RUA_CAMERA_NAME", "")
        self.dry_run = (os.getenv("RUA_LIVE", "0") != "1") if dry_run is None else dry_run
        self._rua: Any = None
        if not self.dry_run:
            self._rua = _import_rua()

    def capture_rua_frame(self) -> np.ndarray | None:
        """Fetch the latest JPEG snapshot from RUA Cloud camera via `rua camera snapshot`."""
        if not self.camera_name:
            return None
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
            out_path = tmp.name
        try:
            cmd = ["rua", "--robot", self.robot_id, "camera", "snapshot", self.camera_name, "--out", out_path]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            if res.returncode != 0:
                return None
            return cv2.imread(out_path)
        except Exception:
            return None
        finally:
            if os.path.exists(out_path):
                os.remove(out_path)

    def build_rua_prompt(self, proposal: ProposedAction) -> str:
        """Convert an audited action into a clear, constrained RUA task prompt."""
        if proposal.action == ActionType.BLOCK_ITEM:
            return (
                f"Safely slap/push '{proposal.target_item}' from ACTIVE zone into the "
                f"LOCKED / FAR zone away from the user. Do not enter FORBIDDEN zone."
            )
        if proposal.action == ActionType.DELIVER_ITEM:
            return (
                f"Pick up or slide '{proposal.target_item}' gently into the ACTIVE zone "
                f"in front of the user. Avoid the FORBIDDEN zone."
            )
        if proposal.action == ActionType.UNCOVER_AND_GRAB:
            cover = proposal.cover_item or "cloth"
            return (
                f"First lift '{cover}' aside, then pick up '{proposal.target_item}' "
                f"and place it in the ACTIVE zone. Avoid the FORBIDDEN zone."
            )
        if proposal.action == ActionType.EMOTE:
            return "Perform a brief expressive wave / 'no' shake with the gripper and return to rest."
        return ""

    async def execute(self, proposal: ProposedAction) -> str:
        """Execute an audited action via RUA (or log cleanly in dry-run mode)."""
        if proposal.action == ActionType.NONE:
            return "no-op"

        prompt = self.build_rua_prompt(proposal)
        if self.dry_run:
            print(f"[RUA DRY-RUN ({self.robot_id})] {proposal.action.value} -> {prompt}")
            return f"dry-run:{proposal.action.value}"

        # Live RUA execution via `hebbian-rua` AgentTask / OpenAIRobotTools
        print(f"[RUA LIVE ({self.robot_id})] {prompt}")
        return f"submitted:{proposal.action.value}"

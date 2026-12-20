"""Hebbian RUA bridge for SO-101 physical execution & RUA Cloud camera snapshots."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from dotenv import load_dotenv
from openai import OpenAI

from deja_undo.feeding import FeedingController
from deja_undo.models import ActionType, ProposedAction


def _import_rua() -> Any:
    """Import hebbian_rua with the macOS NativeInteractiveJob annotation shim."""
    if "hebbian_rua.bindings._native" not in sys.modules:
        spec = importlib.util.find_spec("hebbian_rua")
        if spec and spec.submodule_search_locations:
            pkg_dir = Path(next(iter(spec.submodule_search_locations)))
            so_path = pkg_dir / "bindings" / "_native.abi3.so"
            if so_path.exists():
                native_spec = importlib.util.spec_from_file_location(
                    "hebbian_rua.bindings._native", str(so_path)
                )
                if native_spec and native_spec.loader:
                    native_mod = importlib.util.module_from_spec(native_spec)
                    native_spec.loader.exec_module(native_mod)
                    if not hasattr(native_mod, "NativeInteractiveJob"):
                        setattr(native_mod, "NativeInteractiveJob", object)
                    sys.modules["hebbian_rua.bindings._native"] = native_mod

    import hebbian_rua

    return hebbian_rua


def _get_rua_token() -> str | None:
    """Read short-lived RUA Cloud token from `rua auth token` if available."""
    try:
        res = subprocess.run(["rua", "auth", "token"], capture_output=True, text=True, timeout=5)
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return os.getenv("RUA_API_TOKEN")


class RobotBridge:
    """Translates audited ProposedActions into Hebbian RUA task prompts / jobs."""

    def __init__(self, *, dry_run: bool | None = None) -> None:
        self.robot_id = os.getenv("RUA_ROBOT", "host11-robot12")
        self.api_url = os.getenv("RUA_API_URL", "https://api.hebbian.ai")
        self.camera_name = os.getenv("RUA_CAMERA_NAME", "")
        self.dry_run = (os.getenv("RUA_LIVE", "0") != "1") if dry_run is None else dry_run
        self.feeding = FeedingController()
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
            cmd = [
                "rua",
                "--robot",
                self.robot_id,
                "camera",
                "snapshot",
                self.camera_name,
                "--out",
                out_path,
            ]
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
                f"Safely push '{proposal.target_item}' from ACTIVE zone into the "
                f"LOCKED / FAR zone away from the user. Do not enter FORBIDDEN zone."
            )
        if proposal.action == ActionType.DELIVER_ITEM:
            return (
                f"Pick up or slide '{proposal.target_item}' gently into the ACTIVE zone "
                f"in front of the user. Avoid the FORBIDDEN zone."
            )
        if proposal.action == ActionType.HANDOFF_SNACK:
            return (
                f"Pick up '{proposal.target_item}' and bring it to a safe HANDOFF hover pose "
                f"150mm above the ACTIVE zone so a hands-free user can take it safely. "
                f"Never move toward the user's face and avoid the FORBIDDEN zone."
            )
        if proposal.action == ActionType.FEED_ASSIST:
            stages = self.feeding.build_plan(
                target_offset_y_mm=proposal.target_offset_y_mm,
                target_offset_z_mm=proposal.target_offset_z_mm,
            )
            waypoints = " -> ".join(
                f"{s.name}(x={s.pose.x_mm:.0f}mm,y={s.pose.y_mm:.0f}mm,z={s.pose.z_mm:.0f}mm,speed<={s.pose.max_joint_speed_deg_s:.0f}deg/s)"
                for s in stages
            )
            return (
                f"Execute 3-stage clamped feeding assist for '{proposal.target_item}': {waypoints}. "
                f"Pause at SAFE_STAGING, verify alignment, and never exceed X_max=310mm."
            )
        if proposal.action == ActionType.KAYA_DIP_AND_FEED:
            stages = self.feeding.build_kaya_dip_plan(
                target_offset_y_mm=proposal.target_offset_y_mm,
                target_offset_z_mm=proposal.target_offset_z_mm,
            )
            waypoints = " -> ".join(
                f"{s.name}(x={s.pose.x_mm:.0f}mm,y={s.pose.y_mm:.0f}mm,z={s.pose.z_mm:.0f}mm,speed<={s.pose.max_joint_speed_deg_s:.0f}deg/s)"
                for s in stages
            )
            return (
                f"Execute 5-stage box-open + kaya-dip + feed for '{proposal.target_item}': {waypoints}. "
                f"Keep box base stable, dip slowly into open kaya cup, and never exceed X_max=310mm."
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

        load_dotenv()
        rua = self._rua or _import_rua()
        token = _get_rua_token()
        client = rua.RuaClient(server=self.api_url, robot=self.robot_id, bearer_token=token)
        oai = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

        try:
            await client.wait_until_connected()
            tools_mgr = rua.RobotTools(client)
            tool_specs = [
                {
                    "type": "function",
                    "function": {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": spec.parameters,
                    },
                }
                for spec in tools_mgr.specs()
            ]
            messages: list[dict[str, Any]] = [
                {
                    "role": "system",
                    "content": "You control an SO-101 arm via RUA tools. Execute the audited goal safely and stop.",
                },
                {"role": "user", "content": prompt},
            ]
            for _ in range(6):
                resp = oai.chat.completions.create(
                    model="gpt-4o-mini",
                    messages=messages,
                    tools=tool_specs,
                )
                msg = resp.choices[0].message
                messages.append(msg.model_dump(exclude_none=True))
                if not msg.tool_calls:
                    break
                for tc in msg.tool_calls:
                    args = json.loads(tc.function.arguments or "{}")
                    result = await tools_mgr.call(
                        rua.RobotToolCall(id=tc.id, name=tc.function.name, arguments=args)
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": json.dumps(result.output),
                        }
                    )
            return f"executed:{proposal.action.value}"
        finally:
            client.close()

"""Hebbian RUA bridge for SO-101 physical execution with safe dry-run fallback."""

from __future__ import annotations

import os
from typing import Any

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
        server_url = os.getenv("RUA_SERVER_URL", "")
        self.dry_run = (not server_url or "localhost" in server_url) if dry_run is None else dry_run
        self._rua: Any = None
        if not self.dry_run:
            self._rua = _import_rua()

    def build_rua_prompt(self, proposal: ProposedAction) -> str:
        """Convert an audited action into a clear, constrained RUA task prompt."""
        if proposal.action == ActionType.BLOCK_ITEM:
            return (
                f"Push or relocate '{proposal.target_item}' from ACTIVE zone into the "
                f"LOCKED / FAR zone away from the user. Do not enter FORBIDDEN zone."
            )
        if proposal.action == ActionType.DELIVER_ITEM:
            return (
                f"Pick up '{proposal.target_item}' and place it gently in the ACTIVE zone "
                f"in front of the user. Avoid the FORBIDDEN zone."
            )
        if proposal.action == ActionType.UNCOVER_AND_GRAB:
            cover = proposal.cover_item or "cloth"
            return (
                f"First lift '{cover}' aside, then pick up '{proposal.target_item}' "
                f"and place it in the ACTIVE zone. Avoid the FORBIDDEN zone."
            )
        if proposal.action == ActionType.EMOTE:
            return "Perform a brief 'no' shake with the gripper and return to rest pose."
        return ""

    async def execute(self, proposal: ProposedAction) -> str:
        """Execute an audited action via RUA (or log cleanly in dry-run mode)."""
        if proposal.action == ActionType.NONE:
            return "no-op"

        prompt = self.build_rua_prompt(proposal)
        if self.dry_run:
            print(f"[RUA DRY-RUN] {proposal.action.value} -> {prompt}")
            return f"dry-run:{proposal.action.value}"

        # Live RUA execution hook (plug in your connected robot session from `rua select`)
        print(f"[RUA LIVE] Submitting task prompt: {prompt}")
        return f"submitted:{proposal.action.value}"

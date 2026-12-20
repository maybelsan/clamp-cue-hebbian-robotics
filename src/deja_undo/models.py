"""Typed domain models for Gatekeep (episodic memory, safety rules, and audit logs)."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal
from pydantic import BaseModel, Field


class Zone(str, Enum):
    ACTIVE = "ACTIVE"
    LOCKED = "LOCKED"
    FORBIDDEN = "FORBIDDEN"


class RobotMode(str, Enum):
    GUARDIAN = "GUARDIAN"  # Doomscroll-slap + habit & mistake prevention
    TUTOR = "TUTOR"        # Helpful teaching & coaching mode


class AuditVerdict(str, Enum):
    ALLOW = "ALLOW"
    BLOCK = "BLOCK"
    INTERVENE = "INTERVENE"


class ActionType(str, Enum):
    NONE = "none"
    BLOCK_ITEM = "block_item"
    DELIVER_ITEM = "deliver_item"
    HANDOFF_SNACK = "handoff_snack"  # Safe hands-free accessibility hover/handoff
    FEED_ASSIST = "feed_assist"      # 3-stage clamped visual-aligned feeding trajectory
    KAYA_DIP_AND_FEED = "kaya_dip_and_feed"  # Open taped box -> pick toast -> dip kaya -> feed
    UNCOVER_AND_GRAB = "uncover_and_grab"
    EMOTE = "emote"


class EpisodicEvent(BaseModel):
    item_name: str
    action: str  # e.g., "taken", "moved", "hidden_under_cloth", "blocked"
    location_zone: Zone = Zone.ACTIVE
    summary: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class SafetyRule(BaseModel):
    rule_text: str
    item_name: str | None = None
    forbidden_zone: Zone | None = None
    max_count: int | None = None
    active: bool = True


class ProposedAction(BaseModel):
    action: ActionType
    target_item: str
    target_zone: Zone = Zone.ACTIVE
    cover_item: str | None = None
    signal_confirmed: bool = False
    target_offset_y_mm: float = 0.0
    target_offset_z_mm: float = 0.0
    vlm_reason: str = ""
    roast_line: str = ""


class AuditRecord(BaseModel):
    verdict: AuditVerdict
    proposed_action: ActionType
    executed_action: ActionType
    target_item: str
    reason: str
    vlm_reason: str = ""
    latency_ms: float = 0.0
    tokens_saved_by_gate: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

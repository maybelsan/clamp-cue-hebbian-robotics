"""Automated safety audit and token-saver tests for Gatekeep."""

import numpy as np

from deja_undo.auditor import SafetyAuditor
from deja_undo.memory import MemoryStore
from deja_undo.models import (
    ActionType,
    AuditVerdict,
    EpisodicEvent,
    ProposedAction,
    RobotMode,
    Zone,
)
from deja_undo.robot_bridge import RobotBridge
from deja_undo.vision_gate import LocalVisionGate


def test_auditor_overrides_vlm_hallucination_on_double_dose() -> None:
    store = MemoryStore(url="", key="")
    auditor = SafetyAuditor()

    # Deterministic history: Prop A already taken once.
    store.log_event(
        EpisodicEvent(item_name="A", action="taken", location_zone=Zone.ACTIVE, summary="Took A")
    )

    # Simulate a VLM hallucination proposing to deliver A again.
    hallucinated = ProposedAction(
        action=ActionType.DELIVER_ITEM,
        target_item="A",
        target_zone=Zone.ACTIVE,
        vlm_reason="User asked for A",
        roast_line="Here is A!",
    )
    executed, record = auditor.evaluate(hallucinated, store.get_events(), store.get_rules())

    assert record.verdict == AuditVerdict.INTERVENE
    assert executed.action == ActionType.BLOCK_ITEM
    assert executed.target_zone == Zone.LOCKED
    assert "Max 1 MORNING DOSE" in record.reason


def test_auditor_blocks_forbidden_zone_negative_steering() -> None:
    store = MemoryStore(url="", key="")
    auditor = SafetyAuditor()

    unsafe = ProposedAction(
        action=ActionType.DELIVER_ITEM,
        target_item="HOT_MUG",
        target_zone=Zone.FORBIDDEN,
        vlm_reason="Moving mug",
    )
    executed, record = auditor.evaluate(unsafe, store.get_events(), store.get_rules())

    assert record.verdict == AuditVerdict.BLOCK
    assert executed.action == ActionType.EMOTE


def test_auditor_blocks_banned_phone() -> None:
    store = MemoryStore(url="", key="")
    auditor = SafetyAuditor()

    phone_req = ProposedAction(
        action=ActionType.DELIVER_ITEM,
        target_item="PHONE",
        target_zone=Zone.ACTIVE,
    )
    executed, record = auditor.evaluate(phone_req, store.get_events(), store.get_rules())

    assert record.verdict == AuditVerdict.BLOCK
    assert executed.action == ActionType.BLOCK_ITEM


def test_local_vision_gate_saves_tokens_on_idle_frames() -> None:
    gate = LocalVisionGate(cooldown_seconds=1.0, estimated_tokens_per_frame=850)
    idle = np.zeros((480, 640, 3), dtype=np.uint8)

    # First 5 identical frames -> 0 cloud VLM calls.
    for i in range(5):
        res = gate.evaluate_frame(idle, now=float(i))
        assert res.triggered is False

    assert gate.frames_skipped == 5
    assert gate.frames_forwarded == 0
    assert gate.total_tokens_saved == 5 * 850

    # Inject motion into ACTIVE zone ([80..300, 220..440]) -> triggers VLM.
    moved = idle.copy()
    moved[250:400, 120:260] = 255
    res_move = gate.evaluate_frame(moved, now=10.0)
    assert res_move.triggered is True
    assert Zone.ACTIVE in res_move.triggered_zones
    assert gate.frames_forwarded == 1


def test_robot_bridge_builds_constrained_prompts() -> None:
    bridge = RobotBridge(dry_run=True)
    prompt = bridge.build_rua_prompt(
        ProposedAction(action=ActionType.BLOCK_ITEM, target_item="A", target_zone=Zone.LOCKED)
    )
    assert "LOCKED / FAR" in prompt
    assert "Do not enter FORBIDDEN" in prompt


def test_tutor_mode_allows_coaching_while_enforcing_forbidden_zone() -> None:
    store = MemoryStore(url="", key="")
    auditor = SafetyAuditor()

    coach = ProposedAction(
        action=ActionType.DELIVER_ITEM,
        target_item="SWAG",
        target_zone=Zone.ACTIVE,
        roast_line="Here is the swag item—let's inspect how it's built.",
    )
    _, rec_ok = auditor.evaluate(
        coach, store.get_events(), store.get_rules(), mode=RobotMode.TUTOR
    )
    assert rec_ok.verdict == AuditVerdict.ALLOW

    unsafe = ProposedAction(
        action=ActionType.DELIVER_ITEM,
        target_item="SWAG",
        target_zone=Zone.FORBIDDEN,
    )
    _, rec_block = auditor.evaluate(
        unsafe, store.get_events(), store.get_rules(), mode=RobotMode.TUTOR
    )
    assert rec_block.verdict == AuditVerdict.BLOCK

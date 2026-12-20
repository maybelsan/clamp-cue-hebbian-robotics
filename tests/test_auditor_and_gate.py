"""Automated safety audit and token-saver tests for Gatekeep."""

import json
import threading
import urllib.request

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
from deja_undo.server import AppState, create_server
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


def test_http_api_contract_for_healthcare_meds_and_computer_use() -> None:
    state = AppState(memory=MemoryStore(url="", key=""))
    srv = create_server(host="127.0.0.1", port=0, state=state)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"

        def post(path: str, body: dict) -> dict:
            req = urllib.request.Request(
                base + path,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read().decode("utf-8"))

        # 1. Contraindicated ALLERGY_X is always blocked
        r1 = post("/api/simulate", {"item": "ALLERGY_X", "action": "deliver_item"})
        assert r1["verdict"] == "BLOCK"
        assert r1["executed_action"] == "block_item"

        # 2. MED_A allowed first time, then logged taken -> second request triggers INTERVENE
        r2 = post("/api/simulate", {"item": "MED_A", "action": "deliver_item"})
        assert r2["verdict"] == "ALLOW"
        post("/api/simulate", {"item": "MED_A", "action": "taken"})
        r3 = post("/api/simulate", {"item": "MED_A", "action": "deliver_item"})
        assert r3["verdict"] == "INTERVENE"

        # 3. Mode toggle works via /api/mode
        r4 = post("/api/mode", {"mode": "TUTOR"})
        assert r4["mode"] == "TUTOR"
        with urllib.request.urlopen(base + "/api/state") as resp:
            st = json.loads(resp.read().decode("utf-8"))
        assert st["mode"] == "TUTOR"
        assert len(st["audits"]) == 3
    finally:
        srv.shutdown()
        srv.server_close()


def test_handoff_snack_prompt_and_allergy_guardrail() -> None:
    bridge = RobotBridge(dry_run=True)
    prompt = bridge.build_rua_prompt(
        ProposedAction(
            action=ActionType.HANDOFF_SNACK,
            target_item="SNACK_CUP",
            target_zone=Zone.ACTIVE,
        )
    )
    assert "HANDOFF hover pose" in prompt
    assert "Never move toward the user's face" in prompt

    store = MemoryStore(url="", key="")
    auditor = SafetyAuditor()
    unsafe_handoff = ProposedAction(
        action=ActionType.HANDOFF_SNACK,
        target_item="ALLERGY_X",
        target_zone=Zone.ACTIVE,
    )
    executed, record = auditor.evaluate(unsafe_handoff, store.get_events(), store.get_rules())
    assert record.verdict == AuditVerdict.BLOCK
    assert executed.action == ActionType.BLOCK_ITEM


def test_feeding_envelope_clamps_unsafe_pose_and_verifies_3_stage_plan() -> None:
    from deja_undo.feeding import FeedingController

    ctrl = FeedingController()
    # Request an unsafe forward reach (500mm) and huge offset (200mm)
    stages = ctrl.build_plan(
        target_offset_y_mm=200.0, target_offset_z_mm=-200.0, requested_x_mm=500.0
    )
    assert [s.name for s in stages] == [
        "PICK_UTENSIL",
        "SAFE_STAGING",
        "CONTROLLED_FEED_HOVER",
    ]
    final_pose = stages[-1].pose
    # Hard-clamped inside safe physical envelope and slow final approach speed
    assert final_pose.x_mm == 310.0
    assert final_pose.y_mm == 25.0
    assert final_pose.z_mm == 175.0
    assert final_pose.max_joint_speed_deg_s <= 12.0

    bridge = RobotBridge(dry_run=True)
    prompt = bridge.build_rua_prompt(
        ProposedAction(action=ActionType.FEED_ASSIST, target_item="SOFT_SPOON")
    )
    assert "PICK_UTENSIL" in prompt
    assert "CONTROLLED_FEED_HOVER" in prompt
    assert "X_max=310mm" in prompt


def test_mouth_signal_detector_debounce_and_auditor_signal_gate() -> None:
    from deja_undo.signal_detector import MouthSignalDetector

    detector = MouthSignalDetector(open_threshold=0.30, hold_seconds=0.6)
    # Mouth opens briefly (0.2s) -> not confirmed yet (prevents yawn/talking misfires)
    r1 = detector.evaluate_ratio(face_detected=True, mouth_open_ratio=0.45, now=1.0)
    r2 = detector.evaluate_ratio(face_detected=True, mouth_open_ratio=0.45, now=1.2)
    assert r1.signal_confirmed is False
    assert r2.signal_confirmed is False

    # Held >= 0.6s -> edge-triggered True once
    r3 = detector.evaluate_ratio(face_detected=True, mouth_open_ratio=0.45, now=1.65)
    r4 = detector.evaluate_ratio(face_detected=True, mouth_open_ratio=0.45, now=1.80)
    assert r3.signal_confirmed is True
    assert r4.signal_confirmed is False  # edge-triggered once per open

    # Auditor blocks FEED_ASSIST without signal_confirmed=True
    store = MemoryStore(url="", key="")
    auditor = SafetyAuditor()
    no_sig = ProposedAction(
        action=ActionType.FEED_ASSIST, target_item="SOFT_SPOON", signal_confirmed=False
    )
    exec_no, rec_no = auditor.evaluate(no_sig, store.get_events(), store.get_rules())
    assert rec_no.verdict == AuditVerdict.BLOCK
    assert exec_no.action == ActionType.NONE

    # Auditor allows FEED_ASSIST when signal_confirmed=True
    with_sig = ProposedAction(
        action=ActionType.FEED_ASSIST, target_item="KAYA_TOAST", signal_confirmed=True
    )
    exec_ok, rec_ok = auditor.evaluate(with_sig, store.get_events(), store.get_rules())
    assert rec_ok.verdict == AuditVerdict.ALLOW
    assert exec_ok.action == ActionType.FEED_ASSIST


def test_kaya_toast_and_tuna_sandwich_request_resolution_and_refs() -> None:
    from deja_undo.main import _load_reference_images_b64, resolve_user_food_request

    assert resolve_user_food_request("i want kaya toast") == "KAYA_TOAST"
    assert resolve_user_food_request("I want tuna sandwich please") == "TUNA_SANDWICH"
    assert len(_load_reference_images_b64()) == 2


def test_kaya_dip_and_feed_5_stage_plan_and_signal_gate() -> None:
    store = MemoryStore(url="", key="")
    auditor = SafetyAuditor()

    no_sig = ProposedAction(
        action=ActionType.KAYA_DIP_AND_FEED, target_item="KAYA_TOAST", signal_confirmed=False
    )
    _, rec_block = auditor.evaluate(no_sig, store.get_events(), store.get_rules())
    assert rec_block.verdict == AuditVerdict.BLOCK

    with_sig = ProposedAction(
        action=ActionType.KAYA_DIP_AND_FEED, target_item="KAYA_TOAST", signal_confirmed=True
    )
    _, rec_ok = auditor.evaluate(with_sig, store.get_events(), store.get_rules())
    assert rec_ok.verdict == AuditVerdict.ALLOW

    prompt = RobotBridge(dry_run=True).build_rua_prompt(with_sig)
    assert "HOOK_LID_LIP" in prompt
    assert "LIFT_AND_FOLD_LID" in prompt
    assert "DIP_KAYA_SAUCE" in prompt
    assert "CONTROLLED_FEED_HOVER" in prompt

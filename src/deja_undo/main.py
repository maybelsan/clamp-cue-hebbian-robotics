"""Full-stack Gatekeep runner: LocalVisionGate -> OpenAI VLM -> SafetyAuditor -> RUA."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import time
from functools import lru_cache
from pathlib import Path
import cv2
from dotenv import load_dotenv
from openai import OpenAI

from deja_undo.auditor import SafetyAuditor
from deja_undo.memory import MemoryStore
from deja_undo.models import ActionType, EpisodicEvent, ProposedAction, RobotMode, Zone
from deja_undo.robot_bridge import RobotBridge
from deja_undo.vision_gate import LocalVisionGate
from deja_undo.voice import speak_roast


ASSETS_DIR = Path(__file__).resolve().parents[2] / "assets"

SYSTEM_PROMPT = """You are Gatekeep, a sassy, caring desk & caregiving guardian robot arm.
Given a reference photo of our table's bread boxes, the live webcam frame, recent episodic memory, active safety rules, and any user_request, return JSON:
{
  "observed_event": {"item_name": "KAYA_TOAST|TUNA_SANDWICH|MED_A|MED_B|ALLERGY_X|WATER|COFFEE|PHONE|...", "action": "taken|moved|hidden|idle", "location_zone": "ACTIVE|LOCKED|FORBIDDEN", "summary": "..."} | null,
  "proposal": {
    "action": "none|block_item|deliver_item|handoff_snack|feed_assist|uncover_and_grab|emote",
    "target_item": "KAYA_TOAST|TUNA_SANDWICH|MED_A|MED_B|ALLERGY_X|WATER|COFFEE|PHONE|...",
    "target_zone": "ACTIVE|LOCKED|FORBIDDEN",
    "cover_item": null,
    "vlm_reason": "...",
    "roast_line": "Short 1-sentence sassy/caring line"
  }
}
Visual guide from reference photos:
- KAYA_TOAST: golden-yellow toasted bread (with round kaya dip cup) or white box with 'kaya toast' yellow sticky note.
- TUNA_SANDWICH: grilled striped panini/sandwich with tuna, lettuce & cucumber, or white box with 'tuna sandwich' yellow sticky note.
If user_request asks for kaya toast, pick KAYA_TOAST; if it asks for tuna sandwich, pick TUNA_SANDWICH.
"""


def resolve_user_food_request(user_request: str) -> str | None:
    """Deterministically map user's spoken/typed food request to canonical item ID."""
    q = user_request.lower()
    if "kaya" in q or "toast" in q:
        return "KAYA_TOAST"
    if "tuna" in q or "sandwich" in q:
        return "TUNA_SANDWICH"
    return None


@lru_cache(maxsize=4)
def _encode_reference_image(path: Path, _signature: tuple[int, int, int, int, int]) -> str:
    """Reuse encoded bytes while the file metadata is unchanged."""
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _load_reference_images_b64() -> list[str]:
    """Load local reference photos (closed + open bread boxes) for 1-shot VLM grounding."""
    refs: list[str] = []
    for name in ("bread_boxes_open.jpg", "bread_boxes_closed.jpg"):
        p = ASSETS_DIR / name
        if p.exists():
            stat = p.stat()
            signature = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            refs.append(_encode_reference_image(p, signature))
    return refs


def classify_frame(
    client: OpenAI,
    frame_bgr: cv2.typing.MatLike,
    history: list[EpisodicEvent],
    rules_text: list[str],
    *,
    user_request: str | None = None,
) -> tuple[EpisodicEvent | None, ProposedAction]:
    """Call OpenAI Vision only when LocalVisionGate triggers."""
    _, buf = cv2.imencode(".jpg", frame_bgr)
    b64 = base64.b64encode(buf.tobytes()).decode("ascii")
    context = {
        "user_request": user_request,
        "requested_item_hint": resolve_user_food_request(user_request or ""),
        "recent_memory": [e.model_dump(mode="json") for e in history[-8:]],
        "active_rules": rules_text,
    }
    user_content: list[dict[str, object]] = [{"type": "text", "text": json.dumps(context)}]
    for ref_b64 in _load_reference_images_b64():
        user_content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{ref_b64}", "detail": "low"},
            }
        )
    user_content.append(
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
    )
    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
    )
    data = json.loads(resp.choices[0].message.content or "{}")
    ev_raw = data.get("observed_event")
    event = EpisodicEvent(**ev_raw) if ev_raw else None
    proposal = ProposedAction(**data.get("proposal", {"action": "none", "target_item": "NONE"}))
    return event, proposal


async def run_loop(camera_index: int = 0) -> None:
    load_dotenv()
    memory = MemoryStore()
    auditor = SafetyAuditor()
    gate = LocalVisionGate()
    robot = RobotBridge()
    mode = RobotMode(os.getenv("GATEKEEP_MODE", "GUARDIAN").upper())
    api_key = os.getenv("OPENAI_API_KEY")
    client = OpenAI(api_key=api_key) if api_key and not api_key.startswith("sk-...") else None

    use_rua_cam = bool(robot.camera_name)
    cap = None if use_rua_cam else cv2.VideoCapture(camera_index)
    if not use_rua_cam and (cap is None or not cap.isOpened()):
        print("No RUA camera or local webcam detected; running single simulated dry-run cycle.")
        proposal = ProposedAction(
            action=ActionType.DELIVER_ITEM,
            target_item="A",
            target_zone=Zone.ACTIVE,
            vlm_reason="Simulated user request for A",
            roast_line="Here is Prop A.",
        )
        memory.log_event(
            EpisodicEvent(item_name="A", action="taken", summary="User took MORNING DOSE (A)")
        )
        audited, record = auditor.evaluate(
            proposal, memory.get_events(), memory.get_rules(), mode=mode
        )
        memory.log_audit(record)
        speak_roast(audited.roast_line)
        await robot.execute(audited)
        return

    print(f"Gatekeep running in {mode.value} mode on {robot.robot_id}. Press Ctrl+C to stop.")
    try:
        while True:
            if use_rua_cam:
                frame = robot.capture_rua_frame()
                ok = frame is not None
            else:
                assert cap is not None
                ok, frame = cap.read()

            if not ok or frame is None:
                await asyncio.sleep(0.2)
                continue

            gate_res = gate.evaluate_frame(frame)
            if not gate_res.triggered or client is None:
                await asyncio.sleep(0.15)
                continue

            t0 = time.perf_counter()
            history = memory.get_events()
            rules = memory.get_rules()
            event, proposal = classify_frame(client, frame, history, [r.rule_text for r in rules])
            if event is not None:
                memory.log_event(event)
                history.append(event)

            latency_ms = (time.perf_counter() - t0) * 1000.0
            audited, record = auditor.evaluate(
                proposal,
                history,
                rules,
                mode=mode,
                latency_ms=latency_ms,
                tokens_saved_by_gate=gate.total_tokens_saved,
            )
            memory.log_audit(record)
            speak_roast(audited.roast_line)
            await robot.execute(audited)
    finally:
        if cap is not None:
            cap.release()


def main() -> None:
    asyncio.run(run_loop())


if __name__ == "__main__":
    main()

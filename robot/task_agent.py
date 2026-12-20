"""HELP mode (contract section 6): POST /task runs RUA's own agent loop on the service's client.

Loop = run_openai from ~/Projects/rua/examples/python/agent_quickstart.py (AgentRobotTools,
OpenAIRobotTools, agent_task), with a turn cap, a joint-speed cap, a safety prompt and a
fail-fast arm check. Imported lazily by service.py so gestures never depend on it.
"""

import asyncio
import json
import math
import os
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from uuid import uuid4

sys.path.insert(0, os.path.expanduser("~/Projects/rua/examples/python"))

from agent_quickstart import (  # noqa: E402  (RUA's reference agent loop pieces)
    AgentRobotTools,
    must_stop_after_tools,
    next_observation_revisions,
)
from hebbian_rua import RobotToolCall, TaskOutcome, agent_task, filter_job_actions  # noqa: E402
from hebbian_rua.client.contract.server_api import ArmMode  # noqa: E402
from hebbian_rua.client.llm.openai import OpenAIRobotTools  # noqa: E402

MODEL = os.environ.get("TASK_MODEL", "gpt-6.1-terra")
MAX_TURNS = int(os.environ.get("TASK_MAX_TURNS", "16"))
# Default deliberation made each turn ~7 s (13:10 run: 85 s of 119 s was model time). Low effort is ~2-3x faster.
REASONING_EFFORT = os.environ.get("TASK_REASONING_EFFORT", "low")
SPEED_CAP = float(os.environ.get("TASK_MAX_JOINT_SPEED", "0.8"))  # rad/s, profile max 2.5
ENV_FILE = os.path.expanduser("~/Projects/hebbian-robotics-v1/app/.env")
OFFLINE_MODES = {ArmMode.disconnected, ArmMode.reconnected, ArmMode.faulted}


def openai_key() -> str:
    key = os.environ.get("OPENAI_API_KEY")
    if key:
        return key
    with open(ENV_FILE) as f:
        for line in f:
            k, _, v = line.strip().partition("=")
            if k.strip() == "OPENAI_API_KEY" and v.strip():
                return v.strip().strip('"').strip("'")
    raise RuntimeError("OPENAI_API_KEY not found in app/.env")


def handoff_xyz(pan_offset_deg: float) -> list[float]:
    """Fixed HANDOFF spot on the table in front of the user (base frame, metres)."""
    raw = os.environ.get("TASK_HANDOFF_XYZ")
    if raw:
        return [float(v) for v in raw.split(",")]
    r, z = 0.22, 0.05
    a = math.radians(pan_offset_deg)  # the user sits along the gesture "forward" direction
    return [round(r * math.cos(a), 3), round(r * math.sin(a), 3), z]


def safety_prompt(handoff: list[float], pan_offset_deg: float) -> str:
    # Operator decision 13:05 SGT: the workspace is clear and supervised; be decisive, not cautious.
    return (
        "You are Clamp, a desk-companion SO-101 arm helping a person at their desk (cups, bottles, boxes, small light items). "
        "The workspace around the arm is CLEAR and a human operator is supervising, so act decisively: do the task, "
        "do not refuse because of uncertainty, and do not ask for permission. "
        "SPEED MATTERS: every turn costs seconds, so use as FEW turns as possible. Arm state and camera images are already "
        "in each observation: do NOT call observe_robot or task_progress. Do NOT call preview_pose unless a previous move "
        "came back 'limited'. Put MANY steps in ONE run_job (e.g. open gripper, move above the object, descend, close, "
        "lift, move over the target, descend, open, lift away) instead of one small move per turn. Stay well inside the "
        "arm's reach (about 0.10-0.25 m from the base, 0.03-0.20 m high) so moves are not limited. "
        "HOW TO WORK: 1) If you cannot see the object, SEARCH for it with one sweep job (look left, centre, right, down) "
        "then act. 2) Grasp from above with the gripper open wide. 3) If a grasp misses, adjust once and retry. "
        f"5) To hand something to the person, put it at the HANDOFF spot {handoff} m (base frame, +X forward, +Y left, +Z up; "
        f"the person sits about {pan_offset_deg:.0f} degrees of pan from +X). "
        "ONLY HARD RULE: never aim the gripper at a person's face or body and never push into a person. "
        "Finish as soon as the task is done, with one short sentence a person can hear."
    )


class CappedTools(AgentRobotTools):
    """Clamp every run_job move to SPEED_CAP and record a compact step log."""

    steps: list[dict] | None = None

    async def execute(self, calls: Sequence[RobotToolCall], wrap=None, *, expected_revision=None, expected_revisions=None):
        capped = [replace(c, arguments=_cap_speed(c.arguments)) if c.name == "run_job" else c for c in calls]
        t = time.perf_counter()
        results = await super().execute(capped, wrap, expected_revision=expected_revision, expected_revisions=expected_revisions)
        ms = (time.perf_counter() - t) * 1000
        if self.steps is not None:
            for r in results:
                self.steps.append(
                    {
                        "tool": r.call.name,
                        "args": json.dumps(r.call.arguments)[:400],
                        "result": (r.text or "")[:300],
                        "error": bool(r.is_error),
                        "ms": round(ms),
                    }
                )
        return results


SPEED_KEY = "max_joint_speed_degrees_per_second"  # the tool schema's only speed field (model units)
SPEED_CAP_DEG = math.degrees(SPEED_CAP)


def _cap_speed(obj):
    if isinstance(obj, dict):
        out = {k: _cap_speed(v) for k, v in obj.items()}
        if isinstance(out.get(SPEED_KEY), (int, float)):
            out[SPEED_KEY] = min(float(out[SPEED_KEY]), SPEED_CAP_DEG)
        elif "goal" in out:  # a move step without a speed: cap it
            out[SPEED_KEY] = round(SPEED_CAP_DEG, 1)
        return out
    if isinstance(obj, list):
        return [_cap_speed(v) for v in obj]
    return obj


async def arm_ready(client, arm: str, allow_enable: bool) -> str | None:
    """None if the arm can take a task, else a clear reason. Fails fast (2 s)."""
    try:
        async with asyncio.timeout(2.0):
            st = await client.arm(arm).state()
    except TimeoutError:
        return "arm offline: no state within 2 s"
    except Exception as e:  # e.g. HTTP 409 "Waiting for the assigned controller to connect"
        return f"arm offline: {str(e)[:200]}"
    if st.mode in OFFLINE_MODES:
        return f"arm offline: mode {st.mode.value}"
    if st.mode == ArmMode.disabled:
        if not allow_enable:
            return "arm is disabled (motors off); enable it under supervision first"
        r = await client.arm(arm).enable()
        if not getattr(r, "completed", False):
            return f"could not enable the arm: {str(r)[:200]}"
    return None


async def run_task(client, arm: str, cameras: list[str], instruction: str, *, pan_offset_deg: float, allow_enable: bool) -> dict:
    """Run one agent task to completion. Raises CancelledError on /stop (jobs get cancelled)."""
    from openai import AsyncOpenAI

    t_start = time.perf_counter()
    steps: list[dict] = []
    reason = await arm_ready(client, arm, allow_enable)
    if reason:
        return {"ok": False, "summary": reason, "run_ms": round((time.perf_counter() - t_start) * 1000), "steps": steps, "offline": True}
    handoff = handoff_xyz(pan_offset_deg)
    finish = None
    text_out = ""
    turns = 0
    async with agent_task(client, instruction, report_error=lambda m: print(m, file=sys.stderr)) as lifecycle:
        robot = lifecycle.robot_tools(
            CappedTools(client, arm, optional_cameras=cameras).map_tools(filter_job_actions(lambda a: a != "joints"))
        )
        robot.task = lifecycle
        robot.steps = steps
        instructions = (
            safety_prompt(handoff, pan_offset_deg)
            + " Use the robot tools with Cartesian targets and gripper actions. Pose targets are in the server world "
            "frame. Preview answers feasibility without moving. The loop supplies arm state and camera images after "
            "action batches. Use task_progress for your plan. Call finish alone to report the outcome. "
            "Robot context: " + json.dumps(await robot.context())
        )
        tools = OpenAIRobotTools(robot)
        pending = [{"role": "user", "content": instruction}]
        prev_id = None
        revisions: Mapping[str, int] | None = None
        cache_key = f"clamp-task-{uuid4()}"
        async with AsyncOpenAI(api_key=openai_key()) as oai:
            while turns < MAX_TURNS:
                turns += 1
                if revisions is None or await robot.observation_is_stale(revisions):
                    obs = await tools.observe(wait_for_recovery=False)
                    pending.append(obs.message)
                    revisions = obs.revisions
                t = time.perf_counter()
                response = await oai.responses.create(
                    model=MODEL,
                    instructions=instructions,
                    tools=tools.tools,
                    input=pending,
                    previous_response_id=prev_id,
                    store=True,
                    prompt_cache_key=cache_key,
                    reasoning={"effort": REASONING_EFFORT},
                )
                model_ms = round((time.perf_counter() - t) * 1000)
                if response.status != "completed":
                    raise RuntimeError(f"OpenAI response {response.status}: {response.incomplete_details or response.error}")
                steps.append({"tool": "model", "turn": turns, "ms": model_ms, "calls": [c.name for c in tools.tool_calls(response)]})
                turn = await tools.execute(response, expected_revisions=revisions, include_model_output=False)
                prev_id = response.id
                pending = turn.messages
                text_out = response.output_text or text_out
                if robot.finish is not None:
                    finish = robot.finish
                    break
                if must_stop_after_tools(turn.results) or not turn.results:
                    break
                revisions = next_observation_revisions(revisions, turn.results)
        if finish is not None:
            lifecycle.outcome = TaskOutcome(finish.outcome)
            lifecycle.detail = finish.reason
    run_ms = round((time.perf_counter() - t_start) * 1000)
    if finish is not None:
        return {"ok": finish.outcome == "succeeded", "outcome": finish.outcome, "summary": finish.reason, "run_ms": run_ms, "turns": turns, "steps": steps}
    summary = text_out or ("turn limit reached" if turns >= MAX_TURNS else "stopped after a fault or uncertain outcome")
    return {"ok": False, "outcome": "unknown", "summary": summary[:400], "run_ms": run_ms, "turns": turns, "steps": steps}

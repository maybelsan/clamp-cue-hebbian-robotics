"""Local-only SO-101 simulation. No robot connection, cloud URL or real device path."""

import os
import sys
from math import ceil, degrees
from pathlib import Path

import mujoco as mj
import numpy as np
from hebbian_rua import Job

ROOT = Path(__file__).resolve().parent / ".local"
# Felix's exported service defines the gesture library and its typed RUA job builder.
# Force inert settings before importing. Never start its server, camera, or Robot.start().
os.environ.update(RUA_TARGET="sim", ARMCAM="off")
sys.path.insert(0, str(ROOT / "robot"))
from gestures import HOME
from service import GESTURES, build_job


class SimArm:
    def __init__(self):
        spec = mj.MjSpec.from_file(str(ROOT / "robots/so101/robot.urdf"))
        # URDF convex hulls intersect at the permanent base/shoulder joint.
        # Keep the welded base explicit and exclude just this adjacent pair.
        spec.compiler.fusestatic = False
        spec.add_exclude(bodyname1="base_link", bodyname2="shoulder_link")
        self.model = spec.compile()
        if [self.model.joint(i).name for i in range(self.model.njnt)] != [
            "shoulder_pan",
            "shoulder_lift",
            "elbow_flex",
            "wrist_flex",
            "wrist_roll",
            "gripper",
        ]:
            raise ValueError("Unexpected SO-101 model")
        self.data = mj.MjData(self.model)
        self.home = np.deg2rad(HOME + [20])
        self.data.qpos[:] = self.home
        mj.mj_forward(self.model, self.data)
        self.ready = True

    def run(self, name):
        if not self.ready or name != "shake_no":
            raise ValueError("Simulation unavailable")
        self.ready = False
        m, d = self.model, self.data
        job = Job.model_validate_json(build_job(GESTURES[name]).model_dump_json())
        trace = []
        start = d.time
        peak = 0
        for step in job.steps:
            move = step.arms["arm"]
            goal = np.array([*move.goal.joints, self.home[-1]])
            if np.any(goal < m.jnt_range[:, 0]) or np.any(goal > m.jnt_range[:, 1]):
                raise ValueError("Joint limit")
            initial = d.qpos.copy()
            distance = np.max(np.abs(goal - initial))
            duration = max(
                0.25, 2 * distance / move.max_joint_speed, np.sqrt(6 * distance / 5)
            )
            count = ceil(duration / m.opt.timestep)
            # The URDF has no actuators. Use a smooth minimum-jerk trajectory and
            # inverse-dynamics tracking. This measures simulated motion, not servo timing.
            for k in range(1, count + 151):
                u = min(k / count, 1)
                ref = initial + (goal - initial) * (10 * u**3 - 15 * u**4 + 6 * u**5)
                vel = (goal - initial) * 30 * u**2 * (1 - u) ** 2 / duration
                acc = 2200 * (ref - d.qpos) + 90 * (vel - d.qvel)
                mj.mj_mulM(m, d, d.qfrc_applied, acc)
                d.qfrc_applied[:] += d.qfrc_bias
                mj.mj_step(m, d)
                if (
                    d.ncon
                    or not np.isfinite(d.qpos).all()
                    or np.any(d.qpos < m.jnt_range[:, 0])
                    or np.any(d.qpos > m.jnt_range[:, 1])
                ):
                    raise ValueError("Invalid trajectory")
                peak = max(peak, abs(degrees(d.qpos[0])))
            if np.max(np.abs(d.qpos - goal)) > 0.01:
                raise ValueError("Waypoint tracking error")
            trace.append(round(degrees(d.qpos[0]), 2))
        if peak < 5 or np.max(np.abs(d.qpos - self.home)) > 0.01:
            raise ValueError("Motion not verified")
        self.ready = True
        return dict(
            status="SIMULATED",
            gesture=name,
            peak_deg=round(peak, 2),
            pan_deg=trace,
            simulation_seconds=round(d.time - start, 3),
            returned_home=True,
        )

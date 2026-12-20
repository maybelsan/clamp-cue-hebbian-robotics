"""Sim-only probe: move to candidate joint poses, print tool xyz. Never run on cloud."""

import asyncio
import json
import math
import os
import sys
import time

os.environ["RUA_API_URL"] = "http://127.0.0.1:8792"  # hard pin: sim only

from hebbian_rua import RuaClient
from hebbian_rua.client.contract.server_api import Job, JobJointsGoal, JobMove, JobStep


def rad(ds):
    return [math.radians(d) for d in ds]


async def main():
    poses = json.loads(sys.argv[1])
    accel = float(sys.argv[2]) if len(sys.argv) > 2 else None
    async with RuaClient("http://127.0.0.1:8792") as c:
        await c.connect_to_robot("robot-probe", record=False)
        for p in poses:
            job = Job(steps=[JobStep(arms={"arm": JobMove(goal=JobJointsGoal(joints=rad(p)), max_joint_speed=2.5, max_joint_acceleration=accel)})])
            out = await c.compile_job(job)
            if not hasattr(out, "artifact"):
                print("REJECT", p, out)
                continue
            t = time.perf_counter()
            h = await c.start_compiled_job_execution(out.artifact.compilation_id, purpose="probe")
            r = await h.wait()
            s = await c.state()
            a = s.arms[0]
            print(p, "->", [round(x, 3) for x in a.tool.position], "deg", [round(math.degrees(x), 1) for x in a.measured_joints], f"{time.perf_counter()-t:.2f}s", r.phase.kind if hasattr(r.phase, 'kind') else r.phase)


asyncio.run(main())

"""Sim-only: does an open interactive job start motion faster than a compiled batch job?

Opens one interactive job, sends a tool target 4 cm to the side, traces commanded vs
measured joints at the state-stream rate, then returns. Never run against the cloud.
"""

import asyncio
import math
import sys
import time

from hebbian_rua import RuaClient
from hebbian_rua.client.contract.server_api import LivePose, QuaternionOrientation

SIM = "http://127.0.0.1:8792"


async def trace(c, base_m, base_c, t0, secs=0.7):
    rows = []
    end = time.time() + secs
    while time.time() < end:
        cur = c.change_stamp()
        a = (await c.state()).arms[0]
        samp = int(getattr(a.sampled_unix_nano, "root", a.sampled_unix_nano)) / 1e6
        dm = max(abs(x - y) for x, y in zip(a.measured_joints, base_m))
        dc = max(abs(x - y) for x, y in zip(a.commanded_joints or base_c, base_c))
        rows.append((samp - t0, math.degrees(dc), math.degrees(dm), str(a.mode)))
        try:
            await asyncio.wait_for(c.wait_for_change(cur), 0.2)
        except TimeoutError:
            pass
    return rows


async def main():
    speed = float(sys.argv[1]) if len(sys.argv) > 1 else None
    async with RuaClient(SIM) as c:
        await c.connect_to_robot("robot-interactive-probe", record=False)
        arm = c.arm("arm")
        t = time.perf_counter()
        async with arm.interactive_job(max_joint_speed=speed) as job:
            print(f"interactive job open {(time.perf_counter()-t)*1000:.1f} ms id={job.id}")
            await asyncio.sleep(0.3)
            for dy in (0.04, 0.0, -0.04, 0.0):
                a = (await c.state()).arms[0]
                pos = list(a.tool.position)
                q = list(a.tool.quaternion)
                base_m, base_c = list(a.measured_joints), list(a.commanded_joints or a.measured_joints)
                target = LivePose(position=[pos[0], dy, pos[2]], orientation=None)
                t0 = time.time() * 1000
                t = time.perf_counter()
                await job.update(target)
                upd = (time.perf_counter() - t) * 1000
                rows = await trace(c, base_m, base_c, t0)
                first_c = next((r[0] for r in rows if r[1] > 0.05), None)
                first_m = next((r[0] for r in rows if r[2] > 0.5), None)
                print(f"dy={dy:+.2f} update {upd:.1f} ms; first cmd>0.05deg sample {first_c and round(first_c)} ms; first meas>0.5deg sample {first_m and round(first_m)} ms")
                for r in rows[:6]:
                    print(f"   sampled {r[0]:7.1f}  d_cmd {r[1]:6.2f}  d_meas {r[2]:6.2f}  {r[3]}")
                await asyncio.sleep(0.8)
            await job.hold()
    print("finished")


asyncio.run(main())

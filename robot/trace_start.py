"""Sim-only: fire a gesture at the service, then log state samples (commanded vs measured)."""

import asyncio
import http.client
import controller_auth
import json
import math
import sys
import time

from hebbian_rua import RuaClient


async def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "look_around"
    async with RuaClient("http://127.0.0.1:8792") as c:
        s0 = (await c.state()).arms[0]
        base_m, base_c = list(s0.measured_joints), list(s0.commanded_joints)
        conn = http.client.HTTPConnection("127.0.0.1", 8799)
        conn.request("GET", "/health", headers=controller_auth.headers())
        if json.loads(conn.getresponse().read()).get("target") != "sim":
            raise RuntimeError("Trace requires simulator")
        t0 = time.time() * 1000
        conn.request("POST", "/gesture", body=json.dumps({"name": name}), headers={**controller_auth.headers(), "Content-Type": "application/json"})
        print(conn.getresponse().read().decode())
        t_end = time.time() + 0.6
        rows = []
        while time.time() < t_end:
            cur = c.change_stamp()
            a = (await c.state()).arms[0]
            samp = int(getattr(a.sampled_unix_nano, "root", a.sampled_unix_nano)) / 1e6
            dm = max(abs(x - y) for x, y in zip(a.measured_joints, base_m))
            dc = max(abs(x - y) for x, y in zip(a.commanded_joints or base_c, base_c))
            rows.append((time.time() * 1000 - t0, samp - t0, math.degrees(dc), math.degrees(dm), str(a.mode)))
            try:
                await asyncio.wait_for(c.wait_for_change(cur), 0.2)
            except TimeoutError:
                pass
        for r in rows:
            print(f"rx {r[0]:7.1f}  sampled {r[1]:7.1f}  d_cmd {r[2]:6.2f}deg  d_meas {r[3]:6.2f}deg  {r[4]}")


asyncio.run(main())

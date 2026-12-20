"""Latency bench for the robot service (sim) + read-only RUA Cloud state RTT.

  uv run --project ~/Projects/rua --locked python robot/bench.py            # sim gestures + preempt
  uv run --project ~/Projects/rua --locked python robot/bench.py --cloud-read  # READ-ONLY cloud RTT

Never moves the cloud arm: --cloud-read only issues GET /state over one keep-alive TLS connection.
"""

import http.client
import controller_auth
import json
import os
import statistics
import sys
import time

SERVICE = ("127.0.0.1", 8799)


def ms():
    return time.time() * 1000.0


class Conn:
    def __init__(self):
        self.c = http.client.HTTPConnection(*SERVICE, timeout=10)

    def req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        t = time.perf_counter()
        self.c.request(method, path, body=data, headers={**controller_auth.headers(), "Content-Type": "application/json"})
        r = self.c.getresponse()
        out = json.loads(r.read())
        return r.status, out, (time.perf_counter() - t) * 1000


def wait_done(conn, run_id, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        _, m, _ = conn.req("GET", "/metrics")
        for rec in m["history"]:
            if rec.get("run_id") == run_id and "outcome" in rec:
                return rec
        time.sleep(0.05)
    return None


def pct(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))
    return round(xs[k], 1)


def bench_sim(reps):
    conn = Conn()
    st, h, rtt = conn.req("GET", "/health")
    if st != 200 or h.get("target") != "sim":
        raise RuntimeError("Bench requires simulator")
    print("health", h, f"{rtt:.2f} ms")
    health_rtts = [conn.req("GET", "/health")[2] for _ in range(50)]
    print(f"service /health keep-alive RTT p50 {statistics.median(health_rtts):.2f} ms")
    rows = []
    for _ in range(reps):
        for name in h["gestures"]:
            t0 = ms()
            st, out, rtt = conn.req("POST", "/gesture", {"name": name, "t0": t0})
            rec = wait_done(conn, out.get("run_id"))
            rows.append((name, rtt, out.get("accepted_ms"), rec and rec.get("first_motion_ms"), rec and rec.get("done_ms"), rec and rec.get("outcome")))
            print(f"{name:14s} client_rtt {rtt:6.1f}  accepted_ms {out.get('accepted_ms')!s:>7}  first_motion_ms {rows[-1][3] and round(rows[-1][3],1)!s:>7}  done_ms {rows[-1][4] and round(rows[-1][4])!s:>6}  {rows[-1][5]}")
    acc = [r[1] for r in rows]
    mot = [r[3] for r in rows]
    print(f"\nPOST /gesture client RTT (accept): p50 {pct(acc,50)} p90 {pct(acc,90)} max {pct(acc,100)} ms (n={len(acc)})")
    print(f"recv -> first joint change >0.5deg: p50 {pct(mot,50)} p90 {pct(mot,90)} max {pct(mot,100)} ms")

    # Preemption: latest wins while a gesture runs.
    pre = []
    for _ in range(reps * 3):
        conn.req("POST", "/gesture", {"name": "look_around"})
        time.sleep(0.6)
        st, out, rtt = conn.req("POST", "/gesture", {"name": "shake_no", "t0": ms()})
        rec = wait_done(conn, out.get("run_id"))
        pre.append((rtt, rec and rec.get("first_motion_ms"), rec and rec.get("outcome")))
        time.sleep(0.2)
    print(f"PREEMPT accept RTT: p50 {pct([p[0] for p in pre],50)} max {pct([p[0] for p in pre],100)} ms; outcomes {[p[2] for p in pre]}")
    st, out, rtt = conn.req("POST", "/stop")
    print("stop", out, f"{rtt:.1f} ms")


def bench_cloud_read(n=30):
    sess = json.load(open(os.path.expanduser("~/.config/rua/cloud-session.json")))
    token = sess["access_token"]  # never printed
    robot = "945a9ed8-bf27-4790-9c84-63fead891cc2"
    host = "api.hebbianrobotics.com"
    t = time.perf_counter()
    c = http.client.HTTPSConnection(host, timeout=10)
    c.connect()
    print(f"TCP+TLS connect {(time.perf_counter()-t)*1000:.1f} ms")
    hdr = {"Authorization": f"Bearer {token}", "X-Rua-Client-Version": "0.3.0"}
    rtts = []
    for i in range(n):
        t = time.perf_counter()
        c.request("GET", f"/v1/robots/{robot}/state", headers=hdr)
        r = c.getresponse()
        body = r.read()
        rtts.append((time.perf_counter() - t) * 1000)
        if i == 0:
            print("status", r.status, "bytes", len(body))
    print(f"cloud GET /state warm keep-alive RTT: p50 {statistics.median(rtts):.1f} min {min(rtts):.1f} max {max(rtts):.1f} ms (n={n})")
    if r.status == 200:
        d = json.loads(body)
        arms = d.get("arms", [])
        if arms:
            age = time.time() * 1000 - int(arms[0].get("sampled_unix_nano") or 0) / 1e6
            print(f"cloud state sample age at receipt ~{age:.0f} ms (clock skew included), mode {arms[0].get('mode')}")


if __name__ == "__main__":
    if "--cloud-read" in sys.argv:
        bench_cloud_read()
    else:
        bench_sim(int(os.environ.get("REPS", "2")))

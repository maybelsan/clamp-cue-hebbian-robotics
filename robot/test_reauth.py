"""Unit test (fakes, no network): RUA Cloud 401 -> rebuild the client from the CLI sign-in, with backoff.

  RUA_TARGET=cloud RUA_CLOUD_MOTION_SUPERVISED=yes ARMCAM=off uv run --project ~/Projects/rua --locked python robot/test_reauth.py
Nothing here connects to RUA: RuaClient and cloud_token are replaced by fakes.
"""

import asyncio
import json
import os
import sys

os.environ.setdefault("RUA_TARGET", "cloud")
os.environ.setdefault("RUA_CLOUD_MOTION_SUPERVISED", "yes")  # import-time guard only; fakes never move anything
os.environ.setdefault("ARMCAM", "off")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import service  # noqa: E402


class Http401(Exception):
    status = 401

    def __str__(self):
        return 'HTTP 401: {"detail":"Sign in to access shared Workspaces."}'


class FakeArm:
    def __init__(self, fail):
        self.fail = fail

    async def state(self):
        if self.fail:
            raise Http401()

        class S:
            mode = "holding"
            fault = None
            revision = 1

        return S()


class FakeClient:
    made: list = []
    fail_connects = 0

    def __init__(self, url=None, robot=None, bearer_token=None, expired=False):
        self.token, self.expired, self.closed = bearer_token, expired, False
        FakeClient.made.append(self)

    async def connect_to_robot(self, *a, **k):
        if FakeClient.fail_connects > 0:
            FakeClient.fail_connects -= 1
            raise ConnectionError("network blip")

    async def state(self):
        if self.expired:
            raise Http401()

    async def get_session(self):
        if self.expired:
            raise Http401()

    def arm(self, name):
        return FakeArm(self.expired)

    async def close(self):
        self.closed = True


async def main():
    service.RuaClient = FakeClient
    tokens = iter(f"tok-{i}" for i in range(2, 99))
    service.cloud_token = lambda: next(tokens)
    R = service.ROBOT
    ok = []

    # 1. detection
    ok.append(service.is_auth_error(Http401()) and service.is_auth_error(Exception('HTTP 401: Sign in to access shared Workspaces'))
              and not service.is_auth_error(Exception("HTTP 409: Waiting for the assigned controller to connect")))
    print("1 detect 401 (not 409):", ok[-1])

    # 2. arm watch sees 401 -> background re-auth swaps the client, old one closed
    old = FakeClient(bearer_token="tok-1", expired=True)
    R.client = old
    watch = asyncio.create_task(R._arm_watch())
    await asyncio.sleep(2.6)
    watch.cancel()
    ok.append(R.client is not old and R.client.token == "tok-2" and old.closed and R.arm_health.get("mode") == "reauthenticating")
    print("2 arm watch 401 -> new client tok-2, old closed:", ok[-1], "| health during:", R.arm_health.get("mode"))

    # 3. backoff: two failed connects, then success (1 s + 2 s waits)
    R._reauth_at = 0.0
    FakeClient.fail_connects = 2
    t = asyncio.get_running_loop().time()
    res = await R.reauth("test backoff")
    ok.append(res and FakeClient.fail_connects == 0 and R.client.token == "tok-5")
    print(f"3 backoff 2 failures then ok in {asyncio.get_running_loop().time() - t:.1f}s:", ok[-1], R.client.token)

    # 4. a command hitting 401 returns 503 're-signing in' and triggers re-auth
    R._reauth_at = 0.0
    R.warm = True

    async def boom(*a, **k):
        raise Http401()

    R.gesture = boom
    R.compiled = {"wave": "x"}
    before = R.client
    raw = await service.route("POST", "/gesture", json.dumps({"name": "wave"}).encode())
    await asyncio.sleep(0.2)
    status = raw.split(b"\r\n", 1)[0].decode()
    ok.append(status.endswith("503 Service Unavailable") and b"re-signing in" in raw and R.client is not before)
    print("4 command 401 -> 503 + re-auth:", ok[-1], status)
    print("ALL PASS" if all(ok) else "FAIL")
    return 0 if all(ok) else 1


sys.exit(asyncio.run(main()))

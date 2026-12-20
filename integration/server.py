"""Loopback companion to the existing Gatekeep rehearsal. No hardware routes."""

import argparse
import hmac
import sys
import json
import os
import secrets
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import UUID, uuid4

import memory
import sensors
import snack
import tray
import lid
from arm import SimArm
from memory import HERE, Conflict, Invalid

sys.path.insert(0, str(HERE.parent / "robot"))
from controller_auth import credentials

DESK = tuple(memory.CLAMP_ITEMS)
LOCAL = "127.0.0.1"


def uid(value):
    if not isinstance(value, str) or len(value) != 36:
        raise Invalid("Missing request or round identifier.")
    try:
        return str(UUID(value))
    except ValueError:
        raise Invalid("Invalid identifier.") from None


def fields(data, *names):
    if not isinstance(data, dict) or set(data) != set(names):
        raise Invalid("Check the command format.")


def parse(path, data, bridge):
    if bridge:
        fields(data, "kind", "observed")
        if data["kind"] not in DESK or type(data["observed"]) is not int:
            raise Invalid("Invalid desk signal.")
        return "buddy", {"kind": data["kind"]}, data["observed"]
    if path == "/api/observe":
        fields(data, "item", "zone")
        if data["item"] not in ("A", "B", "X", "UNKNOWN") or data["zone"] not in (
            "ACTIVE",
            "FORBIDDEN",
            "FAR",
            "UNKNOWN",
        ):
            raise Invalid("Use a labeled prop and known zone.")
        return "rehearsal", dict(kind="seen", **data), None
    if path == "/api/intent":
        fields(data, "text")
        return "user", memory.text_intent(data["text"]), None
    if path == "/api/decide":
        fields(data, "item")
        if data["item"] not in ("A", "B", "X"):
            raise Invalid("Unknown prop.")
        return "user", dict(kind="request", **data), None
    if path == "/api/confirm":
        fields(data, "observation", "completed")
        if type(data["completed"]) is not bool:
            raise Invalid("Confirm or dismiss the observed box.")
        return (
            "user",
            dict(
                kind="confirm" if data["completed"] else "dismiss",
                item="A",
                observation=uid(data["observation"]),
            ),
            None,
        )
    if path == "/api/prepare-kaya":
        fields(data, "dip")
        if type(data["dip"]) is not bool:
            raise Invalid("Choose whether to dip the toast.")
        return (
            "user",
            {
                "kind": "stage_snack",
                "item": "KAYA_TOAST",
                "prepare": True,
                "dip": data["dip"],
            },
            None,
        )
    if path == "/api/snack":
        fields(data, "item")
        if data["item"] not in snack.NAMES:
            raise Invalid("Choose kaya toast or tuna sandwich.")
        return "user", {"kind": "stage_snack", "item": data["item"]}, None
    if path == "/api/snack-sample":
        fields(data, "item")
        if data["item"] not in snack.NAMES:
            raise Invalid("Choose a labeled sample.")
        item = snack.identify(snack.marker_frame(data["item"]))
        return "rehearsal", {"kind": "scan_snack", "item": item}, None
    if path == "/api/round":
        fields(data)
        return "user", dict(kind="new"), None
    raise Invalid("Unsupported route.")


class Desk(ThreadingHTTPServer):
    def __init__(self, port=8081, watch=False, fast=False, follow=None):
        self.key = secrets.token_hex(32)
        self.bridge = secrets.token_hex(32)
        self.watch = watch
        self.follow = follow
        self.connected = not follow
        self.gate = threading.Lock()
        self.shutdown_timer = threading.Event()
        self.arm = SimArm()
        rid = memory.snapshot()["round"]
        super().__init__((LOCAL, port), Handler)
        self.host = f"{LOCAL}:{self.server_port}"
        env = dict(
            PATH=os.environ["PATH"],
            HOME=os.environ["HOME"],
            DESK_PORT=str(self.server_port),
            DESK_BRIDGE=self.bridge,
            DESK_FOLLOW=str(follow or ""),
            DESK_WATCH=str(int(watch)),
        )
        if fast:
            env.update(
                BUDDY_DISTRACTED_MS="30",
                BUDDY_PHONE_MS="30",
                BUDDY_EXIT_MS="20",
                BUDDY_SETTLE_MS="20",
            )
        self.buddy = subprocess.Popen(
            ["node", "buddy.mjs"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            cwd=HERE,
            env=env,
        )
        self.signal(rid, init=True)
        if self.buddy.stdout.readline().strip() != "ready":
            raise RuntimeError("Desk Buddy failed to start.")
        threading.Thread(target=self.drain, daemon=True).start()
        self.timer = threading.Thread(target=self.clock, daemon=True)
        self.timer.start()

    def drain(self):
        for line in self.buddy.stdout:
            self.connected = line.strip() == "connected"

    def signal(self, rid, **data):
        self.buddy.stdin.write(json.dumps(dict(round=rid, **data)) + "\n")
        self.buddy.stdin.flush()

    def clock(self):
        while not self.shutdown_timer.wait(1):
            try:
                with self.gate:
                    memory.transact("clock", dict(kind="tick", item="A"), uuid4(), "")
            except Exception:
                print("Local reminder paused. Check the database.", flush=True)
                self.shutdown_timer.wait(4)

    def server_close(self):
        self.shutdown_timer.set()
        self.timer.join(3)
        self.buddy.stdin.close()
        try:
            self.buddy.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.buddy.kill()
            self.buddy.wait()
        self.buddy.stdout.close()
        super().server_close()

    def act(self, source, command, request, rid, observed):
        with self.gate:
            result = memory.transact(source, command, request, rid, observed)
            if command["kind"] == "new" and not result.get("replayed"):
                self.signal(memory.snapshot()["round"])
            if result.get("gesture"):
                try:
                    if result["gesture"] == "prepare_kaya":
                        evidence = lid.run(command["dip"])
                    else:
                        evidence = (
                            tray.transfer()
                            if result["gesture"] == "stage_snack"
                            else self.arm.run(result["gesture"])
                        )
                except Exception:
                    evidence = {"status": "FAILED", "returned_home": False}
                memory.outcome(result, evidence)
                result["outcome"] = evidence
            return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def send(self, status, data, mime="application/json"):
        body = (
            data if isinstance(data, bytes) else json.dumps(data, default=str).encode()
        )
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; connect-src 'self'; img-src 'self' data:; script-src 'self'; style-src 'self' 'unsafe-inline'; media-src 'self' blob:; frame-ancestors http://127.0.0.1:3000; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self):
        try:
            if (
                self.headers.get("Host") != self.server.host
                or self.headers.get("Origin", "http://" + self.server.host)
                != "http://" + self.server.host
            ):
                raise PermissionError()
            if self.command == "GET":
                return self.page()
            return self.submit()
        except PermissionError:
            self.send(403, {"error": "Local session required. Reload the desk."})
        except Conflict as exc:
            self.send(409, {"error": str(exc)})
        except Invalid as exc:
            self.send(400, {"error": str(exc)})
        except ValueError, RecursionError:
            self.send(400, {"error": "Malformed request."})
        except BrokenPipeError, ConnectionResetError:
            return
        except Exception:
            self.send(
                503,
                {
                    "error": "Local check unavailable. Refresh the log before trying again."
                },
            )

    do_GET = do_POST = dispatch

    def auth(self):
        if not secrets.compare_digest(self.headers.get("X-Desk", ""), self.server.key):
            raise PermissionError()

    def page(self):
        if self.path == "/":
            content = (HERE.parent / "dashboard/desk.html").read_bytes()
            return self.send(
                200,
                content.replace(b"__SESSION__", self.server.key.encode()),
                "text/html; charset=utf-8",
            )
        if self.path == "/desk.js":
            return self.send(
                200,
                (HERE.parent / "dashboard/desk.js").read_bytes(),
                "text/javascript; charset=utf-8",
            )
        if self.path == "/tags.png":
            return self.send(200, sensors.sheet(), "image/png")
        if self.path == "/snack-labels.png":
            return self.send(200, snack.labels(), "image/png")
        assets = {
            "/snack-open.jpg": "bread_boxes_open.jpg",
            "/snack-closed.jpg": "bread_boxes_closed.jpg",
        }
        if self.path in assets:
            return self.send(
                200,
                (HERE.parent / "assets" / assets[self.path]).read_bytes(),
                "image/jpeg",
            )
        self.auth()
        if self.path == "/api/state":
            state = memory.snapshot()
            state.update(
                bridge=self.server.buddy.poll() is None and self.server.connected,
                watch=self.server.watch,
                follow=bool(self.server.follow),
                voice=sensors.MODEL.is_file(),
                simulator=self.server.arm.ready,
            )
            return self.send(200, state)
        if self.path == "/api/outcome":
            return self.send(
                200,
                {
                    "outcomes": [
                        {"event": e["id"], **e["outcome"]}
                        for e in memory.snapshot()["events"]
                        if e["outcome"]
                    ]
                },
            )
        self.send(404, {"error": "Unknown route."})

    def console(self, raw):
        # Signatures are for this rehearsal only. Never accept the robot bearer token.
        signature = self.headers.get("X-Desk-Console", "")
        if not signature or not signature.isascii() or not secrets.compare_digest(
            signature, hmac.digest(credentials()["operator"].encode(), raw, "sha256").hex()
        ):
            raise PermissionError()
        data = json.loads(raw)
        fields(data, "item", "action", "request", "timestamp")
        props = {"MED_A": "A", "MED_B": "B", "ALLERGY_X": "X"}
        if not isinstance(data["item"], str) or data["item"] not in props:
            raise Invalid("Unknown prop.")
        item = props[data["item"]]
        stamp = data["timestamp"]
        if type(stamp) is not int or data["action"] not in ("taken", "deliver_item"):
            raise Invalid("Invalid console command.")
        request = UUID(uid(data["request"]))
        state = memory.snapshot()
        command = dict(kind="request", item=item)
        if data["action"] == "taken":
            if item != "A" or not state["pending"] or stamp < int(state["checked"].timestamp() * 1000):
                raise Conflict("Show A first, then confirm the pending check.")
            command = dict(kind="confirm", item=item, observation=str(state["pending"]))
        result = self.server.act("user", command, request, state["round"], stamp)
        # Only ALLOW can dispatch hardware in Clamp. Never issue it here.
        verdict = result["verdict"]
        if verdict == "ALLOW":
            raise Conflict("Rehearsal cannot authorize motion.")
        return self.send(200, dict(verdict=verdict, reason=result["reason"],
                                   logged=verdict == "CONFIRMED", simulated=True))

    def submit(self):
        bridge = self.path == "/api/observe" and "X-Desk-Bridge" in self.headers
        console = self.path == "/api/simulate"
        if console:
            if not self.headers.get("X-Desk-Console"):
                raise PermissionError()
        elif bridge:
            if not secrets.compare_digest(
                self.headers["X-Desk-Bridge"], self.server.bridge
            ):
                raise PermissionError()
        else:
            self.auth()
        binary = self.path in ("/api/frame", "/api/voice", "/api/snack-frame")
        mime = "application/octet-stream" if binary else "application/json"
        size = int(self.headers.get("Content-Length", "0"))
        if self.headers.get_content_type() != mime or not 1 <= size <= (
            320000 if binary else 2048
        ):
            raise Invalid("Unexpected format or size.")
        raw = self.rfile.read(size)
        if len(raw) != size:
            raise Invalid("Incomplete data.")
        if console:
            return self.console(raw)
        if self.path == "/api/voice":
            return self.send(200, {"text": sensors.transcribe(raw)})
        if self.path in ("/api/frame", "/api/snack-frame"):
            rid = uid(self.headers.get("X-Round"))
            request = UUID(uid(self.headers.get("X-Request")))
            cmd = (
                "camera",
                {"kind": "scan_snack", "item": snack.identify(raw)}
                if self.path == "/api/snack-frame"
                else sensors.observe(raw),
                int(self.headers.get("X-Captured", "0")),
            )
        else:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise Invalid("Expected an object.")
            rid = uid(data.pop("round", None))
            request = UUID(uid(data.pop("request", None)))
            if self.path == "/api/demo":
                fields(data, "signal")
                if (
                    self.server.watch
                    or self.server.follow
                    or data["signal"] not in ("down", "video", "work")
                ):
                    raise Invalid("Choose a rehearsal signal.")
                with self.server.gate:
                    if rid != memory.snapshot()["round"]:
                        raise Conflict("Round changed.")
                    self.server.signal(rid, signal=data["signal"])
                return self.send(202, {"queued": True})
            cmd = parse(self.path, data, bridge)
        source, command, observed = cmd
        self.send(200, self.server.act(source, command, request, rid, observed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    options = parser.add_mutually_exclusive_group()
    options.add_argument(
        "--follow-buddy",
        action="store_true",
        help="Observe an existing simulator-only Desk Buddy on localhost:3000",
    )
    options.add_argument(
        "--watch",
        action="store_true",
        help="Opt into local macOS foreground application signals",
    )
    args = parser.parse_args()
    with Desk(watch=args.watch, follow=3000 if args.follow_buddy else None) as desk:
        print(f"Local rehearsal at http://{desk.host} • simulation only", flush=True)
        try:
            desk.serve_forever()
        except KeyboardInterrupt:
            pass

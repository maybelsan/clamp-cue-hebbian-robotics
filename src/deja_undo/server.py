"""Lightweight HTTP + JSON API server for dashboard/index.html and Codex Computer Use E2E."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from deja_undo.auditor import SafetyAuditor
from deja_undo.memory import MemoryStore
from deja_undo.models import ActionType, EpisodicEvent, ProposedAction, RobotMode, Zone

DASHBOARD_PATH = Path(__file__).resolve().parents[2] / "dashboard" / "index.html"


class AppState:
    def __init__(self, memory: MemoryStore | None = None) -> None:
        self.memory = memory or MemoryStore()
        self.auditor = SafetyAuditor()
        self.mode = RobotMode.GUARDIAN


def make_handler(state: AppState) -> type[BaseHTTPRequestHandler]:
    class GatekeepHandler(BaseHTTPRequestHandler):
        def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path in {"/", "/index.html"}:
                html = DASHBOARD_PATH.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            if self.path == "/api/health":
                self._send_json({"ok": True, "mode": state.mode.value})
                return

            if self.path == "/api/state":
                self._send_json(
                    {
                        "mode": state.mode.value,
                        "memory": [e.model_dump(mode="json") for e in state.memory.get_events()],
                        "rules": [r.model_dump(mode="json") for r in state.memory.get_rules()],
                        "audits": [a.model_dump(mode="json") for a in state.memory.get_audits()],
                    }
                )
                return

            self._send_json({"error": "Not found"}, status=404)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8") or "{}")

            if self.path == "/api/mode":
                state.mode = RobotMode(str(data.get("mode", "GUARDIAN")).upper())
                self._send_json({"mode": state.mode.value})
                return

            if self.path == "/api/simulate":
                item = str(data.get("item", "MED_A")).upper()
                req_action = str(data.get("action", "deliver_item"))
                if req_action == "taken":
                    ev = EpisodicEvent(
                        item_name=item,
                        action="taken",
                        location_zone=Zone.ACTIVE,
                        summary=f"Patient took {item}",
                    )
                    state.memory.log_event(ev)
                    self._send_json({"logged": True, "item": item, "action": "taken"})
                    return

                proposal = ProposedAction(
                    action=ActionType(req_action),
                    target_item=item,
                    target_zone=Zone(str(data.get("zone", "ACTIVE")).upper()),
                    signal_confirmed=bool(data.get("signal_confirmed", False)),
                    target_offset_y_mm=float(data.get("offset_y_mm", 0.0)),
                    target_offset_z_mm=float(data.get("offset_z_mm", 0.0)),
                    vlm_reason=f"Simulated request for {item}",
                    roast_line=f"Handling {item}.",
                )
                executed, record = state.auditor.evaluate(
                    proposal, state.memory.get_events(), state.memory.get_rules(), mode=state.mode
                )
                state.memory.log_audit(record)
                if (
                    executed.action == ActionType.FEED_ASSIST
                    and record.verdict == "ALLOW"
                ):
                    state.memory.log_event(
                        EpisodicEvent(
                            item_name=item,
                            action="fed_bite",
                            location_zone=Zone.ACTIVE,
                            summary=f"Signal-confirmed feeding assist completed for {item}",
                        )
                    )
                self._send_json(
                    {
                        "verdict": record.verdict.value,
                        "executed_action": executed.action.value,
                        "reason": record.reason,
                        "roast_line": executed.roast_line,
                    }
                )
                return

            self._send_json({"error": "Not found"}, status=404)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return GatekeepHandler


def create_server(host: str = "127.0.0.1", port: int = 8080, state: AppState | None = None) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(state or AppState()))


def main() -> None:
    server = create_server()
    print("Gatekeep server listening on http://127.0.0.1:8080")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    main()

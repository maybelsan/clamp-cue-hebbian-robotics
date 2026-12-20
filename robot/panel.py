"""Clamp control panel: a plain web page with big labelled buttons so a computer-use agent
(OpenAI Skydive in the ChatGPT macOS app, or a human) can drive the arm by clicking.

Run:  python3 robot/panel.py            -> http://127.0.0.1:8800
Proxies /api/<path> to the robot service (ROBOT_URL, default http://127.0.0.1:8799), same origin,
so no CORS. Stdlib only. Every limit (reach, keep-out, speed, stop) is enforced by the robot service.
"""

import json
import os
import secrets
import controller_auth
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROBOT = os.environ.get("ROBOT_URL", "http://127.0.0.1:8799").rstrip("/")
PORT = int(os.environ.get("PANEL_PORT", "8800"))

PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8><title>Clamp control panel</title>
<style>
body{background:#101214;color:#eee;font:18px system-ui;margin:16px;display:grid;grid-template-columns:minmax(420px,1fr) 520px;gap:20px}
h1{font-size:22px;margin:0 0 8px} h2{font-size:16px;margin:14px 0 6px;color:#9cf}
img{width:100%;border:2px solid #333;border-radius:6px;background:#000}
button{font:600 18px system-ui;padding:14px 16px;margin:4px;border-radius:8px;border:0;background:#2b3a4a;color:#fff;cursor:pointer;min-width:120px}
button:hover{background:#3d5370} .stop{background:#b3261e;font-size:24px;width:100%;padding:20px} .go{background:#1e7d3a}
.grid{display:grid;grid-template-columns:repeat(3,1fr)} #log{font:13px ui-monospace;white-space:pre-wrap;background:#000;padding:8px;height:160px;overflow:auto;border-radius:6px}
#step{font:18px system-ui;width:80px}
</style></head><body>
<div><h1>Clamp's view (overview camera) <span id=ts></span></h1><img id=cam alt="Clamp camera">
<h2>Status</h2><div id=log></div></div>
<div>
<button class=stop onclick="api('stop',{})">STOP</button>
<h2>Move gripper (from the user's side of the desk) · step <input id=step type=number value=30 min=5 max=50> mm</h2>
<div class=grid>
<button onclick="nudge(0,0,1)">Up</button><button onclick="nudge(-1,0,0)">Further away</button><button onclick="nudge(0,0,-1)">Down</button>
<button onclick="nudge(0,1,0)">Left</button><button onclick="api('home',{})">Home</button><button onclick="nudge(0,-1,0)">Right</button>
<button onclick="grip('open')">Open gripper</button><button onclick="nudge(1,0,0)">Closer to user</button><button onclick="grip('close')">Close gripper</button>
</div>
<h2>Tasks</h2>
<button class=go onclick="task('Pass me box A','MED_A')">Pass box A</button>
<button class=go onclick="task('Pass me my snack','SNACK')">Pass snack</button>
<button onclick="task('Put it back','MED_A')">Put it back</button>
<h2>Teach the current gripper position as</h2>
<button onclick="teach('C1')">Teach C1</button><button onclick="teach('C2')">Teach C2</button><button onclick="teach('C3')">Teach C3</button><button onclick="teach('C4')">Teach C4</button>
<button onclick="teach('PICK')">Teach PICK</button><button onclick="teach('HANDOFF')">Teach HANDOFF</button><button onclick="teach('LAPTOP')">Teach LAPTOP (keep out)</button>
<h2>Gestures</h2>
<button onclick="g('wave')">Wave</button><button onclick="g('nod_yes')">Nod</button><button onclick="g('shake_no')">Shake head</button><button onclick="g('celebrate')">Celebrate</button><button onclick="g('look_around')">Look around</button>
<h2>Taught spots</h2><div id=spots>-</div>
</div>
<script>
const log=(m)=>{const l=document.getElementById('log');l.textContent=new Date().toLocaleTimeString()+'  '+m+'\\n'+l.textContent};
async function api(path,body){log('-> '+path+' '+JSON.stringify(body));try{const r=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const t=await r.text();log('<- '+r.status+' '+t.slice(0,300));if(path==='teach')spots();return t}catch(e){log('error '+e)}}
const step=()=>Math.max(5,Math.min(50,+document.getElementById('step').value||30));
const nudge=(x,y,z)=>api('nudge',{dx_mm:x*step(),dy_mm:y*step(),dz_mm:z*step()});
const grip=(s)=>api('nudge',{dx_mm:0,dy_mm:0,dz_mm:0,grip:s});
const g=(n)=>api('gesture',{name:n});
const teach=(n)=>api('teach',{name:n});
const task=(i,item)=>api('task',{instruction:i,item});
async function spots(){try{const j=await (await fetch('/api/spots')).json();document.getElementById('spots').textContent=Object.keys(j.spots||{}).join(', ')||'none yet'}catch(e){}}
const cam=document.getElementById('cam');
setInterval(()=>{const i=new Image();i.onload=()=>{cam.src=i.src;document.getElementById('ts').textContent=new Date().toLocaleTimeString()};i.src='/api/camera.jpg?'+Date.now()},500);
spots();setInterval(spots,5000);
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _proxy(self, method: str):
        path = self.path[len("/api") :]
        body = None
        if method == "POST":
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not lengths[0].isdecimal() or len(lengths[0]) > 5 or int(lengths[0]) > 65536:
                return self.send_error(400)
            n = int(lengths[0])
            body = self.rfile.read(n) if n else b"{}"
            try:
                json.loads(body)
            except Exception:
                return self._send(400, b'{"ok":false,"error":"bad json"}', "application/json")
        try:
            status, data, mime = controller_auth.local_request(ROBOT + path, method, body, 120)
            return self._send(status, data, mime)
        except Exception:
            return self._send(502, b'{"ok":false,"error":"Controller unavailable"}', "application/json")

    def _authorized(self):
        host = f"127.0.0.1:{self.server.server_port}"
        origins = self.headers.get_all("Origin", [])
        if (self.headers.get_all("Host") != [host] or
                ((origins or self.command == "POST") and origins != ["http://" + host]) or
                self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin") or
                "Transfer-Encoding" in self.headers):
            self.send_error(403)
            return False
        values = self.headers.get_all("Authorization", [])
        if len(values) != 1 or not secrets.compare_digest(
                values[0].encode("latin-1"), controller_auth.operator_header().encode()):
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.send_header("WWW-Authenticate", 'Basic realm="Clamp panel"')
            self.end_headers()
            return False
        return True

    def _send(self, code, data, ctype):
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._authorized():
            return
        if self.path.startswith("/api/"):
            return self._proxy("GET")
        self._send(200, PAGE.encode(), "text/html; charset=utf-8")

    def do_POST(self):
        if not self._authorized():
            return
        if self.path.startswith("/api/"):
            return self._proxy("POST")
        self._send(404, b"not found", "text/plain")


if __name__ == "__main__":
    controller_auth.credentials()
    print(f"Clamp panel on http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()

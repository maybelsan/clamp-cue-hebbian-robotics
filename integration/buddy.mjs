// Consume the Desk Buddy section 2 'director' frame. The pinned detector and
// an optional local /api/buddy socket both go through the same allowlist.
import { randomUUID } from "node:crypto";
import { createInterface } from "node:readline";

const {
  DESK_PORT: port,
  DESK_BRIDGE: key,
  DESK_WATCH: watch,
  DESK_FOLLOW: follow,
} = process.env;
if (!/^\d+$/.test(port) || !key) throw Error("Launch via server.py");
Object.assign(process.env, {
  BUDDY_SESSION_LOG: "0",
  BUDDY_LOOK: "0",
  BUDDY_GLOBAL_COOLDOWN_MS: "0",
  BUDDY_COOLDOWN_MS: "0",
  BUDDY_RENAG_MS: "1500000",
});
// Director can print window titles. Never forward these to the parent process.
console.log = () => {};
const { memoryEnabled } = await import("./.local/app/server/memory.ts");
if (memoryEnabled) throw Error("Direct cloud writes must be disabled");
const { Director } = await import("./.local/app/server/director.ts");
const allowed = new Set([
  "phone",
  "distracted_app",
  "back_to_work",
  "away",
  "sleepy",
]);
let director,
  round,
  resetTimer,
  stopSignals,
  queue = Promise.resolve();
let lastTime = 0;
function receive(msg) {
  if (
    !msg ||
    msg.type !== "director" ||
    !allowed.has(msg.state) ||
    !Number.isFinite(msg.t)
  )
    return;
  if (
    msg.t <= lastTime ||
    msg.t > Date.now() + 1000 ||
    Date.now() - msg.t > 4000
  )
    return;
  lastTime = msg.t;
  const body = JSON.stringify({
    round,
    request: randomUUID(),
    kind: msg.state,
    observed: Math.round(msg.t),
  });
  queue = queue
    .then(async () => {
      const response = await fetch(
        "http://127.0.0.1:" + port + "/api/observe",
        {
          method: "POST",
          body,
          redirect: "error",
          signal: AbortSignal.timeout(3500),
          headers: { "Content-Type": "application/json", "X-Desk-Bridge": key },
        },
      );
      await response.text();
      if (!response.ok) throw Error("Event rejected");
    })
    .catch(() => console.error("Desk event dropped. Check local memory."));
}
function reset(id) {
  round = id;
  const owner = (director = new Director());
  owner.setBroadcast((msg) => {
    if (owner === director) receive(msg);
  });
}
function sample(signal) {
  clearTimeout(resetTimer);
  const t = Date.now();
  director.onSignal(
    {
      type: "front",
      app: signal === "video" ? "Netflix" : "Editor",
      bundle: "",
      t,
    },
    t,
  );
  director.onVision({ face: true, headDown: signal === "down", t }, t);
  if (signal !== "work") resetTimer = setTimeout(() => sample("work"), 4600);
}
function subscribe() {
  const socket = new WebSocket("ws://127.0.0.1:" + follow + "/api/buddy");
  let snapshot = true;
  socket.onmessage = (event) => {
    if (typeof event.data !== "string" || Buffer.byteLength(event.data) > 1024)
      return;
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch {
      return;
    }
    if (msg?.type !== "director") return;
    // Felix sends the existing state at connection time. A reconnect is not an action.
    if (snapshot) {
      snapshot = false;
      process.stdout.write("connected\n");
      return;
    }
    receive(msg);
  };
  socket.onerror = () => socket.close();
  socket.onclose = () => {
    process.stdout.write("disconnected\n");
    setTimeout(subscribe, 2500).unref();
  };
}
const input = createInterface({ input: process.stdin });
for await (const line of input) {
  const msg = JSON.parse(line);
  if (msg.round !== round) {
    clearTimeout(resetTimer);
    reset(msg.round);
  }
  if (follow) {
    if (msg.init) subscribe();
  } else if (watch === "1" && !stopSignals) {
    const { startSignals } = await import("./.local/app/server/signals.ts");
    stopSignals = startSignals((signal, t) => director.onSignal(signal, t));
  } else if (watch !== "1" && msg.signal) sample(msg.signal);
  if (msg.init) process.stdout.write("ready\n");
}
stopSignals?.();
process.exit(0);

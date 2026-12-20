// Run with node dashboard/check-embed.mjs. Real desk script, isolated DOM and HTTP.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const script = readFileSync(new URL("./desk.js", import.meta.url), "utf8");
const origin = "http://127.0.0.1:3000";
const settle = () => new Promise((resolve) => setImmediate(resolve));

async function desk({ hash = "#embed=1", framed = true, respond, ...override } = {}) {
  const requests = [], messages = [], jumps = [], listeners = {};
  const state = {
    round: "private-round", pending: "private-observation", bridge: true,
    focus: new Date(Date.now() + 60000).toISOString(), clamp_today: {}, rules: [],
    events: Array.from({ length: 6 }, (_, i) => ({
      id: "private-" + i, verdict: "CHECK", action: i ? "seen" : "invalid/path",
      evidence: {}, reason: "Review the box.", created_at: Date.now(),
    })),
    ...override,
  };
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) elements.set(id, {
      children: [], content: "private-key", dataset: {}, textContent: "", classList: { add() {}, toggle() {}, remove() {} },
      setAttribute() {}, append() {}, replaceChildren() {}, focus() {}, scrollIntoView() { jumps.push(id); },
    });
    return elements.get(id);
  }
  const parent = { postMessage(message, target) { messages.push([structuredClone(message), target]); } };
  const window = { parent, addEventListener(name, fn) { listeners[name] = fn; } };
  if (!framed) window.parent = window;
  const document = {
    documentElement: element("html"), querySelector: element, getElementById: element,
    createElement: () => element(Symbol()), querySelectorAll: () => [],
  };
  let poll;
  runInNewContext(script, {
    window, location: { hash }, document, navigator: {}, AbortSignal, crypto,
    setTimeout(fn) { if (hash === "#tour") queueMicrotask(fn); else poll = fn; },
    async fetch(url, options) {
      if (url !== "/api/state") requests.push([url, JSON.parse(options.body)]);
      const reply = respond ? respond(url, options.body && JSON.parse(options.body), state) : state;
      return { ok: true, json: async () => structuredClone(reply) };
    },
  });
  await settle();
  return {
    messages, requests, jumps, state, element, poll: () => poll(),
    post(data, from = origin, source = parent) {
      listeners.message?.({ data, origin: from, source });
    },
  };
}

const signal = { type: "cue-signal", signal: "video" };
const sync = { type: "cue-sync" };
const jump = { type: "cue-jump", target: "check" };

test("standalone and non-embed views never exchange messages", async () => {
  for (const config of [{ framed: false }, { hash: "" }]) {
    const d = await desk(config);
    d.post(signal);
    d.post(sync);
    assert.deepEqual(d.requests, []);
    assert.deepEqual(d.messages, []);
  }
});

test("only the exact parent at the console origin can sync, jump or signal", async () => {
  const d = await desk();
  for (const data of [signal, sync, jump]) {
    d.post(data, origin, {});
    d.post(data, "null");
    d.post(data, "http://127.0.0.1:3001");
    d.post(data, "http://localhost:3000");
  }
  d.post({ ...jump, target: "confirm" });
  d.post({ ...signal, signal: "confirm" });
  assert.deepEqual(d.requests, []);
  assert.deepEqual(d.jumps, []);
  assert.equal(d.messages.length, 1);
  d.post(jump);
  assert.deepEqual(d.jumps, ["check"]);
});

test("publish only five short event labels, deduplicate, resync on demand", async () => {
  const d = await desk();
  const [cue, target] = d.messages[0];
  assert.equal(target, origin);
  assert.equal(cue.type, "cue-state");
  assert.equal(cue.online, true);
  assert.equal(cue.pending, true);
  assert.equal(cue.events.length, 5);
  assert.deepEqual(cue.events[0], { action: "unknown", verdict: "CHECK" });
  assert.doesNotMatch(JSON.stringify(cue), /private-|invalid\/path/);
  await d.poll();
  assert.equal(d.messages.length, 1);
  d.post(sync);
  assert.equal(d.messages.length, 2);
  d.state.focus = null;
  await d.poll();
  assert.equal(d.messages[2][0].focus, false);
});

test("signals require active focus and local simulation, and cannot select an action", async () => {
  for (const config of [{ focus: null }, { focus: "2000-01-01" }, { bridge: false }, { watch: true }, { follow: true }]) {
    const d = await desk(config);
    d.post(signal);
    assert.deepEqual(d.requests, []);
  }
  const d = await desk();
  for (const value of ["video", "work", "down"]) {
    d.post({ ...signal, signal: value, action: "taken", route: "confirm" });
    d.post(signal); // busy
    await settle();
  }
  assert.deepEqual(d.requests.map(([url, body]) => [url, body.signal, Object.keys(body).sort()]),
    ["video", "work", "down"].map(value => ["/api/demo", value, ["request", "round", "signal"]]));
});

function tour(extra = {}) {
  return desk({
    hash: "#tour", simulator: true, pending: null, ...extra,
    respond(url, body, state) {
      switch (url) {
        case "/api/state": return state;
        case "/api/round":
          state.round = "new-round";
          return { verdict: "READY" };
        case "/api/intent": return { verdict: body.text.startsWith("Focus") ? "FOCUS" : "SCHEDULED" };
        case "/api/demo":
          state.events = [{ action: "distracted_app", verdict: "NUDGE",
            outcome: { status: "SIMULATED", returned_home: true } }];
          return { queued: true };
        case "/api/observe": return body.item === "B" ? { verdict: "WRONG" } : { verdict: "PENDING", id: "seen-a" };
        case "/api/confirm":
          state.logged = "2026-12-20T03:00:00Z";
          return { verdict: "CONFIRMED" };
        case "/api/decide": return { verdict: "INTERVENE" };
        case "/api/snack-sample":
          state.item = body.item;
          return { verdict: "SNACK_SEEN" };
        case "/api/prepare-kaya":
          if (state.item === "TUNA_SANDWICH") return { verdict: "CHECK" };
          return { verdict: "TRANSFER_RESERVED", outcome: {
            status: "SIMULATED", arrived: true, gripper_retreated: true,
            lid_deg: 97.3, base_shift_mm: 0.26, dry_dip: body.dip, ...extra.outcome,
          }};
        default: throw Error("Unexpected tour endpoint");
      }
    },
  });
}

test("tour waits for start, explicit prop confirmation and verified tray delivery", async () => {
  const d = await tour();
  assert.deepEqual(d.messages, [["tour-ready", origin]]);
  assert.deepEqual(d.requests, []);
  const button = d.element("tourNext");
  await button.onclick();
  assert.equal(button.textContent, "Yes, log A");
  assert.equal(d.state.logged, undefined);
  assert.deepEqual(d.requests.slice(-2).map(([, body]) => body.item), ["B", "A"]);
  await Promise.all([button.onclick(), button.onclick()]);
  assert.equal(button.textContent, "Replay demo");
  const confirmations = d.requests.filter(([path]) => path === "/api/confirm");
  assert.equal(confirmations.length, 1);
  assert.equal(confirmations[0][1].observation, "seen-a");
  assert.deepEqual(d.requests.filter(([path]) => path === "/api/snack-sample").map(([, body]) => body.item),
    ["TUNA_SANDWICH", "KAYA_TOAST"]);
  assert.ok(d.requests.slice(1).every(([, body]) => body.round === "new-round"));
});

test("tour cannot start with live inputs or unavailable simulation", async () => {
  for (const options of [{watch: true}, {follow: true}, {simulator: false}, {bridge: false}]) {
    const d = await tour(options);
    assert.equal(d.element("tourNext").onclick, undefined);
    assert.deepEqual(d.requests, []);
  }
});

test("tour pauses if delivery evidence is missing or outside tolerance", async () => {
  for (const outcome of [{base_shift_mm: null}, {base_shift_mm: 2}, {gripper_retreated: false}, {dry_dip: false}]) {
    const d = await tour({outcome});
    const button = d.element("tourNext");
    await button.onclick();
    await button.onclick();
    assert.equal(button.textContent, "Try again");
    assert.equal(d.element("tourStage").textContent, "Rehearsal paused");
  }
});

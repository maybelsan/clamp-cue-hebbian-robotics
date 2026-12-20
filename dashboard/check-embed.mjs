// Run with node dashboard/check-embed.mjs. Real desk script, isolated DOM and HTTP.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const script = readFileSync(new URL("./desk.js", import.meta.url), "utf8");
const origin = "http://127.0.0.1:3000";
const settle = () => new Promise((resolve) => setImmediate(resolve));

async function desk({ hash = "#embed=1", framed = true, ...override } = {}) {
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
      content: "private-key", dataset: {}, textContent: "", classList: { add() {}, toggle() {}, remove() {} },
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
    setTimeout(fn) { poll = fn; },
    async fetch(url, options) {
      if (url !== "/api/state") requests.push([url, JSON.parse(options.body)]);
      return { ok: true, json: async () => structuredClone(state) };
    },
  });
  await settle();
  return {
    messages, requests, jumps, state, poll: () => poll(),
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

"use strict";

const el = (id) => document.getElementById(id);
const input = document.querySelector("#command input");
const video = document.querySelector("#frame video");
const sessionKey = document.querySelector("meta[name=desk-session]").content;
const clock = (value) =>
  new Date(value).toLocaleTimeString("en-GB", { timeZone: "Asia/Singapore" });
const decisionLabel = (code) =>
  ({
    TRANSFER_RESERVED: "Reserved",
    SNACK_SEEN: "Label checked",
    INTERVENE: "Repeat stopped",
    WRONG: "Mismatch",
    BLOCK: "Blocked",
    PENDING: "Pending",
  })[code] || code.replaceAll("_", " ");
const headlines = {
  TRANSFER_RESERVED: "Snack transfer",
  SNACK_SEEN: "Snack label verified.",
  READY: "Did I already do it?",
  MATCH: "A matches the plan.",
  CHECK: "Let’s check first.",
  WRONG: "That’s the other box.",
  BLOCK: "Leave it in place.",
  INTERVENE: "A is already logged.",
  CONFIRMED: "A is on the record.",
  DISMISSED: "Left unconfirmed.",
  PENDING: "Seen. Was it done?",
  PARK: "A is in the far tray.",
  REMINDER: "Check your A log.",
  SCHEDULED: "Reminder set.",
  RECORDED: "A is already logged.",
  FOCUS: "Focus updated.",
  NUDGE: "Back to work?",
};
let state,
  busy = false,
  online = false,
  poll = 0,
  lastSeen,
  sound = false,
  recorder,
  stream;
const consoleOrigin = "http://127.0.0.1:3000";
const embedded = window.parent !== window && location.hash === "#embed=1";
let previousCue = "";
function syncCue(force = false) {
  if (!embedded) return;
  // Only local display copy and short event labels may leave this frame.
  const code = (s) => typeof s === "string" && /^[a-z_]{1,40}$/i.test(s) ? s : "unknown";
  const cue = {
    type: "cue-state",
    online,
    logged: Boolean(state?.logged),
    pending: Boolean(state?.pending),
    focus: online && Date.parse(state?.focus) > Date.now(),
    headline: el("title").textContent.slice(0, 80),
    reason: el("explain").textContent.slice(0, 240),
    events: (state?.events || []).slice(0, 5).map(({ action, verdict }) => ({
      action: code(action), verdict: code(verdict),
    })),
  };
  const key = JSON.stringify(cue);
  if (!force && previousCue === key) return;
  previousCue = key;
  window.parent.postMessage(cue, consoleOrigin);
}
if (embedded) {
  document.documentElement.classList.add("embedded");
  const jump = (target) => {
    if (!["check", "focusPanel", "events", "snacks", "askDesk"].includes(target)) return;
    const panel = el(target);
    panel.focus({ preventScroll: true });
    panel.scrollIntoView({ block: "start" });
  };
  document.querySelectorAll(".jump a").forEach((a) => {
    a.addEventListener("click", (event) => {
      event.preventDefault();
      jump(a.hash.slice(1));
    });
  });
  window.addEventListener("message", ({ data, origin, source }) => {
    if (origin !== consoleOrigin || source !== window.parent || !data) return;
    if (data.type === "cue-sync") syncCue(true);
    if (data.type === "cue-jump") jump(data.target);
    if (data.type === "cue-signal" && ["down", "work", "video"].includes(data.signal)
        && online && !busy && state?.bridge && !state.watch && !state.follow
        && Date.parse(state.focus) > Date.now()) {
      send("demo", { signal: data.signal });
    }
  });
}
const node = (tag, text, style = "") => {
  const item = document.createElement(tag);
  item.textContent = text;
  item.className = style;
  return item;
};
function feedback(text, error = false) {
  el("feedback").dataset.error = String(error);
  el("feedback").textContent = text;
}
async function api(route, data, headers = {}) {
  const opts = {
    headers: { "X-Desk": sessionKey, ...headers },
    signal: AbortSignal.timeout(10000),
    redirect: "error",
  };
  if (data !== undefined) {
    const bytes = ArrayBuffer.isView(data);
    opts.method = "POST";
    opts.headers["Content-Type"] = bytes
      ? "application/octet-stream"
      : "application/json";
    opts.body = bytes
      ? data
      : JSON.stringify({
          round: state.round,
          request: crypto.randomUUID(),
          ...data,
        });
  }
  const r = await fetch("/api/" + route, opts);
  const result = await r.json();
  if (!r.ok) throw Error(result.error || "Check unavailable.");
  return result;
}
function speak(message) {
  if (!sound) return;
  const voice = window.speechSynthesis
    .getVoices()
    .find((v) => v.localService && /^en\b/.test(v.lang));
  if (!voice) {
    feedback(
      "No local English voice available. Read the on-screen reply.",
      true,
    );
    sound = false;
    return;
  }
  const u = new SpeechSynthesisUtterance(message);
  u.voice = voice;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(u);
}
let audience = null;
const audienceControls = () => {
  const stage = audience?.stage;
  el("demoPlain").hidden = el("demoDip").hidden = Boolean(stage && stage !== "done" && stage !== "failed");
  el("demoReveal").hidden = stage !== "tuna";
  el("demoDeliver").hidden = stage !== "kaya";
};
function controls() {
  audienceControls();
  for (const b of document.querySelectorAll("button,input,select"))
    b.disabled = !online || busy;
  el("voice").disabled ||=
    !state?.voice || !window.MediaRecorder || !navigator.mediaDevices;
  el("preview").disabled ||= !navigator.mediaDevices;
  el("sound").disabled ||= !window.speechSynthesis;
  el("sound").textContent = sound ? "Voice on" : "Voice off";
  el("sound").setAttribute("aria-pressed", String(sound));
  for (const b of document.querySelectorAll("[data-signal]"))
    b.disabled ||= !state?.bridge;
  el("confirm").disabled ||=
    !state?.pending || Date.now() - Date.parse(state.checked) > 600000;
}
function show(s) {
  const latest = s.events[0];
  const changed =
    lastSeen !== latest?.id + String(latest?.outcome?.status) || state?.round !== s.round || !online;
  const first = state?.round !== s.round || !online;
  if (audience && audience.round !== s.round) {
    audience = null;
    el("audienceLine").textContent = "Ask the audience: plain or dip? Their choice starts a fresh rehearsal.";
  }
  state = s;
  online = true;
  el("link").textContent = s.bridge
    ? "Local memory connected"
    : "Desk Buddy offline";
  el("dot").classList.toggle("online", s.bridge);
  el("warning").textContent = s.bridge
    ? ""
    : "Desk Buddy disconnected. Restart the local desk before rehearsing focus cues.";
  const focus = Date.parse(s.focus) > Date.now();
  el("focus").textContent = focus ? "End focus" : "Focus for 25 min";
  el("focusTime").textContent = focus
    ? "Focus until " + clock(s.focus)
    : "Focus off";
  el("reminder").textContent = s.due ? "Check at " + clock(s.due) : "";
  el("log").textContent = s.logged
    ? "A logged at " + clock(s.logged)
    : s.pending
      ? "A awaiting confirmation"
      : "A unconfirmed";
  el("plan").textContent = s.logged
    ? "Logged once"
    : s.pending
      ? "Check open"
      : "Scheduled · once";
  el("pending").hidden = !s.pending;
  el("samples").hidden = s.watch || s.follow;
  el("buddy").textContent = s.follow
    ? "Listening to Desk Buddy on this Mac. Its own actions are independent."
    : s.watch
      ? "Local app detection on. Only categories enter the log."
      : "Try a laptop signal. Desk Buddy returns to work automatically after five seconds.";
  const count = s.clamp_today.distracted_app || 0;
  el("today").textContent = count
    ? `Today · ${count} distracting app signal${count === 1 ? "" : "s"} across rehearsals`
    : "";
  if (!changed) return;
  lastSeen = latest?.id + String(latest?.outcome?.status);
  const top = s.events.find((e) => e.verdict !== "QUIET");
  const verdict = top?.verdict || "READY";
  const explanation =
    (top?.verdict === "TRANSFER_RESERVED" && top.outcome
      ? top.outcome.arrived && (top.outcome.returned_home || top.outcome.gripper_retreated)
        ? top.outcome.gripper_retreated ? "The toast is in the simulated tray. The gripper retreated." : "The box is in the simulated tray. The arm returned home."
        : "The transfer could not be verified."
      : top?.reason) ||
    "Show empty box A, then try a distraction before you confirm.";
  el("title").textContent = headlines[verdict] || "Review this check.";
  el("badge").textContent = decisionLabel(verdict);
  document.querySelector(".hero").dataset.tone = verdict;
  el("explain").textContent = explanation;
  const letter =
    top && ["A", "B", "X"].includes(top.item_name) ? top.item_name : "A";
  el("box").dataset.id = letter;
  el("letter").textContent = letter;
  if (!audience && !first && latest && latest.id === top?.id) {
    if (latest.verdict === "TRANSFER_RESERVED") {
      if (latest.outcome?.arrived && latest.outcome.gripper_retreated) speak("Your kaya toast is ready in the simulated tray.");
      else if (latest.outcome?.arrived && latest.outcome.returned_home) speak("Your snack box is ready in the simulated tray.");
      else if (latest.outcome) speak("I could not verify the transfer.");
    } else speak(explanation);
  }
  el("rules").replaceChildren(...s.rules.map((text) => node("li", text)));
  const rows = s.events.map((e) => {
    const label =
      {
        buddy: "Desk Buddy",
        clock: "Reminder",
        user: "You",
        camera: "Camera",
        rehearsal: "Table",
      }[e.source] || "Desk";
    let action =
      {
        stage_snack: "requested tray delivery",
        scan_snack: "checked snack label",
        phone: "looked down",
        distracted_app: "video or app",
        back_to_work: "back at work",
      }[e.action] || (e.action || "check").replaceAll("_", " ");
    if (e.action === "seen") {
      action = e.item_name === "UNKNOWN" ? "unclear label" : "saw " + e.item_name;
      if (e.location_note) action += " · " + e.location_note.toLowerCase();
    }
    const li = node("li", "", "entry");
    const copy = node("div", "");
    copy.append(node("b", label + " · " + action), node("small", e.reason));
    li.append(
      node("time", clock(e.created_at)),
      copy,
      node("span", decisionLabel(e.verdict), "tag " + e.verdict),
    );
    return li;
  });
  el("history").replaceChildren(
    ...(rows.length
      ? rows
      : [
          node(
            "li",
            "Show a box or ask the desk to start the timeline.",
            "empty",
          ),
        ]),
  );
  const transfer = s.snack_transfer;
  const denied = s.events.find((e) => e.action === "stage_snack");
  const scanned = s.events.find((e) => e.action === "scan_snack");
  const names = { KAYA_TOAST: "Kaya toast", TUNA_SANDWICH: "Tuna sandwich" };
  const receipt = transfer?.outcome;
  el("snackStatus").textContent = transfer
    ? receipt?.arrived && receipt.gripper_retreated
      ? `Kaya toast ready in the simulated tray. Lid opened ${receipt.lid_deg}°. Base moved ${receipt.base_shift_mm} mm. ${receipt.dry_dip ? "Dry dip verified." : ""}`
      : receipt?.arrived && receipt.returned_home
      ? names[transfer.item_name] + " box ready in the simulated tray. Arm returned home."
      : receipt ? "Transfer could not be verified. Inspect the tray before restarting." : "Transfer reserved. Waiting for verification."
    : (denied && (!scanned || Date.parse(denied.created_at) >= Date.parse(scanned.created_at)) ? denied.reason : "") || (scanned && names[scanned.item_name] ? names[scanned.item_name] + " label verified." : "Awaiting a clear label.");
  const motion = s.events.find((e) => e.evidence.simulation === "shake_no");
  const result = motion?.outcome;
  el("sim").textContent = !motion
    ? "SO-101 simulator · Waiting for a focus cue"
    : !result
      ? "Simulation pending · No verified result"
      : result.returned_home
        ? "Simulated “no” at " +
          clock(motion.created_at) +
          " · " +
          result.peak_deg +
          "° · Returned home"
        : "Simulation failed · Restart before retrying";
  if (result?.returned_home) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("width", "82");
    svg.setAttribute("height", "32");
    const path = document.createElementNS(svg.namespaceURI, "polyline");
    path.setAttribute(
      "points",
      [0, ...result.pan_deg]
        .map((v, i) => [1 + 16 * i, 16 - v].join(","))
        .join(" "),
    );
    path.setAttribute("stroke", "#006954");
    path.setAttribute("fill", "none");
    path.setAttribute("stroke-width", "2");
    svg.append(path);
    svg.setAttribute(
      "aria-label",
      "Measured shoulder angles in degrees, " + result.pan_deg.join(", "),
    );
    el("sim").prepend(svg);
  }
  if (latest?.source === "buddy") feedback("");
}
async function refresh() {
  const seq = ++poll;
  try {
    const s = await api("state");
    if (seq === poll) show(s);
  } catch (err) {
    if (seq !== poll) return;
    online = false;
    el("link").textContent = "Local memory paused";
    el("dot").classList.remove("online");
    el("warning").textContent =
      err instanceof TypeError
        ? "The desk could not refresh. Last known log shown. Reload to reconnect."
        : err.message + " Last known log shown. Reload to reconnect.";
    el("title").textContent = "Checks paused.";
    el("explain").textContent = "Wait for local memory before continuing.";
    el("badge").textContent = "Offline";
  } finally {
    controls();
    if (seq === poll) syncCue();
  }
}
async function act(fn) {
  if (!online || busy) return;
  busy = true;
  poll++;
  controls();
  feedback("");
  try {
    await fn();
  } catch (err) {
    feedback(err.message + " Check your log before retrying.", true);
  } finally {
    await refresh();
    busy = false;
    controls();
  }
}
const send = (route, data) => act(() => api(route, data));
function audienceLine(text, spoken = text) {
  el("audienceLine").textContent = text;
  if (spoken) speak(spoken);
}
function startAudience(dip) {
  return act(async () => {
    await api("round", {});
    const fresh = await api("state");
    audience = {stage: "tuna", round: fresh.round, dip};
    audienceLine(dip ? "Dip it is. Show the tuna label first." : "Plain it is. Show the tuna label first.");
  });
}
el("demoPlain").onclick = () => startAudience(false);
el("demoDip").onclick = () => startAudience(true);
el("demoReveal").onclick = () => act(async () => {
  if (audience?.stage !== "tuna") return;
  const sighting = await api("snack-sample", {item: "TUNA_SANDWICH"});
  if (sighting.verdict !== "SNACK_SEEN") throw Error("Tuna label was not verified.");
  const refused = await api("prepare-kaya", {dip: audience.dip});
  if (refused.verdict !== "CHECK" || refused.outcome) {
    audience.stage = "failed";
    audienceLine("The label check did not behave as expected. Start a new rehearsal.");
    return;
  }
  audience.stage = "kaya";
  audienceLine("That’s tuna. Kaya is still on the menu. Swap to the kaya box.", "That’s tuna. Kaya is still on the menu.");
});
el("demoDeliver").onclick = () => act(async () => {
  if (audience?.stage !== "kaya") return;
  const sighting = await api("snack-sample", {item: "KAYA_TOAST"});
  if (sighting.verdict !== "SNACK_SEEN") throw Error("Kaya label was not verified.");
  audienceLine("Kaya verified. Checking the simulated lid, transfer and tray.", "");
  const result = await api("prepare-kaya", {dip: audience.dip});
  const outcome = result.outcome;
  const verified = trayVerified(result, audience.dip);
  audience.stage = verified ? "done" : "failed";
  if (!verified) {
    audienceLine("Tray delivery couldn’t be verified. Check the rehearsal log before trying again.");
    return;
  }
  const joke = audience.dip ? "Kaya toast with dip. Five-star service, zero thumbs." :
    "Plain kaya toast. I’ll leave the drama to the tuna.";
  audienceLine(`Tray verified · Lid ${outcome.lid_deg}° · Base shift ${outcome.base_shift_mm} mm · ${joke}`, joke);
});
el("snackSample").onclick = () => send("snack-sample", {item: el("snackChoice").value});
el("prepareKaya").onclick = () => send("prepare-kaya", {dip: el("dipKaya").checked});
el("snackBring").onclick = () => send("snack", {item: el("snackChoice").value});
for (const b of document.querySelectorAll("[data-see]"))
  b.onclick = () =>
    send("observe", { item: b.dataset.see, zone: el("zoneChoice").value });
for (const b of document.querySelectorAll("[data-ask]"))
  b.onclick = () => send("decide", { item: b.dataset.ask });
for (const b of document.querySelectorAll("[data-signal]"))
  b.onclick = () =>
    act(async () => {
      await api("demo", { signal: b.dataset.signal });
      feedback("Desk Buddy is checking the signal. Allow two seconds.");
      setTimeout(() => {
        if (el("feedback").textContent.startsWith("Desk Buddy is"))
          feedback("");
      }, 3500);
    });
el("confirm").onclick = () =>
  send("confirm", { observation: state.pending, completed: true });
el("dismiss").onclick = () =>
  send("confirm", { observation: state.pending, completed: false });
el("unclear").onclick = () =>
  send("observe", { item: "UNKNOWN", zone: "UNKNOWN" });
el("new").onclick = () => {
  if (
    window.confirm("Archive this round and start a fresh empty-box rehearsal?")
  ) {
    el("zoneChoice").value = "ACTIVE";
    send("round", {});
  }
};
el("focus").onclick = () =>
  send("intent", {
    text:
      Date.parse(state.focus) > Date.now()
        ? "Stop focus"
        : "Focus for 25 minutes",
  });
el("recall").onclick = () => send("intent", { text: "Did I log A?" });
el("schedule").onclick = () =>
  send("intent", { text: "Remind me about A in 1 minute" });
el("command").onsubmit = (e) => {
  e.preventDefault();
  act(async () => {
    await api("intent", { text: input.value });
    input.value = "";
  });
};
el("sound").onclick = () => {
  sound = !sound;
  if (sound) speak("Local voice on.");
  else window.speechSynthesis.cancel();
  controls();
};
window.speechSynthesis?.getVoices();
el("voice").onclick = async () => {
  if (recorder?.state === "recording") {
    recorder.stop();
    return;
  }
  let audio;
  try {
    audio = await navigator.mediaDevices.getUserMedia({ audio: true });
    const chunks = [];
    const capture = (recorder = new MediaRecorder(audio));
    capture.ondataavailable = (e) => chunks.push(e.data);
    capture.onstop = () => {
      audio.getTracks().forEach((t) => t.stop());
      el("voice").textContent = "Dictate";
      act(async () => {
        const ctx = new OfflineAudioContext(1, 16000, 16000);
        const decoded = await ctx.decodeAudioData(
          await new Blob(chunks).arrayBuffer(),
        );
        const pcm = Int16Array.from(
          decoded.getChannelData(0),
          (x) => Math.max(-1, Math.min(1, x)) * 32767,
        );
        const result = await api("voice", pcm);
        input.value = result.text;
        feedback("Review the transcript, then press Send.");
      });
    };
    capture.start();
    el("voice").textContent = "Stop";
    setTimeout(() => {
      if (capture.state === "recording") capture.stop();
    }, 7000);
  } catch {
    audio?.getTracks().forEach((t) => t.stop());
    feedback("Microphone unavailable. Type your command.", true);
  }
};
function closeCamera() {
  stream?.getTracks().forEach((t) => t.stop());
  stream = video.srcObject = null;
  el("frame").hidden = el("scan").hidden = el("scanSnack").hidden = true;
  el("preview").textContent = "Preview camera";
}
el("camera").ontoggle = () => {
  if (!el("camera").open) closeCamera();
};
el("preview").onclick = async () => {
  if (stream) return closeCamera();
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { width: 640, height: 480, facingMode: "environment" },
    });
    video.srcObject = stream;
    await video.play();
    if (!el("camera").open) return closeCamera();
    el("frame").hidden = el("scan").hidden = el("scanSnack").hidden = false;
    el("preview").textContent = "Close camera";
  } catch {
    closeCamera();
    feedback("Camera unavailable. Use Show to simulate a box.", true);
  }
};
const scan = (route) =>
  act(async () => {
    if (!stream?.active || video.readyState < 2)
      throw Error("Camera unavailable.");
    const canvas = document.createElement("canvas");
    canvas.width = 640;
    canvas.height = 480;
    const ctx = canvas.getContext("2d");
    const t = Date.now();
    ctx.drawImage(video, 0, 0, 640, 480);
    closeCamera();
    const raw = ctx.getImageData(0, 0, 640, 480).data;
    const gray = new Uint8Array(640 * 480);
    for (let i = 0; i < gray.length; i++)
      gray[i] = (raw[i * 4] + 2 * raw[i * 4 + 1] + raw[i * 4 + 2]) / 4;
    await api(route, gray, {
      "X-Request": crypto.randomUUID(),
      "X-Round": state.round,
      "X-Captured": String(t),
    });
  });
el("scan").onclick = () => scan("frame");
el("scanSnack").onclick = () => scan("snack-frame");
window.addEventListener("pagehide", () => {
  closeCamera();
  recorder?.stream.getTracks().forEach((track) => track.stop());
});
controls();
async function loop() {
  if (!busy) await refresh();
  setTimeout(loop, 900);
}
function trayVerified({verdict, outcome}, dip) {
  return verdict === "TRANSFER_RESERVED" && outcome?.status === "SIMULATED" &&
    outcome.arrived === true && outcome.gripper_retreated === true && outcome.dry_dip === dip &&
    Number.isFinite(outcome.lid_deg) && outcome.lid_deg > 95 &&
    Number.isFinite(outcome.base_shift_mm) && outcome.base_shift_mm >= 0 && outcome.base_shift_mm <= 1;
}

async function guidedTour() {
  const button = el("tourNext");
  const drawing = el("drawing");
  el("tourScene").append(drawing);
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const check = ok => { if (!ok) throw Error("Unverified demo step"); };
  const expect = async (path, body, verdict) => {
    const result = await api(path, body);
    check(result.verdict === verdict);
    return result;
  };
  function scene(step, title, line, label = "A") {
    Array.from(el("tourTrack").children).forEach((node, index) =>
      node.classList.toggle("passed", index < step));
    el("tourStage").textContent = ["Rehearsal paused", "01 / Focus", "02 / Medication reminder", "03 / Lunch break"][step];
    el("tourTitle").textContent = title;
    el("tourLine").textContent = line;
    el("box").dataset.id = el("letter").textContent = label;
    drawing.classList.toggle("shake", label === "!");
    if (!step || !window.speechSynthesis) return;
    const voice = window.speechSynthesis.getVoices().find(v => v.localService && /^en\b/.test(v.lang));
    if (voice) {
      const phrase = new SpeechSynthesisUtterance(line);
      phrase.voice = voice;
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(phrase);
    }
  }
  function offer(text, note, action) {
    el("tourNote").textContent = note;
    button.textContent = text;
    button.hidden = button.disabled = false;
    button.onclick = async () => {
      if (button.disabled) return;
      button.hidden = button.disabled = true;
      el("tourNote").textContent = "Simulated desk · Empty props only";
      try {
        await action();
      } catch {
        scene(0, "Let’s pause.", "I couldn’t verify this step. Check the simulator before starting another round.");
        offer("Try again", "Starts a fresh simulation and archives this round.", start);
      }
    };
  }
  async function start() {
    state = await api("state");
    check(state.simulator && state.bridge && !state.watch && !state.follow);
    const previous = state.round;
    await expect("round", {}, "READY");
    state = await api("state");
    check(state.round && state.round !== previous && !state.pending && !state.logged);
    await expect("intent", {text:"Focus for 25 minutes"}, "FOCUS");
    scene(1, "Just one more video…", "You started a focus session. Now you’re scrolling again.", "▶");
    await api("demo", {signal:"video"});
    let nudged = false;
    for (let attempt = 0; attempt < 24 && !nudged; attempt++) {
      await wait(450);
      const current = await api("state");
      check(current.round === state.round);
      nudged = current.events.some(e => e.action === "distracted_app" &&
        e.verdict === "NUDGE" && e.outcome?.status === "SIMULATED" && e.outcome.returned_home === true);
    }
    check(nudged);
    scene(1, "Clamp shakes its head.", "Eh, one video became five already. Back to work?", "!");
    await wait(4500);
    await expect("intent", {text:"Remind me about A in one minute"}, "SCHEDULED");
    scene(2, "Reminder set.", "I’ll remind you to check box A in one minute. Let’s check early.");
    await wait(5100);
    await expect("observe", {item:"B",zone:"ACTIVE"}, "WRONG");
    scene(2, "Wrong box.", "That’s B. The reminder says A. I haven’t logged anything.", "B");
    await wait(4400);
    const seen = await expect("observe", {item:"A",zone:"ACTIVE"}, "PENDING");
    scene(2, "That’s box A.", "Seeing the box isn’t enough. Did you finish the mock check?");
    check(seen.id);
    offer("Yes, log A", "Confirms an empty-box rehearsal only.", () => finish(seen.id));
  }
  async function finish(observation) {
    await expect("confirm", {observation,completed:true}, "CONFIRMED");
    await expect("decide", {item:"A"}, "INTERVENE");
    const record = await api("state");
    check(record.round === state.round && record.logged && !record.due);
    scene(2, "Already logged.", "You asked for A again. I remember your check at " + clock(record.logged) + " Singapore time.");
    await wait(5400);
    scene(3, "“Kaya toast, please.”", "You’re still on a call. I’ll check the lunch box.", "?");
    await wait(3800);
    await expect("snack-sample", {item:"TUNA_SANDWICH"}, "SNACK_SEEN");
    const refused = await expect("prepare-kaya", {dip:true}, "CHECK");
    check(!refused.outcome);
    scene(3, "Hold the tuna.", "That’s tuna. Kaya is still on the menu.", "T");
    await wait(3600);
    await expect("snack-sample", {item:"KAYA_TOAST"}, "SNACK_SEEN");
    scene(3, "Kaya toast found.", "Let’s try the lid, a dry dip and a careful trip to the tray.", "K");
    const transfer = await api("prepare-kaya", {dip:true});
    check(trayVerified(transfer, true));
    await wait(4700);
    scene(3, "Toast on the tray.", "Kaya toast with dip. Five-star service, zero thumbs.", "✓");
    offer("Replay demo", "Simulation complete · Lid opened, base stayed in place, gripper withdrew. Replay archives this round.", start);
  }
  const initial = await api("state");
  if (!initial.simulator || !initial.bridge || initial.watch || initial.follow) {
    el("tourNote").textContent = "Start the simulator without app monitoring or a live connection, then reload.";
  } else offer("Start Demo", el("tourNote").textContent, start);
  if (window.parent !== window) window.parent.postMessage("tour-ready", consoleOrigin);
}

if (location.hash === "#tour") {
  guidedTour().catch(() => {
    el("tourNote").textContent = "The simulator is offline. Reload once it’s running.";
  });
} else {
  loop();
}

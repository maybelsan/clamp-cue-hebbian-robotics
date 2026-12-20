// Desk Buddy director: vision (browser) + OS signals -> state machine -> reactions.
// On a transition the hot path fires robot gesture, bark push and Live nudges with no awaits.
import { randomUUID } from 'node:crypto';
import { logEvent } from './sessionLog.ts';
import * as fp from './fastpath.ts';
import { memoryNote, remember } from './memory.ts';
import * as robot from './robotClient.ts';
import type { Signal } from './signals.ts';

export type BuddyState = 'working' | 'distracted_app' | 'phone' | 'away' | 'sleepy' | 'back_to_work';
export interface Situation {
  state: string;
  app?: string;
  title?: string;
  idleSec?: number;
  secondsInState: number;
  streak?: number;
  bark?: string; // text of the bark that just played
}
export interface Bark {
  id: string;
  state: string;
  text: string;
  file: string;
  ms?: number;
}
export interface BarkManifest {
  format: 'mp3' | 'wav' | 'pcm';
  barks: Bark[];
}
export interface LiveHook {
  // Sends a sideband event; returns its event_id (for ack correlation) or '' on failure.
  append(type: 'session.thinking.append' | 'session.instructions.append', content: string): string;
}
type Out = Record<string, unknown> & { type: string };

const epoch = () => performance.timeOrigin + performance.now();
const env = process.env;
const DEMO = env.DEMO !== '0'; // demo day: short thresholds unless DEMO=0
const num = (key: string, demo: number, normal: number) => {
  const v = Number(env[key]);
  return Number.isFinite(v) && env[key] !== undefined && env[key] !== '' ? v : DEMO ? demo : normal;
};
export const tuning = {
  demo: DEMO,
  enterMs: {
    // Sustained before any reaction (interruption policy): phone flaps every 2-6 s otherwise.
    distracted_app: num('BUDDY_DISTRACTED_MS', 10000, 10000),
    phone: num('BUDDY_PHONE_MS', 8000, 8000),
    away: num('BUDDY_AWAY_MS', 15000, 15000),
    sleepy_yawn: num('BUDDY_YAWN_MS', 250, 600),
    sleepy_idle: num('BUDDY_SLEEPY_IDLE_S', 40, 180) * 1000,
  },
  exitMs: num('BUDDY_EXIT_MS', 3000, 3000), // all-clear hysteresis before back_to_work
  settleMs: num('BUDDY_SETTLE_MS', 2500, 4000), // back_to_work -> working
  cooldownMs: num('BUDDY_COOLDOWN_MS', 6000, 45000), // per state, between reactions
  globalCooldownMs: num('BUDDY_GLOBAL_COOLDOWN_MS', 2000, 8000), // any reaction
  renagMs: num('BUDDY_RENAG_MS', 90000, 120000), // repeat roast while still in a bad state
  // ---- interruption policy ("knows when to talk")
  celebrateMs: num('BUDDY_CELEBRATE_MIN_MS', 60000, 60000), // return is silent unless distraction lasted this long
  roastBudgetMs: num('BUDDY_ROAST_BUDGET_MS', 90000, 90000), // max 1 proactive roast per window
  userQuietMs: num('BUDDY_USER_QUIET_MS', 20000, 20000), // quiet after any user transcript
  assistantQuietMs: num('BUDDY_ASSISTANT_QUIET_MS', 10000, 10000), // quiet after Clamp audio
  armQuietMs: num('BUDDY_ARM_QUIET_MS', 30000, 30000), // quiet after any arm tool / fast-path action
  nudgeMinMs: num('BUDDY_NUDGE_MIN_MS', 20000, 20000), // Live context updates, coalesced
  greetMinMs: num('BUDDY_GREET_MIN_MS', 600000, 600000), // greet at most once per window (reconnects)
  visionStaleMs: num('BUDDY_VISION_STALE_MS', 4000, 4000),
  look: env.BUDDY_LOOK !== '0',
  // Where Live nudges go: 'sideband' (server WSS to api.openai.com) or 'datachannel'
  // (pushed to the browser as a live_events frame; it forwards them on the WebRTC data channel).
  nudgePath: env.BUDDY_NUDGE_PATH === 'datachannel' ? 'datachannel' : 'sideband',
};

const GESTURES: Record<BuddyState, string[]> = {
  distracted_app: ['point_at_user', 'menacing_lean', 'table_slap'],
  phone: ['shake_no', 'menacing_lean', 'table_slap'],
  away: ['look_around'],
  sleepy: ['table_slap', 'sigh_droop'],
  back_to_work: ['celebrate', 'nod_yes'],
  working: ['idle_breathe'],
};

const DISTRACTING_APPS =
  /^(messages|whatsapp|telegram|discord|steam|tv|netflix|instagram|tiktok|facebook|reddit|twitter|x|music|spotify|photos|chess|minecraft|roblox)$/i;
const DISTRACTING_BUNDLES =
  /^(com\.apple\.MobileSMS|net\.whatsapp\.WhatsApp|ru\.keepcoder\.Telegram|com\.hnc\.Discord|com\.valvesoftware\.steam|com\.apple\.TV|com\.spotify\.client)$/i;
const DISTRACTING_TITLES = new RegExp(
  [
    '\\byoutube\\b',
    '\\breddit\\b',
    '\\binstagram\\b',
    '\\btiktok\\b',
    '\\bnetflix\\b',
    '\\btwitch\\b',
    '\\bfacebook\\b',
    '\\b9gag\\b',
    'disney\\+',
    '\\bprime video\\b',
    '\\bhulu\\b',
    '\\bpinterest\\b',
    '\\btwitter\\b',
    ' / x$',
    ' on x: ',
    '^x$',
    '\\bshopee\\b',
    '\\blazada\\b',
    '\\bwhatsapp\\b',
    ...(env.BUDDY_DISTRACT_EXTRA ? [env.BUDDY_DISTRACT_EXTRA] : []),
  ].join('|'),
  'i',
);
export function classifyDistraction(app: string, bundle: string, title: string): string | undefined {
  if (DISTRACTING_BUNDLES.test(bundle) || DISTRACTING_APPS.test(app)) return app;
  const m = title && DISTRACTING_TITLES.exec(title);
  if (m) return m[0].replace(/[^a-z0-9+ ]/gi, '').trim() || title.slice(0, 40);
  return undefined;
}

// ---- persona / barks: loaded dynamically so a broken sibling module cannot take the server down
interface PersonaApi {
  contextNote(s: Situation): string;
  roastNudge(s: Situation): string;
  frontend?: string;
  backend?: string;
  name?: string;
}
interface BarksApi {
  prepareBarks(): Promise<BarkManifest>;
  getManifest(): BarkManifest | undefined;
  barkBytes?(id: string): Buffer | undefined;
  pickBark(state: string): Bark | undefined;
  barkFilePath(id: string): string | undefined;
}
const fallbackPersona: PersonaApi = {
  contextNote: (s) =>
    `Desk buddy observation: user is ${s.state}${s.app ? ` in ${s.app}` : ''}${s.title ? ` ("${s.title}")` : ''} for ${s.secondsInState.toFixed(0)}s.`,
  roastNudge: (s) =>
    `Right now, say one short funny roast (max 15 words) about the user being ${s.state.replace('_', ' ')}${s.app ? ` in ${s.app}` : ''}.`,
};
export let persona: PersonaApi = fallbackPersona;
export let barks: BarksApi | undefined;
let barksReady: Promise<BarkManifest | undefined> | undefined;
const BUDDY_FALLBACK_FRONTEND = `You are Desk Buddy, a sarcastic but affectionate robot arm on the user's desk.
You can see the user through the camera. Keep every reply to one or two short, funny sentences.
Roast the user for slacking off; cheer when they get back to work. Talk back when they talk to you.`;

async function importRetry<T>(name: string, attempts = 40): Promise<T> {
  for (let i = 0; ; i++) {
    try {
      const url = new URL(name, import.meta.url);
      if (i) url.search = `?retry=${i}`;
      return (await import(url.href)) as T;
    } catch (error) {
      if (i >= attempts) throw error;
      if (i === 0) console.warn(`[director] ${name} not loadable yet; retrying every 3 s`);
      await new Promise((r) => setTimeout(r, 3000).unref());
    }
  }
}
export function loadSiblings() {
  void importRetry<Record<string, unknown>>('./persona.ts')
    .then((m) => {
      persona = {
        contextNote:
          typeof m.contextNote === 'function'
            ? (m.contextNote as PersonaApi['contextNote'])
            : fallbackPersona.contextNote,
        roastNudge:
          typeof m.roastNudge === 'function'
            ? (m.roastNudge as PersonaApi['roastNudge'])
            : fallbackPersona.roastNudge,
        frontend:
          typeof m.BUDDY_FRONTEND_INSTRUCTIONS === 'string' ? m.BUDDY_FRONTEND_INSTRUCTIONS : undefined,
        backend: typeof m.BUDDY_BACKEND_INSTRUCTIONS === 'string' ? m.BUDDY_BACKEND_INSTRUCTIONS : undefined,
        name: typeof m.BUDDY_NAME === 'string' ? m.BUDDY_NAME : undefined,
      };
      console.log('[director] persona loaded');
    })
    .catch(() => console.warn('[director] persona.ts unavailable; using fallback persona'));
  barksReady = importRetry<BarksApi>('./barks.ts')
    .then(async (m) => {
      barks = m;
      const t = epoch();
      const manifest = await m.prepareBarks();
      console.log(`[director] barks ready: ${manifest.barks.length} clips in ${(epoch() - t).toFixed(0)} ms`);
      return manifest;
    })
    .catch((error: unknown) => {
      console.warn(`[director] barks unavailable: ${error instanceof Error ? error.message : 'error'}`);
      return undefined;
    });
}
const SILENCE_RULE = `
When to talk: developer notes that start with "Optional" are context, not orders. You may choose silence; only speak if it is genuinely funny and the user is not busy talking to you. Never interrupt the user, never celebrate small returns to work, never repeat yourself.`;
export function frontendInstructions() {
  return (persona.frontend || BUDDY_FALLBACK_FRONTEND) + SILENCE_RULE;
}
let lastGreetAt = -Infinity;
export function backendInstructions() {
  return (
    persona.backend || 'Answer briefly and with humor. Return one or two sentences the voice model can say.'
  );
}
export async function waitForBarks(timeoutMs = 25000) {
  if (barks?.getManifest()) return barks.getManifest();
  return Promise.race([
    barksReady ?? Promise.resolve(undefined),
    new Promise<undefined>((r) => setTimeout(() => r(undefined), timeoutMs).unref()),
  ]);
}

// ---- latency stats
const hopSamples = new Map<string, number[]>();
export function latencyStats() {
  const out: Record<string, { n: number; p50: number; p95: number; max: number; last: number }> = {};
  for (const [hop, xs] of hopSamples) {
    const s = [...xs].sort((a, b) => a - b);
    const q = (p: number) => s[Math.min(s.length - 1, Math.floor(p * s.length))];
    out[hop] = { n: s.length, p50: q(0.5), p95: q(0.95), max: s[s.length - 1], last: xs[xs.length - 1] };
  }
  return out;
}

// ---- director
type Cond = 'away' | 'phone' | 'sleepy_yawn' | 'distracted_app' | 'sleepy_idle';
const PRIORITY: Cond[] = ['away', 'phone', 'sleepy_yawn', 'distracted_app', 'sleepy_idle'];
const STATE_OF: Record<Cond, BuddyState> = {
  away: 'away',
  phone: 'phone',
  sleepy_yawn: 'sleepy',
  distracted_app: 'distracted_app',
  sleepy_idle: 'sleepy',
};
const BAD = new Set<BuddyState>(['distracted_app', 'phone', 'away', 'sleepy']);

export class Director {
  state: BuddyState = 'working';
  private enteredAt = Date.now();
  private detail = '';
  private broadcast: (msg: Out) => void = () => undefined;
  private live?: LiveHook;
  private since = new Map<Cond, number>();
  private clearSince?: number;
  private timer?: ReturnType<typeof setTimeout>;
  private lastReact = new Map<BuddyState, number>();
  private lastAnyReact = 0;
  private streak = new Map<BuddyState, number>();
  private pendingAcks = new Map<string, { t0: number; hop: string }>();
  private speechSince?: number;
  private audioSince?: number;
  private lastLook = 0;
  private holdUntil = 0;
  clock: () => number = epoch; // injectable for scripts/director-policy-test.mjs
  // interruption policy state
  private episodeStart = 0; // first bad state of the current distraction episode
  private episodeBarked = false; // only the first reaction per episode gets a bark + gesture
  private lastEpisodeMs = 0;
  private lastRoastAt = -Infinity;
  private lastNudgeAt = -Infinity;
  private lastUserTextAt = -Infinity;
  private ctxPending?: string;
  private ctxTimer?: ReturnType<typeof setTimeout>;
  // inputs
  private vision = {
    t: 0,
    face: false,
    headDown: false,
    yawn: false,
    lookingAway: false,
    faceX: 0,
    faceY: 0,
  };
  private front = { app: '', bundle: '' };
  private title = { app: '', title: '' };
  private idleSec = 0;

  setBroadcast(fn: (msg: Out) => void) {
    this.broadcast = fn;
  }
  snapshot(): Out {
    return { type: 'director', state: this.state, detail: this.detail, t: Date.now() };
  }
  latency(hop: string, ms: number) {
    const xs = hopSamples.get(hop) || [];
    xs.push(ms);
    if (xs.length > 200) xs.shift();
    hopSamples.set(hop, xs);
    this.broadcast({ type: 'latency', hop, ms: Math.round(ms * 10) / 10 });
  }

  // -- inputs
  onVision(v: Record<string, unknown>, receivedAt: number) {
    const b = (k: string) => v[k] === true;
    const n = (k: string) =>
      typeof v[k] === 'number' && Number.isFinite(v[k]) ? Math.max(-1, Math.min(1, v[k] as number)) : 0;
    const t = typeof v.t === 'number' ? v.t : receivedAt;
    if (t > 0 && Math.abs(receivedAt - t) < 60000) this.latency('vision_in', Math.max(0, receivedAt - t));
    this.vision = {
      t: receivedAt,
      face: b('face'),
      headDown: b('headDown'),
      yawn: b('yawn'),
      lookingAway: b('lookingAway'),
      faceX: n('faceX'),
      faceY: n('faceY'),
    };
    if (
      tuning.look &&
      !this.taskRunning &&
      this.vision.face &&
      this.state === 'working' &&
      receivedAt - this.lastLook >= 200
    ) {
      this.lastLook = receivedAt;
      robot.look(this.vision.faceX, this.vision.faceY);
    }
    this.evaluate(receivedAt);
  }
  onSignal(s: Signal, receivedAt: number) {
    if (s.t > 0 && Math.abs(receivedAt - s.t) < 60000)
      this.latency(`signal_${s.type}`, Math.max(0, receivedAt - s.t));
    if (s.type === 'front') {
      this.front = { app: s.app, bundle: s.bundle };
      if (this.title.app !== s.app) this.title = { app: s.app, title: '' };
    } else if (s.type === 'title') this.title = { app: s.app, title: s.title };
    else this.idleSec = s.sec;
    this.evaluate(receivedAt);
  }
  // Manual trigger (debug/demo): hold the forced state briefly before the rules take over again.
  force(state: BuddyState) {
    const now = this.clock();
    this.holdUntil = now + (Number(env.BUDDY_FORCE_HOLD_MS) || 3000);
    this.transition(state, now, 'forced', 0);
  }

  // -- state machine
  private conds(now: number) {
    const fresh = this.vision.t > 0 && now - this.vision.t < tuning.visionStaleMs;
    const title = this.title.app === this.front.app ? this.title.title : '';
    const distraction = classifyDistraction(this.front.app, this.front.bundle, title);
    const v = this.vision;
    const on: Record<Cond, boolean> = {
      away: fresh && !v.face,
      phone: fresh && v.headDown,
      sleepy_yawn: fresh && v.yawn,
      distracted_app: Boolean(distraction),
      sleepy_idle: this.idleSec * 1000 >= tuning.enterMs.sleepy_idle && fresh && v.face,
    };
    return { on, distraction };
  }
  private evaluate(now = this.clock()) {
    clearTimeout(this.timer);
    this.timer = undefined;
    const { on, distraction } = this.conds(now);
    for (const c of PRIORITY) {
      if (on[c]) {
        if (!this.since.has(c)) this.since.set(c, now);
      } else this.since.delete(c);
    }
    if (now < this.holdUntil) {
      this.clearSince = undefined;
      this.timer = setTimeout(() => this.evaluate(), this.holdUntil - now);
      return;
    }
    const anyOn = PRIORITY.some((c) => on[c]);
    if (anyOn) this.clearSince = undefined;
    else this.clearSince ??= now;

    let next = Infinity;
    let target: Cond | undefined;
    for (const c of PRIORITY) {
      const since = this.since.get(c);
      if (since === undefined) continue;
      const due = since + (c === 'sleepy_idle' ? 0 : tuning.enterMs[c]);
      if (due <= now) {
        target = c;
        break;
      }
      next = Math.min(next, due);
    }
    const detailFor = (c: Cond) =>
      c === 'distracted_app'
        ? `${distraction}${this.title.title ? ` — ${this.title.title.slice(0, 80)}` : ''}`
        : c;

    if (target) {
      const state = STATE_OF[target];
      const due = this.since.get(target)! + (target === 'sleepy_idle' ? 0 : tuning.enterMs[target]);
      if (state !== this.state) this.transition(state, now, detailFor(target), now - due);
      else {
        // still bad: re-nag on schedule
        const renagAt = (this.lastReact.get(state) || this.enteredAt) + tuning.renagMs;
        if (now >= renagAt) this.react(state, now, detailFor(target), true);
        else next = Math.min(next, renagAt);
      }
    } else if (BAD.has(this.state) && this.clearSince !== undefined) {
      const due = this.clearSince + tuning.exitMs;
      if (now >= due) this.transition('back_to_work', now, 'cleared', now - due);
      else next = Math.min(next, due);
    } else if (this.state === 'back_to_work') {
      const due = this.enteredAt + tuning.settleMs;
      if (now >= due) this.transition('working', now, 'settled', 0);
      else next = Math.min(next, due);
    }
    if (next < Infinity) this.timer = setTimeout(() => this.evaluate(), Math.max(0, next - this.clock()));
  }

  private situation(state: BuddyState, now: number): Situation {
    return {
      state,
      app: this.front.app || undefined,
      title: (this.title.app === this.front.app && this.title.title) || undefined,
      idleSec: Math.round(this.idleSec),
      secondsInState: Math.round((now - this.enteredAt) / 100) / 10,
      streak: this.streak.get(state) || 0,
    };
  }

  private transition(state: BuddyState, now: number, detail: string, triggerLagMs: number) {
    const prev = this.state;
    if (BAD.has(state) && !BAD.has(prev)) {
      this.episodeStart = now;
      this.episodeBarked = false;
    }
    if (state === 'back_to_work') this.lastEpisodeMs = Math.max(0, now - this.episodeStart - tuning.exitMs);
    this.state = state;
    this.enteredAt = now;
    this.detail = detail;
    if (triggerLagMs > 0) this.latency('trigger_lag', triggerLagMs);
    if (state === 'working') this.broadcast(this.snapshot());
    else this.react(state, now, detail, false);
    console.log(`[director] ${new Date().toISOString()} ${prev} -> ${state} (${detail})`);
    logEvent('state', { prev, state, detail });
    this.evaluate(now);
  }

  // ---- HELP mode (contract section 6): no roasts/gestures while a task runs and for a while after.
  taskRunning = false;
  private helpUntil = 0;
  private reminders = new Map<string, ReturnType<typeof setTimeout>>();
  get helping() {
    return this.taskRunning || this.clock() < this.helpUntil;
  }
  private taskGen = 0;
  // Returns a generation id; helpEnd/isCurrentTask ignore tasks that were stopped meanwhile.
  helpBegin(instruction: string) {
    this.taskRunning = true;
    const gen = ++this.taskGen;
    robot.cancelLook();
    const bark = barks?.pickBark('help');
    if (bark) this.broadcast({ type: 'bark', id: bark.id, state: 'help', text: bark.text, t: Date.now() });
    this.broadcast({
      type: 'director',
      state: this.state,
      detail: `help: ${instruction.slice(0, 80)}`,
      t: Date.now(),
    });
    logEvent('help', { phase: 'begin', instruction, bark: bark?.text });
    return gen;
  }
  // Operator pause: no roasts/gestures/nudges for `ms` (tasks still allowed).
  pause(ms: number) {
    this.helpUntil = Math.max(this.helpUntil, this.clock() + ms);
    logEvent('help', { phase: 'pause', ms });
    return Math.round(this.helpUntil - this.clock());
  }
  isCurrentTask(gen: number) {
    return gen === this.taskGen;
  }
  helpEnd(gen = this.taskGen) {
    if (gen !== this.taskGen) return; // stopped: the gate was already cleared
    this.taskRunning = false;
    this.helpUntil = this.clock() + (Number(env.BUDDY_HELP_HOLD_MS) || 60000);
    logEvent('help', { phase: 'end', holdMs: this.helpUntil - this.clock() });
  }
  // Stop motion now and clear the HELP gate (roasts may resume). Always allowed.
  stopRobot(source: string) {
    const wasRunning = this.taskRunning;
    this.taskGen++;
    this.taskRunning = false;
    this.helpUntil = 0;
    robot.cancelLook();
    logEvent('help', { phase: 'stop', source, wasRunning });
    this.broadcast({ type: 'director', state: this.state, detail: `stop (${source})`, t: Date.now() });
    return robot.stop().then((r) => {
      this.latency('robot_stop', r.ms);
      logEvent('tool', { name: 'stop_robot', source, ...r });
      return { ...r, was_running: wasRunning };
    });
  }

  // Speak-now line on the sideband (task results, reminders). No-op without a Live session.
  announce(instruction: string, note?: string) {
    if (!this.live) return;
    try {
      if (note) this.live.append('session.thinking.append', clip(note));
      this.live.append('session.instructions.append', clip(instruction));
      logEvent('nudge', { note, instruction, kind: 'announce' });
    } catch {
      /* session.ts owns failure handling */
    }
  }
  scheduleReminder(kind: 'water' | 'medication' | 'stretch', minutes: number) {
    if (this.reminders.size >= 12) return { ok: false, reason: 'Too many reminders already set.' };
    const id = `rem_${randomUUID().slice(0, 8)}`;
    const ms = Math.round(minutes * 60000);
    const timer = setTimeout(() => {
      this.reminders.delete(id);
      this.remind(kind);
    }, ms);
    timer.unref();
    this.reminders.set(id, timer);
    const firesAt = new Date(Date.now() + ms).toISOString();
    logEvent('reminder', { phase: 'set', id, kind, minutes, firesAt });
    return { ok: true, id, kind, minutes, fires_at: firesAt };
  }
  private remind(kind: string) {
    const t0 = this.clock();
    const phrase =
      kind === 'water'
        ? 'drink some water'
        : kind === 'medication'
          ? 'take their medication'
          : 'stand up and stretch';
    if (!this.taskRunning) void robot.gesture('point_at_user', t0); // never preempt a running task
    const bark = barks?.pickBark(`reminder_${kind}`);
    if (bark)
      this.broadcast({
        type: 'bark',
        id: bark.id,
        state: `reminder_${kind}`,
        text: bark.text,
        t: Date.now(),
      });
    this.broadcast({
      type: 'director',
      state: this.state,
      detail: `reminder: ${kind}`,
      gesture: 'point_at_user',
      t: Date.now(),
    });
    this.announce(
      `Speak now: remind them to ${phrase}, one line, in character.${bark ? ` You just said "${bark.text}", so don't repeat it.` : ''}`,
      `A ${kind} reminder the user set just fired.`,
    );
    logEvent('reminder', { phase: 'fired', kind, bark: bark?.text });
  }

  // Interruption policy: why Clamp should stay quiet right now ('' = may react).
  private quietReason(state: BuddyState, t0: number, renag: boolean, liveOnly: boolean): string {
    if (this.taskRunning) return 'task_running';
    if (this.helping) return 'help_gate'; // post-task hold or operator pause
    if (fp.recentArm(tuning.armQuietMs)) return 'recent_arm';
    if (state === 'back_to_work' && this.lastEpisodeMs < tuning.celebrateMs) return 'short_return';
    if (t0 - this.lastUserTextAt < tuning.userQuietMs) return 'user_talking';
    if (this.lastAudioAt !== undefined && t0 - this.lastAudioAt < tuning.assistantQuietMs)
      return 'assistant_speaking';
    if (BAD.has(state) && t0 - this.lastRoastAt < tuning.roastBudgetMs) return 'roast_budget';
    if (t0 - (this.lastReact.get(state) || -Infinity) < (renag ? tuning.renagMs : tuning.cooldownMs))
      return 'cooldown';
    if (t0 - this.lastAnyReact < tuning.globalCooldownMs) return 'global_cooldown';
    if (liveOnly && (!this.live || t0 - this.lastNudgeAt < tuning.nudgeMinMs))
      return this.live ? 'nudge_rate' : 'no_live';
    return '';
  }
  private suppress(state: BuddyState, reason: string, detail: string, t0: number, renag: boolean) {
    if (renag) this.lastReact.set(state, t0); // consume the re-nag slot (no per-frame retries)
    logEvent('suppressed', { state, reason, detail, renag });
    this.broadcast({ ...this.snapshot(), detail: `${detail} (quiet: ${reason})` });
    // Live still learns the situation, as a coalesced, rate-limited context note (never a speak order).
    if (!renag && this.live)
      try {
        this.sendContext(persona.contextNote(this.situation(state, t0)), t0);
      } catch {
        /* persona failure: skip the note */
      }
  }
  // Context-only note to Live, <= 1 per nudgeMinMs; within the window the latest note wins.
  private sendContext(note: string, t0: number) {
    if (!this.live) return;
    const wait = this.lastNudgeAt + tuning.nudgeMinMs - t0;
    if (wait <= 0) {
      this.ctxPending = undefined;
      this.lastNudgeAt = t0;
      try {
        this.live.append('session.thinking.append', clip(note));
        logEvent('nudge', { note, kind: 'context' });
      } catch {
        /* session.ts owns failure handling */
      }
      return;
    }
    this.ctxPending = note;
    this.ctxTimer ??= setTimeout(() => {
      this.ctxTimer = undefined;
      const n = this.ctxPending;
      if (n) this.sendContext(n, this.clock());
    }, wait);
    this.ctxTimer.unref?.();
  }

  private react(state: BuddyState, t0: number, detail: string, renag: boolean) {
    // First reaction to a new distraction: bark + gesture + Live follow-up. Everything else
    // (re-nags, state changes within an episode, long-return line) is Live-only and optional.
    const firstOfEpisode = BAD.has(state) && !renag && !this.episodeBarked;
    const liveOnly = !firstOfEpisode;
    const why = this.quietReason(state, t0, renag, liveOnly);
    if (why) {
      this.suppress(state, why, detail, t0, renag);
      return;
    }
    this.lastReact.set(state, t0);
    this.lastAnyReact = t0;
    if (BAD.has(state)) this.lastRoastAt = t0;
    const streak = this.streak.get(state) || 0; // prior reactions to this state this run
    this.streak.set(state, streak + 1);
    if (liveOnly) {
      this.broadcast({ type: 'director', state, detail, t: Date.now() });
      logEvent('react', { state, renag, live: true, liveOnly: true });
      const s: Situation = { ...this.situation(state, t0), streak };
      const ask =
        state === 'back_to_work'
          ? `Optional: the user is back after ${Math.round(this.lastEpisodeMs / 1000)} s away from work. At most one short line, or stay silent.`
          : `Optional: ${persona.roastNudge(s).replace(/^Speak now,?\s*/i, '')} Only speak if it is genuinely funny and the user is not busy talking to you; otherwise stay silent.`;
      try {
        this.nudge(clip(`${persona.contextNote(s)} ${memoryNote(state)}`), clip(ask), t0);
      } catch (error) {
        console.warn(`[director] live nudge failed: ${error instanceof Error ? error.message : 'error'}`);
      }
      return;
    }
    this.episodeBarked = true;
    const list = GESTURES[state];
    const gestureName = list[streak % list.length];
    // (a) robot first: its network I/O starts before anything else.
    void robot.gesture(gestureName, t0).then((r) => {
      this.latency('robot_http', r.ms);
      if (r.acceptedMs !== undefined) this.latency('robot_accept', r.acceptedMs);
      if (!r.ok) console.warn(`[director] gesture ${gestureName} failed: ${r.error || 'rejected'}`);
    });
    // (b) bark to every browser.
    const bark = barks?.pickBark(state);
    if (bark) this.broadcast({ type: 'bark', id: bark.id, state, text: bark.text, t: Date.now() });
    logEvent('react', { state, gesture: gestureName, bark: bark?.text, renag, live: !!this.live });
    if (state !== 'working') remember(state, detail, bark?.text);
    this.broadcast({ type: 'director', state, detail, gesture: gestureName, t: Date.now() });
    // (c) Live roast, same tick as the bark: Live's ~1 s turnaround lands it as the bark ends.
    if (this.live) {
      const s: Situation = { ...this.situation(state, t0), streak, bark: bark?.text };
      try {
        this.nudge(clip(`${persona.contextNote(s)} ${memoryNote(state)}`), clip(persona.roastNudge(s)), t0);
      } catch (error) {
        console.warn(`[director] live nudge failed: ${error instanceof Error ? error.message : 'error'}`);
      }
    }
    this.latency('decide', this.clock() - t0);
  }

  // thinking + instructions back to back (no awaits) on the chosen path.
  private nudge(note: string, instruction: string, t0: number) {
    if (!this.live) return;
    if (t0 - this.lastNudgeAt < tuning.nudgeMinMs) {
      logEvent('suppressed', { state: this.state, reason: 'nudge_rate', detail: 'live follow-up' });
      return;
    }
    this.lastNudgeAt = t0;
    this.ctxPending = undefined; // this nudge carries the latest context
    let noteId = '',
      nudgeId = '';
    if (tuning.nudgePath === 'datachannel' && this.hasBrowser()) {
      const mk = (type: string, content: string) => ({
        type,
        event_id: `event_${randomUUID()}`,
        delegation_id: null,
        content,
      });
      // One {"type":"live","event":...} frame per event, each <= 1024 bytes (contract section 2).
      for (const ev of [
        mk('session.thinking.append', note),
        mk('session.instructions.append', instruction),
      ]) {
        while (Buffer.byteLength(JSON.stringify({ type: 'live', event: ev })) > 1024)
          ev.content = ev.content.slice(0, Math.floor(ev.content.length * 0.9));
        this.dcPending.set(ev.event_id, { t0, type: ev.type, content: ev.content });
        this.broadcast({ type: 'live', event: ev });
        if (ev.type === 'session.thinking.append') noteId = ev.event_id;
        else nudgeId = ev.event_id;
      }
    } else {
      noteId = this.live.append('session.thinking.append', note);
      nudgeId = this.live.append('session.instructions.append', instruction);
    }
    if (noteId) this.pendingAcks.set(noteId, { t0, hop: `live_thinking_ack_${tuning.nudgePath}` });
    if (nudgeId) this.pendingAcks.set(nudgeId, { t0, hop: `live_nudge_ack_${tuning.nudgePath}` });
    this.speechSince = t0;
    this.audioSince = t0;
    logEvent('nudge', { note, instruction });
  }
  private lastUserSpeech: number | undefined;
  private lastAudioAt: number | undefined;
  private dcPending = new Map<string, { t0: number; type: string; content: string }>();
  // Browser ack for a forwarded data-channel event; ok:false -> resend on the sideband.
  onLiveSent(eventId: string, ok: boolean) {
    const p = this.dcPending.get(eventId);
    if (!p) return;
    this.dcPending.delete(eventId);
    if (ok) this.latency('live_dc_sent', this.clock() - p.t0);
    else if (this.live)
      this.live.append(p.type as 'session.thinking.append' | 'session.instructions.append', p.content);
    if (this.dcPending.size > 64) this.dcPending.clear();
  }
  private hasBrowser: () => boolean = () => false;
  setBrowserPresence(fn: () => boolean) {
    this.hasBrowser = fn;
  }

  // -- Live session wiring (session.ts)
  attachLive(hook: LiveHook) {
    this.live = hook;
    const now = this.clock();
    try {
      const note = clip(persona.contextNote(this.situation(this.state, now)));
      const greet =
        env.BUDDY_GREET === '0' || now - lastGreetAt < tuning.greetMinMs
          ? ''
          : `Speak now: greet the user with one short cheeky sentence. You are ${persona.name || 'their desk buddy robot'}, the robot arm on their desk, and you are watching them work.`;
      // Always sideband here: the browser data channel may not be open yet.
      hook.append('session.thinking.append', note);
      if (greet) {
        lastGreetAt = now;
        hook.append('session.instructions.append', greet);
      }
    } catch {
      /* session.ts owns failure handling */
    }
  }
  detachLive(hook: LiveHook) {
    if (this.live === hook) this.live = undefined;
    this.pendingAcks.clear();
  }
  // ---- voice fast path (BUDDY_FASTPATH=0 disables): act on partial transcript, before gpt-live delegates
  private fpText = '';
  private fpFirst = 0;
  private fpLast = 0;
  private fpFired = new Set<string>();
  private fpLastNudge?: { dx: number; dy: number; dz: number };
  private fpStopUntil = 0;
  private fpStopped = false;
  private fpTimer?: ReturnType<typeof setTimeout>;
  private fastPath(delta: string) {
    const now = this.clock();
    if (!this.fpText || now - this.fpLast > 1500) {
      this.fpText = '';
      this.fpFirst = now;
      this.fpFired.clear();
      this.fpStopped = false;
    }
    this.fpLast = now;
    this.fpText += delta;
    // Voice safety net: stop words (on the accumulated text, so split deltas still match) stop the arm
    // while a task runs or after any recent arm action; then lock the fast path out for 3 s.
    if (!this.fpStopped && (this.taskRunning || fp.recentArm()) && fp.STOP_RE.test(this.fpText)) {
      this.fpStopped = true;
      this.fpStopUntil = now + 3000;
      this.fpText = '';
      if (this.fpTimer) clearTimeout(this.fpTimer);
      void this.stopRobot('voice_keyword');
      return;
    }
    if (!fp.FASTPATH_ON || now < this.fpStopUntil) return;
    // Skip a trailing partial word ("up" of "upset"); a 120 ms quiet-gap timer re-parses the full text.
    if (this.fpTimer) clearTimeout(this.fpTimer);
    const cut = this.fpText.search(/[\s.,!?;:]\S*$/);
    this.fpScan(cut > 0 ? this.fpText.slice(0, cut) : '');
    this.fpTimer = setTimeout(() => this.fpScan(this.fpText), 120);
  }
  private fpScan(text: string) {
    const now = this.clock();
    if (!text || this.taskRunning || now < this.fpStopUntil) return;
    const t = text.toLowerCase();
    if (!fp.hasName(t, persona.name) && !fp.recentArm(8000)) return;
    for (const c of fp.parse(t, this.fpLastNudge)) {
      if (this.fpFired.has(c.key)) continue;
      this.fpFired.add(c.key);
      const fire = this.clock();
      logEvent('hop', { hop: 'user_word>fastpath_fire', ms: Math.round(fire - this.fpFirst), cmd: c.key });
      let p: Promise<Record<string, unknown> | { acceptedMs?: number; ok: boolean }>;
      if (c.kind === 'home') {
        fp.recordFast('go_home', '');
        p = robot.home();
      } else if (c.kind === 'gesture') {
        fp.recordFast('gesture', c.name);
        p = robot.gesture(c.name, fire);
      } else {
        const a = { dx_mm: c.dx, dy_mm: c.dy, dz_mm: c.dz, grip: c.grip };
        fp.recordFast('nudge', fp.nudgeSig(a));
        if (c.dx || c.dy || c.dz) this.fpLastNudge = { dx: c.dx, dy: c.dy, dz: c.dz };
        p = robot.nudge({ dx_mm: c.dx, dy_mm: c.dy, dz_mm: c.dz, ...(c.grip ? { grip: c.grip } : {}) });
      }
      void p.then((r) => {
        const acc =
          (r as { accepted_ms?: number; acceptedMs?: number }).accepted_ms ??
          (r as { acceptedMs?: number }).acceptedMs;
        logEvent('hop', {
          hop: 'fastpath_fire>robot_accepted',
          ms: Math.round(this.clock() - fire),
          accepted_ms: acc,
          ok: (r as { ok?: boolean }).ok,
        });
      });
      try {
        this.live?.append(
          'session.thinking.append',
          `FAST PATH already did: ${c.label}. Do not repeat it; just give a short quip.`,
        );
      } catch {
        /* session.ts owns failure handling */
      }
    }
  }
  onLiveEvent(value: Record<string, unknown>) {
    const type = value.type;
    if (type === 'session.input_transcript.delta') {
      // Late transcript deltas during/just after a reply must not re-arm the turn timer.
      if (this.lastAudioAt === undefined || this.clock() - this.lastAudioAt > 3000)
        this.lastUserSpeech = this.clock();
      this.lastUserTextAt = this.clock();
      if (typeof value.delta === 'string') this.fastPath(value.delta);
    } else if (type === 'session.output_audio.delta') {
      if (this.lastUserSpeech !== undefined) {
        const gap = this.clock() - this.lastUserSpeech;
        this.lastUserSpeech = undefined;
        if (gap < 15000) {
          this.latency('turn_gap', gap);
          logEvent('turn_gap', { ms: Math.round(gap) });
        }
      }
      this.lastAudioAt = this.clock();
      this.fpText = '';
    }
    if (type === 'session.output_audio.delta') {
      if (this.audioSince !== undefined) {
        this.latency(`live_audio_${tuning.nudgePath}`, this.clock() - this.audioSince);
        this.audioSince = undefined;
      }
      return;
    }
    if (type === 'session.output_transcript.delta') {
      if (this.speechSince !== undefined) {
        this.latency(`live_text_${tuning.nudgePath}`, this.clock() - this.speechSince);
        this.speechSince = undefined;
      }
      return;
    }
    if (type === 'session.instructions.appended' || type === 'session.thinking.appended') {
      const id = typeof value.client_event_id === 'string' ? value.client_event_id : '';
      const pending = this.pendingAcks.get(id);
      if (pending) {
        this.pendingAcks.delete(id);
        this.latency(pending.hop, this.clock() - pending.t0);
      }
    }
  }
}
// ~500 token limit per append; 1500 chars is a safe bound.
const clip = (s: string) => (s.length > 1500 ? s.slice(0, 1500) : s);

export const director = new Director();

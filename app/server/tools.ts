// HELP-mode function tools (contract section 6). Executed only on the trusted sideband path
// (session.ts). Medication/allergen items go through Mabel's DéjàUndo auditor first and fail closed.
import { signDesk } from './controllerAuth.ts';
import http from 'node:http';
import type { FunctionTool } from 'openai/resources/responses/responses';
import { director } from './director.ts';
import * as robot from './robotClient.ts';
import * as fp from './fastpath.ts';
import { logEvent } from './sessionLog.ts';

const MABEL = new URL(process.env.MABEL_URL || 'http://127.0.0.1:8080');
const rehearsal = MABEL.origin === 'http://127.0.0.1:8081';
const TASK_WAIT_MS = Number(process.env.BUDDY_TASK_WAIT_MS) || 300; // longer tasks finish in the background
let currentTask = '';
const WAIT =
  'Already doing it; tell the user one short line and wait. Do not call robot_task again until told it finished.';
const epoch = () => performance.timeOrigin + performance.now();

const GESTURE_NAMES = [
  'wave',
  'nod_yes',
  'shake_no',
  'point_at_user',
  'celebrate',
  'look_around',
  'sigh_droop',
  'menacing_lean',
  'idle_breathe',
];

export const toolDefinitions: FunctionTool[] = [
  {
    type: 'function',
    name: 'gesture',
    strict: true,
    description:
      'INSTANT expressive arm motion (~0.1 s to start). Use this for any simple body-language request: wave, nod, shake head, point at the user, celebrate, look around, sigh, lean in. ' +
      'Prefer this over robot_task whenever no object needs to be moved.',
    parameters: {
      type: 'object',
      properties: { name: { type: 'string', enum: GESTURE_NAMES } },
      required: ['name'],
      additionalProperties: false,
    },
  },
  {
    type: 'function',
    name: 'robot_task',
    strict: true,
    description:
      'SLOW (20-40 s, the arm plans with its camera). Only for moving or handing over an object on the desk, e.g. pass the water bottle or hand over a medication prop. ' +
      'Hand-offs go to a fixed spot on the table, never to the face. Medication/allergen props are safety-checked first; ' +
      'if the result has ok:false, tell the user the reason (or roast_line) and do not retry.',
    parameters: {
      type: 'object',
      properties: {
        instruction: {
          type: 'string',
          description:
            'Short imperative instruction for the arm, e.g. "Pick up the water bottle and place it at the handoff spot."',
        },
        item: {
          type: ['string', 'null'],
          description:
            'Object involved. Use MED_A, MED_B or ALLERGY_X for medication or allergen props; otherwise a short name or null.',
        },
      },
      required: ['instruction', 'item'],
      additionalProperties: false,
    },
  },
  {
    type: 'function',
    name: 'nudge',
    strict: true,
    description:
      "LIVE DRIVE (~0.1 s to start, ~1 s per step). For quick 'move a bit left / up / closer / grab it / let go' commands, " +
      "call nudge repeatedly in small steps while watching CLAMP'S EYE (a handheld desk camera that may shake; it is NOT your arm pose, so ground claims about where the arm is on these tool results), correcting after each step. " +
      "Max 50 mm per axis per call. Directions are from the user's point of view: dx_mm + = toward the user, " +
      "dy_mm + = the user's left, dz_mm + = up. grip: open or close the gripper (none = leave it). " +
      'Use robot_task only for full multi-step jobs (fetch or move an object end to end).',
    parameters: {
      type: 'object',
      properties: {
        dx_mm: { type: 'number', description: 'Toward (+) or away from (-) the user, -50..50.' },
        dy_mm: { type: 'number', description: "To the user's left (+) or right (-), -50..50." },
        dz_mm: { type: 'number', description: 'Up (+) or down (-), -50..50.' },
        yaw_deg: { type: 'number', description: 'Twist the gripper, -45..45; 0 for none.' },
        grip: { type: 'string', enum: ['open', 'close', 'none'] },
      },
      required: ['dx_mm', 'dy_mm', 'dz_mm', 'yaw_deg', 'grip'],
      additionalProperties: false,
    },
  },
  {
    type: 'function',
    name: 'teach_spot',
    strict: true,
    description:
      "Remember where the gripper is right now as a named table spot, when the user says e.g. 'teach PICK', 'this is the pick spot' or 'remember this as HANDOFF'. " +
      'PICK = where the prop sits; HANDOFF = where to hand things to the user. Drive the gripper there with nudge first.',
    parameters: {
      type: 'object',
      properties: { name: { type: 'string', description: 'Spot name in capitals, e.g. PICK or HANDOFF.' } },
      required: ['name'],
      additionalProperties: false,
    },
  },
  {
    type: 'function',
    name: 'go_home',
    strict: true,
    description:
      'Return the arm to its resting pose (looking at the desk). Use after live driving or when asked to go back.',
    parameters: { type: 'object', properties: {}, required: [], additionalProperties: false },
  },
  {
    type: 'function',
    name: 'stop_robot',
    strict: true,
    description:
      'Immediately stop all arm motion, including a running task. Call this only when the user clearly says stop, cancel, enough or berhenti (not for wait/okay). Always allowed.',
    parameters: { type: 'object', properties: {}, required: [], additionalProperties: false },
  },
  {
    type: 'function',
    name: 'log_taken',
    strict: true,
    description: 'Record that the user says they took a medication prop (MED_A, MED_B or ALLERGY_X).',
    parameters: {
      type: 'object',
      properties: { item: { type: 'string', description: 'MED_A, MED_B or ALLERGY_X.' } },
      required: ['item'],
      additionalProperties: false,
    },
  },
  {
    type: 'function',
    name: 'set_reminder',
    strict: true,
    description: 'Set a reminder. When it fires the robot points at the user and says it out loud.',
    parameters: {
      type: 'object',
      properties: {
        kind: { type: 'string', enum: ['water', 'medication', 'stretch'] },
        minutes: { type: 'number', description: 'Minutes from now, 0.25 to 720. Fractions allowed.' },
      },
      required: ['kind', 'minutes'],
      additionalProperties: false,
    },
  },
];

const MED_CODE = /^(MED_[A-Z0-9_]+|ALLERGY_X)$/;
const MED_WORDS =
  /\b(meds?|medicines?|medications?|pills?|tablets?|capsules?|drugs?|allerg\w*|panadol|paracetamol|ibuprofen|vitamins?|supplements?|strips?|sleeping|dose|box)\b/i;

function mabel(item: string, action: 'deliver_item' | 'taken'): Promise<Record<string, unknown>> {
  return new Promise((resolve, reject) => {
    const payload = JSON.stringify({
      item,
      action,
      ...(rehearsal ? { request: crypto.randomUUID(), timestamp: Date.now() } : {}),
    });
    const req = http.request(
      {
        protocol: MABEL.protocol,
        hostname: MABEL.hostname,
        port: MABEL.port,
        path: '/api/simulate',
        method: 'POST',
        headers: {
          ...(rehearsal ? { 'X-Desk-Console': signDesk(payload) } : {}),
          'Content-Type': 'application/json',
          'Content-Length': Buffer.byteLength(payload),
        },
        timeout: 2500,
      },
      (res) => {
        const chunks: Buffer[] = [];
        res.on('data', (c: Buffer) => chunks.push(c));
        res.on('end', () => {
          try {
            if ((res.statusCode || 500) >= 400) throw new Error(`HTTP ${res.statusCode}`);
            const v: unknown = JSON.parse(Buffer.concat(chunks).toString());
            if (!v || typeof v !== 'object' || Array.isArray(v)) throw new Error('bad body');
            resolve(v as Record<string, unknown>);
          } catch (e) {
            reject(e instanceof Error ? e : new Error('bad response'));
          }
        });
      },
    );
    req.on('timeout', () => req.destroy(new Error('timeout')));
    req.on('error', reject);
    req.end(payload);
  });
}
const str = (v: unknown, max = 300) => (typeof v === 'string' ? v.slice(0, max) : '');

async function robotTask(args: Record<string, unknown>) {
  const instruction = str(args.instruction, 400).trim();
  if (!instruction) return { ok: false, reason: 'Empty instruction.' };
  const item = fp.medItem(args.item, instruction);
  const isMed = MED_CODE.test(item);
  if (director.taskRunning)
    return { ok: true, status: 'already_running', instruction: currentTask, note: WAIT };
  if (!isMed && MED_WORDS.test(`${instruction} ${item}`))
    // Fail closed: medication talk without a known prop code never reaches the arm.
    return {
      ok: false,
      verdict: 'NEEDS_ITEM',
      reason: 'Medication requests must name the prop: MED_A, MED_B or ALLERGY_X.',
      roast_line: 'Which one ah? Say MED A or MED B, I am not guessing with medicine.',
    };
  if (isMed) {
    let verdict: Record<string, unknown>;
    try {
      verdict = await mabel(item, 'deliver_item');
    } catch {
      return {
        ok: false,
        verdict: 'AUDITOR_OFFLINE',
        reason: 'The medication safety auditor is offline, so medication tasks are refused.',
        roast_line: 'Safety checker is down, so no medicine from me. Not risking it.',
      };
    }
    if (rehearsal || str(verdict.verdict) !== 'ALLOW')
      return {
        ok: false,
        verdict: str(verdict.verdict) || 'UNKNOWN',
        reason: str(verdict.reason),
        roast_line: str(verdict.roast_line),
      };
  }
  const t0 = epoch();
  currentTask = instruction;
  const gen = director.helpBegin(instruction);
  const run = robot.task(instruction, t0, undefined, item || undefined).then(
    (r) => {
      director.helpEnd(gen);
      logEvent('tool', { name: 'robot_task', phase: 'finished', instruction, ...r });
      return r;
    },
    (e: unknown) => {
      director.helpEnd(gen);
      const r = { ok: false, summary: `Robot task failed: ${e instanceof Error ? e.message : 'error'}` };
      logEvent('tool', { name: 'robot_task', phase: 'finished', instruction, ...r });
      return r as Awaited<ReturnType<typeof robot.task>>;
    },
  );
  const first = await Promise.race([
    run,
    new Promise<undefined>((r) => setTimeout(() => r(undefined), TASK_WAIT_MS).unref()),
  ]);
  if (first) return { ...first, ...(isMed ? { verdict: 'ALLOW' } : {}) };
  // Still running: tell Live when it ends instead of holding the delegation open.
  void run.then(
    (r) =>
      // Skip the announcement if the task was stopped (stop_robot already explained it).
      director.isCurrentTask(gen) &&
      director.announce(
        `Speak now: the arm task "${instruction.slice(0, 120)}" ${r.ok ? 'finished' : 'failed'}${r.summary ? `: ${String(r.summary).slice(0, 200)}` : ''}. Tell the user in one short line, in character.`,
      ),
  );
  return {
    ok: true,
    status: 'running',
    ...(isMed ? { verdict: 'ALLOW' } : {}),
    note: 'The arm is doing it now. You will be told when it finishes; say one quip meanwhile.',
  };
}

async function logTaken(args: Record<string, unknown>) {
  const item = fp.medItem(args.item);
  if (!MED_CODE.test(item)) return { ok: false, reason: 'Use MED_A, MED_B or ALLERGY_X.' };
  try {
    const r = await mabel(item, 'taken');
    return { ok: r.logged === true, item, logged: r.logged === true };
  } catch {
    return { ok: false, item, reason: 'The medication log is offline; nothing was recorded.' };
  }
}

function setReminder(args: Record<string, unknown>) {
  const kind = args.kind;
  const minutes = typeof args.minutes === 'number' ? args.minutes : NaN;
  if (kind !== 'water' && kind !== 'medication' && kind !== 'stretch')
    return { ok: false, reason: 'kind must be water, medication or stretch.' };
  if (!Number.isFinite(minutes) || minutes < 0.25 || minutes > 720)
    return { ok: false, reason: 'minutes must be from 0.25 to 720.' };
  return director.scheduleReminder(kind, minutes);
}

// Never throws: every failure becomes a tool result Live can talk about.
export async function executeTool(
  name: string,
  rawArgs: string,
): Promise<{ arguments: unknown; result: unknown }> {
  const t0 = epoch();
  let args: Record<string, unknown> = {};
  let result: Record<string, unknown>;
  try {
    const parsed: unknown = JSON.parse(rawArgs || '{}');
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed))
      args = parsed as Record<string, unknown>;
    if (name === 'robot_task') result = await robotTask(args);
    else if (name === 'log_taken') result = await logTaken(args);
    else if (name === 'set_reminder') result = setReminder(args);
    else if (name === 'stop_robot') result = await director.stopRobot('tool');
    else if (
      (name === 'nudge' && fp.consumeDup('nudge', fp.nudgeSig(args))) ||
      (name === 'go_home' && fp.consumeDup('go_home', '')) ||
      (name === 'gesture' && fp.consumeDup('gesture', String(args.name || '')))
    )
      result = { ok: true, already_done: true, note: 'Already moved by fast path; just say a short quip.' };
    else if (name === 'teach_spot') {
      const spot = String(args.name || '')
        .trim()
        .toUpperCase();
      const r = await robot.teach(spot);
      result =
        r.ok === false
          ? { ok: false, reason: String(r.error || 'rejected') }
          : { ok: true, spot, xyz_mm: r.xyz_mm, ...(r.warning ? { warning: r.warning } : {}) };
    } else if (name === 'nudge' || name === 'go_home') {
      fp.markArm();
      if (director.taskRunning)
        result = {
          ok: false,
          reason: 'The arm is busy with a task; say stop first.',
          note: WAIT.replace('robot_task', 'nudge or gesture'),
        };
      else if (name === 'go_home') result = await robot.home();
      else {
        const n = (k: string) => {
          const v = Number(args[k]);
          return Number.isFinite(v) ? Math.max(-50, Math.min(50, v)) : 0;
        };
        const grip = args.grip === 'open' || args.grip === 'close' ? args.grip : undefined;
        const r = await robot.nudge({
          dx_mm: n('dx_mm'),
          dy_mm: n('dy_mm'),
          dz_mm: n('dz_mm'),
          yaw_deg: Math.max(-45, Math.min(45, Number(args.yaw_deg) || 0)),
          ...(grip ? { grip } : {}),
        });
        result =
          r.ok === false
            ? { ok: false, reason: String(r.error || 'rejected') }
            : {
                ok: true,
                target_mm: r.target_mm,
                clamped: r.clamped,
                ...(r.previous_nudge ? { previous_nudge: r.previous_nudge } : {}),
              };
      }
    } else if (name === 'gesture') {
      fp.markArm();
      const g = String(args.name || '');
      if (!GESTURE_NAMES.includes(g)) result = { ok: false, reason: `Unknown gesture ${g.slice(0, 30)}.` };
      else if (director.taskRunning)
        result = {
          ok: false,
          reason: 'The arm is busy with a task; say stop first.',
          note: WAIT.replace('robot_task', 'nudge or gesture'),
        };
      else {
        const r = await robot.gesture(g);
        result = {
          ok: r.ok,
          gesture: g,
          accepted_ms: r.acceptedMs,
          ...(r.ok ? {} : { reason: r.error || 'rejected' }),
        };
      }
    } else result = { ok: false, reason: `Unknown tool ${name.slice(0, 40)}.` };
  } catch (e) {
    result = { ok: false, reason: e instanceof Error ? e.message.slice(0, 200) : 'Tool failed.' };
  }
  const ms = Math.round(epoch() - t0);
  director.latency(`tool_${name.slice(0, 20)}`, ms);
  logEvent('tool', { name, args, result, ms });
  return { arguments: args, result };
}

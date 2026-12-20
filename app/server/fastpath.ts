// Voice fast path: keyword matcher on the rolling user transcript. Pure (no imports) so it can be
// unit-tested with `node --experimental-strip-types scripts/fastpath-test.mjs`.
export type FastCmd =
  | { kind: 'nudge'; key: string; label: string; dx: number; dy: number; dz: number; grip?: 'open' | 'close' }
  | { kind: 'home'; key: string; label: string }
  | { kind: 'gesture'; key: string; label: string; name: string };

export const FASTPATH_ON = process.env.BUDDY_FASTPATH !== '0';
const STEP = 30;
const NAMES = ['clamp', 'buddy', 'robot', 'arm'];
const VERB =
  /\b(move|go|nudge|push|shift|slide|lean|bring|come|reach|raise|lift|lower|turn|tilt|bit|little|more)\b/;
const AMOUNT = /\b(a bit|a little|abit|little bit|slightly|more|again)\b/;
const BIG = /\b(a lot|far|all the way)\b/;
const FILLER =
  /\b(please|pls|lah|leh|lor|can|could|you|just|now|the|to|a|bit|little|clamp|buddy|robot|arm|hey|ok|okay)\b/g;
// phrases that look like commands but are not
const NEG =
  /\b(what'?s up|wassup|what up|all right|alright|right now|right away|that'?s right|you'?re right|right\?|(i|we|he|she|they|i'?ve|had|just|already) left|pick me up|pick (him|her) up|later|back to (work|bed|sleep|school)|going home|go(ing)? to (work|bed)|(stop|don'?t|do not|not|never)\b(\s+\w+){0,2}\s+(left|right|up|down|forward|back|away|closer))\b/;
// Medication talk must never move the arm via the fast path (local copy of tools.ts MED_WORDS).
export const MED_WORDS =
  /\b(meds?|medicines?|medications?|pills?|tablets?|capsules?|drugs?|allerg\w*|panadol|paracetamol|ibuprofen|vitamins?|supplements?|strips?|sleeping|dose|box)\b/i;
export const STOP_RE = /\b(stop|berhenti|freeze|cancel|enough|halt|tahan|jangan|too far)\b/i;
// "box A/B/X" -> MED_A / MED_B / ALLERGY_X; also recovers the code from the instruction text.
export function medItem(item: unknown, instruction = ''): string {
  const norm = (v: string) => {
    const x = v
      .trim()
      .toUpperCase()
      .replace(/[\s-]+/g, '_')
      .slice(0, 40);
    const m = /^(?:BOX|MED)_?([ABX])$/.exec(x);
    return m ? (m[1] === 'X' ? 'ALLERGY_X' : `MED_${m[1]}`) : x;
  };
  const n = typeof item === 'string' ? norm(item) : '';
  if (/^(MED_[A-Z0-9_]+|ALLERGY_X)$/.test(n)) return n;
  const m = /\bbox\s+([abx])\b/i.exec(instruction);
  return m ? norm(`box ${m[1]}`) : n;
}

export function hasName(t: string, extra?: string) {
  const names = extra ? [...NAMES, extra.toLowerCase()] : NAMES;
  return names.some((n) => n && new RegExp(`\\b${n.replace(/[^a-z0-9]/g, '')}\\b`).test(t));
}

export function parse(raw: string, last?: { dx: number; dy: number; dz: number }): FastCmd[] {
  const t = raw.toLowerCase().replace(/[.,!?]/g, (c) => (c === '?' ? ' ?' : ' '));
  if (NEG.test(t) || MED_WORDS.test(t)) return [];
  const u = t.replace(/pick (it|that|this) up/g, ' pickup ');
  const out: FastCmd[] = [];
  const words = t.replace(FILLER, ' ').split(/\s+/).filter(Boolean);
  const short = words.length <= 3;
  const gated = VERB.test(t) || short;
  const amt = BIG.test(t) ? 50 : STEP;

  if (/\b(wave|wave hello|say hi)\b/.test(t))
    out.push({ kind: 'gesture', key: 'g:wave', label: 'wave', name: 'wave' });
  if (/\b(nod|say yes)\b/.test(t))
    out.push({ kind: 'gesture', key: 'g:nod_yes', label: 'nod', name: 'nod_yes' });

  const homey = /\b(go home|come home|go back|come back)\b/.test(t) && !AMOUNT.test(t);
  if (homey) out.push({ kind: 'home', key: 'home', label: 'go home' });

  if (!homey && gated) {
    const add = (key: string, label: string, dx: number, dy: number, dz: number) =>
      out.push({ kind: 'nudge', key, label: `nudge ${label} ${Math.abs(dx || dy || dz)} mm`, dx, dy, dz });
    if (/\bleft\b/.test(t)) add('n:left', 'left', 0, amt, 0);
    if (/\bright\b/.test(t)) add('n:right', 'right', 0, -amt, 0);
    if (/\b(up|higher|raise|lift)\b/.test(u)) add('n:up', 'up', 0, 0, amt);
    if (/\b(down|lower)\b/.test(u)) add('n:down', 'down', 0, 0, -amt);
    if (/\b(forward|forwards|closer|towards? me|toward me)\b/.test(t)) add('n:fwd', 'toward user', amt, 0, 0);
    if (/\b(back|backward|backwards|away|further)\b/.test(t)) add('n:away', 'away', -amt, 0, 0);
    // bare "more" / "again": repeat last direction
    if (!out.some((c) => c.kind === 'nudge') && /\b(more|again)\b/.test(t) && last)
      add('n:repeat', 'repeat', last.dx, last.dy, last.dz);
  }
  const grab = /\b(grab|grip|pinch|close (it|that|claw|gripper|hand|grip)|pick (it|that|this) up)\b/.test(t);
  const rel = /\b(let go|release|open (it|claw|gripper|hand|grip|up)|drop (it|that|this))\b/.test(t);
  if (grab)
    out.push({ kind: 'nudge', key: 'grip:close', label: 'grip close', dx: 0, dy: 0, dz: 0, grip: 'close' });
  else if (rel)
    out.push({ kind: 'nudge', key: 'grip:open', label: 'grip open', dx: 0, dy: 0, dz: 0, grip: 'open' });
  return out;
}

// ---- fast-path action ledger, shared with tools.ts for de-dupe
interface Rec {
  kind: string;
  sig: string;
  t: number;
  used: boolean;
}
let rec: Rec | undefined;
let lastArmAt = 0;
const sgn = (n: number) => (n > 0 ? 1 : n < 0 ? -1 : 0);
export const nudgeSig = (a: { dx_mm?: unknown; dy_mm?: unknown; dz_mm?: unknown; grip?: unknown }) =>
  `${sgn(Number(a.dx_mm) || 0)},${sgn(Number(a.dy_mm) || 0)},${sgn(Number(a.dz_mm) || 0)},${a.grip || ''}`;
export function recordFast(kind: string, sig: string) {
  rec = { kind, sig, t: Date.now(), used: false };
  lastArmAt = Date.now();
}
export function markArm() {
  lastArmAt = Date.now();
}
export const recentArm = (ms = 30000) => Date.now() - lastArmAt < ms;
// True (once) if an equivalent fast-path action ran within 4 s.
export function consumeDup(kind: string, sig: string): boolean {
  if (rec && !rec.used && rec.kind === kind && rec.sig === sig && Date.now() - rec.t < 4000) {
    rec.used = true;
    return true;
  }
  return false;
}

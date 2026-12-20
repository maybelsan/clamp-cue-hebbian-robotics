// Clamp's episodic memory in the team's Supabase project (Mabel's `episodic_memory` table,
// schema: item_name, action, location_note, summary, created_at). Plain PostgREST over fetch,
// no SDK. Disabled unless SUPABASE_URL + SUPABASE_KEY are set (same names as deja_undo).
// Never on the reaction path: writes are fire-and-forget; counts are cached and refreshed async.

const URL_ = process.env.SUPABASE_URL?.replace(/\/$/, '');
const KEY = process.env.SUPABASE_KEY;
export const memoryEnabled =
  process.env.GATEKEEP_DESK !== '1' && Boolean(URL_ && KEY && !URL_.includes('your-project'));
const TAG = '[Clamp]';

const ITEM: Record<string, string> = {
  phone: 'PHONE',
  distracted_app: 'SCREEN',
  away: 'DESK',
  sleepy: 'USER',
  back_to_work: 'USER',
  working: 'USER',
};

const todayCounts = new Map<string, number>(); // action -> count since SGT midnight (Clamp rows)
let countsDay = '';

function headers(extra: Record<string, string> = {}): Record<string, string> {
  return { apikey: KEY!, Authorization: `Bearer ${KEY}`, 'Content-Type': 'application/json', ...extra };
}

/** Midnight Asia/Singapore (UTC+8, no DST) as an ISO string. */
function sgtMidnightIso(now = Date.now()): string {
  const sgt = new Date(now + 8 * 3600_000);
  sgt.setUTCHours(0, 0, 0, 0);
  return new Date(sgt.getTime() - 8 * 3600_000).toISOString();
}

function resetIfNewDay() {
  const day = sgtMidnightIso();
  if (day !== countsDay) {
    countsDay = day;
    todayCounts.clear();
  }
}

/** Times this action happened today (cached; includes the in-flight write). */
export function countToday(action: string): number {
  resetIfNewDay();
  return todayCounts.get(action) || 0;
}

/** Fire-and-forget insert; bumps the local count immediately. */
export function remember(action: string, detail: string, said?: string): void {
  resetIfNewDay();
  todayCounts.set(action, (todayCounts.get(action) || 0) + 1);
  if (!memoryEnabled) return;
  const summary = `${TAG} ${action}: ${detail}${said ? ` | said: "${said}"` : ''}`.slice(0, 500);
  void fetch(`${URL_}/rest/v1/episodic_memory`, {
    method: 'POST',
    headers: headers({ Prefer: 'return=minimal' }),
    body: JSON.stringify({ item_name: ITEM[action] || 'USER', action, location_note: 'ACTIVE', summary }),
    signal: AbortSignal.timeout(5000),
  })
    .then((r) => {
      if (!r.ok) console.warn(`[memory] insert ${r.status}`);
    })
    .catch((e) => console.warn(`[memory] insert failed: ${e instanceof Error ? e.message : e}`));
}

/** Load today's Clamp counts per action from Supabase (call at boot; safe to repeat). */
export async function loadToday(): Promise<void> {
  resetIfNewDay();
  if (!memoryEnabled) return;
  const since = encodeURIComponent(countsDay);
  const tag = encodeURIComponent(`${TAG}*`);
  try {
    const r = await fetch(
      `${URL_}/rest/v1/episodic_memory?select=action&created_at=gte.${since}&summary=like.${tag}`,
      { headers: headers(), signal: AbortSignal.timeout(8000) },
    );
    if (!r.ok) {
      console.warn(`[memory] load ${r.status}`);
      return;
    }
    const rows = (await r.json()) as { action: string }[];
    todayCounts.clear();
    for (const { action } of rows) todayCounts.set(action, (todayCounts.get(action) || 0) + 1);
    console.log(`[memory] Supabase on: ${rows.length} Clamp events today`);
  } catch (e) {
    console.warn(`[memory] load failed: ${e instanceof Error ? e.message : e}`);
  }
}

/** One line of quiet context for gpt-live: today's history, for callbacks. */
export function memoryNote(state: string): string {
  const n = countToday(state);
  const others = [...todayCounts.entries()]
    .filter(([a, c]) => a !== state && a !== 'working' && a !== 'back_to_work' && c > 0)
    .map(([a, c]) => `${a} x${c}`)
    .join(', ');
  return `Memory (today): this is ${state} number ${n}${others ? `; also ${others}` : ''}. Use it for a callback if funny.`;
}

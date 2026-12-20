// Local-only session log for analysing human <-> Clamp loops.
// One JSON line per event in app/.cache/sessions/YYYY-MM-DD.jsonl (gitignored, owner-only).
// Contains transcripts and window titles: never commit or upload it.
import { appendFile, mkdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const dir = join(dirname(fileURLToPath(import.meta.url)), '..', '.cache', 'sessions');
let ready: Promise<unknown> | undefined;
let chain: Promise<unknown> = Promise.resolve();

export function logEvent(kind: string, fields: Record<string, unknown> = {}): void {
  if (process.env.BUDDY_SESSION_LOG === '0') return;
  const now = new Date();
  const file = join(dir, `${now.toISOString().slice(0, 10)}.jsonl`);
  const line = JSON.stringify({ t: now.getTime(), iso: now.toISOString(), kind, ...fields }) + '\n';
  ready ??= mkdir(dir, { recursive: true, mode: 0o700 });
  // Serialised, fire-and-forget: never blocks the reaction path.
  chain = chain
    .then(() => ready)
    .then(() => appendFile(file, line, { mode: 0o600 }))
    .catch(() => undefined);
}

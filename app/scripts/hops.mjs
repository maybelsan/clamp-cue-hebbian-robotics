// p50/p90 per hop (+ per tool) from today's session log. Usage: node scripts/hops.mjs [YYYY-MM-DD]
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
const day = process.argv[2] || new Date().toISOString().slice(0, 10);
const f = join(dirname(fileURLToPath(import.meta.url)), '..', '.cache', 'sessions', `${day}.jsonl`);
const g = new Map();
for (const l of readFileSync(f, 'utf8').split('\n')) {
  if (!l) continue;
  let r;
  try {
    r = JSON.parse(l);
  } catch {
    continue;
  }
  if (r.kind !== 'hop') continue;
  for (const k of r.tool ? [r.hop, `${r.hop} [${r.tool}]`] : [r.hop])
    (g.get(k) ?? g.set(k, []).get(k)).push(r.ms);
}
const q = (a, p) => a[Math.min(a.length - 1, Math.floor(p * a.length))];
for (const [k, v] of [...g].sort()) {
  v.sort((a, b) => a - b);
  console.log(`${k.padEnd(44)} n=${String(v.length).padStart(3)} p50=${q(v, 0.5)}ms p90=${q(v, 0.9)}ms`);
}
if (!g.size) console.log('no hop rows yet in', f);

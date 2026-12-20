#!/usr/bin/env node
// End-to-end trace waterfall. Read-only: session JSONL + robot service log + GET endpoints.
// usage: node app/scripts/trace.mjs [--since 30m] [--json] [--robot-log FILE] [--no-live]
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const argv = process.argv.slice(2);
const opt = (n, d) => {
  const i = argv.indexOf('--' + n);
  return i < 0 ? d : (argv[i + 1] ?? true);
};
const flag = (n) => argv.includes('--' + n);
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const sinceStr = String(opt('since', '30m'));
const m = sinceStr.match(/^(\d+(?:\.\d+)?)([smhd])$/);
if (!m) {
  console.error('bad --since (e.g. 30m, 2h)');
  process.exit(2);
}
const winMs = +m[1] * { s: 1e3, m: 6e4, h: 36e5, d: 864e5 }[m[2]];
const now = Date.now(),
  t0 = now - winMs;

// ---- session rows (local-date files covering the window; filenames use UTC date as logged)
const dir = path.join(root, '.cache/sessions');
const days = new Set([new Date(t0).toISOString().slice(0, 10), new Date(now).toISOString().slice(0, 10)]);
const rows = [];
for (const d of days) {
  const f = path.join(dir, d + '.jsonl');
  if (!fs.existsSync(f)) continue;
  for (const l of fs.readFileSync(f, 'utf8').split('\n')) {
    if (!l) continue;
    try {
      const r = JSON.parse(l);
      if (r.t >= t0 - 15000 && r.t <= now) rows.push(r);
    } catch {}
  }
}
rows.sort((a, b) => a.t - b.t);

// ---- robot log lines
const re = /^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),(\d{3}) (.*)$/;
const rlogs = [];
if (opt('robot-log')) rlogs.push(opt('robot-log'));
else {
  const base = '/private/tmp/claude-501/-Users-felix-Projects';
  try {
    for (const s of fs.readdirSync(base)) {
      const td = path.join(base, s, 'tasks');
      if (!fs.existsSync(td)) continue;
      for (const f of fs.readdirSync(td))
        if (f.endsWith('.output')) {
          const p = path.join(td, f),
            st = fs.statSync(p);
          if (st.mtimeMs >= t0 - 36e5 && st.size < 5e7) rlogs.push(p);
        }
    }
  } catch {}
}
const acc = [],
  mot = [];
for (const p of rlogs) {
  let txt;
  try {
    txt = fs.readFileSync(p, 'utf8');
  } catch {
    continue;
  }
  for (const l of txt.split('\n')) {
    const mm = l.match(re);
    if (!mm) continue;
    const ts = new Date(mm[1].replace(' ', 'T') + '.' + mm[2]).getTime(); // local tz
    let x;
    if ((x = mm[3].match(/gesture (\S+) accepted ([\d.]+) ms(?: run=(\S+))?/)))
      acc.push({ ts, g: x[1], ms: +x[2], run: x[3] });
    else if ((x = mm[3].match(/gesture (\S+) first motion ([\d.]+) ms after recv(?: run=(\S+))?/)))
      mot.push({ ts, g: x[1], ms: +x[2], run: x[3] });
  }
}
function robotFor(g, around, before = 800, after = 4000) {
  const a = acc
    .filter((x) => x.g === g && x.ts >= around - before && x.ts <= around + after)
    .sort((p, q) => Math.abs(p.ts - around) - Math.abs(q.ts - around))[0];
  if (!a) return null;
  const recv = a.ts - a.ms;
  const mo = mot.find(
    (x) => x.g === g && (a.run && x.run ? x.run === a.run : x.ts >= a.ts - 50 && x.ts <= a.ts + 5000),
  );
  return { recv, accepted: a.ts, firstMotion: mo ? recv + mo.ms : null, run: a.run };
}

// ---- build traces
const traces = [];
const hopRows = rows.filter((r) => r.kind === 'hop');
const says = rows.filter((r) => r.kind === 'say');
const toolRows = rows.filter((r) => r.kind === 'tool');

for (const h of hopRows.filter((r) => r.hop === 'user_end>delegation' && r.t >= t0)) {
  const userEnd = h.t - h.ms,
    deleg = h.t;
  const tr = { type: 'voice', t: userEnd, ev: [], hops: {} };
  const us = says.filter((s) => s.role === 'user' && s.t <= userEnd + 300 && s.t >= userEnd - 15000);
  let start = null;
  for (let i = us.length - 1; i >= 0; i--) {
    if (start !== null && start - us[i].t > 2500) break;
    start = us[i].t;
  }
  if (start !== null) {
    tr.ev.push(['speech start', start]);
    tr.hops.speech = userEnd - start;
  }
  tr.ev.push(['speech end', userEnd], ['delegation', deleg]);
  tr.hops['user_end>delegation'] = h.ms;
  const dt = hopRows.find(
    (r) =>
      r.hop === 'delegation>tool' && r.t >= deleg && r.t - deleg < 8000 && Math.abs(r.t - r.ms - deleg) < 400,
  );
  let toolEndT = null,
    tname = null;
  if (dt) {
    tname = dt.tool;
    tr.tool = tname;
    tr.hops['delegation>tool'] = dt.ms;
    tr.ev.push(['tool call', dt.t]);
    const te = hopRows.find((r) => r.hop === 'tool_exec' && r.tool === tname && r.t >= dt.t);
    const tl = toolRows.find((r) => r.name === tname && r.t >= dt.t && !r.phase);
    if (te) {
      tr.hops.tool_exec = te.ms;
      toolEndT = te.t;
      tr.ev.push(['tool done', te.t]);
    }
    if (tname === 'gesture' && tl?.args?.name) {
      const rb = robotFor(tl.args.name, tl.t - tl.ms + (tl.result?.accepted_ms ?? 0));
      const accT =
        tl.result?.accepted_ms != null ? tl.t - tl.ms + tl.result.accepted_ms : (rb?.accepted ?? null);
      if (accT) {
        tr.ev.push(['robot accepted', accT]);
        tr.hops['tool>robot_accept'] = tl.result.accepted_ms ?? null;
      }
      if (rb?.firstMotion) {
        tr.ev.push(['first motion', rb.firstMotion]);
        tr.hops['accept>first_motion'] = rb.firstMotion - (accT ?? rb.accepted);
        tr.hops.total_to_motion = rb.firstMotion - userEnd;
      }
    }
    if (tname === 'robot_task') {
      const fin = toolRows.find((r) => r.name === 'robot_task' && r.phase === 'finished' && r.t >= dt.t);
      if (fin) {
        tr.ev.push(['task done' + (fin.ok ? '' : ' (FAILED)'), fin.t]);
        tr.hops.task_run = fin.run_ms;
        tr.outcome = fin.ok ? 'ok' : 'failed: ' + (fin.summary ?? '');
      }
    }
  }
  const aud = says.find((s) => s.role === 'assistant' && s.t > userEnd);
  if (aud) {
    tr.ev.push(['assistant 1st audio', aud.t]);
    tr.hops.assistant_first_audio = aud.t - userEnd;
  }
  tr.ev.sort((a, b) => a[1] - b[1]);
  traces.push(tr);
}
// fast-path
for (const f of hopRows.filter((r) => r.hop === 'user_word>fastpath_fire' && r.t >= t0)) {
  const tr = {
    type: 'fastpath',
    t: f.t - f.ms,
    ev: [
      ['user word', f.t - f.ms],
      ['fastpath fire', f.t],
    ],
    hops: { 'user_word>fastpath_fire': f.ms },
  };
  const a = hopRows.find((r) => r.hop === 'fastpath_fire>robot_accepted' && r.t >= f.t && r.t - f.t < 5000);
  if (a) {
    tr.hops['fastpath_fire>robot_accepted'] = a.ms;
    tr.ev.push(['robot accepted', a.t]);
    tr.tool = a.tool;
  }
  traces.push(tr);
}
// watch-mode reactions
for (const r of rows.filter((r) => r.kind === 'react' && r.t >= t0)) {
  const st = [...rows].reverse().find((s) => s.kind === 'state' && s.t <= r.t && r.t - s.t < 6000);
  const tr = { type: 'watch', t: st ? st.t : r.t, tool: r.gesture, state: r.state, ev: [], hops: {} };
  if (st) tr.ev.push(['trigger ' + r.state, st.t]);
  tr.ev.push(['bark+gesture ' + r.gesture, r.t]);
  if (st) tr.hops['trigger>react'] = r.t - st.t;
  const rb = r.gesture ? robotFor(r.gesture, r.t, 500, 3000) : null;
  if (rb) {
    tr.ev.push(['robot accepted', rb.accepted]);
    tr.hops['react>robot_accept'] = rb.accepted - r.t;
    if (rb.firstMotion) {
      tr.ev.push(['first motion', rb.firstMotion]);
      tr.hops['accept>first_motion'] = rb.firstMotion - rb.accepted;
      tr.hops.total_to_motion = rb.firstMotion - tr.t;
    }
  }
  tr.ev.sort((a, b) => a[1] - b[1]);
  traces.push(tr);
}
traces.sort((a, b) => a.t - b.t);

// ---- stats
const pct = (a, p) => {
  if (!a.length) return null;
  const s = [...a].sort((x, y) => x - y);
  return s[Math.min(s.length - 1, Math.floor(p * s.length))];
};
const CHAIN = [
  'user_end>delegation',
  'delegation>tool',
  'tool_exec',
  'accept>first_motion',
  'user_word>fastpath_fire',
  'fastpath_fire>robot_accepted',
  'trigger>react',
  'react>robot_accept',
];
const keys = new Set();
traces.forEach((t) => Object.keys(t.hops).forEach((k) => keys.add(k)));
const stats = [...keys].map((k) => {
  const v = traces.map((t) => t.hops[k]).filter((x) => typeof x === 'number');
  return {
    hop: k,
    n: v.length,
    p50: pct(v, 0.5),
    p90: pct(v, 0.9),
    max: Math.max(...v),
    chain: CHAIN.includes(k),
  };
});
const chainSum = stats.filter((s) => s.chain).reduce((a, s) => a + s.p50, 0) || 1;
stats.forEach((s) => (s.pctTotal = s.chain ? +((100 * s.p50) / chainSum).toFixed(1) : null));
stats.sort((a, b) => b.p50 - a.p50);

let live = {};
if (!flag('no-live')) {
  for (const [k, u] of [
    ['director', 'http://127.0.0.1:3000/api/latency'],
    ['robot', 'http://127.0.0.1:8799/health'],
  ]) {
    try {
      const auth = await import('../server/controllerAuth.ts');
      const headers = { Authorization: k === 'robot' ? auth.robotHeader() : auth.operatorHeader() };
      live[k] = await (
        await fetch(u, { headers, redirect: 'error', signal: AbortSignal.timeout(1500) })
      ).json();
    } catch {
      live[k] = null;
    }
  }
}
if (flag('json')) {
  console.log(
    JSON.stringify(
      {
        since: sinceStr,
        traces,
        stats,
        live,
        robotLogs: rlogs.length,
        robotLines: { accepted: acc.length, motion: mot.length },
      },
      null,
      1,
    ),
  );
  process.exit(0);
}

// ---- ASCII
const W = 50,
  loc = (t) => new Date(t + 8 * 36e5).toISOString().slice(11, 23);
console.log(
  `Trace waterfall: last ${sinceStr}, ${traces.length} traces (times SGT). robot log: ${acc.length} accepted / ${mot.length} first-motion lines${acc.length ? '' : ' (none in window: service restarted or log rotated, motion hops missing)'}`,
);
for (const tr of traces) {
  const t0_ = tr.ev[0][1],
    tN = tr.ev[tr.ev.length - 1][1],
    span = Math.max(1, tN - t0_);
  console.log(
    `\n[${tr.type}] ${loc(tr.t)}${tr.tool ? ' tool=' + tr.tool : ''}${tr.outcome ? ' ' + tr.outcome : ''}  span ${Math.round(span)} ms`,
  );
  let prev = t0_;
  for (const [n, t] of tr.ev) {
    const a = Math.round(((prev - t0_) / span) * W),
      b = Math.max(a + 1, Math.round(((t - t0_) / span) * W));
    console.log(
      `  ${n.padEnd(26)} ${(' '.repeat(a) + (t === t0_ ? '|' : '#'.repeat(b - a))).padEnd(W + 1)} +${String(Math.round(t - t0_)).padStart(6)} ms (${t - prev >= 0 ? '+' : ''}${Math.round(t - prev)})`,
    );
    prev = t;
  }
}
console.log('\nSummary (ms; % of total = share of summed p50 over the command chain, * = on chain)');
console.log(
  'hop'.padEnd(32) +
    'n'.padStart(4) +
    'p50'.padStart(8) +
    'p90'.padStart(8) +
    'max'.padStart(8) +
    '  % total',
);
for (const s of stats)
  console.log(
    (s.chain ? '* ' : '  ') +
      s.hop.padEnd(30) +
      String(s.n).padStart(4) +
      String(Math.round(s.p50)).padStart(8) +
      String(Math.round(s.p90)).padStart(8) +
      String(Math.round(s.max)).padStart(8) +
      '  ' +
      (s.pctTotal != null ? s.pctTotal + '%' : '-'),
  );
const top = stats.find((s) => s.chain);
if (top) console.log(`\nBiggest chain hop: ${top.hop} p50 ${Math.round(top.p50)} ms (${top.pctTotal}%)`);

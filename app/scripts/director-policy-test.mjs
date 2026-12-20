// Interruption-policy replay: node --experimental-strip-types scripts/director-policy-test.mjs
// Barks need the manifest (not loaded here), so the gesture count stands in for "bark path".
// Drives the real Director on a simulated clock; robot calls go to a dead port, session log off.
process.env.BUDDY_SESSION_LOG = '0';
process.env.ROBOT_PORT = '9';
process.env.ROBOT_URL = 'http://127.0.0.1:9';
process.env.BUDDY_GREET = '0';
process.env.BUDDY_LOOK = '0';
const { Director } = await import('../server/director.ts');

function rig() {
  const d = new Director();
  let now = 1_000_000;
  d.clock = () => now;
  const out = { barks: 0, gestures: 0, speaks: 0, notes: 0 };
  d.setBroadcast((m) => {
    if (m.type === 'bark') out.barks++;
    if (m.type === 'director' && m.gesture) out.gestures++;
  });
  d.attachLive({
    append: (type) => {
      if (type === 'session.instructions.append') out.speaks++;
      else out.notes++;
      return 'ev';
    },
  });
  out.speaks = out.notes = 0; // ignore attach context
  const frame = (v) => d.onVision({ face: true, headDown: false, ...v, t: now }, now);
  const run = (ms, v = {}, each) => {
    for (const end = now + ms; now < end; now += 100) {
      each?.(now);
      frame(v);
    }
  };
  return { d, out, run, reactions: () => out.barks + out.gestures + out.speaks };
}
let fail = 0;
const check = (name, ok, info) => {
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name} ${JSON.stringify(info)}`);
  if (!ok) fail++;
};

// 1. phone <-> back flapping every 2-6 s for 7 min (today's log) -> at most 1 reaction
{
  const r = rig();
  let seed = 7;
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let i = 0; i < 70; i++) {
    r.run(2000 + rnd() * 4000, { headDown: true });
    r.run(2000 + rnd() * 4000);
  }
  check('flapping phone, 7 min', r.reactions() <= 1, r.out);
}
// 2. sustained phone 12 s then back -> exactly one bark, silent return
{
  const r = rig();
  r.run(5000);
  r.run(12000, { headDown: true });
  const atPhone = { ...r.out };
  r.run(15000);
  check('sustained phone: 1 bark', atPhone.gestures === 1 && atPhone.barks <= 1, atPhone);
  check('short return silent', r.out.gestures === 1 && r.out.speaks === atPhone.speaks, r.out);
}
// 3. user talking to Clamp while head down -> no reaction
{
  const r = rig();
  r.run(20000, { headDown: true }, (t) => {
    if (t % 3000 === 0) r.d.onLiveEvent({ type: 'session.input_transcript.delta', delta: 'so what do you ' });
  });
  check('quiet while user talks', r.reactions() === 0, r.out);
}
// 4. long distraction (3 min phone): bark once, re-nags Live-only within budget
{
  const r = rig();
  r.run(180000, { headDown: true });
  const mid = { ...r.out };
  r.run(10000);
  check('long phone: 1 bark, <=2 live re-nags', mid.gestures === 1 && mid.speaks <= 3, mid);
  check(
    'long return: <=1 extra live line, no bark',
    r.out.gestures === 1 && r.out.speaks - mid.speaks <= 1,
    r.out,
  );
}
console.log(fail ? `${fail} failed` : 'all passed');
process.exit(fail ? 1 : 0);

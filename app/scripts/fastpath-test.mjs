import { parse } from '../server/fastpath.ts';
const L = { dx: 0, dy: 30, dz: 0 };
const cases = [
  ['move left a bit', 'n:left'], ['clamp go right', 'n:right'], ['up a bit', 'n:up'], ['down lah', 'n:down'],
  ['come closer', 'n:fwd'], ['move towards me', 'n:fwd'], ['go away', 'n:away'], ['move back a bit', 'n:away'],
  ['left', 'n:left'], ['more', 'n:repeat'], ['grab it', 'grip:close'], ['let go', 'grip:open'], ['release', 'grip:open'],
  ['go home', 'home'], ['wave', 'g:wave'], ['nod', 'g:nod_yes'], ['pick that up', 'grip:close'],
  ['I left my phone', null], ["what's up", null], ['pick me up later lah', null], ['all right then', null],
  ['I think it is right now fine', null], ['we talked about the project yesterday', null],
];
let bad = 0;
for (const [txt, want] of cases) {
  const got = parse(txt, L).map((c) => c.key);
  const ok = want === null ? got.length === 0 : got.includes(want);
  if (!ok) { bad++; console.log('FAIL', JSON.stringify(txt), 'want', want, 'got', got); }
}
console.log(`${cases.length - bad}/${cases.length} pass`);
process.exit(bad ? 1 : 0);

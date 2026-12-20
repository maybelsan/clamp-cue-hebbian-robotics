import { parse, medItem, MED_WORDS, STOP_RE } from '../server/fastpath.ts';
const L = { dx: 0, dy: 30, dz: 0 };
const cases = [
  ['move left a bit', 'n:left'],
  ['clamp go right', 'n:right'],
  ['up a bit', 'n:up'],
  ['down lah', 'n:down'],
  ['come closer', 'n:fwd'],
  ['move towards me', 'n:fwd'],
  ['go away', 'n:away'],
  ['move back a bit', 'n:away'],
  ['left', 'n:left'],
  ['more', 'n:repeat'],
  ['grab it', 'grip:close'],
  ['let go', 'grip:open'],
  ['release', 'grip:open'],
  ['go home', 'home'],
  ['wave', 'g:wave'],
  ['nod', 'g:nod_yes'],
  ['pick that up', 'grip:close'],
  ['I left my phone', null],
  ["what's up", null],
  ['pick me up later lah', null],
  ['all right then', null],
  ['stop moving left', null],
  ["don't go left", null],
  ['go back to work', null],
  ['going home soon', null],
  ['pick that up', 'grip:close'],
  ['bring my pills closer', null],
  ['pass me the vitamins', null],
  ['pass me box B', null],
  ['home', null],
  ['go home', 'home'],
  ['go back', 'home'],
  ['I think it is right now fine', null],
  ['we talked about the project yesterday', null],
];
let bad = 0;
for (const [txt, want] of cases) {
  const got = parse(txt, L).map((c) => c.key);
  const ok = want === null ? got.length === 0 : got.includes(want);
  if (!ok) {
    bad++;
    console.log('FAIL', JSON.stringify(txt), 'want', want, 'got', got);
  }
}
const more = [];
const chk = (n, c) => {
  if (!c) {
    bad++;
    console.log('FAIL', n);
  }
  more.push(n);
};
chk('pick that up no nudge up', !parse('pick that up', L).some((c) => c.key === 'n:up'));
chk('box B -> MED_B', medItem('', 'pass me box B') === 'MED_B' && medItem('Box B') === 'MED_B');
chk('box X -> ALLERGY_X', medItem('box x') === 'ALLERGY_X' && medItem('MED_A') === 'MED_A');
chk(
  'med words',
  ['vitamins', 'dose', 'box B', 'sleeping tablets', 'test strips'].every((w) => MED_WORDS.test(w)),
);
chk(
  'stop words',
  ['halt', 'tahan', 'jangan', 'too far', 'berhenti', 'stop'].every((w) => STOP_RE.test(w)) &&
    !STOP_RE.test('okay wait'),
);
console.log(`${cases.length + more.length - bad}/${cases.length + more.length} pass`);
process.exit(bad ? 1 : 0);

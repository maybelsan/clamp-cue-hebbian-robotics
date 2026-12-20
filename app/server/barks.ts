// Pre-rendered "barks": short reaction lines in the buddy's voice, played the instant a
// trigger fires (before the gpt-live roast). Rendered once with OpenAI TTS, cached on disk
// by hash(model+voice+instructions+text), trimmed of silence, stored as 24 kHz mono 16-bit WAV
// (the browser decodes WAV with no codec work; client/barks.ts parses it directly).
import { createHash } from 'node:crypto';
import { mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import OpenAI from 'openai';

export interface Bark {
  id: string;
  state: string;
  text: string;
  file: string; // absolute path
  ms?: number; // clip duration after trimming
}
export interface BarkManifest {
  format: 'mp3' | 'wav' | 'pcm';
  barks: Bark[];
}

// gpt-4o-mini-tts is the only Speech API model that has `marin` (the Live voice) and
// takes delivery instructions (used here for the Singaporean accent). https://developers.openai.com/api/docs/guides/text-to-speech
const TTS_MODEL = process.env.BUDDY_TTS_MODEL?.trim() || 'gpt-4o-mini-tts-2025-12-15';
const TTS_VOICE = process.env.BUDDY_TTS_VOICE?.trim() || 'marin';
// The Singlish style reads slowly at 1.0 (A/B on 2 lines x 3 takes: 2.4-4.5 s at 1.0 vs 1.5-1.9 s at 1.3).
const TTS_SPEED = 1.3;
const SAMPLE_RATE = 24000; // Speech API `pcm` = 24 kHz, 16-bit signed LE, mono
const CONCURRENCY = 8;
const TRIM_VERSION = 'trim2';
const CACHE_DIR = join(dirname(fileURLToPath(import.meta.url)), '..', '.cache', 'barks');

// Singlish voice (Felix, 2026-12-20: "make it more singaporean and comically"). The accent comes
// from the instructions; literal wording keeps the model from ad-libbing (an earlier
// "theatrical" style turned a 5-word line into 7 s). Length is also guarded after rendering.
const BASE_STYLE =
  'Accent: Singaporean English with casual Singlish intonation, like a cheeky Singaporean auntie nagging. ' +
  'Very fast, rapid-fire, clipped delivery; particles like lah, leh, sia, meh are short and punchy. ' +
  'Say only these exact words, nothing before or after. No laughter, sighs, breaths or sound effects. No pauses.';
const STATE_STYLE: Record<string, string> = {
  distracted_app: 'Tone: mock-outraged auntie catching you red-handed.',
  phone: 'Tone: stern NS sergeant, but playful.',
  away: 'Tone: dramatic, feeling left out.',
  sleepy: 'Tone: loud, snapping someone awake.',
  back_to_work: 'Tone: proud auntie, delighted.',
  working: 'Tone: warm and cheeky encouragement.',
};
const MAX_ATTEMPTS = 5;
const BUDGET_MS = 1400; // accept the first take at or under this
// A take shorter than this is a dud (TTS occasionally returns ~300 ms of silence).
const minMs = (text: string) => Math.max(350, text.split(/\s+/).length * 140);

// About half universal, half lightly Singlish (Felix: "a fine balance between singaporean,
// and like also just like that"). The accent stays on every line.
export const BARK_LINES: Record<string, string[]> = {
  distracted_app: [
    'Oh, we’re doing this?',
    'I saw that tab.',
    'Bold choice.',
    'That is not work.',
    'Walao, this one work ah?',
    'Don’t play play ah!',
    'This one count as work meh?',
    'Caught you!',
  ],
  phone: [
    'Phone down. Now.',
    'Drop it. Slowly.',
    'I see that phone!',
    'Phone’s not your boss.',
    'Eh, phone down lah!',
    'Scroll until die liao.',
    'Phone again ah?',
    'Is the phone paying you?',
  ],
  away: [
    'And they’re gone.',
    'Abandoned. Again.',
    'I’ll be here. Judging.',
    'Left me on read.',
    'Bo jio ah?',
    'Go chope seat ah?',
    'Kopi also bo jio?',
    'Knock off so early meh?',
  ],
  sleepy: [
    'Wake up! Hey!',
    'Is this a nap?',
    'Coffee. Immediately.',
    'Big yawn, big mistake.',
    'Wake up! Kopi time!',
    'Oi, don’t sleep lah!',
    'Wake up! Book in already!',
    'Buay tahan liao?',
  ],
  back_to_work: [
    'Look who’s back!',
    'There it is!',
    'That’s my human.',
    'I’m so proud!',
    'Steady lah!',
    'Wah, like that then can!',
    'Auntie proud of you!',
    'Steady pom pi pi!',
  ],
  working: [
    'Look at you, working.',
    'Love this for you.',
    'Elite focus.',
    'Don’t stop now.',
    'Shiok, keep going.',
    'Can, can, continue.',
    'Five PM coming, jia you!',
  ],
};

let manifest: BarkManifest | undefined;
let preparing: Promise<BarkManifest> | undefined;
const byId = new Map<string, Bark>();
const bytesById = new Map<string, Buffer>();
const lastByState = new Map<string, string>();
const bags = new Map<string, string[]>();

export function prepareBarks(options: { apiKey?: string; log?: (line: string) => void } = {}) {
  preparing ??= render(options).catch((error) => {
    preparing = undefined;
    throw error;
  });
  return preparing;
}
export function getManifest(): BarkManifest | undefined {
  return manifest;
}
export function barkFilePath(id: string): string | undefined {
  return byId.get(id)?.file;
}
/** In-memory WAV bytes (serve these instead of reading the file per request). */
export function barkBytes(id: string): Buffer | undefined {
  return bytesById.get(id);
}
/** Random bark for a state: shuffle-bag (every line before any repeat), never the same clip twice in a row. */
export function pickBark(state: string): Bark | undefined {
  const ids = manifest?.barks.filter((b) => b.state === state).map((b) => b.id) ?? [];
  if (!ids.length) return undefined;
  let bag = bags.get(state);
  if (!bag?.length) {
    bag = shuffle(ids);
    if (bag.length > 1 && bag[bag.length - 1] === lastByState.get(state)) bag.unshift(bag.pop()!);
    bags.set(state, bag);
  }
  const id = bag.pop()!;
  lastByState.set(state, id);
  return byId.get(id);
}

async function render(options: { apiKey?: string; log?: (line: string) => void }): Promise<BarkManifest> {
  const log = options.log ?? ((line: string) => console.log(`[barks] ${line}`));
  const started = performance.now();
  await mkdir(CACHE_DIR, { recursive: true });
  const apiKey = options.apiKey ?? process.env.OPENAI_API_KEY?.trim();
  const client = apiKey ? new OpenAI({ apiKey, maxRetries: 2, timeout: 30000 }) : undefined;
  const jobs = Object.entries(BARK_LINES).flatMap(([state, lines]) =>
    lines.map((text, i) => ({ state, text, id: `${state}-${String(i + 1).padStart(2, '0')}` })),
  );
  let rendered = 0,
    cached = 0,
    failed = 0;
  const results: (Bark | undefined)[] = new Array(jobs.length);
  let next = 0;
  const worker = async () => {
    while (next < jobs.length) {
      const index = next++;
      const job = jobs[index];
      const instructions = `${BASE_STYLE} ${STATE_STYLE[job.state] ?? ''}`.trim();
      const key = createHash('sha256')
        .update([TTS_MODEL, TTS_VOICE, instructions, job.text, TTS_SPEED, TRIM_VERSION].join('\u0000'))
        .digest('hex')
        .slice(0, 20);
      const file = join(CACHE_DIR, `${key}.wav`);
      try {
        let wav: Buffer | undefined = await readFile(file).catch(() => undefined);
        if (wav && ((wav.length - 44) / 2 / SAMPLE_RATE) * 1000 < minMs(job.text)) wav = undefined;
        if (wav) cached++;
        else {
          if (!client) throw new Error('OPENAI_API_KEY missing and clip not cached');
          // TTS sometimes ad-libs; re-roll until the clip fits the budget, keep the shortest.
          let best: Int16Array | undefined;
          for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
            const response = await client.audio.speech.create({
              model: TTS_MODEL,
              voice: TTS_VOICE,
              input: job.text,
              instructions,
              response_format: 'pcm',
              speed: TTS_SPEED,
            });
            const bytes = new Uint8Array(await response.arrayBuffer());
            const pcm = trim(new Int16Array(bytes.slice(0, bytes.byteLength & ~1).buffer));
            const takeMs = (pcm.length / SAMPLE_RATE) * 1000;
            if (takeMs < minMs(job.text) || peak(pcm) < 4000) continue;
            if (!best || pcm.length < best.length) best = pcm;
            if (takeMs <= BUDGET_MS) break;
          }
          if (!best) throw new Error(`no usable take in ${MAX_ATTEMPTS} attempts`);
          wav = wavFile(best);
          const temp = `${file}.${process.pid}.tmp`;
          await writeFile(temp, wav);
          await rename(temp, file);
          rendered++;
        }
        const ms = Math.round(((wav.length - 44) / 2 / SAMPLE_RATE) * 1000);
        results[index] = { id: job.id, state: job.state, text: job.text, file, ms };
        bytesById.set(job.id, wav);
      } catch (error) {
        failed++;
        log(`failed ${job.id}: ${error instanceof Error ? error.message : String(error)}`);
      }
    }
  };
  await Promise.all(Array.from({ length: CONCURRENCY }, worker));
  const barks = results.filter((b): b is Bark => !!b);
  byId.clear();
  for (const bark of barks) byId.set(bark.id, bark);
  bags.clear();
  manifest = { format: 'wav', barks };
  log(
    `${barks.length}/${jobs.length} ready (${cached} cached, ${rendered} rendered, ${failed} failed) ` +
      `model=${TTS_MODEL} voice=${TTS_VOICE} in ${Math.round(performance.now() - started)} ms`,
  );
  return manifest;
}

// Cut leading/trailing silence (every ms before the first word is latency), with a few ms of
// pre-roll and short fades so the cut never clicks.
function trim(pcm: Int16Array): Int16Array {
  const threshold = 700; // ~ -33 dBFS
  const window = 48; // 2 ms
  const loud = (i: number) => {
    let peak = 0;
    for (let j = i; j < Math.min(i + window, pcm.length); j++) peak = Math.max(peak, Math.abs(pcm[j]));
    return peak > threshold;
  };
  let start = 0;
  while (start < pcm.length && !loud(start)) start += window;
  let end = pcm.length;
  while (end > start && !loud(Math.max(start, end - window))) end -= window;
  if (end <= start) return pcm;
  start = Math.max(0, start - Math.round(SAMPLE_RATE * 0.008));
  end = Math.min(pcm.length, end + Math.round(SAMPLE_RATE * 0.09));
  const out = squeezeGaps(pcm.slice(start, end), threshold);
  const fadeIn = Math.min(out.length, Math.round(SAMPLE_RATE * 0.004));
  const fadeOut = Math.min(out.length, Math.round(SAMPLE_RATE * 0.03));
  for (let i = 0; i < fadeIn; i++) out[i] = Math.round((out[i] * i) / fadeIn);
  for (let i = 0; i < fadeOut; i++) {
    const k = out.length - 1 - i;
    out[k] = Math.round((out[k] * i) / fadeOut);
  }
  return out;
}
function peak(pcm: Int16Array): number {
  let p = 0;
  for (let i = 0; i < pcm.length; i++) p = Math.max(p, Math.abs(pcm[i]));
  return p;
}
// Shorten internal silences longer than 140 ms to 90 ms (keeps rhythm, cuts dead air).
function squeezeGaps(pcm: Int16Array, threshold: number): Int16Array {
  const keep = Math.round(SAMPLE_RATE * 0.09),
    limit = Math.round(SAMPLE_RATE * 0.14);
  const out = new Int16Array(pcm.length);
  let n = 0,
    i = 0;
  while (i < pcm.length) {
    if (Math.abs(pcm[i]) > threshold) {
      out[n++] = pcm[i++];
      continue;
    }
    let j = i;
    while (j < pcm.length && Math.abs(pcm[j]) <= threshold) j++;
    const run = j - i;
    const take = run > limit ? keep : run;
    // keep the start and end of the gap so the waveform stays continuous at both edges
    const head = take >> 1;
    out.set(pcm.subarray(i, i + head), n);
    out.set(pcm.subarray(j - (take - head), j), n + head);
    n += take;
    i = j;
  }
  return out.slice(0, n);
}
function wavFile(pcm: Int16Array): Buffer {
  const data = Buffer.from(pcm.buffer, pcm.byteOffset, pcm.byteLength);
  const header = Buffer.alloc(44);
  header.write('RIFF', 0);
  header.writeUInt32LE(36 + data.length, 4);
  header.write('WAVE', 8);
  header.write('fmt ', 12);
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(1, 20); // PCM
  header.writeUInt16LE(1, 22); // mono
  header.writeUInt32LE(SAMPLE_RATE, 24);
  header.writeUInt32LE(SAMPLE_RATE * 2, 28);
  header.writeUInt16LE(2, 32);
  header.writeUInt16LE(16, 34);
  header.write('data', 36);
  header.writeUInt32LE(data.length, 40);
  return Buffer.concat([header, data]);
}
function shuffle<T>(items: T[]): T[] {
  const out = items.slice();
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

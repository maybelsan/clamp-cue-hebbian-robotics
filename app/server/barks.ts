// Pre-rendered "barks": short reaction lines in the buddy's voice, played the instant a
// trigger fires (before the gpt-live roast). Rendered once with gpt-realtime-2.1-mini over a
// server-side Realtime WebSocket (fallback: gpt-4o-mini-tts), cached on disk by
// hash(model+voice+instructions+text), trimmed of silence, stored as 24 kHz mono 16-bit WAV
// (the browser decodes WAV with no codec work; client/barks.ts parses it directly).
import { createHash } from 'node:crypto';
import { mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { HttpsProxyAgent } from 'https-proxy-agent';
import OpenAI from 'openai';
import { getProxyForUrl } from 'proxy-from-env';
import WebSocket from 'ws';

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

// gpt-4o-mini-tts and tts-1 shut down 2027-01-06; the deprecations page names
// gpt-realtime-2.1-mini as the replacement and points speech migrations to the Realtime guide.
// https://developers.openai.com/api/docs/deprecations
const BARK_MODEL = process.env.BUDDY_BARK_MODEL?.trim() || 'gpt-realtime-2.1-mini';
const TTS_MODEL = process.env.BUDDY_TTS_MODEL?.trim() || 'gpt-4o-mini-tts-2025-12-15'; // per-clip fallback
const VOICE = process.env.BUDDY_TTS_VOICE?.trim() || 'marin'; // same as the Live voice
// The Singlish style reads slowly at 1.0 (TTS A/B, 2 lines x 3 takes: 2.4-4.5 s at 1.0 vs 1.5-1.9 s at 1.3).
const TTS_SPEED = 1.3;
const REALTIME_SPEED = 1.3; // Realtime audio.output.speed, 0.25-1.5 (post-processing)
const SAMPLE_RATE = 24000; // pcm16 24 kHz mono for both Speech `pcm` and Realtime `audio/pcm`
const CONCURRENCY = 6; // max parallel Realtime sessions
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
  help: 'Tone: cheerful and can-do, already moving.',
  reminder_water: 'Tone: cheeky nagging auntie.',
  // Medication lines override the cheeky base style: health is never the punchline.
  reminder_medication:
    'Tone: drop the cheekiness; gentle, warm, calm and clear, like a caring nurse. Not joking.',
  reminder_stretch: 'Tone: upbeat coach.',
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
  // HELP mode (CONTRACT §6): instant ack when a task starts, and timer reminders.
  help: [
    'On it lah.',
    'Wait ah, coming.',
    'Okay, okay, I go.',
    'Leave it to me.',
    'One arm, full service.',
    'Coming, boss.',
  ],
  reminder_water: [
    'Oi, drink water!',
    'Water time, lah.',
    'Hydrate, please.',
    'Drink water, can?',
    'Sip sip, go.',
    'Your water is lonely.',
  ],
  reminder_medication: [
    'Medicine time, ah.',
    'Time for your medicine.',
    'Medication reminder.',
    'Your medicine is due.',
    'Gentle reminder: medicine.',
    'Don’t forget your medicine.',
  ],
  reminder_stretch: [
    'Stand up, stretch!',
    'Stretch break, lah.',
    'Up, up, stretch!',
    'Shoulders down, stretch.',
    'Your back says stretch.',
  ],
};

let manifest: BarkManifest | undefined;
let preparing: Promise<BarkManifest> | undefined;
const byId = new Map<string, Bark>();
const bytesById = new Map<string, Buffer>();
const lastByState = new Map<string, string>();
const bags = new Map<string, string[]>();

export function prepareBarks(options: RenderOptions = {}) {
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

export interface ClipInfo {
  id: string;
  model: string;
  takes: number;
  ms: number;
  firstByteMs?: number; // response.create -> first audio delta (realtime only)
  transcript?: string;
  fallback?: string; // why the TTS fallback was used
}
interface RenderOptions {
  apiKey?: string;
  log?: (line: string) => void;
  onClip?: (info: ClipInfo) => void;
}

const cacheKey = (parts: (string | number)[]) =>
  createHash('sha256').update(parts.join('\u0000')).digest('hex').slice(0, 20);

// Shared re-roll: keep the shortest usable take, stop at the first one within budget.
async function bestTake(
  text: string,
  synth: () => Promise<{ pcm: Int16Array; firstByteMs?: number; transcript?: string }>,
): Promise<{ pcm: Int16Array; takes: number; firstByteMs?: number; transcript?: string }> {
  let best: { pcm: Int16Array; firstByteMs?: number; transcript?: string } | undefined;
  let takes = 0;
  for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
    takes++;
    const take = await synth();
    take.pcm = trim(take.pcm);
    const takeMs = (take.pcm.length / SAMPLE_RATE) * 1000;
    if (takeMs < minMs(text) || peak(take.pcm) < 4000) continue;
    if (!best || take.pcm.length < best.pcm.length) best = take;
    if (takeMs <= BUDGET_MS) break;
  }
  if (!best) throw new Error(`no usable take in ${MAX_ATTEMPTS} attempts`);
  return { ...best, takes };
}

async function render(options: RenderOptions): Promise<BarkManifest> {
  const log = options.log ?? ((line: string) => console.log(`[barks] ${line}`));
  const started = performance.now();
  await mkdir(CACHE_DIR, { recursive: true });
  // Desk startup can use cached clips but must not start a paid voice session.
  const apiKey =
    process.env.GATEKEEP_DESK === '1' ? undefined : (options.apiKey ?? process.env.OPENAI_API_KEY?.trim());
  const client = apiKey ? new OpenAI({ apiKey, maxRetries: 2, timeout: 30000 }) : undefined;
  const jobs = Object.entries(BARK_LINES).flatMap(([state, lines]) =>
    lines.map((text, i) => ({ state, text, id: `${state}-${String(i + 1).padStart(2, '0')}` })),
  );
  let rendered = 0,
    cached = 0,
    failed = 0,
    fallbacks = 0;
  const results: (Bark | undefined)[] = new Array(jobs.length);
  let next = 0;
  const worker = async () => {
    let voice: RealtimeVoice | undefined; // one Realtime session per worker, reused across clips
    try {
      while (next < jobs.length) {
        const index = next++;
        const job = jobs[index];
        const style = `${BASE_STYLE} ${STATE_STYLE[job.state] ?? ''}`.trim();
        const primary = join(
          CACHE_DIR,
          `${cacheKey([BARK_MODEL, VOICE, style, job.text, REALTIME_SPEED, TRIM_VERSION])}.wav`,
        );
        // Fallback clips are keyed separately so old TTS renders never mask a missing realtime clip.
        const backup = join(
          CACHE_DIR,
          `${cacheKey([TTS_MODEL, VOICE, style, job.text, TTS_SPEED, TRIM_VERSION, `fallback-for:${BARK_MODEL}`])}.wav`,
        );
        try {
          let file = primary;
          let wav = await readCached(primary, job.text);
          if (!wav) {
            file = backup;
            wav = await readCached(backup, job.text);
          }
          if (wav) cached++;
          else {
            if (!apiKey || !client) throw new Error('OPENAI_API_KEY missing and clip not cached');
            let info: ClipInfo;
            try {
              voice ??= await RealtimeVoice.connect(apiKey);
              const take = await bestTake(job.text, () => voice!.say(realtimeInstructions(style, job.text)));
              file = primary;
              wav = wavFile(take.pcm);
              info = {
                id: job.id,
                model: BARK_MODEL,
                takes: take.takes,
                ms: 0,
                firstByteMs: take.firstByteMs,
                transcript: take.transcript,
              };
            } catch (error) {
              voice?.close();
              voice = undefined;
              const reason = error instanceof Error ? error.message : String(error);
              log(`fallback ${job.id} to ${TTS_MODEL}: ${BARK_MODEL} failed (${reason})`);
              const take = await bestTake(job.text, async () => {
                const response = await client.audio.speech.create({
                  model: TTS_MODEL,
                  voice: VOICE,
                  input: job.text,
                  instructions: style,
                  response_format: 'pcm',
                  speed: TTS_SPEED,
                });
                const bytes = new Uint8Array(await response.arrayBuffer());
                return { pcm: new Int16Array(bytes.slice(0, bytes.byteLength & ~1).buffer) };
              });
              file = backup;
              wav = wavFile(take.pcm);
              fallbacks++;
              info = { id: job.id, model: TTS_MODEL, takes: take.takes, ms: 0, fallback: reason };
            }
            const temp = `${file}.${process.pid}.tmp`;
            await writeFile(temp, wav);
            await rename(temp, file);
            rendered++;
            info.ms = clipMs(wav);
            options.onClip?.(info);
          }
          results[index] = { id: job.id, state: job.state, text: job.text, file, ms: clipMs(wav) };
          bytesById.set(job.id, wav);
        } catch (error) {
          failed++;
          log(`failed ${job.id}: ${error instanceof Error ? error.message : String(error)}`);
        }
      }
    } finally {
      voice?.close();
    }
  };
  await Promise.all(Array.from({ length: CONCURRENCY }, worker));
  const barks = results.filter((b): b is Bark => !!b);
  byId.clear();
  for (const bark of barks) byId.set(bark.id, bark);
  bags.clear();
  manifest = { format: 'wav', barks };
  log(
    `${barks.length}/${jobs.length} ready (${cached} cached, ${rendered} rendered, ${fallbacks} via ${TTS_MODEL} fallback, ${failed} failed) ` +
      `model=${BARK_MODEL} voice=${VOICE} in ${Math.round(performance.now() - started)} ms`,
  );
  return manifest;
}

const clipMs = (wav: Buffer) => Math.round(((wav.length - 44) / 2 / SAMPLE_RATE) * 1000);
async function readCached(file: string, text: string): Promise<Buffer | undefined> {
  const wav: Buffer | undefined = await readFile(file).catch(() => undefined);
  return wav && clipMs(wav) >= minMs(text) ? wav : undefined;
}

// Realtime has no TTS endpoint; the Realtime conversations guide's no-context pattern is an
// out-of-band response (`conversation: "none"`, `input: []`) whose instructions say
// "Say exactly the following". https://developers.openai.com/api/docs/guides/realtime-conversations
function realtimeInstructions(style: string, text: string): string {
  return (
    `You are a voice actor recording one short line for a comedy desk robot. ${style} ` +
    `Say exactly the following words and nothing else: no greeting, no reply, no reaction, then stop. ` +
    `Words: ${text}`
  );
}

class RealtimeVoice {
  private socket: WebSocket;
  private pending?: {
    resolve: (value: { pcm: Int16Array; firstByteMs?: number; transcript?: string }) => void;
    reject: (error: Error) => void;
    chunks: Buffer[];
    sentAt: number;
    firstByteMs?: number;
    transcript?: string;
    timer: NodeJS.Timeout;
  };
  private constructor(socket: WebSocket) {
    this.socket = socket;
    socket.on('message', (bytes) => this.onMessage(bytes.toString()));
    socket.on('close', () => this.fail(new Error('realtime socket closed')));
    socket.on('error', (error) => this.fail(error instanceof Error ? error : new Error(String(error))));
  }
  static connect(apiKey: string): Promise<RealtimeVoice> {
    return new Promise((resolve, reject) => {
      const proxy = getProxyForUrl('https://api.openai.com');
      const socket = new WebSocket(
        `wss://api.openai.com/v1/realtime?model=${encodeURIComponent(BARK_MODEL)}`,
        {
          headers: { Authorization: `Bearer ${apiKey}` },
          agent: proxy ? new HttpsProxyAgent(proxy) : undefined,
          handshakeTimeout: 15000,
        },
      );
      const timer = setTimeout(() => {
        socket.terminate();
        reject(new Error('realtime connect timeout'));
      }, 20000);
      socket.once('error', (error) => {
        clearTimeout(timer);
        reject(error);
      });
      socket.on('message', function first(bytes) {
        const event = JSON.parse(bytes.toString()) as { type?: string; error?: { message?: string } };
        if (event.type === 'error') {
          clearTimeout(timer);
          socket.off('message', first);
          socket.close();
          reject(new Error(event.error?.message || 'realtime error'));
        } else if (event.type === 'session.updated') {
          clearTimeout(timer);
          socket.off('message', first);
          resolve(new RealtimeVoice(socket));
        }
      });
      socket.once('open', () =>
        socket.send(
          JSON.stringify({
            type: 'session.update',
            session: {
              type: 'realtime',
              model: BARK_MODEL,
              output_modalities: ['audio'],
              instructions: 'You are a voice actor. Read the requested line exactly, then stop.',
              audio: {
                input: { turn_detection: null },
                output: {
                  format: { type: 'audio/pcm', rate: SAMPLE_RATE },
                  voice: VOICE,
                  speed: REALTIME_SPEED,
                },
              },
            },
          }),
        ),
      );
    });
  }
  say(instructions: string): Promise<{ pcm: Int16Array; firstByteMs?: number; transcript?: string }> {
    if (this.pending) return Promise.reject(new Error('realtime voice busy'));
    if (this.socket.readyState !== WebSocket.OPEN)
      return Promise.reject(new Error('realtime socket not open'));
    return new Promise((resolve, reject) => {
      this.pending = {
        resolve,
        reject,
        chunks: [],
        sentAt: performance.now(),
        timer: setTimeout(() => this.fail(new Error('realtime response timeout')), 20000),
      };
      this.socket.send(
        JSON.stringify({
          type: 'response.create',
          response: { conversation: 'none', input: [], output_modalities: ['audio'], instructions },
        }),
      );
    });
  }
  close() {
    this.pending = undefined;
    try {
      this.socket.close();
    } catch {
      /* already closed */
    }
  }
  private onMessage(raw: string) {
    const p = this.pending;
    let event: {
      type?: string;
      delta?: string;
      transcript?: string;
      error?: { message?: string };
      response?: { status?: string; status_details?: unknown };
    };
    try {
      event = JSON.parse(raw);
    } catch {
      return;
    }
    if (!p) return;
    if (event.type === 'response.output_audio.delta' && event.delta) {
      p.firstByteMs ??= Math.round(performance.now() - p.sentAt);
      p.chunks.push(Buffer.from(event.delta, 'base64'));
    } else if (event.type === 'response.output_audio_transcript.done') {
      p.transcript = event.transcript;
    } else if (event.type === 'error') {
      this.fail(new Error(event.error?.message || 'realtime error'));
    } else if (event.type === 'response.done') {
      clearTimeout(p.timer);
      this.pending = undefined;
      if (event.response?.status !== 'completed') {
        p.reject(
          new Error(
            `realtime response ${event.response?.status}: ${JSON.stringify(event.response?.status_details)}`,
          ),
        );
        return;
      }
      const bytes = Buffer.concat(p.chunks);
      const pcm = new Int16Array(new Uint8Array(bytes.subarray(0, bytes.length & ~1)).slice().buffer);
      p.resolve({ pcm, firstByteMs: p.firstByteMs, transcript: p.transcript });
    }
  }
  private fail(error: Error) {
    const p = this.pending;
    if (!p) return;
    clearTimeout(p.timer);
    this.pending = undefined;
    p.reject(error);
  }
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

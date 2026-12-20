// Instant bark playback. Every clip is fetched and turned into an AudioBuffer at page load, so
// playBark() is synchronous: no fetch, no decode, no await between the trigger and sound.
// Clips are 24 kHz mono 16-bit WAV; they are parsed by hand (no decodeAudioData round trip),
// with decodeAudioData as a fallback for any other format.

interface BarkInfo {
  id: string;
  state: string;
  text: string;
  ms?: number;
}

let context: AudioContext | undefined;
let output: GainNode | undefined;
let current: AudioBufferSourceNode | undefined;
let duckTarget: HTMLMediaElement | undefined;
let duckLevel = 0.3;
let duckRestore: number | undefined;
const buffers = new Map<string, AudioBuffer>();
const info = new Map<string, BarkInfo>();

function audio(): AudioContext {
  if (!context) {
    context = new AudioContext({ latencyHint: 'interactive' });
    output = context.createGain();
    output.connect(context.destination);
  }
  return context;
}

/** Fetch /api/barks and every clip, convert all to AudioBuffers. Resolves with the count loaded. */
export async function preloadBarks(): Promise<number> {
  const started = performance.now();
  const response = await fetch('/api/barks', { cache: 'no-store' });
  if (!response.ok) throw new Error(`/api/barks ${response.status}`);
  const manifest = (await response.json()) as { format: string; barks: BarkInfo[] };
  await Promise.all(
    manifest.barks.map(async (bark) => {
      try {
        const clip = await fetch(`/barks/${encodeURIComponent(bark.id)}`);
        if (!clip.ok) return;
        buffers.set(bark.id, await toBuffer(await clip.arrayBuffer()));
        info.set(bark.id, bark);
      } catch {
        /* one missing clip should not block the rest */
      }
    }),
  );
  console.info(
    `[barks] ${buffers.size}/${manifest.barks.length} ready in ${Math.round(performance.now() - started)} ms`,
  );
  return buffers.size;
}

/** Call from the first user click/keypress (autoplay policy). Safe to call repeatedly. */
export function unlockAudio(): void {
  const ctx = audio();
  if (ctx.state !== 'running') void ctx.resume();
  // A silent one-sample buffer fully unlocks output on Safari.
  const source = ctx.createBufferSource();
  source.buffer = ctx.createBuffer(1, 1, ctx.sampleRate);
  source.connect(ctx.destination);
  source.start();
}

/**
 * Start a bark now. Stops any bark already playing. Returns performance.now() at start,
 * or -1 if the clip is not loaded (unknown id or preload not finished).
 */
export function playBark(id: string): number {
  const buffer = buffers.get(id);
  if (!buffer) return -1;
  const ctx = audio();
  if (ctx.state !== 'running') void ctx.resume();
  stopBark();
  const source = ctx.createBufferSource();
  source.buffer = buffer;
  source.connect(output!);
  source.onended = () => {
    if (current !== source) return;
    current = undefined;
    unduck();
  };
  const t = performance.now();
  source.start();
  current = source;
  duck();
  return t;
}

/** Stop the playing bark, if any. */
export function stopBark(): void {
  const source = current;
  current = undefined;
  if (source) {
    source.onended = null;
    try {
      source.stop();
    } catch {
      /* already stopped */
    }
  }
  unduck();
}

export function isBarkPlaying(): boolean {
  return !!current;
}

/** Clip length in ms (0 if unknown); handy for timing the Live roast after the bark. */
export function barkDurationMs(id: string): number {
  const buffer = buffers.get(id);
  return buffer ? buffer.duration * 1000 : 0;
}

/** Bark volume, 0..1 (independent of the Live voice volume). */
export function setBarkVolume(value: number): void {
  audio();
  output!.gain.value = Math.min(1, Math.max(0, value));
}

/**
 * Optional: pass the <audio> element that plays the Live voice. While a bark plays, that
 * element's volume drops to `level` x its current volume, then is restored, so the two
 * voices never fight at full level.
 */
export function duckWhileBarking(element: HTMLMediaElement | null, level = 0.3): void {
  unduck();
  duckTarget = element ?? undefined;
  duckLevel = level;
}

function duck() {
  if (!duckTarget || duckRestore !== undefined) return;
  duckRestore = duckTarget.volume;
  duckTarget.volume = duckRestore * duckLevel;
}
function unduck() {
  if (!duckTarget || duckRestore === undefined) return;
  duckTarget.volume = duckRestore;
  duckRestore = undefined;
}

async function toBuffer(bytes: ArrayBuffer): Promise<AudioBuffer> {
  return parseWav(bytes) ?? (await audio().decodeAudioData(bytes));
}

// 16-bit PCM WAV -> AudioBuffer without the decoder. Returns undefined for anything else.
function parseWav(bytes: ArrayBuffer): AudioBuffer | undefined {
  const view = new DataView(bytes);
  const tag = (offset: number) =>
    String.fromCharCode(
      view.getUint8(offset),
      view.getUint8(offset + 1),
      view.getUint8(offset + 2),
      view.getUint8(offset + 3),
    );
  if (bytes.byteLength < 44 || tag(0) !== 'RIFF' || tag(8) !== 'WAVE') return undefined;
  let offset = 12,
    channels = 0,
    rate = 0,
    bits = 0;
  while (offset + 8 <= bytes.byteLength) {
    const id = tag(offset),
      size = view.getUint32(offset + 4, true),
      body = offset + 8;
    if (id === 'fmt ') {
      if (view.getUint16(body, true) !== 1) return undefined;
      channels = view.getUint16(body + 2, true);
      rate = view.getUint32(body + 4, true);
      bits = view.getUint16(body + 14, true);
    } else if (id === 'data') {
      if (bits !== 16 || !channels || !rate) return undefined;
      const frames = Math.floor(Math.min(size, bytes.byteLength - body) / (2 * channels));
      const buffer = new AudioBuffer({
        length: Math.max(1, frames),
        numberOfChannels: channels,
        sampleRate: rate,
      });
      for (let c = 0; c < channels; c++) {
        const out = buffer.getChannelData(c);
        for (let i = 0; i < frames; i++) out[i] = view.getInt16(body + (i * channels + c) * 2, true) / 32768;
      }
      return buffer;
    }
    offset = body + size + (size & 1);
  }
  return undefined;
}

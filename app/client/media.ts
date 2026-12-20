// Media plumbing: webcam + mic prewarm at page load, screen share on click, and a
// webcam|screen composite video track for gpt-live-1.2.
//
// Chrome path (preferred): MediaStreamTrackProcessor reads frames straight from the
// capture source, so vision and compositing keep running when the tab is hidden or
// occluded (rAF / rVFC / timers stop or throttle there). Fallback: rVFC + canvas.

interface TrackProcessor {
  readable: ReadableStream<VideoFrame>;
}
interface TrackGenerator extends MediaStreamTrack {
  writable: WritableStream<VideoFrame>;
}
type ProcessorCtor = new (init: { track: MediaStreamTrack; maxBufferSize?: number }) => TrackProcessor;
type GeneratorCtor = new (init: { kind: 'video' }) => TrackGenerator;
const g = globalThis as unknown as {
  MediaStreamTrackProcessor?: ProcessorCtor;
  MediaStreamTrackGenerator?: GeneratorCtor;
};
export const insertableStreams = Boolean(g.MediaStreamTrackProcessor && g.MediaStreamTrackGenerator);

/** Composite layout. gpt-live resizes frames anyway; keep it small and cheap to encode. */
// YOU (4:3) | SCREEN (16:9, double width so on-screen text stays legible) | CLAMP'S EYE (4:3)
export const COMPOSITE = { width: 1536, height: 432, fps: 2 } as const;
const CAM = { x: 0, y: 0, w: 384, h: 432 };
const SCR = { x: 384, y: 0, w: 768, h: 432 };
const ARM = { x: 1152, y: 0, w: 384, h: 432 };
const ARM_URL = '/api/armcam.jpg';

function label(
  ctx: OffscreenCanvasRenderingContext2D | CanvasRenderingContext2D,
  text: string,
  box: { x: number; y: number },
) {
  ctx.font = 'bold 20px system-ui, sans-serif';
  const w = ctx.measureText(text).width + 16;
  ctx.fillStyle = 'rgba(0,0,0,0.75)';
  ctx.fillRect(box.x + 6, box.y + 6, w, 30);
  ctx.fillStyle = '#fff';
  ctx.fillText(text, box.x + 14, box.y + 28);
}
function placeholder(
  ctx: OffscreenCanvasRenderingContext2D | CanvasRenderingContext2D,
  text: string,
  box: { x: number; y: number; w: number; h: number },
) {
  ctx.fillStyle = '#9aa';
  ctx.font = '20px system-ui, sans-serif';
  const w = ctx.measureText(text).width;
  ctx.fillText(text, box.x + (box.w - w) / 2, box.y + box.h / 2);
}

export type FrameSink = (frame: VideoFrame | HTMLVideoElement, now: number) => void;

export async function getCameraAndMic(): Promise<{
  camera?: MediaStream;
  mic?: MediaStream;
  error?: string;
}> {
  const audio: MediaTrackConstraints = {
    channelCount: 1,
    echoCancellation: true,
    noiseSuppression: true,
    autoGainControl: true,
  };
  const video: MediaTrackConstraints = {
    width: { ideal: 640 },
    height: { ideal: 480 },
    frameRate: { ideal: 30 },
    facingMode: 'user',
  };
  try {
    // One call = one permission prompt for both devices.
    const both = await navigator.mediaDevices.getUserMedia({ audio, video });
    return {
      camera: new MediaStream(both.getVideoTracks()),
      mic: new MediaStream(both.getAudioTracks()),
    };
  } catch {
    const [cam, mic] = await Promise.allSettled([
      navigator.mediaDevices.getUserMedia({ video }),
      navigator.mediaDevices.getUserMedia({ audio }),
    ]);
    return {
      camera: cam.status === 'fulfilled' ? cam.value : undefined,
      mic: mic.status === 'fulfilled' ? mic.value : undefined,
      error: cam.status === 'rejected' ? 'Camera blocked: allow camera access for this page.' : undefined,
    };
  }
}

/** Pull frames from a track forever (until stop). Drops frames while the sink is busy. */
export function pumpFrames(track: MediaStreamTrack, video: HTMLVideoElement, sink: FrameSink): () => void {
  let stopped = false;
  if (g.MediaStreamTrackProcessor) {
    const clone = track.clone();
    const reader = new g.MediaStreamTrackProcessor({ track: clone, maxBufferSize: 1 }).readable.getReader();
    void (async () => {
      while (!stopped) {
        const { value, done } = await reader.read().catch(() => ({ value: undefined, done: true }));
        if (done || !value) break;
        try {
          sink(value, performance.now());
        } finally {
          value.close();
        }
      }
    })();
    return () => {
      stopped = true;
      void reader.cancel().catch(() => undefined);
      clone.stop();
    };
  }
  // Fallback: rVFC on the preview element (stops when the tab is hidden).
  let handle = 0;
  const tick = (now: number) => {
    if (stopped) return;
    sink(video, now);
    handle = video.requestVideoFrameCallback(tick);
  };
  handle = video.requestVideoFrameCallback(tick);
  return () => {
    stopped = true;
    video.cancelVideoFrameCallback(handle);
  };
}

function fit(srcW: number, srcH: number, box: { x: number; y: number; w: number; h: number }) {
  const scale = Math.min(box.w / srcW, box.h / srcH);
  const w = Math.round(srcW * scale);
  const h = Math.round(srcH * scale);
  return { x: box.x + Math.round((box.w - w) / 2), y: box.y + Math.round((box.h - h) / 2), w, h };
}
function sourceSize(src: VideoFrame | HTMLVideoElement) {
  return src instanceof HTMLVideoElement
    ? { w: src.videoWidth, h: src.videoHeight }
    : { w: src.displayWidth, h: src.displayHeight };
}

/**
 * Composite of webcam (left) and screen (right) as one video track for Live.
 * Drawn from the webcam frame pump at COMPOSITE.fps; screen frames are copied into
 * a small canvas as they arrive and closed immediately (no capture-pool stalls).
 */
export class Compositor {
  readonly track: MediaStreamTrack;
  private canvas: OffscreenCanvas | HTMLCanvasElement;
  private ctx: OffscreenCanvasRenderingContext2D | CanvasRenderingContext2D;
  private screenCanvas: OffscreenCanvas | HTMLCanvasElement;
  private screenCtx: OffscreenCanvasRenderingContext2D | CanvasRenderingContext2D;
  private writer?: WritableStreamDefaultWriter<VideoFrame>;
  private lastDraw = 0;
  private lastScreen = 0;
  private hasScreen = false;
  private writing = false;
  private writeStarted = 0;
  private stopScreenPump?: () => void;
  private screenVideo = document.createElement('video');
  screenTrack?: MediaStreamTrack;
  // Arm wrist camera (polled JPEG via same-origin proxy), driven by the webcam frame pump
  // so it keeps going when timers are throttled in a hidden tab.
  private arm?: ImageBitmap;
  private armPending = false;
  private armLastFetch = 0;
  private armLastOk = 0;
  armOnline = false;

  /** ms since the last good arm-cam frame (Infinity if none yet). */
  armAgeMs(now = performance.now()) {
    return this.armLastOk ? now - this.armLastOk : Infinity;
  }

  private pollArm(now: number) {
    if (this.armPending || now - this.armLastFetch < 1000 / COMPOSITE.fps - 4) return;
    this.armPending = true;
    this.armLastFetch = now;
    void fetch(ARM_URL, { cache: 'no-store', credentials: 'same-origin' })
      .then(async (response) => {
        if (!response.ok) throw new Error(String(response.status));
        const bitmap = await createImageBitmap(await response.blob());
        this.arm?.close();
        this.arm = bitmap;
        this.armOnline = true;
        this.armLastOk = performance.now();
      })
      .catch(() => {
        this.arm?.close();
        this.arm = undefined;
        this.armOnline = false;
      })
      .finally(() => {
        this.armPending = false;
      });
  }

  constructor() {
    const make = (w: number, h: number) => {
      if (insertableStreams) return new OffscreenCanvas(w, h);
      const c = document.createElement('canvas');
      c.width = w;
      c.height = h;
      return c;
    };
    this.canvas = make(COMPOSITE.width, COMPOSITE.height);
    this.ctx = this.canvas.getContext('2d', { alpha: false }) as CanvasRenderingContext2D;
    this.screenCanvas = make(SCR.w, SCR.h);
    this.screenCtx = this.screenCanvas.getContext('2d', { alpha: false }) as CanvasRenderingContext2D;
    this.ctx.fillStyle = '#111';
    this.ctx.fillRect(0, 0, COMPOSITE.width, COMPOSITE.height);
    if (insertableStreams) {
      const generator = new g.MediaStreamTrackGenerator!({ kind: 'video' });
      this.writer = generator.writable.getWriter();
      this.track = generator;
    } else {
      this.track = (this.canvas as HTMLCanvasElement).captureStream(COMPOSITE.fps).getVideoTracks()[0];
    }
    this.screenVideo.muted = true;
    this.screenVideo.playsInline = true;
  }

  /** Feed every webcam frame; draws + emits at most COMPOSITE.fps. */
  camFrame(src: VideoFrame | HTMLVideoElement, now: number) {
    if (now - this.lastDraw < 1000 / COMPOSITE.fps - 4) return;
    const { w, h } = sourceSize(src);
    if (!w || !h) return;
    this.lastDraw = now;
    this.pollArm(now);
    const ctx = this.ctx;
    ctx.fillStyle = '#111';
    ctx.fillRect(0, 0, COMPOSITE.width, COMPOSITE.height);
    const r = fit(w, h, CAM);
    ctx.drawImage(src, r.x, r.y, r.w, r.h);
    if (this.hasScreen) ctx.drawImage(this.screenCanvas, SCR.x, SCR.y);
    else placeholder(ctx, 'screen not shared', SCR);
    if (this.arm) {
      const a = fit(this.arm.width, this.arm.height, ARM);
      ctx.drawImage(this.arm, a.x, a.y, a.w, a.h);
    } else placeholder(ctx, 'arm cam offline', ARM);
    // Panel separators + labels so the model knows which view is which.
    ctx.fillStyle = '#333';
    ctx.fillRect(SCR.x - 1, 0, 2, COMPOSITE.height);
    ctx.fillRect(ARM.x - 1, 0, 2, COMPOSITE.height);
    label(ctx, 'YOU', CAM);
    label(ctx, 'SCREEN', SCR);
    label(ctx, "CLAMP'S EYE", ARM);
    // Safety: never let one stuck write() stall the video forever.
    if (this.writing && now - this.writeStarted > 500) this.writing = false;
    if (this.writer && !this.writing && src instanceof VideoFrame) {
      this.writing = true;
      this.writeStarted = now;
      const out = new VideoFrame(this.canvas as OffscreenCanvas, { timestamp: src.timestamp });
      void this.writer
        .write(out)
        .catch(() => out.close())
        .finally(() => {
          this.writing = false;
        });
    }
  }

  private screenFrame(src: VideoFrame | HTMLVideoElement, now: number) {
    if (now - this.lastScreen < 1000 / COMPOSITE.fps - 4) return;
    const { w, h } = sourceSize(src);
    if (!w || !h) return;
    this.lastScreen = now;
    const ctx = this.screenCtx;
    ctx.fillStyle = '#111';
    ctx.fillRect(0, 0, SCR.w, SCR.h);
    const r = fit(w, h, { x: 0, y: 0, w: SCR.w, h: SCR.h });
    ctx.drawImage(src, r.x, r.y, r.w, r.h);
    this.hasScreen = true;
  }

  /** Must run inside a click handler (getDisplayMedia user-activation rule). */
  async shareScreen(onEnded: () => void): Promise<boolean> {
    if (this.screenTrack) return true;
    const stream = await navigator.mediaDevices.getDisplayMedia({
      video: { frameRate: { ideal: 5, max: 10 }, width: { ideal: 1280 }, displaySurface: 'monitor' },
      audio: false,
      // Chrome hints: offer whole screens first, don't offer this tab.
      selfBrowserSurface: 'exclude',
      surfaceSwitching: 'include',
      monitorTypeSurfaces: 'include',
    } as DisplayMediaStreamOptions);
    const [track] = stream.getVideoTracks();
    if (!track) return false;
    this.screenTrack = track;
    this.screenVideo.srcObject = stream;
    if (!insertableStreams) void this.screenVideo.play().catch(() => undefined);
    this.stopScreenPump = pumpFrames(track, this.screenVideo, (f, now) => this.screenFrame(f, now));
    track.addEventListener('ended', () => {
      this.stopScreen();
      onEnded();
    });
    return true;
  }

  stopScreen() {
    this.stopScreenPump?.();
    this.stopScreenPump = undefined;
    this.screenTrack?.stop();
    this.screenTrack = undefined;
    this.screenVideo.srcObject = null;
    this.hasScreen = false;
  }
}

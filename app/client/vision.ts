// In-browser face signals (MediaPipe FaceLandmarker, GPU delegate, VIDEO mode).
// Emits contract §2 `vision` frames: immediately on any boolean change, else <= 5 Hz.
import { FaceLandmarker, FilesetResolver } from '@mediapipe/tasks-vision';
import type { FaceLandmarkerResult } from '@mediapipe/tasks-vision';

export interface VisionFrame {
  type: 'vision';
  t: number;
  face: boolean;
  headDown: boolean;
  yawn: boolean;
  lookingAway: boolean;
  /** Face centre in the camera image, -1 (image left) .. 1 (image right). Not mirrored. */
  faceX: number;
  /** -1 (image bottom) .. 1 (image top). */
  faceY: number;
}
export interface VisionDebug {
  pitch: number; // deg relative to calibrated neutral, negative = head down
  yaw: number; // deg relative to neutral
  jaw: number; // jawOpen blendshape 0..1
  eyesDown: number; // eyeLookDown avg 0..1
  box?: { x: number; y: number; w: number; h: number }; // normalized 0..1, unmirrored
  inferMs: number;
  hz: number;
  delegate: string;
}

const TH = {
  headDownDeg: -16, // pitch below neutral
  headDownEyesDeg: -7, // weaker pitch + eyes looking down (phone in lap)
  eyesDown: 0.55,
  awayDeg: 28, // |yaw| from neutral
  jawOpen: 0.55,
};
// Minimal debounce: asserting needs `on` ms of agreement, releasing needs `off` ms.
const HOLD: Record<'face' | 'headDown' | 'lookingAway' | 'yawn', { on: number; off: number }> = {
  face: { on: 0, off: 350 },
  headDown: { on: 90, off: 300 },
  lookingAway: { on: 90, off: 300 },
  yawn: { on: 450, off: 400 },
};
const MIN_INFER_GAP_MS = 45; // cap detection near 20 Hz
const MAX_SEND_GAP_MS = 200; // 5 Hz keep-alive / position updates

class Debounced {
  value = false;
  private since = 0;
  private pending = false;
  constructor(private hold: { on: number; off: number }) {}
  update(raw: boolean, now: number): boolean {
    if (raw === this.value) {
      this.pending = false;
      return this.value;
    }
    if (!this.pending) {
      this.pending = true;
      this.since = now;
    }
    if (now - this.since >= (raw ? this.hold.on : this.hold.off)) {
      this.value = raw;
      this.pending = false;
    }
    return this.value;
  }
}

function median(values: number[]) {
  const s = [...values].sort((a, b) => a - b);
  return s[Math.floor(s.length / 2)] ?? 0;
}

export class Vision {
  private landmarker?: FaceLandmarker;
  private loading?: Promise<void>;
  delegate = 'loading';
  private lastInfer = 0;
  private lastTs = 0;
  private lastSent = 0;
  private lastKey = '';
  private frameErrors = 0;
  private hzWindow: number[] = [];
  private flags = {
    face: new Debounced(HOLD.face),
    headDown: new Debounced(HOLD.headDown),
    lookingAway: new Debounced(HOLD.lookingAway),
    yawn: new Debounced(HOLD.yawn),
  };
  private calib: { pitch: number[]; yaw: number[] } = { pitch: [], yaw: [] };
  private neutral?: { pitch: number; yaw: number };
  private smoothX = 0;
  private smoothY = 0;

  constructor(
    private emit: (frame: VisionFrame) => void,
    private debug: (d: VisionDebug, frame: VisionFrame) => void,
  ) {}

  /** Start loading wasm + model immediately (page load). */
  load(): Promise<void> {
    this.loading ??= (async () => {
      const fileset = await FilesetResolver.forVisionTasks('/mediapipe/wasm');
      const options = (delegate: 'GPU' | 'CPU') => ({
        baseOptions: { modelAssetPath: '/models/face_landmarker.task', delegate },
        runningMode: 'VIDEO' as const,
        numFaces: 1,
        outputFaceBlendshapes: true,
        outputFacialTransformationMatrixes: true,
        minFaceDetectionConfidence: 0.5,
        minFacePresenceConfidence: 0.5,
        minTrackingConfidence: 0.5,
      });
      try {
        this.landmarker = await FaceLandmarker.createFromOptions(fileset, options('GPU'));
        this.delegate = 'GPU';
      } catch {
        this.landmarker = await FaceLandmarker.createFromOptions(fileset, options('CPU'));
        this.delegate = 'CPU';
      }
    })();
    return this.loading;
  }

  get ready() {
    return Boolean(this.landmarker);
  }

  /** Re-learn the neutral head pose over the next ~1 s of face frames. */
  recalibrate() {
    this.neutral = undefined;
    this.calib = { pitch: [], yaw: [] };
  }

  /** Feed a webcam frame (VideoFrame or <video>). Drops frames to cap CPU/GPU. */
  frame(src: VideoFrame | HTMLVideoElement, now: number, fallback?: HTMLVideoElement | null) {
    if (!this.landmarker || now - this.lastInfer < MIN_INFER_GAP_MS) return;
    this.lastInfer = now;
    const ts = Math.max(now, this.lastTs + 1); // MediaPipe needs strictly increasing timestamps
    this.lastTs = ts;
    // If VideoFrame input keeps failing on this GPU path, read the preview <video> instead.
    const input = this.frameErrors >= 5 && fallback ? fallback : src;
    let result: FaceLandmarkerResult;
    const t0 = performance.now();
    try {
      result = this.landmarker.detectForVideo(input, ts);
      if (input === src) this.frameErrors = 0;
    } catch (error) {
      if (input === src && ++this.frameErrors === 5)
        console.warn('[vision] VideoFrame input failing, using <video> fallback', error);
      return;
    }
    const inferMs = performance.now() - t0;
    this.hzWindow.push(now);
    while (this.hzWindow.length && now - this.hzWindow[0] > 1000) this.hzWindow.shift();
    this.process(result, now, inferMs);
  }

  private process(result: FaceLandmarkerResult, now: number, inferMs: number) {
    const landmarks = result.faceLandmarks[0];
    const rawFace = Boolean(landmarks?.length);
    let pitch = 0,
      yaw = 0,
      jaw = 0,
      eyesDown = 0;
    let box: VisionDebug['box'];
    if (rawFace) {
      let minX = 1,
        minY = 1,
        maxX = 0,
        maxY = 0;
      for (const p of landmarks) {
        if (p.x < minX) minX = p.x;
        if (p.x > maxX) maxX = p.x;
        if (p.y < minY) minY = p.y;
        if (p.y > maxY) maxY = p.y;
      }
      box = { x: minX, y: minY, w: maxX - minX, h: maxY - minY };
      const cx = (minX + maxX) / 2,
        cy = (minY + maxY) / 2;
      this.smoothX += (cx * 2 - 1 - this.smoothX) * 0.5;
      this.smoothY += (1 - cy * 2 - this.smoothY) * 0.5;
      const m = result.facialTransformationMatrixes?.[0]?.data;
      if (m && m.length >= 16) {
        // Column-major 4x4; third column = face forward axis in camera space (y up).
        const fx = m[8],
          fy = m[9],
          fz = m[10];
        pitch = (Math.asin(Math.max(-1, Math.min(1, fy))) * 180) / Math.PI;
        yaw = (Math.atan2(fx, fz) * 180) / Math.PI;
      }
      for (const c of result.faceBlendshapes?.[0]?.categories || []) {
        if (c.categoryName === 'jawOpen') jaw = c.score;
        else if (c.categoryName === 'eyeLookDownLeft' || c.categoryName === 'eyeLookDownRight')
          eyesDown += c.score / 2;
      }
      if (!this.neutral) {
        this.calib.pitch.push(pitch);
        this.calib.yaw.push(yaw);
        if (this.calib.pitch.length >= 15)
          this.neutral = { pitch: median(this.calib.pitch), yaw: median(this.calib.yaw) };
      }
      if (this.neutral) {
        pitch -= this.neutral.pitch;
        yaw -= this.neutral.yaw;
      } else {
        pitch = 0;
        yaw = 0;
      }
    }
    const face = this.flags.face.update(rawFace, now);
    const headDown = this.flags.headDown.update(
      rawFace && (pitch < TH.headDownDeg || (pitch < TH.headDownEyesDeg && eyesDown > TH.eyesDown)),
      now,
    );
    const lookingAway = this.flags.lookingAway.update(rawFace && Math.abs(yaw) > TH.awayDeg, now);
    const yawn = this.flags.yawn.update(rawFace && jaw > TH.jawOpen, now);
    const frame: VisionFrame = {
      type: 'vision',
      t: Date.now(),
      face,
      headDown: face && headDown,
      yawn: face && yawn,
      lookingAway: face && lookingAway,
      faceX: Math.round(this.smoothX * 100) / 100,
      faceY: Math.round(this.smoothY * 100) / 100,
    };
    const key = `${frame.face}${frame.headDown}${frame.yawn}${frame.lookingAway}`;
    if (key !== this.lastKey || now - this.lastSent >= MAX_SEND_GAP_MS) {
      this.lastKey = key;
      this.lastSent = now;
      this.emit(frame);
    }
    this.debug(
      { pitch, yaw, jaw, eyesDown, box, inferMs, hz: this.hzWindow.length, delegate: this.delegate },
      frame,
    );
  }
}

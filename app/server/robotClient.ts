// Robot service client (contract section 1). Keep-alive socket kept warm so a gesture
// POST never pays a TCP handshake. Never throws; never awaited on the director hot path.
import http from 'node:http';
import { robotHeader } from './controllerAuth.ts';

const base = new URL(process.env.ROBOT_URL || 'http://127.0.0.1:8799');
if (
  !['http://127.0.0.1:8799', 'http://127.0.0.1:8797', 'http://127.0.0.1:' + process.env.ROBOT_PORT].includes(
    base.origin,
  ) ||
  base.username ||
  base.password ||
  base.search ||
  base.hash ||
  base.pathname !== '/'
)
  throw new Error('Expected the configured loopback robot service');
const agent = new http.Agent({ keepAlive: true, keepAliveMsecs: 1000, maxSockets: 4, maxFreeSockets: 4 });
const epoch = () => performance.timeOrigin + performance.now();

export interface GestureResult {
  ok: boolean;
  ms: number; // round trip, t0 -> response
  acceptedMs?: number; // robot service's own accept latency
  error?: string;
}

function request(
  method: string,
  path: string,
  body?: unknown,
  timeoutMs = 400,
): Promise<Record<string, unknown>> {
  return new Promise((resolve, reject) => {
    const payload = body === undefined ? undefined : JSON.stringify(body);
    const req = http.request(
      {
        protocol: base.protocol,
        hostname: base.hostname,
        port: base.port,
        path,
        method,
        agent,
        headers: {
          Authorization: robotHeader(),
          ...(payload
            ? { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(payload) }
            : {}),
        },
        timeout: timeoutMs,
      },
      (res) => {
        const chunks: Buffer[] = [];
        res.on('data', (c: Buffer) => chunks.push(c));
        res.on('end', () => {
          let parsed: Record<string, unknown> = {};
          try {
            parsed = JSON.parse(Buffer.concat(chunks).toString() || '{}') as Record<string, unknown>;
          } catch {
            /* non-JSON */
          }
          if ((res.statusCode || 500) >= 400)
            reject(
              new Error(
                `HTTP ${res.statusCode}${typeof parsed.error === 'string' ? `: ${parsed.error.slice(0, 160)}` : ''}`,
              ),
            );
          else resolve(parsed);
        });
      },
    );
    req.setNoDelay(true);
    req.on('timeout', () => req.destroy(new Error('timeout')));
    req.on('error', reject);
    req.end(payload);
  });
}

export function gesture(name: string, t0 = epoch()): Promise<GestureResult> {
  return request('POST', '/gesture', { name, t0 }, 2000).then(
    (r) => ({
      ok: r.ok !== false,
      ms: epoch() - t0,
      acceptedMs: typeof r.accepted_ms === 'number' ? r.accepted_ms : undefined,
    }),
    (e: Error) => ({ ok: false, ms: epoch() - t0, error: e.message }),
  );
}

// LIVE DRIVE: one small relative move (user frame: +dx toward the user, +dy user's left, +dz up).
// Returns at RUA acceptance (~5 ms on the sim), not at motion end. Never throws.
export interface NudgeArgs {
  dx_mm: number;
  dy_mm: number;
  dz_mm: number;
  yaw_deg?: number;
  grip?: 'open' | 'close';
}
export function nudge(args: NudgeArgs): Promise<Record<string, unknown>> {
  return request('POST', '/nudge', args, 2000).catch((e: Error) => ({ ok: false, error: e.message }));
}
export function home(): Promise<Record<string, unknown>> {
  return request('POST', '/home', {}, 2000).catch((e: Error) => ({ ok: false, error: e.message }));
}
// Taught spots: record the gripper's current position under a name (PICK, HANDOFF, ...).
export function teach(name: string): Promise<Record<string, unknown>> {
  return request('POST', '/teach', { name }, 2000).catch((e: Error) => ({ ok: false, error: e.message }));
}

// Coalesced face-follow: one request in flight, only the latest target matters.
let lookInFlight = false;
let lookNext: { x: number; y: number } | undefined;
export function look(x: number, y: number) {
  lookNext = { x, y };
  if (lookInFlight) return;
  const send = () => {
    const target = lookNext;
    lookNext = undefined;
    if (!target) {
      lookInFlight = false;
      return;
    }
    lookInFlight = true;
    request('POST', '/look', target, 300)
      .catch(() => undefined)
      .finally(send);
  };
  send();
}

// Arm camera frames: own keep-alive agent so frame polling never queues behind gestures.
const cameraAgent = new http.Agent({
  keepAlive: true,
  keepAliveMsecs: 1000,
  maxSockets: 2,
  maxFreeSockets: 2,
});
export function cameraJpeg(timeoutMs = 1500): Promise<{ bytes: Buffer; frameAgeMs?: string }> {
  return new Promise((resolve, reject) => {
    const req = http.request(
      {
        protocol: base.protocol,
        hostname: base.hostname,
        port: base.port,
        path: '/camera.jpg',
        method: 'GET',
        agent: cameraAgent,
        headers: { Authorization: robotHeader() },
        timeout: timeoutMs,
      },
      (res) => {
        const chunks: Buffer[] = [];
        res.on('data', (c: Buffer) => chunks.push(c));
        res.on('error', reject);
        res.on('end', () => {
          if ((res.statusCode || 500) >= 400) return reject(new Error(`HTTP ${res.statusCode}`));
          const age = res.headers['x-frame-age-ms'];
          resolve({ bytes: Buffer.concat(chunks), frameAgeMs: typeof age === 'string' ? age : undefined });
        });
      },
    );
    req.setNoDelay(true);
    req.on('timeout', () => req.destroy(new Error('timeout')));
    req.on('error', reject);
    req.end();
  });
}

// HELP mode: RUA agent task. The robot service returns when the task ends, so this uses its
// own agent and a long timeout (never blocks gesture sockets).
const taskAgent = new http.Agent({ keepAlive: true, maxSockets: 1 });
export interface TaskResult {
  ok: boolean;
  summary?: string;
  run_ms?: number;
  steps?: number;
}
export function task(
  instruction: string,
  t0 = epoch(),
  timeoutMs = 240000,
  item?: string,
): Promise<TaskResult> {
  return new Promise((resolve, reject) => {
    // item (e.g. MED_A, snack) lets the robot service route PICK-spot props straight to pick_and_place.
    const payload = JSON.stringify(item ? { instruction, t0, item } : { instruction, t0 });
    const req = http.request(
      {
        protocol: base.protocol,
        hostname: base.hostname,
        port: base.port,
        path: '/task',
        method: 'POST',
        agent: taskAgent,
        headers: {
          Authorization: robotHeader(),
          'Content-Type': 'application/json',
          'Content-Length': Buffer.byteLength(payload),
        },
        timeout: timeoutMs,
      },
      (res) => {
        const chunks: Buffer[] = [];
        res.on('data', (c: Buffer) => chunks.push(c));
        res.on('end', () => {
          let v: Record<string, unknown> = {};
          try {
            v = JSON.parse(Buffer.concat(chunks).toString() || '{}') as Record<string, unknown>;
          } catch {
            /* non-JSON */
          }
          const ok = (res.statusCode || 500) < 400 && v.ok !== false;
          resolve({
            ok,
            summary:
              typeof v.summary === 'string'
                ? v.summary.slice(0, 400)
                : typeof v.error === 'string'
                  ? v.error.slice(0, 400)
                  : ok
                    ? undefined
                    : `HTTP ${res.statusCode}`,
            run_ms: typeof v.run_ms === 'number' ? v.run_ms : undefined,
            steps: typeof v.steps === 'number' ? v.steps : undefined,
          });
        });
      },
    );
    req.on('timeout', () => req.destroy(new Error('timeout')));
    req.on('error', reject);
    req.end(payload);
  });
}

export function cancelLook() {
  lookNext = undefined;
}

export function stop(): Promise<{ ok: boolean; ms: number; error?: string }> {
  const t0 = epoch();
  return request('POST', '/stop', {}, 1500).then(
    (r) => ({ ok: r.ok !== false, ms: epoch() - t0 }),
    (e: Error) => ({ ok: false, ms: epoch() - t0, error: e.message }),
  );
}

let healthy = false;
export function robotHealthy() {
  return healthy;
}
// Keep the socket warm (and know whether the service is up) without blocking anything.
export function startRobotWarmup(intervalMs = 2000) {
  const tick = () =>
    request('GET', '/health', undefined, 500).then(
      () => (healthy = true),
      () => (healthy = false),
    );
  void tick();
  const timer = setInterval(() => void tick(), intervalMs);
  timer.unref();
  return () => clearInterval(timer);
}

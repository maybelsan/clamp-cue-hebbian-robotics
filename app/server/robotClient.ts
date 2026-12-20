// Robot service client (contract section 1). Keep-alive socket kept warm so a gesture
// POST never pays a TCP handshake. Never throws; never awaited on the director hot path.
import http from 'node:http';

const base = new URL(process.env.ROBOT_URL || 'http://127.0.0.1:8799');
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
        headers: payload
          ? { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(payload) }
          : {},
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
          if ((res.statusCode || 500) >= 400) reject(new Error(`HTTP ${res.statusCode}`));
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

export function stop() {
  return request('POST', '/stop', {}).catch(() => undefined);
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

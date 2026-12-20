import { createFocusHelper } from './signals.ts';
import { isOperator } from './controllerAuth.ts';
import http from 'node:http';
import { randomBytes, timingSafeEqual } from 'node:crypto';
import { WebSocketServer, WebSocket } from 'ws';
import type { Settings } from './config.ts';
import type { Gateway } from './openai.ts';
import { MODEL, record, sessionConfiguration } from './protocol.ts';
import type { Mode } from '../shared/types.ts';
import { SampleError, publicError } from './errors.ts';
import { LiveSession } from './session.ts';
import { barks, director, latencyStats, tuning, waitForBarks } from './director.ts';
import type { BuddyState } from './director.ts';
import * as robot from './robotClient.ts';
import { createReadStream } from 'node:fs';
import { stat } from 'node:fs/promises';
import { extname } from 'node:path';

// HELP mode: tools run through Responses delegation, whatever mode the client asked for.
const delegationMode = (requested: unknown): Mode =>
  process.env.BUDDY_DELEGATION === 'client' && requested === 'client' ? 'client' : 'responses';
const BUDDY_STATES = new Set(['working', 'distracted_app', 'phone', 'away', 'sleepy', 'back_to_work']);
const AUDIO_TYPES: Record<string, string> = {
  '.mp3': 'audio/mpeg',
  '.wav': 'audio/wav',
  '.pcm': 'application/octet-stream',
  '.ogg': 'audio/ogg',
  '.opus': 'audio/ogg',
};
const epoch = () => performance.timeOrigin + performance.now();

interface Owner {
  csrf: string;
  expires: number;
  operations: Set<string>;
  current?: { operation: string; session: LiveSession };
}
const COOKIE = 'live_console';
const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;

function equal(a: string, b: string) {
  const aa = Buffer.from(a),
    bb = Buffer.from(b);
  return aa.length === bb.length && timingSafeEqual(aa, bb);
}
function cookie(req: http.IncomingMessage) {
  return (
    (req.headers.cookie || '')
      .split(';')
      .map((p) => p.trim())
      .find((p) => p.startsWith(`${COOKIE}=`))
      ?.slice(COOKIE.length + 1) || ''
  );
}
function json(res: http.ServerResponse, status: number, body: unknown) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
  res.end(JSON.stringify(body));
}
function body(req: http.IncomingMessage): Promise<Record<string, unknown>> {
  if (req.headers['content-type']?.split(';')[0] !== 'application/json')
    throw new SampleError(415, 'json_required', 'This endpoint accepts JSON only.');
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks: Buffer[] = [];
    const fail = (error: Error) => {
      req.off('data', data);
      req.off('end', end);
      req.off('error', fail);
      reject(error);
    };
    const data = (chunk: Buffer) => {
      size += chunk.length;
      if (size > 128 * 1024) {
        req.pause();
        fail(new SampleError(413, 'body_too_large', 'Request exceeds 128 KiB.'));
      } else chunks.push(chunk);
    };
    const end = () => {
      req.off('error', fail);
      try {
        const parsed: unknown = JSON.parse(Buffer.concat(chunks).toString());
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error();
        resolve(parsed as Record<string, unknown>);
      } catch {
        reject(new SampleError(400, 'invalid_json', 'Expected one JSON object.'));
      }
    };
    req.on('data', data);
    req.once('end', end);
    req.once('error', fail);
  });
}

export function createHttpApp(
  settings: Settings,
  gateway: Gateway,
  fallback: http.RequestListener = (_req, res) => {
    res.writeHead(404);
    res.end('Not found');
  },
) {
  const focusHelper = createFocusHelper();
  const owners = new Map<string, Owner>();
  const sessions = new Map<string, LiveSession>();
  let active: LiveSession | undefined;
  let starts: number[] = [];
  let prepares: number[] = [];
  const tickets = new Map<string, { owner: string; operationId: string; mode: Mode; expires: number }>();
  const instantConnect = process.env.BUDDY_INSTANT_CONNECT === '1';
  let shuttingDown = false;
  const gc = setInterval(() => {
    for (const [id, owner] of owners) if (owner.expires < Date.now() && !owner.current) owners.delete(id);
  }, 60000);
  gc.unref();
  const expectedHost = new URL(settings.origin).host;
  const guard = (req: http.IncomingMessage, mutation = false) => {
    if (
      req.headers.host !== expectedHost ||
      !['127.0.0.1', '::ffff:127.0.0.1'].includes(req.socket.remoteAddress || '')
    )
      throw new SampleError(421, 'local_only', `Open this local sample at ${settings.origin}.`);
    const origin = req.headers.origin;
    if (
      (origin && origin !== settings.origin) ||
      (mutation && origin !== settings.origin) ||
      req.headers['sec-fetch-site'] === 'cross-site'
    )
      throw new SampleError(403, 'origin_rejected', 'Cross-origin access is not allowed.');
  };
  const ownerFor = (req: http.IncomingMessage) => {
    const id = cookie(req),
      owner = owners.get(id);
    if (!owner || owner.expires < Date.now())
      throw new SampleError(
        401,
        'console_expired',
        'This console session expired.',
        'Reload the page to start a new local console session.',
      );
    owner.expires = Date.now() + 30 * 60000;
    return { id, owner };
  };
  const server = http.createServer(async (req, res) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('X-Frame-Options', 'DENY');
    res.setHeader('Referrer-Policy', 'no-referrer');
    res.setHeader('Cross-Origin-Resource-Policy', 'same-origin');
    res.setHeader(
      'Permissions-Policy',
      process.env.GATEKEEP_DESK === '1'
        ? 'microphone=(self "http://127.0.0.1:8081"), camera=(self "http://127.0.0.1:8081"), display-capture=(self), geolocation=(), payment=(), speaker-selection=(self)'
        : 'microphone=(self), camera=(self), display-capture=(self), geolocation=(), payment=(), speaker-selection=(self)',
    );
    res.setHeader('Cache-Control', 'no-store');
    try {
      guard(req);
      if (!isOperator(req.headers.authorization)) {
        res.writeHead(401, { 'WWW-Authenticate': 'Basic realm="Desk Buddy"' });
        res.end('Operator sign-in required.');
        return;
      }
      const url = new URL(req.url || '/', settings.origin);
      if (req.method === 'GET' && url.pathname.startsWith('/barks/')) {
        const id = decodeURIComponent(url.pathname.slice('/barks/'.length));
        const valid = /^[\w.-]{1,128}$/.test(id);
        const bytes = valid ? barks?.barkBytes?.(id) : undefined;
        if (bytes) {
          res.writeHead(200, {
            'Content-Type': 'audio/wav',
            'Content-Length': bytes.length,
            'Cache-Control': 'no-cache',
          });
          res.end(bytes);
          return;
        }
        const file = valid ? barks?.barkFilePath(id) : undefined;
        const info = file ? await stat(file).catch(() => undefined) : undefined;
        if (!file || !info?.isFile()) throw new SampleError(404, 'not_found', 'Unknown bark.');
        res.writeHead(200, {
          'Content-Type': AUDIO_TYPES[extname(file).toLowerCase()] || 'application/octet-stream',
          'Content-Length': info.size,
          'Cache-Control': 'no-cache',
        });
        createReadStream(file)
          .on('error', () => res.destroy())
          .pipe(res);
        return;
      }
      if (!url.pathname.startsWith('/api/')) {
        fallback(req, res);
        return;
      }
      // Arm camera proxy; a cache-busting query string is tolerated here.
      if (req.method === 'GET' && url.pathname === '/api/armcam.jpg') {
        let frame: Awaited<ReturnType<typeof robot.cameraJpeg>>;
        try {
          frame = await robot.cameraJpeg();
        } catch {
          throw new SampleError(503, 'armcam_unavailable', 'Robot camera is unavailable.');
        }
        res.writeHead(200, {
          'Content-Type': 'image/jpeg',
          'Content-Length': frame.bytes.length,
          'Cache-Control': 'no-store',
          ...(frame.frameAgeMs ? { 'X-Frame-Age-Ms': frame.frameAgeMs } : {}),
        });
        res.end(frame.bytes);
        return;
      }
      if (url.search) throw new SampleError(400, 'unexpected_query', 'Unexpected query parameters.');
      if (req.method === 'GET' && url.pathname === '/api/barks') {
        const manifest = await waitForBarks();
        if (!manifest) throw new SampleError(503, 'barks_unavailable', 'Barks are not ready.');
        json(res, 200, {
          format: manifest.format,
          barks: manifest.barks.map(({ id, state, text, ms }) => ({ id, state, text, ms })),
        });
        return;
      }
      if (req.method === 'GET' && url.pathname === '/api/latency') {
        json(res, 200, { state: director.state, tuning, hops: latencyStats() });
        return;
      }
      if (req.method === 'POST' && url.pathname === '/api/director/pause') {
        guard(req, true);
        const payload = await body(req);
        const secs = Math.min(1800, Math.max(0, Number(payload.seconds) || 120));
        json(res, 200, { ok: true, pausedMs: director.pause(secs * 1000) });
        return;
      }
      if (req.method === 'POST' && url.pathname === '/api/director/trigger') {
        guard(req, true);
        const payload = await body(req);
        if (typeof payload.state !== 'string' || !BUDDY_STATES.has(payload.state))
          throw new SampleError(400, 'invalid_state', 'Unknown director state.');
        director.force(payload.state as BuddyState);
        json(res, 200, { ok: true, state: director.state });
        return;
      }
      if (req.method === 'GET' && url.pathname === '/api/config') {
        let id = cookie(req),
          owner = owners.get(id);
        if (!owner || owner.expires < Date.now()) {
          if (owners.size >= 128)
            throw new SampleError(
              503,
              'console_limit',
              'Too many local console sessions. Restart the server.',
            );
          id = randomBytes(32).toString('hex');
          owner = {
            csrf: randomBytes(32).toString('hex'),
            expires: Date.now() + 30 * 60000,
            operations: new Set(),
          };
          owners.set(id, owner);
        }
        res.setHeader('Set-Cookie', `${COOKIE}=${id}; HttpOnly; SameSite=Strict; Path=/api; Max-Age=1800`);
        json(res, 200, {
          csrf: owner.csrf,
          configured: Boolean(settings.apiKey),
          deskMode: process.env.GATEKEEP_DESK === '1',
          model: MODEL,
          backendModel: settings.backendModel,
          maxSessionSeconds: settings.maxSessionSeconds,
          warp: true,
          instantConnect,
          nudgePath: tuning.nudgePath,
        });
        return;
      }
      if (req.method === 'GET' && url.pathname === '/api/focus-helper') {
        json(res, 200, focusHelper.status(cookie(req)));
        return;
      }
      if (req.method !== 'POST') throw new SampleError(405, 'method_not_allowed', 'Method not allowed.');
      guard(req, true);
      const { id, owner } = ownerFor(req);
      const csrf = req.headers['x-console-csrf'];
      if (typeof csrf !== 'string' || !equal(csrf, owner.csrf))
        throw new SampleError(
          403,
          'csrf_rejected',
          'Console verification failed.',
          'Reload the page and try again.',
        );
      const payload = await body(req);
      if (url.pathname === '/api/focus-helper') {
        if (Object.keys(payload).length !== 1 || typeof payload.enabled !== 'boolean')
          throw new SampleError(400, 'invalid_focus', 'Expected a single enabled flag.');
        if (shuttingDown) throw new SampleError(503, 'closing', 'Console is closing.');
        json(res, 200, focusHelper.set(id, payload.enabled));
        return;
      }
      if (url.pathname === '/api/sessions/close') {
        if (
          Object.keys(payload).join(',') !== 'operationId' ||
          typeof payload.operationId !== 'string' ||
          !uuid.test(payload.operationId)
        )
          throw new SampleError(400, 'invalid_operation', 'A valid operationId is required.');
        if (!owner.current || owner.current.operation !== payload.operationId) {
          owner.operations.add(payload.operationId);
          if (owner.operations.size > 32) owner.operations.delete(owner.operations.values().next().value!);
          json(res, 200, { type: 'cancelled' });
          return;
        }
        if (owner.current.session.rejectedBeforeCreation) {
          json(res, 200, { type: 'cancelled' });
          return;
        }
        const session = owner.current.session;
        session.cancelStart();
        const result = await session.stop('Stop requested');
        json(res, 200, session.rejectedBeforeCreation ? { type: 'cancelled' } : result);
        return;
      }
      if (url.pathname === '/api/connections') {
        if (!instantConnect) throw new SampleError(404, 'not_found', 'Instant Connect is off.');
        if (
          !['mode,operationId,sdp', 'dcid,mode,operationId,sdp'].includes(
            Object.keys(payload).sort().join(','),
          ) ||
          (payload.dcid !== undefined &&
            (!Number.isInteger(payload.dcid) ||
              (payload.dcid as number) < 0 ||
              (payload.dcid as number) > 65534)) ||
          !['responses', 'client'].includes(String(payload.mode)) ||
          typeof payload.sdp !== 'string' ||
          !payload.sdp.startsWith('v=0') ||
          typeof payload.operationId !== 'string' ||
          !uuid.test(payload.operationId)
        )
          throw new SampleError(
            400,
            'invalid_connection_request',
            'Expected a mode, operationId, and SDP offer.',
          );
        if (!settings.apiKey) throw new SampleError(503, 'key_missing', 'The server has no OPENAI_API_KEY.');
        if (shuttingDown) throw new SampleError(503, 'shutting_down', 'The server is shutting down.');
        prepares = prepares.filter((time) => Date.now() - time < 60000);
        if (prepares.length >= 10)
          throw new SampleError(429, 'prepare_limit', 'Too many connection tickets. Wait one minute.');
        prepares.push(Date.now());
        const t0 = performance.now();
        const ticket = await gateway.connect(
          sessionConfiguration(delegationMode(payload.mode), settings.backendModel),
          payload.sdp,
          payload.dcid as number | undefined,
        );
        director.latency('live_ticket', performance.now() - t0);
        tickets.set(ticket.id, {
          owner: id,
          operationId: payload.operationId,
          mode: payload.mode as Mode,
          expires: (ticket.expires_at || Date.now() / 1000 + 300) * 1000,
        });
        for (const [key, value] of tickets)
          if (value.expires < Date.now() || tickets.size > 16) tickets.delete(key);
        res.writeHead(201, {
          'Content-Type': 'application/json; charset=utf-8',
          'Cache-Control': 'private, no-store',
        });
        res.end(JSON.stringify({ id: ticket.id, sdp: ticket.transport.sdp, expiresAt: ticket.expires_at }));
        return;
      }
      if (url.pathname === '/api/connections/attach') {
        const ticketId = typeof payload.ticket === 'string' ? payload.ticket : '';
        const sessionId = typeof payload.sessionId === 'string' ? payload.sessionId : '';
        const ticket = tickets.get(ticketId);
        if (
          Object.keys(payload).sort().join(',') !== 'operationId,sessionId,ticket' ||
          typeof payload.operationId !== 'string' ||
          !uuid.test(payload.operationId) ||
          !/^[\w-]{1,128}$/.test(sessionId) ||
          !ticket ||
          ticket.owner !== id ||
          ticket.operationId !== payload.operationId
        )
          throw new SampleError(
            400,
            'invalid_attach_request',
            'Expected a known ticket, operationId and sessionId.',
          );
        if (owner.operations.has(payload.operationId))
          throw new SampleError(409, 'duplicate_operation', 'This startup operation was already used.');
        if (active && !active.isTerminal)
          throw new SampleError(409, 'session_busy', 'This sample allows one active session at a time.');
        tickets.delete(ticketId);
        owner.operations.add(payload.operationId);
        if (owner.operations.size > 32) owner.operations.delete(owner.operations.values().next().value!);
        const session = new LiveSession(id, delegationMode(ticket.mode), settings, gateway);
        active = session;
        owner.current = { operation: payload.operationId, session };
        sessions.set(session.id, session);
        void session.done.then(() => {
          if (active === session) active = undefined;
          const timer = setTimeout(() => {
            sessions.delete(session.id);
            if (owner.current?.session === session) owner.current = undefined;
          }, 30000);
          timer.unref();
        });
        session.adopt(sessionId);
        json(res, 201, { id: session.id });
        return;
      }
      if (url.pathname !== '/api/sessions') throw new SampleError(404, 'not_found', 'Endpoint not found.');
      if (
        !['mode,operationId,sdp', 'dcid,mode,operationId,sdp'].includes(
          Object.keys(payload).sort().join(','),
        ) ||
        (payload.dcid !== undefined &&
          (!Number.isInteger(payload.dcid) ||
            (payload.dcid as number) < 0 ||
            (payload.dcid as number) > 65534)) ||
        !['responses', 'client'].includes(String(payload.mode)) ||
        typeof payload.sdp !== 'string' ||
        !payload.sdp.startsWith('v=0') ||
        payload.sdp.length < 32 ||
        typeof payload.operationId !== 'string' ||
        !uuid.test(payload.operationId)
      )
        throw new SampleError(
          400,
          'invalid_session_request',
          'Expected a mode, operationId, and complete SDP offer.',
        );
      if (!settings.apiKey)
        throw new SampleError(
          503,
          'key_missing',
          'The server has no OPENAI_API_KEY.',
          'Set it in the local .env file, then restart the server.',
        );
      if (shuttingDown) throw new SampleError(503, 'shutting_down', 'The server is shutting down.');
      if (owner.operations.has(payload.operationId))
        throw new SampleError(409, 'duplicate_operation', 'This startup operation was already used.');
      if (active && !active.isTerminal)
        throw new SampleError(
          409,
          'session_busy',
          'This sample allows one active session at a time.',
          'Stop the existing session before starting another.',
        );
      starts = starts.filter((time) => Date.now() - time < 60000);
      if (starts.length >= 6)
        throw new SampleError(
          429,
          'start_limit',
          'Too many session starts. Wait one minute before trying again.',
        );
      starts.push(Date.now());
      owner.operations.add(payload.operationId);
      if (owner.operations.size > 32) owner.operations.delete(owner.operations.values().next().value!);
      const session = new LiveSession(id, delegationMode(payload.mode), settings, gateway);
      active = session;
      owner.current = { operation: payload.operationId, session };
      sessions.set(session.id, session);
      // Keep creation under server ownership if the browser cancels its fetch.
      res.once('close', () => {
        if (!res.writableEnded) session.cancelStart();
      });
      void session.done.then(() => {
        if (active === session) active = undefined;
        // Retain the terminal receipt briefly for a concurrent stop request.
        const timer = setTimeout(() => {
          sessions.delete(session.id);
          if (owner.current?.session === session) owner.current = undefined;
        }, 30000);
        timer.unref();
      });
      const sdp = await session.start(payload.sdp, payload.dcid as number | undefined);
      if (!res.destroyed) json(res, 201, { id: session.id, sdp });
    } catch (error) {
      if (!res.destroyed && !res.headersSent) {
        const status = error instanceof SampleError ? error.status : 502;
        if (status === 413) res.setHeader('Connection', 'close');
        json(res, status, publicError(error));
      }
    }
  });
  server.requestTimeout = 30000;
  server.headersTimeout = 10000;
  server.keepAliveTimeout = 5000;
  const sockets = new WebSocketServer({ noServer: true, maxPayload: 1024, perMessageDeflate: false });
  // Always-on buddy channel (contract section 2): vision in, bark/director/latency out.
  const buddySockets = new WebSocketServer({ noServer: true, maxPayload: 1024, perMessageDeflate: false });
  const buddyClients = new Set<WebSocket>();
  director.setBrowserPresence(() => buddyClients.size > 0);
  director.setBroadcast((message) => {
    const frame = JSON.stringify(message);
    for (const ws of buddyClients) if (ws.readyState === WebSocket.OPEN) ws.send(frame);
  });
  const acceptBuddy = (ws: WebSocket) => {
    buddyClients.add(ws);
    ws.send(JSON.stringify(director.snapshot()));
    ws.on('message', (raw, isBinary) => {
      const received = epoch();
      if (isBinary) return;
      let value: Record<string, unknown>;
      try {
        value = record(JSON.parse(raw.toString()));
      } catch {
        return;
      }
      if (value.type === 'vision') director.onVision(value, received);
      else if (value.type === 'ping')
        ws.send(
          JSON.stringify({ type: 'pong', t: typeof value.t === 'number' ? value.t : 0, st: Date.now() }),
        );
      else if (value.type === 'live_sent' && typeof value.event_id === 'string')
        director.onLiveSent(value.event_id, value.ok === true);
      else if (value.type === 'trigger' && typeof value.state === 'string' && BUDDY_STATES.has(value.state))
        director.force(value.state as BuddyState);
    });
    ws.on('error', () => ws.close());
    ws.once('close', () => buddyClients.delete(ws));
  };
  server.on('upgrade', (req, socket, head) => {
    // Vite's HMR upgrade has its own handler and carries no application authority.
    if (!req.url?.startsWith('/api/')) return;
    try {
      guard(req, true);
      if (!isOperator(req.headers.authorization)) throw new Error('Operator required');
      const url = new URL(req.url, settings.origin);
      if (url.pathname === '/api/buddy' && !url.search) {
        buddySockets.handleUpgrade(req, socket, head, acceptBuddy);
        return;
      }
      if (url.pathname !== '/api/events' || [...url.searchParams.keys()].join(',') !== 'session')
        throw new Error();
      const { id } = ownerFor(req);
      const session = sessions.get(url.searchParams.get('session') || '');
      if (!session || session.owner !== id) throw new Error();
      sockets.handleUpgrade(req, socket, head, (ws) => {
        let unsubscribe: (() => void) | undefined;
        try {
          unsubscribe = session.subscribe((value) => {
            if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(value));
          });
        } catch {
          ws.close(1008, 'Session already connected');
          return;
        }
        ws.on('message', (raw) => {
          try {
            const value = record(JSON.parse(raw.toString()));
            if (Object.keys(value).join(',') !== 'type' || value.type !== 'heartbeat') throw new Error();
            session.beat();
          } catch {
            ws.close(1008, 'Only heartbeat messages are accepted');
          }
        });
        ws.on('error', () => ws.close());
        ws.once('close', () => unsubscribe?.());
        void session.done.then(() => {
          const timer = setTimeout(() => ws.close(1000, 'Session ended'), 250);
          timer.unref();
        });
      });
    } catch {
      socket.write('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');
      socket.destroy();
    }
  });
  return {
    server,
    async dispose() {
      shuttingDown = true;
      focusHelper.close();
      clearInterval(gc);
      await Promise.all(
        [...sessions.values()].filter((s) => !s.isTerminal).map((s) => s.stop('Server shutting down')),
      );
      for (const client of sockets.clients) client.close();
      sockets.close();
      for (const client of buddyClients) client.close();
      buddySockets.close();
    },
  };
}

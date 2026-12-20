// Always-on /api/buddy WebSocket (contract §2). Opened at page load, auto-reconnects.
// Barks are played synchronously inside onmessage: no awaits before playBark().
import { playBark } from './barks.ts';

export type BuddyMessage =
  | { type: 'bark'; id: string; state: string; text: string; t: number }
  | { type: 'director'; state: string; detail: string; t: number }
  | { type: 'latency'; hop: string; ms: number }
  | { type: 'pong'; t: number; st: number }
  /** Server asks the browser to forward a Live client event on the oai-events data channel. */
  | { type: 'live'; event: Record<string, unknown>; t?: number };

export interface BarkTiming {
  id: string;
  text: string;
  state: string;
  /** Server event t -> bark audio start, ms (same-machine epoch clocks; offset-corrected). */
  serverToStartMs: number;
  /** Message receive -> playBark() return, ms. */
  handleMs: number;
}

export interface BuddyHandlers {
  bark(msg: Extract<BuddyMessage, { type: 'bark' }>, timing: BarkTiming): void;
  director(msg: Extract<BuddyMessage, { type: 'director' }>): void;
  latency(msg: Extract<BuddyMessage, { type: 'latency' }>): void;
  /** Return the event_id sent on the data channel, or '' if Live is not connected. */
  live(event: Record<string, unknown>): string;
  rtt(ms: number): void;
  status(open: boolean): void;
}

export class BuddySocket {
  private socket?: WebSocket;
  private retry = 250;
  private pingTimer?: ReturnType<typeof setInterval>;
  private reconnectTimer?: ReturnType<typeof setTimeout>;
  private closed = false;
  /** server clock - client clock, ms (from pings). */
  offset = 0;
  constructor(private handlers: BuddyHandlers) {}

  connect() {
    if (this.closed) return;
    const url = new URL('/api/buddy', window.location.href);
    url.protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const socket = new WebSocket(url);
    this.socket = socket;
    socket.onopen = () => {
      this.retry = 250;
      this.handlers.status(true);
      this.ping();
      clearInterval(this.pingTimer);
      this.pingTimer = setInterval(() => this.ping(), 2000);
    };
    socket.onmessage = (event) => {
      const received = performance.now();
      if (typeof event.data !== 'string') return;
      let msg: BuddyMessage;
      try {
        msg = JSON.parse(event.data) as BuddyMessage;
      } catch {
        return;
      }
      if (msg.type === 'bark') {
        // Hot path: start audio first, then do bookkeeping.
        const startedPerf = playBark(msg.id);
        if (startedPerf < 0) {
          this.handlers.bark(msg, {
            id: msg.id,
            text: msg.text,
            state: msg.state,
            serverToStartMs: NaN,
            handleMs: NaN,
          });
          return;
        }
        const startedEpoch = performance.timeOrigin + startedPerf;
        this.handlers.bark(msg, {
          id: msg.id,
          text: msg.text,
          state: msg.state,
          serverToStartMs: startedEpoch + this.offset - msg.t,
          handleMs: startedPerf - received,
        });
      } else if (msg.type === 'director') this.handlers.director(msg);
      else if (msg.type === 'latency') this.handlers.latency(msg);
      else if (msg.type === 'live' && msg.event && typeof msg.event === 'object') {
        const eventId = this.handlers.live(msg.event);
        // Ack so the server can time the browser path (ws -> data channel).
        this.send({ type: 'live_sent', event_id: eventId, ok: Boolean(eventId), t: Date.now() });
      } else if (msg.type === 'pong') {
        const now = Date.now();
        const rtt = now - msg.t;
        if (typeof msg.st === 'number') this.offset = msg.st - (msg.t + rtt / 2);
        this.handlers.rtt(rtt);
      }
    };
    socket.onclose = () => {
      clearInterval(this.pingTimer);
      this.handlers.status(false);
      if (this.closed) return;
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = setTimeout(() => this.connect(), this.retry);
      this.retry = Math.min(2000, this.retry * 2);
    };
    socket.onerror = () => socket.close();
  }

  private ping() {
    this.send({ type: 'ping', t: Date.now() });
  }

  send(value: object): boolean {
    if (this.socket?.readyState !== WebSocket.OPEN) return false;
    // Skip if the socket is backed up; vision frames are superseded by the next one.
    if (this.socket.bufferedAmount > 4096) return false;
    this.socket.send(JSON.stringify(value));
    return true;
  }

  dispose() {
    this.closed = true;
    clearInterval(this.pingTimer);
    clearTimeout(this.reconnectTimer);
    this.socket?.close();
  }
}

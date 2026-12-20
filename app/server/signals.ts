// OS signals (contract section 5): spawns app/native/bin/buddy-signals once and parses its
// JSON lines. Falls back to lsappinfo/ioreg polling when the helper cannot run.
import { spawn, execFile } from 'node:child_process';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { createInterface } from 'node:readline';

export type Signal =
  | { type: 'front'; app: string; bundle: string; t: number }
  | { type: 'title'; app: string; title: string; t: number }
  | { type: 'idle'; sec: number; t: number };
export type SignalSink = (signal: Signal, receivedAt: number) => void;

const nativeDir = fileURLToPath(new URL('../native/', import.meta.url));
const binary = `${nativeDir}bin/buddy-signals`;
const epoch = () => performance.timeOrigin + performance.now();

function parse(line: string): Signal | undefined {
  try {
    const v = JSON.parse(line) as Record<string, unknown>;
    const t = typeof v.t === 'number' ? v.t : Date.now();
    if (v.type === 'front' && typeof v.app === 'string')
      return { type: 'front', app: v.app, bundle: typeof v.bundle === 'string' ? v.bundle : '', t };
    if (v.type === 'title' && typeof v.title === 'string')
      return { type: 'title', app: typeof v.app === 'string' ? v.app : '', title: v.title.slice(0, 300), t };
    if (v.type === 'idle' && typeof v.sec === 'number') return { type: 'idle', sec: v.sec, t };
  } catch {
    /* ignore malformed lines */
  }
  return undefined;
}

function build(): Promise<boolean> {
  return new Promise((resolve) => {
    execFile('/bin/sh', [`${nativeDir}build.sh`], { timeout: 60000 }, (error) => resolve(!error));
  });
}

export function startSignals(sink: SignalSink): () => void {
  let stopped = false;
  let child: ReturnType<typeof spawn> | undefined;
  let fallbackTimer: ReturnType<typeof setInterval> | undefined;
  let restarts = 0;

  const fallback = () => {
    if (fallbackTimer || stopped) return;
    console.warn('[signals] native helper unavailable; polling lsappinfo/ioreg at 2 Hz');
    let lastApp = '';
    let lastIdle = -10;
    fallbackTimer = setInterval(() => {
      execFile(
        '/usr/bin/lsappinfo',
        ['info', '-only', 'name', '-only', 'bundleid', '`front`'],
        { timeout: 400 },
        (e, out) => {
          if (e) return;
          const app = /"LSDisplayName"="([^"]*)"/.exec(out)?.[1] || /"name"="([^"]*)"/i.exec(out)?.[1] || '';
          const bundle = /"CFBundleIdentifier"="([^"]*)"/.exec(out)?.[1] || '';
          if (app && app !== lastApp) {
            lastApp = app;
            sink({ type: 'front', app, bundle, t: Date.now() }, epoch());
          }
        },
      );
      execFile(
        '/usr/sbin/ioreg',
        ['-c', 'IOHIDSystem', '-d', '4'],
        { timeout: 400, maxBuffer: 4 << 20 },
        (e, out) => {
          if (e) return;
          const ns = /"HIDIdleTime" = (\d+)/.exec(out)?.[1];
          if (!ns) return;
          const sec = Math.round(Number(ns) / 1e8) / 10;
          if (Math.abs(sec - lastIdle) >= 0.5) {
            lastIdle = sec;
            sink({ type: 'idle', sec, t: Date.now() }, epoch());
          }
        },
      );
    }, 500);
    fallbackTimer.unref();
  };

  const run = () => {
    if (stopped) return;
    try {
      child = spawn(binary, [], { stdio: ['pipe', 'pipe', 'ignore'] });
    } catch {
      fallback();
      return;
    }
    const lines = createInterface({ input: child.stdout! });
    lines.on('line', (line) => {
      const received = epoch();
      const signal = parse(line);
      if (signal) sink(signal, received);
    });
    child.once('error', () => fallback());
    child.once('exit', () => {
      child = undefined;
      if (stopped) return;
      if (++restarts > 3) fallback();
      else setTimeout(run, 500).unref();
    });
  };

  void (async () => {
    if (process.platform !== 'darwin') return;
    if (!existsSync(binary) && !(await build())) {
      fallback();
      return;
    }
    run();
  })();

  return () => {
    stopped = true;
    clearInterval(fallbackTimer);
    child?.kill();
  };
}

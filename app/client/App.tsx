import { useCallback, useEffect, useRef, useState } from 'react';
import type { ConsoleConfig } from '../shared/types.ts';
import { LiveConsole } from './LiveConsole.tsx';
import { FocusHelper } from './FocusHelper.tsx';
import './workspace.css';

const origin = 'http://127.0.0.1:8081';
const sections = [
  ['check', 'Box check'],
  ['focusPanel', 'Focus'],
  ['snacks', 'Lunch'],
  ['askDesk', 'Ask Clamp'],
  ['events', 'History'],
] as const;
interface Memory {
  online: boolean;
  pending: boolean;
  logged: boolean;
  focus: boolean;
  headline: string;
  reason: string;
}
export function App() {
  return new URLSearchParams(location.search).get('demo') === '1' ? <Presentation /> : <OperatorWorkspace />;
}

function Presentation() {
  const frame = useRef<HTMLIFrameElement>(null);
  const [offline, setOffline] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setOffline(true), 6000);
    function ready(event: MessageEvent) {
      if (
        event.origin === origin &&
        event.source === frame.current?.contentWindow &&
        event.data === 'tour-ready'
      ) {
        clearTimeout(timer);
        setOffline(false);
      }
    }
    window.addEventListener('message', ready);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('message', ready);
    };
  }, []);
  return (
    <>
      <a className="tour-return" href="/">
        ← Workspace
      </a>
      <iframe
        ref={frame}
        title="Clamp Cue guided demo"
        src={origin + '/#tour'}
        allow="autoplay"
        style={{
          position: 'fixed',
          inset: 0,
          width: '100%',
          height: '100%',
          border: 0,
          visibility: offline ? 'hidden' : 'visible',
        }}
      />
      {offline && (
        <main style={{ padding: '72px 5vw 5vw' }}>
          <h1>Clamp Cue</h1>
          <p>The interactive demo is unavailable. Watch the recorded simulation instead.</p>
          <video controls playsInline src="/Clamp-Cue.mp4" style={{ width: '100%', maxHeight: '70vh' }} />
        </main>
      )}
    </>
  );
}

function OperatorWorkspace() {
  const frame = useRef<HTMLIFrameElement>(null);
  const film = useRef<HTMLDialogElement>(null);
  const [state, setState] = useState<Memory>();
  const [config, setConfig] = useState<ConsoleConfig>();
  const [failed, setFailed] = useState(false);
  const [loads, setLoads] = useState(0);
  const [offline, setOffline] = useState(false);
  const send = useCallback(
    (message: object) => frame.current?.contentWindow?.postMessage(message, origin),
    [],
  );
  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/config', { signal: controller.signal, cache: 'no-store' })
      .then(async (r) => {
        if (!r.ok) throw Error();
        setConfig(await r.json());
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    let last = Date.now();
    function receive(event: MessageEvent) {
      if (event.origin !== origin || event.source !== frame.current?.contentWindow) return;
      const data = event.data;
      if (
        data?.type !== 'cue-state' ||
        typeof data.headline !== 'string' ||
        typeof data.reason !== 'string' ||
        ![data.online, data.pending, data.logged, data.focus].every((x) => typeof x === 'boolean')
      )
        return;
      last = Date.now();
      setOffline(false);
      setState({
        online: data.online,
        pending: data.pending,
        logged: data.logged,
        focus: data.focus,
        headline: data.headline.slice(0, 80),
        reason: data.reason.slice(0, 240),
      });
    }
    window.addEventListener('message', receive);
    send({ type: 'cue-sync' });
    const interval = setInterval(() => {
      if (Date.now() - last > 5500) setOffline(true);
      send({ type: 'cue-sync' });
    }, 2000);
    return () => {
      clearInterval(interval);
      window.removeEventListener('message', receive);
    };
  }, [loads, send]);
  const ready = !!state?.online && !offline;
  const relay = useCallback(
    (signal: 'down' | 'video' | 'work') => {
      if (ready && state?.focus && config?.deskMode) send({ type: 'cue-signal', signal });
    },
    [ready, state?.focus, config?.deskMode, send],
  );
  return (
    <div className="cue-shell">
      <header className="workspace-bar">
        <div className="cue-title">
          <svg viewBox="0 0 40 40" aria-hidden="true">
            <rect width="40" height="40" rx="13" fill="#d6fa76" />
            <path
              d="M27 9H16L8 20l8 11h11M27 14l5 6-5 6M15 20h8"
              fill="none"
              stroke="#123431"
              strokeWidth="3.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          Clamp Cue
        </div>
        <span className="device-state">
          {config?.deskMode
            ? 'Simulator mode'
            : config
              ? 'Operator mode · hardware possible'
              : 'Checking connection'}
        </span>
        <nav aria-label="Demos">
          {config?.deskMode && <a href="?demo=1">Guided demo</a>}
          <button onClick={() => film.current?.showModal()}>▶ Watch 1 min</button>
          <a href="https://clamp.johntan.blog/" target="_blank" rel="noopener noreferrer">
            Play challenge ↗
          </a>
        </nav>
      </header>
      <div className="workspace-columns">
        <section className="station" aria-label="Live workspace">
          <div className="cue-intro">
            <div className="cue-eyebrow">CLAMP / SO-101</div>
            <h1>Stay in the flow.</h1>
            <p>
              Share a window to preview it. Turn on app detection for local distraction reminders. Sharing
              alone won’t detect scrolling.
            </p>
            {config && (
              <p className="cue-privacy">
                {config.configured
                  ? 'Wake Clamp sends shared video and audio to OpenAI.'
                  : 'OpenAI voice is offline. Local focus reminders and the desk still work.'}{' '}
                {config.deskMode
                  ? 'The arm target is the simulator.'
                  : 'Live commands may move the arm. Keep the workspace clear.'}
              </p>
            )}
            {failed && <p role="alert">Console unavailable. Reload and sign in as operator.</p>}
          </div>
          {config?.deskMode && (
            <FocusHelper
              csrf={config.csrf}
              onCue={relay}
              ready={ready}
              pending={!!state?.pending}
              focus={ready && !!state?.focus}
            />
          )}
          <LiveConsole onCue={relay} />
        </section>
        <aside className="cue-desk" aria-label="Memory and desk simulation">
          <div className="desk-ribbon">
            <div>
              <strong>Desk memory</strong>
              <a href={origin} target="_blank" rel="noreferrer">
                Open separately ↗
              </a>
            </div>
            <p aria-live="polite">
              {!ready
                ? offline || state
                  ? 'Memory disconnected'
                  : 'Connecting to desk…'
                : (state.logged ? 'A confirmed' : state.pending ? 'A needs confirmation' : 'A unconfirmed') +
                  '  ·  ' +
                  (state.focus ? 'Focus on' : 'Focus off') +
                  '  ·  Simulation'}
            </p>
            <nav aria-label="Go to desk activity">
              {sections.map(([target, label]) => (
                <button
                  key={target}
                  disabled={!ready}
                  onClick={() => {
                    frame.current?.scrollIntoView({ block: 'nearest' });
                    send({ type: 'cue-jump', target });
                  }}
                >
                  {label}
                </button>
              ))}
            </nav>
          </div>
          {offline && (
            <div className="desk-error" role="alert">
              Start the desk with <code>bash integration/run.sh</code> from the project folder.{' '}
              <button
                onClick={() => {
                  setState(undefined);
                  setOffline(false);
                  setLoads((x) => x + 1);
                }}
              >
                Reconnect
              </button>
            </div>
          )}
          <iframe
            key={loads}
            ref={frame}
            title="Desk rehearsal"
            src={origin + '/#embed=1'}
            onLoad={() => send({ type: 'cue-sync' })}
            referrerPolicy="no-referrer"
            allow="camera http://127.0.0.1:8081; microphone http://127.0.0.1:8081"
          />
        </aside>
      </div>
      <dialog className="cue-film" ref={film} onClose={() => film.current?.querySelector('video')?.pause()}>
        <div>
          <strong>Clamp Cue · narrated simulation</strong>
          <button onClick={() => film.current?.close()}>Close</button>
        </div>
        <video
          controls
          playsInline
          preload="none"
          aria-label="One-minute demonstration with burned-in captions"
          src="/Clamp-Cue.mp4"
        />
      </dialog>
    </div>
  );
}

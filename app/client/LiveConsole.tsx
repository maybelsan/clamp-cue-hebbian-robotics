import { useEffect, useReducer, useRef, useState } from 'react';
import type { ConsoleConfig, ConsoleEvent, Phase } from '../shared/types.ts';
import { duckWhileBarking, preloadBarks, unlockAudio } from './barks.ts';
import { BuddySocket } from './buddy.ts';
import type { BarkTiming } from './buddy.ts';
import { Compositor, getCameraAndMic, isDriveHop, insertableStreams, pumpFrames } from './media.ts';
import { BrowserSession } from './session.ts';
import { emptyState, reduceEvent } from './state.ts';
import type { ViewState } from './state.ts';
import { Vision } from './vision.ts';
import type { VisionDebug, VisionFrame } from './vision.ts';

const STATE_LABEL: Record<string, string> = {
  working: 'Working. Suspiciously.',
  distracted_app: 'Distracted',
  phone: 'On the phone',
  away: 'Gone',
  sleepy: 'Falling asleep',
  back_to_work: 'Back to work',
};
const phaseLabels: Record<Phase, string> = {
  idle: 'Buddy asleep',
  connecting: 'Waking buddy…',
  live: 'Buddy is live',
  closing: 'Ending…',
  closed: 'Ended',
  incomplete: 'Ended (usage unconfirmed)',
  error: 'Error',
};
const VIDEO_NOTE_BOTH =
  "Video has three labelled panels: YOU (the caller's webcam, left), SCREEN (their screen, middle), CLAMP'S EYE (desk cam: a handheld overview camera of the desk and arm, right; not the arm's own wrist view). Use them to roast what they are doing. Don't announce this.";
const VIDEO_NOTE_CAM =
  "Video has three labelled panels: YOU (the caller's webcam, left), SCREEN (not shared yet, middle), CLAMP'S EYE (desk cam: a handheld overview camera of the desk and arm, right; not the arm's own wrist view). Don't announce this.";
function clock(seconds: number) {
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
}
type Notice = { message: string; action?: string; code?: string };
interface Hop {
  ms: number;
  at: number;
}

type FocusCue = 'down' | 'video' | 'work';
export function LiveConsole({ onCue }: { onCue?: (signal: FocusCue) => void }) {
  const [generation, reset] = useState(0);
  return <ConsoleSession key={generation} onCue={onCue} release={() => reset((g) => g + 1)} />;
}

function ConsoleSession({
  onCue,
  release,
}: {
  onCue: ((signal: FocusCue) => void) | undefined;
  release: () => void;
}) {
  const [enabled, setEnabled] = useState(false);
  const cue = useRef(onCue);
  useEffect(() => {
    cue.current = onCue;
  }, [onCue]);
  const compositePreview = useRef<HTMLVideoElement>(null);
  const [sharing, setSharing] = useState(false);

  const [config, setConfig] = useState<ConsoleConfig>();
  const [phase, setPhase] = useState<Phase>('idle');
  const [view, dispatch] = useReducer(
    (state: ViewState, action: ConsoleEvent | { type: 'reset' }) =>
      action.type === 'reset' ? emptyState() : reduceEvent(state, action),
    undefined,
    emptyState,
  );
  const [error, setError] = useState<Notice>();
  const [muted, setMuted] = useState(false);
  const [level, setLevel] = useState(0);
  const [blocked, setBlocked] = useState(false);
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [inputDevice, setInputDevice] = useState('');
  const [outputDevice, setOutputDevice] = useState('');
  const [startedAt, setStartedAt] = useState<number>();
  const [now, setNow] = useState(Date.now());
  // Buddy state
  const [wsOpen, setWsOpen] = useState(false);
  const [rtt, setRtt] = useState<number>();
  const [director, setDirector] = useState<{ state: string; detail: string; t: number }>();
  const [bark, setBark] = useState<BarkTiming & { at: number }>();
  const [hops, setHops] = useState<Record<string, Hop>>({});
  const [startup, setStartup] = useState<Record<string, number>>({});
  const [barksLoaded, setBarksLoaded] = useState<number | string>('loading');
  const [visionReady, setVisionReady] = useState('loading');
  const [camOn, setCamOn] = useState(false);
  const [screenOn, setScreenOn] = useState(false);
  const [vis, setVis] = useState<{ d: VisionDebug; f: VisionFrame }>();
  const [arm, setArm] = useState<{ online: boolean; age: number }>({ online: false, age: Infinity });

  const audio = useRef<HTMLAudioElement>(null);
  const preview = useRef<HTMLVideoElement>(null);
  const session = useRef<BrowserSession | undefined>(undefined);
  const buddy = useRef<BuddySocket | undefined>(undefined);
  const vision = useRef<Vision | undefined>(undefined);
  const compositor = useRef<Compositor | undefined>(undefined);
  const transcript = useRef<HTMLDivElement>(null);
  const audioSettings = useRef<HTMLDialogElement>(null);
  const visLatest = useRef<{ d: VisionDebug; f: VisionFrame } | undefined>(undefined);
  const active = ['connecting', 'live', 'closing'].includes(phase);
  const elapsed = startedAt ? Math.max(0, (now - startedAt) / 1000) : 0;

  const refreshDevices = () => {
    void navigator.mediaDevices
      ?.enumerateDevices()
      .then(setDevices)
      .catch(() => undefined);
  };

  // The screen picker can run on its own. The same compositor feeds voice after consent.
  const getCompositor = () => (compositor.current ??= new Compositor());
  useEffect(
    () => () => {
      compositor.current?.dispose();
      compositor.current = undefined;
    },
    [],
  );
  useEffect(() => {
    if (!enabled) return;
    const comp = getCompositor();
    let alive = true;
    let previous: string | undefined;
    let interrupted = false;
    // 1. Director socket (always on).
    const socket = new BuddySocket({
      bark: (msg, timing) => {
        setBark({ ...timing, at: Date.now() });
        setDirector((d) => (d && d.t > msg.t ? d : { state: msg.state, detail: d?.detail || '', t: msg.t }));
      },
      director: ({ state, detail, t }) => {
        if (!alive) return;
        // Never relay window titles, instructions, reminders or manual test triggers.
        const forced = detail.startsWith('forced');
        setDirector({ state, detail: forced ? 'Simulated cue' : '', t });
        const changed = previous !== undefined && state !== previous;
        previous = state;
        if (forced) interrupted = false;
        if (!changed || forced || /^(help:|stop |reminder:)/.test(detail)) return;
        if (state === 'phone' || state === 'distracted_app') {
          interrupted = true;
          cue.current?.(state === 'phone' ? 'down' : 'video');
        } else if (state === 'back_to_work' && interrupted) {
          interrupted = false;
          cue.current?.('work');
        }
      },
      latency: (msg) => {
        if (isDriveHop(msg.hop)) compositor.current?.noteDrive();
        setHops((h) => ({ ...h, [msg.hop]: { ms: msg.ms, at: Date.now() } }));
      },
      live: (event) => session.current?.sendLiveEvent(event) || '',
      rtt: setRtt,
      status: (open) => {
        previous = undefined;
        interrupted = false;
        setWsOpen(open);
      },
    });
    buddy.current = socket;
    socket.connect();
    // 2. Barks (fetch + decode all AudioBuffers).
    void preloadBarks()
      .then((n) => alive && setBarksLoaded(n))
      .catch(() => alive && setBarksLoaded('failed'));
    // 3. Vision model (wasm + .task), GPU delegate.
    const v = new Vision(
      (frame) => socket.send(frame),
      (d, f) => {
        visLatest.current = { d, f };
      },
    );
    vision.current = v;
    void v
      .load()
      .then(() => alive && setVisionReady(v.delegate))
      .catch(() => alive && setVisionReady('failed'));
    // 4. Live session controller + config, then prewarm the WebRTC offer.
    const controller = new BrowserSession(audio.current!, {
      phase: (value) => {
        setPhase(value);
        if (value === 'live') refreshDevices();
      },
      event: (value) => {
        dispatch(value);
        if (value.type === 'ready') setStartedAt(value.startedAt);
        if (value.type === 'error')
          setError({ message: value.message, action: value.action, code: value.code });
      },
      error: (message, action, code) => setError({ message, action, code }),
      level: setLevel,
      playbackBlocked: setBlocked,
      mark: (name, ms) => setStartup((s) => ({ ...s, [name]: ms })),
    });
    session.current = controller;
    duckWhileBarking(audio.current, 0.3); // Live voice dips while a bark plays
    const configReady = fetch('/api/config', { credentials: 'same-origin', cache: 'no-store' }).then(
      async (response) => {
        if (!response.ok) throw new Error('Could not read the server configuration.');
        const value = (await response.json()) as ConsoleConfig;
        if (alive) setConfig(value);
        return value;
      },
    );
    configReady.catch((e: Error) => {
      if (alive) setError({ message: e.message, action: 'Start the local server, then reload this page.' });
    });
    // 5. Webcam + mic (one permission prompt), preview, vision + compositor frame pump.
    let stopPump: (() => void) | undefined;

    const media = getCameraAndMic().then((m) => {
      if (!alive) {
        m.camera?.getTracks().forEach((t) => t.stop());
        m.mic?.getTracks().forEach((t) => t.stop());
        return m;
      }
      if (m.error) setError({ message: m.error });
      const track = m.camera?.getVideoTracks()[0];
      if (track && preview.current) {
        preview.current.srcObject = m.camera!;
        void preview.current.play().catch(() => undefined);
        setCamOn(true);
        track.addEventListener(
          'ended',
          () => {
            if (alive) {
              setCamOn(false);
              stopPump?.();
            }
          },
          { once: true },
        );
        try {
          stopPump = pumpFrames(track, preview.current, (frame, t) => {
            v.frame(frame, t, preview.current);
            comp.camFrame(frame, t);
          });
        } catch {
          track.stop();
          setCamOn(false);
          setError({ message: 'Video preview unavailable. Open this page in Chrome.' });
        }
      }
      refreshDevices();
      return m;
    });
    void Promise.all([configReady.catch(() => undefined), media])
      .then(([cfg, m]) => {
        if (alive && cfg?.configured) void controller.prepare(cfg, m.mic);
        else m.mic?.getTracks().forEach((t) => t.stop());
      })
      .catch(() => undefined);
    // Throttle vision debug renders to 10 Hz.
    const visTimer = setInterval(() => {
      if (visLatest.current) setVis(visLatest.current);
      setArm({ online: comp.armOnline, age: comp.armAgeMs() });
    }, 100);
    navigator.mediaDevices?.addEventListener('devicechange', refreshDevices);
    return () => {
      alive = false;
      clearInterval(visTimer);
      stopPump?.();

      socket.dispose();
      controller.dispose();
      void media
        .then((m) => {
          m.camera?.getTracks().forEach((t) => t.stop());
          m.mic?.getTracks().forEach((t) => t.stop());
        })
        .catch(() => undefined);
      session.current = undefined;
      navigator.mediaDevices?.removeEventListener('devicechange', refreshDevices);
    };
  }, [enabled]);

  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  useEffect(() => {
    const pane = transcript.current;
    if (pane) pane.scrollTop = pane.scrollHeight;
  }, [view.transcript]);

  useEffect(() => {
    const player = compositePreview.current;
    const comp = compositor.current;
    if (!player || !comp) return;
    const track = camOn ? comp.track : comp.screenTrack;
    player.srcObject = track ? new MediaStream([track]) : null;
    return () => {
      player.srcObject = null;
    };
  }, [camOn, screenOn]);
  const stopSharing = () => {
    const comp = compositor.current;
    if (!comp) return;
    comp.stopScreen();
    setScreenOn(false);
    session.current?.setVideoTrack(comp.track, VIDEO_NOTE_CAM);
  };

  const shareScreen = () => {
    setError(undefined);
    const comp = getCompositor();
    setSharing(true);
    // getDisplayMedia must be called synchronously from the click.
    void comp
      .shareScreen(() => {
        setScreenOn(false);
        session.current?.setVideoTrack(comp.track, VIDEO_NOTE_CAM);
      })
      .then((ok) => {
        if (comp !== compositor.current) return comp.stopScreen();
        setScreenOn(ok);
        if (ok) session.current?.setVideoTrack(comp.track, VIDEO_NOTE_BOTH);
      })
      .catch(() =>
        setError({ message: 'Screen sharing cancelled or unavailable. Try Chrome and select a window.' }),
      )
      .finally(() => setSharing(false));
  };

  const start = () => {
    if (!config || !session.current) return;
    unlockAudio(); // first: autoplay unlock inside the user gesture

    vision.current?.recalibrate(); // user is looking at the screen right now
    setError(undefined);
    dispatch({ type: 'reset' });
    setMuted(false);
    setStartedAt(undefined);
    setStartup({});
    session.current.setVideoTrack(
      compositor.current?.track || null,
      compositor.current?.screenTrack ? VIDEO_NOTE_BOTH : VIDEO_NOTE_CAM,
    );
    void session.current.start(config, 'responses', inputDevice, outputDevice);
  };

  const d = vis?.d;
  const f = vis?.f;
  const dirState = director?.state;
  const freshHops = Object.entries(hops).sort(([a], [b]) => a.localeCompare(b));
  const barkAge = bark ? (now - bark.at) / 1000 : Infinity;

  return (
    <div className="app buddy-app">
      <header className="topbar">
        <div className="brand">
          <span>Clamp · SO-101</span>
          <h1>Clamp is here</h1>
        </div>
        <div className="buddy-chips">
          <span className={`chip ${wsOpen ? 'ok' : 'bad'}`}>Cues {wsOpen ? 'on' : 'off'}</span>
          <span className={`chip ${camOn ? 'ok' : 'bad'}`}>Camera {camOn ? 'on' : 'off'}</span>
          <span className={`chip ${screenOn ? 'ok' : 'warn'}`}>Screen {screenOn ? 'shared' : 'off'}</span>
          <span className={`chip ${typeof barksLoaded === 'number' && barksLoaded > 0 ? 'ok' : 'warn'}`}>
            Clips {enabled ? String(barksLoaded) : 'off'}
          </span>
          <span className={`chip ${visionReady === 'GPU' ? 'ok' : 'warn'}`}>
            Vision {enabled ? visionReady : 'off'}
          </span>
          <button
            className="secondary-button"
            onClick={() => {
              refreshDevices();
              audioSettings.current?.showModal();
            }}
          >
            Audio
          </button>
        </div>
      </header>

      <main className="buddy-grid">
        <section className="pane buddy-stage">
          <div className={`buddy-status state-${dirState || 'none'}`}>
            <small>Clamp · {phaseLabels[phase]}</small>
            <strong>
              {dirState
                ? STATE_LABEL[dirState] || dirState
                : enabled
                  ? 'Waiting for a focus cue…'
                  : screenOn
                    ? 'Screen preview'
                    : 'Ready when you are'}
            </strong>
            {director?.detail && <span>{director.detail}</span>}
          </div>
          <div className={`buddy-bark ${barkAge < 6 ? 'fresh' : ''}`} aria-live="polite">
            {bark ? `“${bark.text}”` : '…'}
          </div>
          <div aria-label="Live previews">
            <strong>
              {camOn
                ? 'You · Screen · Arm camera'
                : screenOn
                  ? 'Screen preview only'
                  : 'Choose what to share'}
            </strong>
            <video
              ref={compositePreview}
              aria-label="Clamp video preview"
              muted
              playsInline
              autoPlay
              hidden={!camOn && !screenOn}
              width="100%"
            />
            <p>
              {screenOn ? 'Screen shared' : 'Screen off'} ·{' '}
              {camOn && arm.online && arm.age < 1500 ? 'Arm camera online' : 'No fresh arm view'} ·{' '}
              {phase === 'live' ? 'Conversation live' : phaseLabels[phase]}
            </p>
          </div>
          {!enabled && (
            <p>
              Screen preview stays local until a live conversation. Enabling camera and mic also starts focus
              cues and checks the arm camera. Connected arms can move. Wake Clamp sends audio and video to
              OpenAI.
            </p>
          )}
          <div className="buddy-actions">
            <button
              className="secondary-button"
              disabled={sharing}
              onClick={screenOn ? stopSharing : shareScreen}
            >
              {screenOn ? 'Stop sharing' : sharing ? 'Choose a window…' : 'Share screen'}
            </button>
            {!enabled ? (
              <button className="primary-button big" onClick={() => setEnabled(true)}>
                Enable camera &amp; mic
              </button>
            ) : !active ? (
              <button className="primary-button big" disabled={!config?.configured} onClick={start}>
                Wake Clamp
              </button>
            ) : (
              <>
                {phase === 'live' && (
                  <button
                    className="secondary-button"
                    aria-pressed={muted}
                    onClick={() => {
                      session.current?.setMuted(!muted);
                      setMuted(!muted);
                    }}
                  >
                    {muted ? 'Unmute mic' : 'Mute mic'}
                  </button>
                )}
                {phase !== 'closing' && (
                  <button className="end-button" onClick={() => void session.current?.stop()}>
                    End conversation
                  </button>
                )}
              </>
            )}
            {enabled && !active && (
              <button className="secondary-button" onClick={release}>
                Stop camera, mic & screen
              </button>
            )}
            <button className="text-button" disabled={!camOn} onClick={() => vision.current?.recalibrate()}>
              Recalibrate face
            </button>
            {phase === 'live' && (
              <span className="mic-level" aria-label="Microphone input level">
                <i style={{ height: `${muted ? 3 : 3 + level * 17}px` }} />
                <i style={{ height: `${muted ? 3 : 5 + level * 22}px` }} />
                <i style={{ height: `${muted ? 3 : 3 + level * 14}px` }} />
              </span>
            )}
            {active && startedAt && (
              <time>
                {clock(elapsed)} / {clock(config?.maxSessionSeconds || 180)}
              </time>
            )}
          </div>
          <div className="buddy-cam" hidden={!camOn}>
            <div className="mirror">
              <video ref={preview} muted playsInline autoPlay />
              {d?.box && f?.face && (
                <i
                  className={`face-box ${f.headDown || f.lookingAway || f.yawn ? 'alert' : ''}`}
                  style={{
                    left: `${d.box.x * 100}%`,
                    top: `${d.box.y * 100}%`,
                    width: `${d.box.w * 100}%`,
                    height: `${d.box.h * 100}%`,
                  }}
                />
              )}
            </div>
            <div className="flags">
              <span className={f?.face ? 'on' : ''}>face</span>
              <span className={f?.headDown ? 'on' : ''}>head down</span>
              <span className={f?.lookingAway ? 'on' : ''}>looking away</span>
              <span className={f?.yawn ? 'on' : ''}>yawn</span>
            </div>
          </div>
          <details className="buddy-test" hidden={!enabled}>
            <summary>Simulate focus cues · may trigger connected arm</summary>
            <div>
              {Object.keys(STATE_LABEL).map((s) => (
                <button
                  key={s}
                  className="secondary-button"
                  onClick={() => {
                    unlockAudio();
                    buddy.current?.send({ type: 'trigger', state: s, t: Date.now() });
                  }}
                >
                  {s}
                </button>
              ))}
            </div>
          </details>
          {config && !config.configured && (
            <div className="notice error-notice">
              Voice offline. Screen preview works without OpenAI. Configure OPENAI_API_KEY in app/.env and
              restart for conversation.
            </div>
          )}
          {error && (
            <div className="notice error-notice" role="alert">
              <strong>{error.message}</strong>
              {error.action && <p>{error.action}</p>}
              {error.code && <code>{error.code}</code>}
            </div>
          )}
          {blocked && (
            <div className="notice playback-notice" role="alert">
              <p>Audio playback is blocked.</p>
              <button className="secondary-button" onClick={() => void session.current?.resumePlayback()}>
                Enable audio
              </button>
            </div>
          )}
        </section>

        <section className="pane buddy-side">
          <div className="pane-heading">
            <h2>Conversation</h2>
          </div>
          <div className="transcript buddy-transcript" ref={transcript} tabIndex={0}>
            {!view.transcript.length ? (
              <p className="empty-hint">
                {phase === 'live' ? 'Talk back. It can take it.' : 'Roasts and replies show up here.'}
              </p>
            ) : (
              view.transcript.map((t) => (
                <article className={`utterance ${t.role}`} key={t.id}>
                  <strong>{t.role === 'user' ? 'You' : 'Clamp'}</strong>
                  <p>{t.text}</p>
                </article>
              ))
            )}
          </div>
          <details className="latency-hud">
            <summary>Connection and timing</summary>
            <dl>
              <div>
                <dt>WS ping RTT</dt>
                <dd>{rtt === undefined ? '—' : `${rtt.toFixed(0)} ms`}</dd>
              </div>
              <div>
                <dt>Focus cue → voice clip</dt>
                <dd className={bark && bark.serverToStartMs > 200 ? 'slow' : ''}>
                  {!bark
                    ? '—'
                    : Number.isNaN(bark.serverToStartMs)
                      ? 'clip not loaded'
                      : `${bark.serverToStartMs.toFixed(1)} ms`}
                </dd>
              </div>
              <div>
                <dt>Voice clip playback delay</dt>
                <dd>{bark && !Number.isNaN(bark.handleMs) ? `${bark.handleMs.toFixed(2)} ms` : '—'}</dd>
              </div>
              <div>
                <dt>arm cam frame age</dt>
                <dd className={!arm.online || arm.age > 1500 ? 'slow' : ''}>
                  {arm.online
                    ? `${arm.age.toFixed(0)} ms`
                    : Number.isFinite(arm.age)
                      ? `offline (last ${(arm.age / 1000).toFixed(0)} s ago)`
                      : 'offline'}
                </dd>
              </div>
              <div>
                <dt>vision infer / rate</dt>
                <dd>
                  {d ? `${d.inferMs.toFixed(1)} ms · ${d.hz} Hz` : '—'}
                  {insertableStreams ? '' : ' (rVFC)'}
                </dd>
              </div>
              <div>
                <dt>head pitch / yaw / jaw</dt>
                <dd>{d ? `${d.pitch.toFixed(0)}° / ${d.yaw.toFixed(0)}° / ${d.jaw.toFixed(2)}` : '—'}</dd>
              </div>
              {freshHops.map(([hop, h]) => (
                <div key={hop}>
                  <dt>{hop}</dt>
                  <dd className={h.ms > 200 ? 'slow' : ''}>{h.ms.toFixed(1)} ms</dd>
                </div>
              ))}
              {Object.entries(startup).map(([name, ms]) => (
                <div key={`s-${name}`}>
                  <dt>click → {name}</dt>
                  <dd>{ms.toFixed(0)} ms</dd>
                </div>
              ))}
            </dl>
          </details>
        </section>
      </main>
      <audio ref={audio} autoPlay playsInline hidden />
      <dialog ref={audioSettings} className="settings-dialog" aria-labelledby="audio-title">
        <div className="dialog-heading">
          <h2 id="audio-title">Audio settings</h2>
          <button className="close-button" onClick={() => audioSettings.current?.close()} aria-label="Close">
            ×
          </button>
        </div>
        <label>
          Microphone
          <select value={inputDevice} disabled={active} onChange={(e) => setInputDevice(e.target.value)}>
            <option value="">System microphone</option>
            {devices
              .filter((dv) => dv.kind === 'audioinput' && dv.deviceId && dv.deviceId !== 'default')
              .map((dv, i) => (
                <option key={dv.deviceId} value={dv.deviceId}>
                  {dv.label || `Microphone ${i + 1}`}
                </option>
              ))}
          </select>
        </label>
        <label>
          Speaker (Live voice)
          <select value={outputDevice} disabled={active} onChange={(e) => setOutputDevice(e.target.value)}>
            <option value="">System speaker</option>
            {devices
              .filter((dv) => dv.kind === 'audiooutput' && dv.deviceId && dv.deviceId !== 'default')
              .map((dv, i) => (
                <option key={dv.deviceId} value={dv.deviceId}>
                  {dv.label || `Speaker ${i + 1}`}
                </option>
              ))}
          </select>
        </label>
        {active && <p className="hint">End the conversation to change devices.</p>}
      </dialog>
    </div>
  );
}

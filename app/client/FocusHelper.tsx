import { useEffect, useEffectEvent, useRef, useState } from 'react';
import './FocusHelper.css';

type Props = {
  csrf: string;
  onCue: (signal: 'work' | 'video') => void;
  ready: boolean;
  pending: boolean;
  focus: boolean;
};

type Watch = { enabled: boolean; distracted: boolean; available: boolean };
const endpoint = '/api/focus-helper';

function setWatching(enabled: boolean, csrf: string) {
  return fetch(endpoint, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Console-CSRF': csrf },
    body: JSON.stringify({ enabled }),
    keepalive: true,
  });
}

export function FocusHelper({ csrf, onCue, ready, pending, focus }: Props) {
  const [watch, setWatch] = useState<Watch>();
  const [busy, setBusy] = useState(false);
  const [spoken, setSpoken] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState(false);
  const [revision, refresh] = useState(0);
  const owned = useRef(false);
  const episode = useRef({ since: 0, sustained: false, sent: false });

  const sample = useEffectEvent((state: Watch) => {
    if (!state.enabled) owned.current = false;
    setWatch(state);
    setError(false);
    const event = episode.current;
    if (!ready || !state.enabled || !state.available) {
      episode.current = { since: 0, sustained: false, sent: false };
      setMessage('');
      return;
    }
    if (!state.distracted) {
      if (event.sent && focus) onCue('work');
      if (event.sustained)
        setMessage(pending ? 'Welcome back. Did you finish the check for A?' : 'Welcome back.');
      episode.current = { since: 0, sustained: false, sent: false };
      return;
    }
    if (event.sustained) return;
    const now = performance.now();
    if (!event.since) {
      event.since = now;
      setMessage('');
    }
    if (now - event.since < 5000) return;
    event.sustained = true;
    if (focus) {
      event.sent = true;
      onCue('video');
    }
    if (pending) return;
    const line = 'Eh, still scrolling? Back to work, lah!';
    setMessage(line);
    if (spoken && window.speechSynthesis && !speechSynthesis.speaking && !speechSynthesis.pending) {
      const voice = speechSynthesis.getVoices().find((v) => v.localService && /^en/i.test(v.lang));
      if (!voice) {
        setMessage(line + ' No local English voice available.');
        return;
      }
      const utterance = new SpeechSynthesisUtterance(line);
      utterance.voice = voice;
      speechSynthesis.speak(utterance);
    }
  });

  useEffect(() => {
    if (busy || !csrf) return;
    const controller = new AbortController();
    let timer: number | undefined;
    async function poll() {
      try {
        const response = await fetch(endpoint, { cache: 'no-store', signal: controller.signal });
        if (!response.ok) throw new Error();
        const state: Watch = await response.json();
        if (controller.signal.aborted) return;
        if (![state.enabled, state.available, state.distracted].every((x) => typeof x === 'boolean'))
          throw new Error();
        sample(state);
        if (state.enabled) timer = window.setTimeout(poll, 1500);
      } catch {
        if (controller.signal.aborted) return;
        setError(true);
        if (!episode.current.sustained) episode.current.since = 0;
        if (owned.current) timer = window.setTimeout(poll, 1500);
      }
    }
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [busy, csrf, revision]);

  useEffect(() => {
    const stop = () => {
      if (!owned.current) return;
      owned.current = false;
      void setWatching(false, csrf).catch(() => {});
    };
    window.addEventListener('pagehide', stop);
    return () => {
      window.removeEventListener('pagehide', stop);
      stop();
    };
  }, [csrf]);

  const enabled = watch?.enabled || owned.current;
  async function toggle() {
    setBusy(true);
    const next = !enabled;
    if (next) owned.current = true;
    try {
      const response = await setWatching(next, csrf);
      if (!response.ok) throw new Error();
      const updated: Watch = await response.json();
      owned.current = updated.enabled;
      setWatch(updated);
      if (!next) {
        if (episode.current.sent && focus) onCue('work');
        episode.current = { since: 0, sustained: false, sent: false };
        setMessage('');
        setSpoken(false);
      }
      setError(false);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="focus-helper" aria-label="Active app reminders">
      <div className="focus-actions">
        <button
          type="button"
          disabled={busy || !csrf || (!enabled && !watch?.available)}
          aria-pressed={enabled}
          onClick={toggle}
        >
          {enabled ? 'Stop watching' : 'Watch active app'}
        </button>
        {'speechSynthesis' in window && (
          <label>
            <input type="checkbox" checked={spoken} onChange={(e) => setSpoken(e.target.checked)} /> Speak
            reminders locally
          </label>
        )}
        {error && (
          <button type="button" onClick={() => refresh((n) => n + 1)}>
            Retry
          </button>
        )}
      </div>
      <p>
        Checks active apps and supported browser titles locally for YouTube, Reddit and X. Enable browser
        access on your Mac if prompted. Only focus cues reach the desk.
      </p>
      <strong role="status">
        {error
          ? 'Cannot verify watching status. Retry or stop the helper.'
          : enabled
            ? ready
              ? message || 'Watching active app'
              : 'Reminders paused until desk memory reconnects.'
            : watch && !watch.available
              ? 'App detection unavailable on this device.'
              : ''}
      </strong>
    </section>
  );
}

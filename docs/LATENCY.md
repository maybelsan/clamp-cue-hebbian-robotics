# Latency budget (measured 2026-12-20 ~12:45 SGT, real arm via RUA Cloud)

```mermaid
flowchart LR
  A[User slacks] -->|dwell 1.5–2.5 s<br/>by design| B[Trigger met]
  B -->|~135 ms est.<br/>frame + infer + 90 ms hold| C[Director]
  C -->|2.8 ms| D[Decide]
  D -->|~0 ms| E[Bark plays]
  D -->|114 ms accept| F[RUA Cloud]
  F -->|425 ms p50 / 608 p95| G[Arm visibly moves]
  D -->|1.7 s| H[gpt-live roast speech]
```

| Hop | p50 | p95 | Source |
| --- | --- | --- | --- |
| Dwell before trigger (phone / distracted / away) | 1500 / 2000 / 2500 ms | — | director thresholds (DEMO=1) |
| Face change → server | ~135 ms | — | estimate (35 ms frame + 10 ms infer + 90 ms hold) |
| Director decide | 2.8 ms | — | `/api/latency` decide |
| Bark start after decide | ~0 ms | — | pre-decoded AudioBuffer |
| Robot command accepted (cloud) | 114 ms | 274 ms | robot service log, n=9 |
| Arm first visible motion | 425 ms | 608 ms | robot service log, n=8 |
| Roast: nudge → Clamp's first words | 1.77 s | — | `live_text_sideband`, n=2 |
| Live nudge ack | 1.69 s | — | `live_nudge_ack_sideband` |
| Live session create / sideband attach | 2.8 s / 0.4 s | — | once per session |
| You stop talking → Clamp replies | not measured correctly yet | | `turn_gap` metric is wrong (per audio chunk) |

## Where 10× is (ranked)

1. **Dwell (1.5–2.5 s) is the biggest perceived delay.** Add a 300 ms "suspicion" beat: a glance gesture
   + "Eh…?" bark as soon as the signal starts, and commit the roast at the threshold. Perceived reaction
   goes from ~2 s to ~0.3 s.
2. **Roast speech 1.7 s → ~0.** Speculative roast: while dwell accumulates, generate the specific roast
   text (`gpt-6-luna` or Decisions) and pre-render it with `gpt-realtime-2.1-mini`; at commit, play it as a
   clip instantly. gpt-live stays for conversation and talk-back.
3. **Arm motion 425 ms.** Floor ≈ cloud round trip + profile accel cap (5 rad/s²). Pre-position into
   an "anticipation" pose during suspicion, so the committed gesture starts mid-motion; A/B an
   interactive job (saves cancel+resubmit ~20–40 ms).
4. **Live nudge path.** A/B `BUDDY_NUDGE_PATH=datachannel` (browser → OpenAI) vs sideband (server → OpenAI).
5. **Session start 2.8 s.** Instant Connect / prewarm (one-off; matters for the stage start).

## Re-measure (after HELP mode lands)

Fix `turn_gap` to count once per user turn (speech end → first new assistant item), then run a
scripted bench: N forced triggers per state via `POST /api/director/trigger`, plus 10 talk-back turns,
collecting `/api/latency`, robot `first motion` log lines and the session log into one table.

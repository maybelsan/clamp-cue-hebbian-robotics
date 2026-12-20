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

## Trace waterfall

Read-only end-to-end trace: joins the app session log (`app/.cache/sessions/*.jsonl`: say/hop/tool/react/state rows)
with the robot service stdout (`gesture X accepted` / `first motion` lines) by time, one ASCII waterfall per
voice command, fast-path command and watch-mode reaction, then p50/p90 per hop and share of the command chain.

```sh
node app/scripts/trace.mjs --since 30m          # waterfalls + summary
node app/scripts/trace.mjs --since 2h --json    # machine-readable (traces, stats, /api/latency, /health)
node app/scripts/trace.mjs --robot-log FILE     # override robot log (default: newest .output with the :8799 lines)
```

Hops: speech start/end (say rows), user_end>delegation, delegation>tool, tool_exec, robot accepted, first motion
(robot log), task done (robot_task), assistant first audio. Watch mode: trigger (state) > react > accepted > first motion.
Caveats: robot log only covers since the service last started; chain % = share of summed p50 over starred hops
(excludes speech, task run, parallel assistant audio); voice rows with no tool call (chat only) have no tool hops.

Real summary, 2026-12-20 SGT, --since 3h (4 voice turns, 3 tool calls, 44 watch reactions):

```
Summary (ms; % of total = share of summed p50 over the command chain, * = on chain)
hop                                n     p50     p90     max  % total
  task_run                         2   35493   35493   35493  -
* user_end>delegation              4    1021    3930    3930  51.3%
  speech                           4     895    3395    3395  -
  assistant_first_audio            4     799    3299    3299  -
  total_to_motion                 28     394     542    3501  -
* delegation>tool                  3     304     332     332  15.3%
* tool_exec                        3     301     305     305  15.1%
* accept>first_motion             28     246     397     440  12.3%
* react>robot_accept              32     119     260     517  6%
  tool>robot_accept                1      97      97      97  -
* trigger>react                   44       0       0    4500  0%

Biggest chain hop: user_end>delegation p50 1021 ms (51.3%)
```

Reading: after speech ends, the model deciding to delegate (user_end>delegation, p50 1.0 s, p90 3.9 s) dominates;
tool call + exec add ~0.6 s; arm first motion adds ~0.25 s after accept. robot_task runs ~35 s.

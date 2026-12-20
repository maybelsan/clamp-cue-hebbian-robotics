# Live fast-path research (2026-12-20)

Goal: voice -> arm as snappy as Skydive. Sources fetched 2026-12-20 (generic UA, no project details sent). Marked [doc] = developers.openai.com text, [3p] = third party, [unverified] = not found.

## 1. Can gpt-live-1.2 call function tools directly?

**No.** [doc: https://developers.openai.com/api/docs/guides/live-delegation] GPT-Live has no `session.tools`; tool use is always delegated. Two modes (fixed per session; switching = new session, `immutable_field_update`):

- `responses`: OpenAI runs backend model (Responses API). Backend picks tool, you receive `response.event` envelopes; completed call is in nested `response.output_item.done` (`call_id`, `name`, `arguments`; NOT in `response.completed`, its `output` is empty). You reply with `response.item.create` `{item:{type:'function_call_output',call_id,output}}` for EVERY pending call, then `response.create`. Args streaming deltas: not documented.
- `client`: `{type:'client', acknowledgement_delay_ms: 800}`. Client gets `session.delegation.created` = `{offset_ms, delegation:{id, type:'delegation', target:'client'}}`. **Metadata only, no task text, no tool name.** You infer intent from transcript events (`session.input_transcript.delta` etc.) + app state, run it yourself, speak result via `session.commentary.append {delegation_id, content<=500 tokens}` (Live paraphrases). `session.thinking.append` with empty content cancels auto-acknowledgement ("one moment") for all pending delegations.
- Third mode, native `delegation.type:'decisions'` [doc: .../guides/decisions-voice]: `delegation.decisions {model:'gpt-6-luna', questions:[{type:'choice', name, instructions, choices:[{value}]}]}`. Live calls Decisions directly (no app round trip). Result arrives as `decision.event` (`event.type:'decision.completed'`, `event.decision.answers[name]`, `none` = no action). It returns choices, NOT function calls: you map answer -> arm command in your handler. Needs `api.decisions.write`. Docs give no latency numbers. Allow `decision.event` in `allowed_server_events`.
- `/v1/decisions` standalone endpoint request shape: [unverified] not in the fetched docs. Team's p50 ~290 ms from SG is own measurement.

Answer for us: nudge via client delegation, backend = our own fast path. Reply events: (a) optional `session.thinking.append` content '' immediately on `delegation.created`; (b) move arm; (c) `session.commentary.append` with 1 short sentence ("nudged left"). Cost: we lose model-side intent extraction, so use small choice-classifier (Decisions/luna) on the final transcript, or the trigger path in section 4 to skip even that.

## 2. Fastest backend if `responses` stays

[doc live-delegation, "Reduce backend latency"]
- Docs recommend `gpt-6-luna` first, `gpt-6-sol` for complex. `terra` is never mentioned as a backend -> our 2.6-7 s/call is likely the choice of model + reasoning. Swap to luna.
- Example config in docs: `parallel_tool_calls:true, max_output_tokens:256, service_tier:'priority'`. We use false/512, no tier. Set `service_tier:'priority'` ("Fast mode", subject to model/project availability), `max_output_tokens` ~64 (>=16 allowed) for a nudge-only backend.
- `reasoning.effort`: "lowest the model supports reliably"; `none` not listed in docs, [unverified] -> try `none`, fall back `low`; validation errors return `responses_validation_failed` with `client_event_id`.
- Prompt caching: keep instructions + tools byte-stable, append new info last. Live keeps persistent WebSocket to Responses and prewarms known config.
- Extra: `include_input_audio:false` (default) keep it false; trim tool list to the ~3 tools a nudge needs; parallel_tool_calls true lets one turn emit multi-joint moves.
- Round-trip tax in responses mode: Live -> Responses -> function_call -> our fn -> `response.item.create` + `response.create` -> backend generates a SECOND completion before Live speaks. The second turn is pure waste for a nudge; in client mode this is replaced by one commentary.append.

## 3. Live video

- Official fps / resolution / detail setting: [unverified]; docs (live-conversations, live-migration, launch post) give none. Video is input only, WebRTC send-only video transceiver, $0.07/min vs $0.05 audio. No per-frame token cost published. Third-party "10 fps" is an illustration, not OpenAI.
- Known limits [launch post https://openai.com/index/introducing-gpt-live-1-2/]: "can miss fast movements, misread tiny text, assume you finished a step you skipped". Wake: only mic speech wakes standby; first frame after wake may be stale.
- Implications for us (inference, not sourced): model sees whatever the track carries; our 2 fps composite 1536x432 caps temporal resolution at 500 ms/frame plus encode. Cheap experiments: raise track to 5-10 fps with the same pixels (cost is per minute, flat as published, so likely free), and crop to a smaller window around the arm/target instead of 3-up composite. Measure with a frame-counter overlay: ask "what number is on screen" and compare. Do not expect the model to react faster to frames; its reaction time is gated by turn-taking and tool hop, video fps only fixes staleness.

## 4. speech_eagerness, Instant Connect, triggers

- `speech_eagerness`: low / medium (default) / high; new session to change; we already use high. [doc live-conversations]
- Instant Connect: `/v1/live/connections` pre-negotiated WebRTC ticket [3p: described by a secondary source; official page says a ticket "prepares the connection", no latency numbers]. Saves session start (our 2.8 s), not per-turn.
- `wake_policy` / `idle_timeout_s`: standby session; first reply after standby slower. Keep session awake during the demo (we pay $0.07/min regardless).
- **Triggers** [doc decisions-voice]: `session.triggers:[{type:'decisions', event_type:'session.input_transcript.delta', decisions:{questions:[...]}}]`. Fires on transcript deltas while user is still speaking (also `session.output_transcript.delta`). "Run independently of delegation." Result = `decision.event` with `trigger_id, source_event_type, source_event_id`, `delegation_id:null`. Allow `decision.event` + the transcript events in `allowed_server_events` (result is dropped if the source transcript event is not allowed). Results can arrive out of order and cover combined deltas: apply newest only.
- So yes: a trigger can classify "left a bit / nudge up / stop" on partial transcript and our handler fires the arm on `decision.event` BEFORE the user finishes the sentence and before any delegation. Doc warns fragments can be incomplete: gate on a high-confidence choice and debounce/dedupe, keep a `none` choice.
- Docs also say a "lightweight transcript check" should use a small model at low reasoning.

## 5. How Skydive is fast (public)

[https://openai.com/index/meet-skydive/, venturebeat, ppc.land, neuraltrust; Appendix 10 of GPT-6.1 Terra system card, deploymentsafety.openai.com/gpt-6-1-terra/skydive, NOT directly read]
- Not a screenshot loop: continuous live video of the desktop, visible "while actions are running"; voice goes straight in as audio tokens (no ASR hop).
- Starts the first step "while you're still describing the full request" (speculative early action on partial speech).
- Rebuilt inference stack to stream audio+images, and rebuilt the model-to-computer control software for real-time.
- Speed 17x (Default) / 26x (Fastest, Pro 500, ~10x price) vs Terra's existing computer use; response = see new info and click. Action speed modes Deliberate/Balanced/Fast [3p].
- Action format and fps: not public [unverified]; no sourced evidence of speculative decoding. Skydive = one multimodal model acting directly, no delegation hop. We cannot get that with gpt-live-1.2 (always delegates); we can approximate with trigger + client path.

## Ranked changes (expected ms saved, inference where noted)

1. **Trigger path for nudges** (`session.triggers` decisions on `session.input_transcript.delta`, choice question: direction/amount/none; fire arm in `decision.event` handler). Skips Live->backend entirely and starts while user still talking. Saves ~2.5-7 s vs terra, ~1+ s vs luna; arm moves ~0.3-0.6 s after the word. Also let us reply with one `commentary.append`.
2. **Move delegation to `client` (or native `decisions`) for arm tools**, empty `thinking.append` on `delegation.created`, then act + one short `commentary.append`. Removes the second backend generation. ~1.5-3 s vs responses mode.
3. **If responses stays: `gpt-6-luna`, lowest reasoning, `service_tier:'priority'`, `max_output_tokens` 64, trim tools, stable prefix.** terra -> luna estimate 2-5 s saved (docs name luna as the default, terra not listed as backend; measure).
4. **Instant Connect + keep awake / prewarm** (`/v1/live/connections`): session start 2.8 s -> expect <1 s [unverified gain]; no standby (wake_policy) during the demo, avoids slow first reply.
5. **Video: raise track to 5-10 fps and/or crop to arm+target window** to reduce staleness (up to ~400 ms fresher frames at 2 -> 10 fps) and token load; verify with a counter overlay and compare cost on the $/min meter.

Not recommended: debouncing tuning on `speech_eagerness` beyond `high` (already set; only affects when Live answers, not tool latency).

Open questions: exact `/v1/decisions` request shape; whether `reasoning.effort:'none'` accepted by luna; whether native `decisions` delegation can coexist with `triggers` + `responses`; official video fps/resolution.

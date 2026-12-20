# Decisions (append-only, newest at bottom)

Format: `HH:MM SGT · who · decision · why`

- 10:56 · felix · OpenAI `gpt-live-1.2` is the brain (talks back, takes live video); Gemini out · event rule: OpenAI models + RUA SDK required
- 11:00 · felix · Base the app on `openai/openai-live-console` (MIT), vendored in `app/` · has WebRTC + server sideband + key handling already
- 11:05 · felix · Instant reaction never waits on an LLM: local director → pre-rendered bark + warm-connection gesture; gpt-live roast follows · reaction target < 200 ms, worst case < 500 ms
- 11:05 · felix · Perception runs on the laptop (webcam + screen + front app); the arm only receives gesture commands · arm is remote on RUA Cloud
- 11:09 · felix · Team coordination via `docs/team/` (one update file per person) · teammates use different agents that can't message each other

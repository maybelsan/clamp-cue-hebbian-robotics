# DéjàUndo (`hebbian-robotics-v1`)

> **An SO-101 robotic arm with episodic spatial memory that remembers your actions and physically intervenes before you make a mistake.**

Built for the **Hebbian Robotics × OpenAI Physical AI Hackathon (Singapore)** using:
- **Hebbian RUA SDK** (`hebbian-rua`)
- **OpenAI** (multimodal reasoning & tool-use)
- **Supabase** (episodic memory, spatial state & negative-steering rules)

For Desk Buddy, complete [operator sign-in](robot/README.md#operator-sign-in) before starting the controller or console.

## Quickstart

1. **Install dependencies** (requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/)):
   ```bash
   uv sync
   ```

2. **Configure environment variables**:
   ```bash
   cp .env.example .env
   # Fill in OPENAI_API_KEY, SUPABASE_URL, SUPABASE_KEY, RUA_SERVER_URL
   ```

3. **Run**:
   ```bash
   uv run deja-undo
   ```

## Project Layout
- `src/deja_undo/` — Agent loop, RUA tools, and Supabase episodic memory client
- `pyproject.toml` — Project dependencies (`hebbian-rua[openai]`, `supabase`, `python-dotenv`)

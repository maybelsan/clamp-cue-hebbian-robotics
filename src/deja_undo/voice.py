"""Sassy TTS-first latency masker using OpenAI TTS (with local non-blocking playback)."""

from __future__ import annotations

import os
import subprocess
import tempfile
from openai import OpenAI


def speak_roast(text: str, *, voice: str = "onyx") -> None:
    """Speak a short roast immediately (~1s) while the SO-101 arm begins moving."""
    if not text:
        return
    print(f"[GATEKEEP VOICE] {text}")
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key or api_key.startswith("sk-..."):
        return

    try:
        client = OpenAI(api_key=api_key)
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            out_path = tmp.name
        with client.audio.speech.with_streaming_response.create(
            model="gpt-4o-mini-tts",
            voice=voice,
            input=text,
        ) as response:
            response.stream_to_file(out_path)
        subprocess.Popen(["afplay", out_path])
    except Exception as exc:
        print(f"[VOICE FALLBACK] {exc}")

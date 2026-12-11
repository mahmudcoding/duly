"""Speak the demo video's lines with Kokoro, an open-source neural voice that runs on this Mac.

    out/tts/bin/python tools/tts_kokoro.py af_heart out_dir [speed] < lines.json

lines.json: {"name": "text", ...}; writes out_dir/<name>.wav (24 kHz mono) and prints each length.
Kokoro needs Python 3.12 and PyTorch, so it lives in its own environment (out/tts, not committed):

    uv venv out/tts --python 3.12
    uv pip install --python out/tts/bin/python kokoro soundfile \
        "en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"

Voices: af_heart, af_bella (American, female), am_michael (American, male), bf_emma (British, female), ...
The first download of the model (hexgrad/Kokoro-82M, about 330 MB) goes to ~/.cache/huggingface.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from kokoro import KPipeline

RATE = 24000


def main() -> None:
    voice, out = sys.argv[1], Path(sys.argv[2])
    speed = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0  # a little faster sounds livelier
    out.mkdir(parents=True, exist_ok=True)
    lines = json.load(sys.stdin)
    print(f"Kokoro, voice {voice} at {speed}x: {len(lines)} lines", flush=True)
    pipe = KPipeline(lang_code=voice[0], repo_id="hexgrad/Kokoro-82M")  # a = American, b = British English
    for name, text in lines.items():
        parts = []
        for result in pipe(text, voice=voice, speed=speed):
            audio = result.audio if hasattr(result, "audio") else result[2]
            parts.append(np.asarray(audio, dtype=np.float32))
        audio = np.concatenate(parts)
        sf.write(out / f"{name}.wav", audio, RATE)
        print(f"  {name}: {len(audio) / RATE:.1f} s", flush=True)


if __name__ == "__main__":
    main()

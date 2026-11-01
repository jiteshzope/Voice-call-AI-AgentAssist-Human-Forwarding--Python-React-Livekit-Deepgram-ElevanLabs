"""Create a WAV for Chromium's fake microphone (`--use-file-for-fake-audio-capture`).

    python -m tests.live.make_fake_mic_wav OUT.wav "text to say" [--lead 9] [--tail 30]

Leading silence lets the AI greeting finish before the caller speaks; trailing silence keeps the line quiet.
"""

from __future__ import annotations

import argparse
import asyncio
import wave

from tests.live.caller_bot import TTS_RATE, synthesize


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out")
    parser.add_argument("text")
    parser.add_argument("--lead", type=float, default=9.0)
    parser.add_argument("--tail", type=float, default=30.0)
    parser.add_argument("--voice", default="alloy")
    args = parser.parse_args()
    pcm = await synthesize(args.text, args.voice)
    silence = lambda seconds: b"\x00\x00" * int(TTS_RATE * seconds)  # noqa: E731
    with wave.open(args.out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(TTS_RATE)
        wav.writeframes(silence(args.lead) + pcm + silence(args.tail))
    print(args.out)


if __name__ == "__main__":
    asyncio.run(main())

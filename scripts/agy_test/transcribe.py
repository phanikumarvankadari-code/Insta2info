"""Fill empty transcript.txt files using local Whisper. Run with .venv/bin/python.

WHISPER_MODEL selects the model (default: large-v3-turbo). Existing transcripts are never replaced.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR") or HERE.parent.parent / "data" / "agy_test")


def load_audio(path: Path) -> np.ndarray:
    """Decode with ffmpeg: faster-whisper's own decoder fails with newer PyAV releases."""
    raw = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
        check=True,
        capture_output=True,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32)


def main() -> None:
    pending = []
    for case in sorted((DATA_DIR / "cases").glob("*/")):
        audio, transcript = case / "audio.ogg", case / "transcript.txt"
        if audio.exists() and not (transcript.exists() and transcript.stat().st_size):
            pending.append((case.name, audio, transcript))
    if not pending:
        print("Nothing to transcribe.")
        return

    name = os.environ.get("WHISPER_MODEL") or "large-v3-turbo"
    print(f"Loading {name} (downloaded on first use)...", flush=True)
    model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)

    for case_id, audio, transcript in pending:
        started = time.monotonic()
        # multilingual: detect the language per segment, for mixed Telugu/Hindi/English speech.
        # vad_filter: skip stretches without speech, such as music.
        segments, info = model.transcribe(load_audio(audio), multilingual=True, vad_filter=True)
        lines = [f"[{s.start:.1f}s] {s.text.strip()}" for s in segments if s.text.strip()]
        partial = transcript.with_suffix(".part")
        partial.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
        partial.replace(transcript)
        print(
            f"{case_id}: {info.duration:.0f}s audio, {time.monotonic() - started:.0f}s to transcribe, "
            f"first language {info.language}, {len(lines)} lines",
            flush=True,
        )


if __name__ == "__main__":
    sys.exit(main())

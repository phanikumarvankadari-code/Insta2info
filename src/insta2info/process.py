"""Steps 3 and 4 for downloaded videos: audio, transcript and pictures in data/cases/<id>/."""
import os
import sqlite3
import subprocess
import time
from pathlib import Path

from . import db
from .fetch import media_file
from .frames import extract_frames


def has_audio(video: Path) -> bool:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0",
         str(video)],
        check=True, capture_output=True,
    )  # fmt: skip
    return bool(result.stdout.strip())


class Whisper:
    """Local speech to text. The model loads on first use."""

    def __init__(self, name: str | None = None):
        self.name = name or os.environ.get("WHISPER_MODEL") or "large-v3-turbo"
        self._model = None

    def __call__(self, video: Path) -> tuple[str, str]:
        import numpy as np
        from faster_whisper import WhisperModel

        if self._model is None:
            self._model = WhisperModel(
                self.name, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4
            )
        # Decoded with ffmpeg: faster-whisper's own decoder fails with newer PyAV releases.
        raw = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-vn", "-f", "f32le", "-ac", "1",
             "-ar", "16000", "-"],
            check=True, capture_output=True,
        ).stdout  # fmt: skip
        # multilingual: language per segment, for mixed speech. vad_filter: skip music-only parts.
        segments, info = self._model.transcribe(
            np.frombuffer(raw, dtype=np.float32), multilingual=True, vad_filter=True
        )
        lines = [f"[{s.start:.1f}s] {s.text.strip()}" for s in segments if s.text.strip()]
        return "\n".join(lines), info.language if lines else ""


def _reuse_transcript(root: Path, video_id: str) -> str:
    path = root / "agy_test" / "cases" / video_id / "transcript.txt"
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def process(
    conn: sqlite3.Connection,
    root: Path,
    *,
    transcriber=None,
    trial: bool = False,
    limit: int = 0,
    retry_errors: bool = True,
    log=print,
) -> int:
    transcriber = transcriber or Whisper()
    unfinished = (
        "frames_status != 'done' OR transcript_status NOT IN ('done', 'no_audio')"
        if retry_errors
        else "frames_status = 'pending' OR transcript_status = 'pending'"
    )
    rows = conn.execute(
        f"""SELECT id, caption, frames_status, transcript_status FROM videos
            WHERE fetch_status = 'done' {'AND trial = 1' if trial else ''}
              AND ({unfinished})
            ORDER BY saved_at DESC"""
    ).fetchall()
    if limit:
        rows = rows[:limit]

    for number, row in enumerate(rows, 1):
        video_id, started = row["id"], time.monotonic()
        video = media_file(root, video_id)
        if video is None:
            conn.execute("UPDATE videos SET fetch_status = 'pending', fetch_attempts = 0 WHERE id = ?", (video_id,))
            conn.commit()
            log(f"{video_id}: file missing, will download again")
            continue
        case = root / "cases" / video_id
        case.mkdir(parents=True, exist_ok=True)
        (case / "caption.txt").write_text(row["caption"], encoding="utf-8")
        errors = []

        if row["frames_status"] != "done" and (retry_errors or row["frames_status"] == "pending"):
            try:
                extract_frames(video, case / "frames")
                status = "done"
            except Exception as error:  # one bad file must not stop the run
                status, _ = "error", errors.append(f"frames: {error}")
            conn.execute("UPDATE videos SET frames_status = ? WHERE id = ?", (status, video_id))
            conn.commit()

        wanted = ("pending", "error") if retry_errors else ("pending",)
        if row["transcript_status"] in wanted:
            try:
                text, language = _reuse_transcript(root, video_id), ""
                status = "done"
                if not text:
                    if has_audio(video):
                        text, language = transcriber(video)
                    else:
                        status = "no_audio"
                (case / "transcript.txt").write_text(text, encoding="utf-8")
                conn.execute(
                    "UPDATE videos SET transcript_status = ?, transcript = ?, language = ? WHERE id = ?",
                    (status, text, language, video_id),
                )
                db.index(conn, video_id)
            except Exception as error:
                errors.append(f"transcript: {error}")
                conn.execute("UPDATE videos SET transcript_status = 'error' WHERE id = ?", (video_id,))

        conn.execute("UPDATE videos SET process_error = ? WHERE id = ?", ("; ".join(errors)[:500], video_id))
        conn.commit()
        outcome = "; ".join(errors)[:200] or "ok"
        log(f"[{number}/{len(rows)}] {video_id}: {outcome} ({time.monotonic() - started:.0f}s)")
    return len(rows)

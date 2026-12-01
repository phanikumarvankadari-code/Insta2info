"""Step 2: download videos with yt-dlp, without any login, slowly and resumably."""
import json
import os
import random
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

from . import db

MAX_ATTEMPTS = 3
# Instagram uses one message for rate limits, login walls and some missing posts, so a single
# occurrence proves little. Two in a row stop the run.
STOP_AFTER = {"blocked": 2, "error": 3}


def find_downloader() -> str:
    local = db.PROJECT / ".venv" / "bin" / "yt-dlp"
    return os.environ.get("YTDLP") or (str(local) if local.exists() else "yt-dlp")


def classify(message: str) -> str:
    text = message.lower()
    if "there is no video in this post" in text:
        return "no_video"
    if any(s in text for s in ("rate-limit", "rate limit", "login required", "http error 429", "http error 401")):
        return "blocked"
    if any(s in text for s in ("http error 404", "is private", "has been removed", "video unavailable")):
        return "unavailable"
    return "error"


def media_file(root: Path, video_id: str) -> Path | None:
    for ext in ("mp4", "mov", "webm", "mkv"):
        path = root / "media" / f"{video_id}.{ext}"
        if path.exists():
            return path
    return None


def download(url: str, video_id: str, media: Path, downloader: str) -> tuple[bool, str]:
    command = [
        downloader, "--ignore-config", "--no-progress", "--write-info-json", "--no-write-playlist-metafiles",
        "--playlist-items", "1", "--max-filesize", "500M", "--sleep-requests", "3",
        "-o", str(media / f"{video_id}.%(ext)s"), "--", url,
    ]  # fmt: skip
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        return False, "download timed out"
    errors = [line for line in result.stderr.splitlines() if line.startswith("ERROR")]
    return result.returncode == 0, " ".join(errors) or result.stderr[-500:]


def _duration(media: Path, video_id: str) -> float | None:
    try:
        return json.loads((media / f"{video_id}.info.json").read_text(encoding="utf-8")).get("duration")
    except (OSError, ValueError):
        return None


def _reuse(root: Path, video_id: str) -> None:
    """Use a copy already downloaded for the agy test."""
    for source in (root / "agy_test" / "videos").glob(f"{video_id}.*"):
        target = root / "media" / source.name
        if not target.exists():
            shutil.copy2(source, target)


def pending(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM videos WHERE fetch_status IN ('pending', 'error') AND fetch_attempts < ?",
        (MAX_ATTEMPTS,),
    ).fetchone()[0]


def seconds_until_slot(conn: sqlite3.Connection, daily_cap: int) -> float:
    """How long until one more request fits within `daily_cap` in any 24 hours. 0 if one fits now."""
    now = time.time()
    rows = conn.execute("SELECT attempted_at FROM videos WHERE attempted_at > ? ORDER BY 1", (now - 86400,)).fetchall()
    return rows[-daily_cap][0] + 86400 - now if len(rows) >= daily_cap else 0.0


def queue(conn: sqlite3.Connection, *, trial: bool = False) -> list[sqlite3.Row]:
    """Items still to download, in the order they will be tried."""
    rows = conn.execute(
        f"""SELECT id, url, type, caption, hashtags, fetch_attempts FROM videos
            WHERE fetch_status IN ('pending', 'error') AND fetch_attempts < ? {'AND trial = 1' if trial else ''}
            ORDER BY fetch_attempts, saved_at DESC""",
        (MAX_ATTEMPTS,),
    ).fetchall()
    from .workouts import why  # imported here because workouts itself imports this module

    # The owner wants exercise videos first. Otherwise the order stays: untried first, then newest.
    return sorted(rows, key=lambda r: (r["fetch_attempts"], not why(r["caption"], r["hashtags"], "", None)))


def fetch(
    conn: sqlite3.Connection,
    root: Path,
    *,
    trial: bool = False,
    limit: int = 0,
    daily_cap: int = 100,
    delay: tuple[float, float] = (20, 45),
    downloader: str | None = None,
    log=print,
    state: dict | None = None,
) -> dict[str, int]:
    """Download pending items. `state["stop"]` is set to cap, blocked or error if the run was cut short."""
    state = {} if state is None else state
    media = root / "media"
    media.mkdir(parents=True, exist_ok=True)
    downloader = downloader or find_downloader()
    rows = queue(conn, trial=trial)

    counts: dict[str, int] = {}
    streak = {"blocked": 0, "error": 0}
    requests = 0
    for row in rows:
        if limit and sum(counts.values()) >= limit:
            break
        video_id = row["id"]
        _reuse(root, video_id)
        status, message = "done", ""
        if media_file(root, video_id) is None:
            recent = conn.execute("SELECT COUNT(*) FROM videos WHERE attempted_at > ?", (time.time() - 86400,))
            if recent.fetchone()[0] >= daily_cap:
                log(f"Daily cap of {daily_cap} requests reached.")
                state["stop"] = "cap"
                break
            if requests:
                time.sleep(random.uniform(*delay))
            requests += 1
            ok, message = download(row["url"], video_id, media, downloader)
            if media_file(root, video_id) is not None:
                status, message = "done", ""
            else:
                status = "error" if ok else classify(message)
                message = message or "no video file produced"
                # Photo slideshows give this message. For reels it would point to a downloader fault.
                if row["type"] == "post" and "no video formats found" in message.lower():
                    status = "no_video"
            conn.execute("UPDATE videos SET attempted_at = ? WHERE id = ?", (time.time(), video_id))

        # A block says nothing about the item itself, so it does not use up an attempt.
        stored = "error" if status == "blocked" else status
        conn.execute(
            """UPDATE videos SET fetch_status = ?, fetch_error = ?, fetch_attempts = fetch_attempts + ?,
               duration = COALESCE(?, duration) WHERE id = ?""",
            (stored, message[:500], 0 if status == "blocked" else 1, _duration(media, video_id), video_id),
        )
        conn.commit()
        counts[status] = counts.get(status, 0) + 1
        log(f"{video_id}: {status}")

        for kind in streak:
            streak[kind] = streak[kind] + 1 if status == kind else 0
            if streak[kind] >= STOP_AFTER[kind]:
                log(f"Stopping: {streak[kind]} '{kind}' results in a row. Last message: {message[:300]}")
                state["stop"] = kind
                return counts
    return counts

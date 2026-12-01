"""One web page showing progress and the download schedule: data/dashboard.html.

The page holds counts, topic names and dates, no captions or links. It is written for this computer;
only the 3D library is loaded from the internet.
"""
import bisect
import fcntl
import json
import os
import re
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .fetch import media_file, queue
from .run import BATCH
from .summarize import DAILY_TARGET, done_today
from .workouts import why

TEMPLATE = Path(__file__).with_name("dashboard.html")
DAILY_CAP = 100
DAILY_HOUR = 3  # when cron rebuilds the pages
DOWNLOAD_SECONDS = 45  # one download with the pause before it
DEFAULT_PROCESSING = 240  # seconds per video, until there is something to measure
CAP_CHOICES = (50, 100, 150, 200)
RATE_CHOICES = (20, DAILY_TARGET, 100, 200)


def locked(root: Path, name: str) -> bool:
    """Is a command holding this lock right now?"""
    try:
        with open(root / f"{name}.lock") as handle:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        pass
    return False


def processing_pace(root: Path) -> float:
    """Median seconds one video took to process lately, from the run's log."""
    log = root / "logs" / "run.log"
    found = re.findall(r"^\[\d+/\d+\] \S+: ok \((\d+)s\)", log.read_text(errors="replace"), re.M) if log.exists() else []
    recent = sorted(int(s) for s in found[-60:])
    return float(recent[len(recent) // 2]) if len(recent) >= 5 else DEFAULT_PROCESSING


def plan(recent: list[float], waiting: list[bool], now: float, each: float, cap: int) -> list[list]:
    """Expected time of every waiting download, keeping to `cap` in any 24 hours."""
    times = sorted(t for t in recent if t > now - 86400)
    moment, planned = now, []
    for exercise in waiting:
        moment += each
        if len(times) >= cap:
            moment = max(moment, times[-cap] + 86400)
        times.append(moment)
        planned.append([round(moment), exercise])
    return planned


def next_daily(now: float) -> float:
    """The next time the daily job runs, in this computer's local time."""
    today = time.localtime(now)
    moment = time.mktime((today.tm_year, today.tm_mon, today.tm_mday, DAILY_HOUR, 0, 0, 0, 0, -1))
    return moment if moment > now else moment + 86400


def first_pause(times: list[float], longest: float) -> tuple[float, float] | None:
    """The first gap in the plan that is longer than `longest`: when work stops and when it resumes."""
    return next(((a, b) for a, b in zip(times, times[1:]) if b - a > longest), None)


def processed_times(planned: list[list], backlog: int, now: float, each: float) -> list[float]:
    """When each unfinished video should have its transcript and pictures, one video at a time."""
    moment, finished = now, []
    for ready in [now] * backlog + [t for t, _ in planned]:
        moment = max(moment, ready) + each
        finished.append(moment)
    return finished


def summaries_end(waiting_now: int, later: list[float], per_day: int, now: float) -> float:
    """When the last summary is made, with one batch of `per_day` every 24 hours from now."""
    total = waiting_now + len(later)
    done, day, moment = 0, 0, now
    while done < total:
        moment = now + day * 86400
        available = waiting_now + bisect.bisect_right(later, moment)
        done = min(available, done + per_day)
        day += 1
    # The final batch cannot run before the last video it covers is ready.
    return max(moment, later[-1]) if later else moment


def forecast(recent: list[float], waiting: list[bool], backlog: int, ready: int, now: float, each: float) -> dict:
    """Finishing times for several daily limits and summary rates. Only DAILY_CAP is what actually runs."""
    result = {}
    for cap in sorted({DAILY_CAP, *CAP_CHOICES}):
        planned = plan(recent, waiting, now, DOWNLOAD_SECONDS + each / BATCH, cap)
        finished = processed_times(planned, backlog, now, each)
        result[cap] = {
            "download": planned[-1][0] if planned else None,
            "processing": finished[-1] if finished else None,
            "summaries": {n: summaries_end(ready, finished, n, now) for n in RATE_CHOICES},
        }
    return result


def _topics(root: Path) -> dict:
    page = root / "topics.md"
    if not page.exists():
        return {"count": 0, "grouped": 0, "built": None, "top": []}
    found = re.findall(r"^## \[(.+?)\]\(topics/[^)]*\) \((\d+)\)", page.read_text(encoding="utf-8"), re.M)
    real = [(name, int(n)) for name, n in found if name != "Not enough text yet"]
    return {
        "count": len(real), "grouped": sum(n for _, n in real), "built": page.stat().st_mtime,
        "top": sorted(real, key=lambda t: -t[1])[:10],
    }  # fmt: skip


def collect(conn: sqlite3.Connection, root: Path, now: float | None = None) -> dict:
    now = now or time.time()
    rows = conn.execute(
        """SELECT v.*, s.record FROM videos v LEFT JOIN summaries s ON s.id = v.id"""
    ).fetchall()
    exercise = {
        r["id"]: bool(why(r["caption"], r["hashtags"], r["transcript"], json.loads(r["record"] or "null")))
        for r in rows
    }
    count = lambda test: sum(map(test, rows))  # noqa: E731
    waiting = queue(conn)
    counts = {
        "total": len(rows),
        "downloaded": count(lambda r: r["fetch_status"] == "done"),
        "no_video": count(lambda r: r["fetch_status"] in ("no_video", "unavailable")),
        "failed": count(lambda r: r["fetch_status"] == "error"),
        "waiting": len(waiting),
        "pictures": count(lambda r: r["frames_status"] == "done"),
        "transcripts": count(lambda r: r["transcript_status"] in ("done", "no_audio")),
        "summaries": count(lambda r: r["record"] is not None),
    }
    attempts = sorted(r["attempted_at"] for r in rows if r["attempted_at"])
    recent = [t for t in attempts if t > now - 86400]
    each = processing_pace(root)
    # The queue order decides which come first; the same words decide it here as in the download step.
    order = [bool(why(r["caption"], r["hashtags"], "", None)) for r in waiting]
    step = DOWNLOAD_SECONDS + each / BATCH
    planned = plan(recent, order, now, step, DAILY_CAP)
    unprocessed = count(
        lambda r: r["fetch_status"] == "done"
        and (r["frames_status"] == "pending" or r["transcript_status"] == "pending")
    )
    ready = count(
        lambda r: r["record"] is None
        and r["frames_status"] == "done"
        and r["transcript_status"] in ("done", "no_audio")
    )

    if not locked(root, "run"):
        state = "finished" if not waiting and not unprocessed else "stopped"
    elif unprocessed and (not attempts or now - attempts[-1] > 150):
        state = "processing"
    elif len(recent) >= DAILY_CAP and waiting:
        state = "waiting"
    else:
        state = "downloading"

    milestones = []
    if attempts:
        milestones.append({"at": attempts[0], "text": "First download", "done": True})
    topics = _topics(root)
    if topics["built"]:
        milestones.append({"at": topics["built"], "text": f"{topics['count']} topics built", "done": True})
    milestones.append({"at": now, "text": f"{counts['downloaded']} of {counts['total']} downloaded", "done": True})
    if planned:
        pause = first_pause([now] + [t for t, _ in planned], 3600)
        if pause:
            stop, resume = pause
            if stop > now:
                milestones.append({"at": stop, "text": "Daily limit reached; downloads pause", "done": False})
            milestones.append({"at": resume, "text": "Downloads continue", "done": False})
        exercises = [t for t, is_exercise in planned if is_exercise]
        if exercises:
            milestones.append({"at": exercises[-1], "text": f"Last of {len(exercises)} exercise videos", "done": False})
        milestones.append({"at": planned[-1][0], "text": "Last download; transcripts follow", "done": False})
    milestones.sort(key=lambda m: m["at"])

    scheduled = (root / "schedule_on").exists()
    if scheduled:
        milestones.append({"at": next_daily(now), "text": "Topics and workout list rebuilt (scheduled)", "done": False})
        milestones.sort(key=lambda m: m["at"])

    todo = []
    if state == "stopped":
        todo.append("Start the run again: ./insta2info run")
    elif state != "finished":
        todo.append("Keep this computer switched on")
    today = done_today(conn, now)
    if ready > 0 and today < DAILY_TARGET:
        todo.append(
            f"Summaries today: {today} of {DAILY_TARGET} ({ready} videos ready). "
            "Run ./insta2info summarize in your own terminal"
        )
    if not scheduled:
        todo.append("Rebuild topics after more videos: ./insta2info topics")

    return {
        "at": now,
        "state": state,
        "summarising": locked(root, "summarize"),
        "cap": DAILY_CAP,
        "target": DAILY_TARGET,
        "counts": counts,
        "history": [[round(r["attempted_at"]), exercise[r["id"]]] for r in rows if r["attempted_at"]],
        "plan": planned,
        "forecast": forecast(recent, order, unprocessed, ready, now, each),
        "processing_seconds": each,
        "milestones": milestones,
        "todo": todo,
        "topics": topics,
        "exercise_videos": sum(1 for r in rows if exercise[r["id"]] and media_file(root, r["id"])),
    }


def _replace(path: Path, text: str) -> None:
    """Write in one move, so that an open page never reads half a file."""
    partial = path.with_name(path.name + ".part")
    partial.write_text(text, encoding="utf-8")
    os.replace(partial, path)


def write_dashboard(conn: sqlite3.Connection, root: Path) -> Path:
    # "<" is escaped so that no text can close the script element early.
    data = json.dumps(collect(conn, root)).replace("<", "\\u003c")
    page = root / "dashboard.html"
    _replace(page, TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", data))
    _replace(root / "dashboard-data.js", f"window.insta2info({data});\n")
    return page


PAGES = {
    "/": ("dashboard.html", "text/html"),
    "/dashboard.html": ("dashboard.html", "text/html"),
    "/dashboard-data.js": ("dashboard-data.js", "text/javascript"),
}


def server(root: Path, port: int) -> ThreadingHTTPServer:
    """A web server for the two dashboard files and nothing else, reachable from this computer only."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            page = PAGES.get(self.path.split("?")[0])
            # The name check stops another web site from reading the page through the visitor's browser.
            local = self.headers.get("Host", "").rsplit(":", 1)[0] in ("localhost", "127.0.0.1")
            if page is None or not local:
                self.send_error(404)
                return
            body = (root / page[0]).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", f"{page[1]}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def keep_fresh(conn: sqlite3.Connection, root: Path, *, port: int = 0, every: float = 30, log=print) -> None:
    """Rewrite the numbers until stopped; with a port, serve the page as well."""
    web = server(root, port) if port else None
    if web:
        threading.Thread(target=web.serve_forever, daemon=True).start()
        log(f"Dashboard at http://localhost:{port} (this computer only)")
    log(f"Refreshing every {every:.0f} seconds. Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(every)
            write_dashboard(conn, root)
    except KeyboardInterrupt:
        pass
    finally:
        if web:
            web.shutdown()

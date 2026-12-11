"""Scheduled jobs, through the owner's crontab: keep the run and dashboard alive, rebuild pages daily.

Summaries with `agy` are deliberately not scheduled: the owner starts `summarize` in their own terminal.
The detailed Claude summaries (`claude-batch`) are an opt-in job: `schedule batch-on` / `batch-off`.
"""
import shlex
import sqlite3
import subprocess
import time
from pathlib import Path

from . import db
from .dashboard import DAILY_HOUR, locked
from .fetch import pending

BEGIN, END = "# insta2info schedule: begin", "# insta2info schedule: end"


BATCH_EVERY = 15  # minutes between batches
BATCH_COUNT = 10


def jobs(project: Path, batch: bool = False) -> list[str]:
    here = f"cd {shlex.quote(str(project))} &&"
    log = ">> data/logs/schedule.log 2>&1"
    extra = [f"*/{BATCH_EVERY} * * * * {here} ./insta2info claude-batch --count {BATCH_COUNT} --loop >> data/logs/claude_batch.log 2>&1"]
    return [*(extra if batch else []),
        f"*/15 * * * * {here} ./insta2info ensure {log}",
        f"@reboot sleep 60 && {here} ./insta2info ensure {log}",
        f"0 {DAILY_HOUR} * * * {here} nice -n 10 ./insta2info daily {log}",
    ]


def without_ours(table: str) -> list[str]:
    """The crontab lines that are not ours; whatever else the owner scheduled stays as it is."""
    kept, inside = [], False
    for line in table.splitlines():
        if line == BEGIN:
            inside = True
        elif line == END:
            inside = False
        elif not inside:
            kept.append(line)
    return kept


def read_table(crontab: str = "crontab") -> str:
    result = subprocess.run([crontab, "-l"], capture_output=True, text=True)
    if result.returncode == 0:
        return result.stdout
    if "no crontab" in result.stderr.lower():
        return ""
    # Going on would overwrite a table we could not read.
    raise SystemExit(f"Cannot read the crontab: {result.stderr.strip()}")


def install(root: Path, on: bool, *, crontab: str = "crontab", project: Path = db.PROJECT, batch: bool | None = None) -> None:
    """`batch` None keeps the current choice about the Claude summaries job."""
    marker_batch = root / "claude_batch_on"
    if batch is None:
        batch = marker_batch.exists()
    elif batch:
        marker_batch.touch()
    else:
        marker_batch.unlink(missing_ok=True)
    lines = without_ours(read_table(crontab))
    if on:
        lines += [BEGIN, *jobs(project, batch), END]
    subprocess.run([crontab, "-"], input="".join(f"{line}\n" for line in lines), text=True, check=True)
    marker = root / "schedule_on"
    if on:
        (root / "logs").mkdir(parents=True, exist_ok=True)
        marker.touch()
    else:
        marker.unlink(missing_ok=True)


def launch(root: Path, arguments: list[str], log_name: str) -> None:
    """Start a command that keeps running after this one ends."""
    (root / "logs").mkdir(parents=True, exist_ok=True)
    with open(root / "logs" / log_name, "a") as output:
        subprocess.Popen(
            [str(db.PROJECT / "insta2info"), *arguments],
            cwd=db.PROJECT, stdin=subprocess.DEVNULL, stdout=output, stderr=output, start_new_session=True,
        )  # fmt: skip


def unfinished(conn: sqlite3.Connection) -> int:
    waiting = conn.execute(
        """SELECT COUNT(*) FROM videos WHERE fetch_status = 'done'
           AND (frames_status = 'pending' OR transcript_status = 'pending')"""
    ).fetchone()[0]
    return pending(conn) + waiting


def paused_until(root: Path) -> float:
    try:
        return float((root / "paused_until").read_text())
    except (FileNotFoundError, ValueError):
        return 0.0


def ensure(conn: sqlite3.Connection, root: Path, *, start=launch, log=print) -> list[str]:
    """Start whatever should be running and is not. Says nothing when there is nothing to do."""
    started = []
    stamp = time.strftime("%d %b %H:%M")
    if not locked(root, "dashboard"):
        start(root, ["dashboard", "--serve"], "dashboard.log")
        started.append("dashboard")
        log(f"{stamp} started the dashboard")
    # A run that stopped downloading because of a block or errors must not be restarted straight away.
    if not locked(root, "run") and unfinished(conn) and time.time() >= paused_until(root):
        start(root, ["run"], "run.log")
        started.append("run")
        log(f"{stamp} started the run")
    return started

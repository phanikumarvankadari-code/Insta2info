"""Download and process everything, waiting whenever the daily cap is reached.

Downloads are what limits the finishing date, so each free slot is used promptly: only one video is
processed between looks at the download queue, and a wait ends as soon as the next slot opens.
"""
import fcntl
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .fetch import fetch, pending, seconds_until_slot
from .process import Whisper, process

BATCH = 10
WAIT_SECONDS = 1800  # look again at least this often
BLOCK_PAUSE = 12 * 3600  # after a block or repeated errors, scheduled restarts hold off this long
SHORTEST_WAIT = 60


@contextmanager
def single_run(root: Path, name: str = "run"):
    """Allow only one command of a kind at a time."""
    with open(root / f"{name}.lock", "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit("Another insta2info run is already working. Check ./insta2info status.") from None
        yield


def run(
    conn: sqlite3.Connection,
    root: Path,
    *,
    daily_cap: int = 150,
    delay: tuple[float, float] = (20, 45),
    downloader: str | None = None,
    transcriber=None,
    sleep=time.sleep,
    log=print,
) -> None:
    transcriber = transcriber or Whisper()
    downloading = True
    while True:
        downloaded = {}
        if downloading:
            state: dict = {}
            downloaded = fetch(
                conn, root, limit=BATCH, daily_cap=daily_cap, delay=delay, downloader=downloader, log=log,
                state=state,
            )  # fmt: skip
            if state.get("stop") in ("blocked", "error"):
                downloading = False
                (root / "paused_until").write_text(str(time.time() + BLOCK_PAUSE))
                log("Downloading is off for the rest of this run. Wait some hours before starting again.")
        # Failed items are left for an explicit `process` command, so they cannot loop here.
        handled = process(conn, root, transcriber=transcriber, limit=1, retry_errors=False, log=log)
        if downloaded or handled:
            continue
        if not downloading or not pending(conn):
            break
        wait = min(WAIT_SECONDS, max(SHORTEST_WAIT, seconds_until_slot(conn, daily_cap) + 5))
        log(f"Waiting {wait / 60:.0f} min for a download slot. {pending(conn)} downloads left.")
        sleep(wait)
    log("Run finished.")

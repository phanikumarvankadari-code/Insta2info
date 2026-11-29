"""Download and process everything, a few at a time, waiting whenever the daily cap is reached."""
import fcntl
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .fetch import fetch, pending
from .process import Whisper, process

BATCH = 10
WAIT_SECONDS = 1800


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
    daily_cap: int = 100,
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
                log("Downloading is off for the rest of this run. Wait some hours before starting again.")
        # Failed items are left for an explicit `process` command, so they cannot loop here.
        handled = process(conn, root, transcriber=transcriber, retry_errors=False, log=log)
        if downloaded or handled:
            continue
        if not downloading or not pending(conn):
            break
        log(f"Waiting for the daily cap. {pending(conn)} downloads left.")
        sleep(WAIT_SECONDS)
    log("Run finished.")

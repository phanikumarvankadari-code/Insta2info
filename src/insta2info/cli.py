"""Command line: import, overview, search, select-trial, fetch, process, run, summarize, status, report, workouts."""
import argparse
import collections
import hashlib
import sqlite3
from contextlib import nullcontext
from pathlib import Path

from . import db, inventory
from .fetch import fetch
from .process import process
from .report import write_report, write_summaries
from .run import run, single_run
from .search import search
from .summarize import summarize
from .workouts import write_workouts


def select_trial(conn: sqlite3.Connection, size: int) -> int:
    """Mark a varied, repeatable sample: Indian-script captions and collections first, then every month."""
    rows = conn.execute("SELECT id, type, saved_at, caption, owner, collections, trial, fetch_status FROM videos")
    rows = sorted(rows, key=lambda r: hashlib.sha256(r["id"].encode()).hexdigest())
    chosen = {r["id"] for r in rows if r["trial"]}

    def take(row) -> None:
        if len(chosen) < size:
            chosen.add(row["id"])

    for row in rows:
        indic = any("ऀ" <= ch <= "ॿ" or "ఀ" <= ch <= "౿" for ch in row["caption"])
        if indic or row["collections"] or row["fetch_status"] == "done":
            take(row)
    months = collections.defaultdict(list)
    for row in rows:
        if row["type"] == "reel" and row["id"] not in chosen:
            months[(row["saved_at"] or "")[:7]].append(row)
    owners = {r["owner"] for r in rows if r["id"] in chosen}
    while len(chosen) < size and any(months.values()):
        for month in sorted(months):
            queue = months[month]
            if queue:
                # Prefer a creator not sampled yet.
                row = next((r for r in queue if r["owner"] not in owners), queue[0])
                queue.remove(row)
                owners.add(row["owner"])
                take(row)
    with conn:
        conn.executemany("UPDATE videos SET trial = 1 WHERE id = ?", [(i,) for i in chosen])
    return len(chosen)


def overview(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT type, saved_at, caption, hashtags, owner FROM videos").fetchall()
    if not rows:
        print("Nothing imported yet.")
        return
    dates = sorted(r["saved_at"] for r in rows if r["saved_at"])
    print(f"{len(rows)} saved items: {dict(collections.Counter(r['type'] for r in rows))}")
    if dates:
        print(f"Saved between {dates[0][:10]} and {dates[-1][:10]}")
    for title, counter in (
        ("Top hashtags", collections.Counter(t.lower() for r in rows for t in r["hashtags"].split())),
        ("Top creators", collections.Counter(r["owner"] for r in rows if r["owner"])),
    ):
        print(f"\n{title}: " + ", ".join(f"{name} ({n})" for name, n in counter.most_common(20)))


def status(conn: sqlite3.Connection) -> None:
    for label, where in (("All", ""), ("Trial", "WHERE trial = 1")):
        print(f"{label}:")
        for column in ("fetch_status", "frames_status", "transcript_status"):
            rows = conn.execute(f"SELECT {column}, COUNT(*) FROM videos {where} GROUP BY {column}")
            print(f"  {column.removesuffix('_status'):<11}" + ", ".join(f"{k}={n}" for k, n in rows))
    rows = conn.execute(
        "SELECT language, COUNT(*) FROM videos WHERE transcript_status = 'done' GROUP BY language ORDER BY 2 DESC"
    )
    print("Spoken language (first detected): " + ", ".join(f"{k or 'none/unknown'}={n}" for k, n in rows))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="insta2info", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("import", help="read an extract.json or a list of links").add_argument("path", type=Path)
    commands.add_parser("overview", help="what is in your saved list")
    find = commands.add_parser("search", help="find saved items by words")
    find.add_argument("words", nargs="+")
    find.add_argument("--limit", type=int, default=10)
    commands.add_parser("select-trial", help="mark a varied sample").add_argument("--size", type=int, default=50)
    get = commands.add_parser("fetch", help="download videos, without login")
    get.add_argument("--daily-cap", type=int, default=100)
    work = commands.add_parser("process", help="transcripts and pictures for downloaded videos")
    everything = commands.add_parser("run", help="download and process everything; keeps going for days")
    everything.add_argument("--daily-cap", type=int, default=100)
    commands.add_parser("workouts", help="list exercise videos and collect them in data/workouts/")
    brief = commands.add_parser("summarize", help="summaries with agy; run in your own terminal")
    brief.add_argument("--limit", type=int, default=10, help="videos in this run (default 10)")
    brief.add_argument("--model", default="", help="a name from `agy models`")
    for sub in (get, work):
        sub.add_argument("--trial", action="store_true", help="only the trial sample")
        sub.add_argument("--limit", type=int, default=0)
    commands.add_parser("status", help="progress of each step")
    commands.add_parser("report", help="write data/results.md to browse what is collected")
    args = parser.parse_args(argv)

    root = db.data_dir()
    conn = db.connect(root)
    log = lambda message: print(message, flush=True)  # noqa: E731
    busy = args.command in ("fetch", "process", "run")
    with single_run(root) if busy else nullcontext():
        dispatch(args, conn, root, log)


def dispatch(args, conn: sqlite3.Connection, root: Path, log) -> None:
    if args.command == "import":
        print(inventory.import_file(conn, args.path))
    elif args.command == "overview":
        overview(conn)
    elif args.command == "search":
        results = search(conn, " ".join(args.words), args.limit)
        for row in results:
            snippet = " ".join(row["snippet"].split())
            print(f"{row['url']}  @{row['owner']}  {(row['saved_at'] or '')[:10]}\n    {snippet}")
        if not results:
            print("No matches.")
    elif args.command == "select-trial":
        print(f"{select_trial(conn, args.size)} items in the trial sample")
    elif args.command == "fetch":
        print(fetch(conn, root, trial=args.trial, limit=args.limit, daily_cap=args.daily_cap, log=log))
    elif args.command == "process":
        print(f"{process(conn, root, trial=args.trial, limit=args.limit, log=log)} videos handled")
    elif args.command == "run":
        run(conn, root, daily_cap=args.daily_cap, log=log)
    elif args.command == "summarize":
        with single_run(root, "summarize"):
            try:
                summarize(conn, root, limit=args.limit, model=args.model, log=log)
            finally:
                path, count = write_summaries(conn, root)
                print(f"{count} summaries in {path}")
    elif args.command == "workouts":
        path, count, have = write_workouts(conn, root)
        print(f"{count} exercise items ({have} with video) in {path}")
    elif args.command == "status":
        status(conn)
        print(f"Summaries: {conn.execute('SELECT COUNT(*) FROM summaries').fetchone()[0]}")
    elif args.command == "report":
        path, count = write_report(conn, root)
        print(f"{count} videos written to {path}")


if __name__ == "__main__":
    main()

"""Command line: import, overview, search, select-trial, fetch, process, run, summarize, status, report, workouts, topics, dashboard, schedule."""
import argparse
import collections
import hashlib
import sqlite3
import time
from contextlib import nullcontext
from pathlib import Path

from . import db, inventory
from .fetch import fetch
from .process import process
from .report import write_report, write_summaries
from .run import run, single_run
from .schedule import ensure, install, jobs, read_table
from .search import search
from .summarize import DAILY_TARGET, done_today, summarize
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
    get.add_argument("--daily-cap", type=int, default=150)
    work = commands.add_parser("process", help="transcripts and pictures for downloaded videos")
    everything = commands.add_parser("run", help="download and process everything; keeps going for days")
    everything.add_argument("--daily-cap", type=int, default=150)
    commands.add_parser("workouts", help="list exercise videos and collect them in data/workouts/")
    themes = commands.add_parser("topics", help="group everything by subject into data/topics.md")
    themes.add_argument("--count", type=int, default=0, help="number of topics (default: chosen from the size)")
    board = commands.add_parser("dashboard", help="a web page of progress and schedule: data/dashboard.html")
    board.add_argument("--watch", action="store_true", help="refresh the numbers every 30 seconds")
    board.add_argument("--serve", action="store_true", help="also serve it at http://localhost:PORT")
    board.add_argument("--port", type=int, default=8765)
    timer = commands.add_parser("schedule", help="keep everything running through cron")
    timer.add_argument("action", choices=("on", "off", "status", "batch-on", "batch-off"))
    detail = commands.add_parser("claude-batch", help="detailed summaries by a headless Claude, every picture read")
    detail.add_argument("--count", type=int, default=3)
    detail.add_argument("--loop", action="store_true", help="start the next batch as soon as one ends; stop when none saved")
    detail.add_argument("--model", default="", help="a model alias for claude, default: its own default")
    commands.add_parser("ensure", help="start the run and dashboard if they are not running")
    commands.add_parser("daily", help="rebuild topics, the workout list and other pages")
    brief = commands.add_parser("summarize", help="summaries with agy; run in your own terminal")
    brief.add_argument("--limit", type=int, help=f"videos in this run (default: what is left of today's {DAILY_TARGET})")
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
            limit = max(0, DAILY_TARGET - done_today(conn)) if args.limit is None else args.limit
            if limit <= 0:
                print(f"Today's {DAILY_TARGET} summaries are done. Use --limit to make more.")
                return
            try:
                summarize(conn, root, limit=limit, model=args.model, log=log)
            finally:
                path, count = write_summaries(conn, root)
                print(f"{count} summaries in {path}")
    elif args.command == "workouts":
        path, count, have = write_workouts(conn, root)
        print(f"{count} exercise items ({have} with video) in {path}")
    elif args.command == "topics":
        from .topics import write_topics  # loads the grouping libraries only when needed

        with single_run(root, "topics"):
            path, topics, grouped, unsorted = write_topics(conn, root, count=args.count, log=log)
        print(f"{topics} topics from {grouped} items ({unsorted} with too little text) in {path}")
    elif args.command == "dashboard":
        from .dashboard import keep_fresh, write_dashboard

        print(f"Open {write_dashboard(conn, root)} in a web browser", flush=True)
        if args.watch or args.serve:
            with single_run(root, "dashboard"):
                keep_fresh(conn, root, port=args.port if args.serve else 0, log=log)
    elif args.command == "schedule":
        if args.action in ("on", "off"):
            install(root, args.action == "on")
        elif args.action in ("batch-on", "batch-off"):
            install(root, True, batch=args.action == "batch-on")
        table = read_table().splitlines()
        ours = [job for job in jobs(db.PROJECT, True) if job in table]
        print("Scheduled:" if ours else "Nothing is scheduled.", *ours, sep="\n")
    elif args.command == "claude-batch":
        from .claude_batch import run_batch

        with single_run(root, "claude_batch"):
            while True:
                saved = run_batch(conn, root, count=args.count, model=args.model, log=log)
                print(time.strftime("%d %b %H:%M"), f"{saved} saved", flush=True)
                if not args.loop or saved == 0:  # nothing left, or a problem: cron tries again later
                    break
    elif args.command == "ensure":
        ensure(conn, root, log=log)
    elif args.command == "daily":
        from .topics import write_topics

        print(time.strftime("%d %b %H:%M daily rebuild"), flush=True)
        write_workouts(conn, root)
        write_summaries(conn, root)
        with single_run(root, "topics"):
            write_topics(conn, root, log=log)
        print("done", flush=True)
    elif args.command == "status":
        status(conn)
        print(f"Summaries: {conn.execute('SELECT COUNT(*) FROM summaries').fetchone()[0]}")
    elif args.command == "report":
        path, count = write_report(conn, root)
        print(f"{count} videos written to {path}")


if __name__ == "__main__":
    main()

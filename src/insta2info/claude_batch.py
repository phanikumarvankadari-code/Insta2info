"""Detailed summaries made by a headless Claude: every picture is opened, one video per call.

Meant for cron. The model gets only the Read tool, in a throwaway folder holding one video's caption,
transcript and pictures. It returns the record as structured output and this code validates and stores it,
so the model never writes to the database or runs commands. Never uses `agy`.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

from . import db
from .summarize import BY_CLAUDE, RULES

BATCH_MODEL = "Claude (batch, all pictures read)"
MAX_TRIES = 3
# Signs that the account, not the video, is the problem. These never count as a try, and the batch stops
# so the next cron run (15 minutes later) retries from the same place.
STOP_SIGNS = ("rate limit", "rate_limit", "usage limit", "limit reached", "overloaded", "429", "529",
              "quota", "credit balance", "not logged in", "please run /login", "authentication", "oauth",
              "could not resolve", "connection", "network", "econnreset", "etimedout")
SCHEMA_FILE = db.PROJECT / "scripts" / "agy_test" / "record.schema.json"
WEAK_FIRST = ("DeG_5xov2_0", "Dfte8WDzO-o")  # hand-made records known to be unreliable

TABLES = """
CREATE TABLE IF NOT EXISTS summaries_old (
    id TEXT, record TEXT, model TEXT, created_at REAL, replaced_at REAL
);
CREATE TABLE IF NOT EXISTS batch_tries (id TEXT PRIMARY KEY, tries INTEGER NOT NULL, last_error TEXT);
"""

PROMPT_EXTRA = """
This is a detailed pass. Accuracy matters more than speed.
- First read caption.txt and transcript.txt, then open EVERY picture in frames/ with the Read tool, in time
  order. The file name gives the time (at_00004.7s.jpg is 4.7 seconds).
- Copy all readable on-screen text into screen_text_seen, in the order shown. Use it, and the caption, to
  correct names the transcript got wrong. If speech and pictures disagree, say so in missing_information.
- List in frames_viewed exactly the picture file names you opened, and nothing else.
- Fill steps, list_items, claims (with reasons and examples, each with its source and time) and
  original_quotes fully. Many reels say "comment X to get a link": record that in missing_information.
- Set transcript_quality honestly (good, partly_garbled, unusable or none).
- Answer with the record only."""


def check(value, schema: dict, path: str = "$") -> list[str]:
    """A small JSON Schema check (object, array, string, enum, required, additionalProperties)."""
    errors = []
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            return [f"{path}: not an object"]
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing {key}")
        props = schema.get("properties", {})
        for key, item in value.items():
            if key in props:
                errors += check(item, props[key], f"{path}.{key}")
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected {key}")
    elif kind == "array":
        if not isinstance(value, list):
            return [f"{path}: not a list"]
        for number, item in enumerate(value):
            errors += check(item, schema.get("items", {}), f"{path}[{number}]")
    elif kind == "string":
        if not isinstance(value, str):
            return [f"{path}: not text"]
        if "enum" in schema and value not in schema["enum"]:
            errors.append(f"{path}: {value!r} not one of {schema['enum']}")
    return errors


def validate(record: dict, frames: list[str], schema: dict | None = None) -> list[str]:
    schema = schema or json.loads(SCHEMA_FILE.read_text())
    errors = check(record, schema)
    if errors:
        return errors
    if not record["takeaway"].strip():
        errors.append("empty takeaway")
    viewed = record["frames_viewed"]
    unknown = sorted(set(viewed) - set(frames))
    if unknown:
        errors.append(f"frames_viewed names pictures that do not exist: {unknown[:3]}")
    if frames and len(set(viewed)) < max(1, int(len(frames) * 0.8)):
        errors.append(f"only {len(set(viewed))} of {len(frames)} pictures reported as viewed")
    return errors


def queue(conn: sqlite3.Connection, limit: int) -> list[str]:
    """Videos to do, in order: unreliable hand-made records, other records made without pictures, new ones."""
    conn.executescript(TABLES)
    ready = "frames_status = 'done' AND transcript_status IN ('done', 'no_audio')"
    tried = "id NOT IN (SELECT id FROM batch_tries WHERE tries >= ?)"
    rows = conn.execute(
        f"""SELECT id, (SELECT record FROM summaries s WHERE s.id = videos.id AND s.model = ?) AS record
            FROM videos WHERE {ready} AND {tried} ORDER BY saved_at""",
        (BY_CLAUDE, MAX_TRIES),
    ).fetchall()
    redo = [r["id"] for r in rows if r["record"] and not json.loads(r["record"]).get("frames_viewed")]
    redo.sort(key=lambda i: i not in WEAK_FIRST)  # stable: weak ones first, then oldest first
    new = [
        row["id"]
        for row in conn.execute(
            f"""SELECT id FROM videos WHERE {ready} AND id NOT IN (SELECT id FROM summaries) AND {tried}
                ORDER BY saved_at DESC""",
            (MAX_TRIES,),
        )
    ]
    return (redo + new)[:limit]


def find_claude(claude: str | None = None) -> str:
    path = claude or os.environ.get("CLAUDE_BIN") or shutil.which("claude") or str(Path.home() / ".local/bin/claude")
    if not Path(path).exists():
        raise SystemExit("Cannot find the claude command. Set CLAUDE_BIN to its full path.")
    return path


def ask(claude: str, work: Path, model: str, frames: list[str], timeout: int = 1200) -> tuple[dict | None, str]:
    """Run one headless call in `work`. Only Read is allowed, and only inside that folder."""
    command = [
        claude, "-p", RULES + PROMPT_EXTRA + "\n\nThe video's files are caption.txt, transcript.txt and frames/ "
        "in the current folder. The pictures, all to be opened with Read:\n" + "\n".join(f"frames/{n}" for n in frames),
        "--output-format", "json", "--json-schema", json.dumps(json.loads(SCHEMA_FILE.read_text())),
        "--tools", "Read", "--allowedTools", "Read", "--permission-mode", "dontAsk", "--disable-slash-commands",
        "--strict-mcp-config", "--no-session-persistence", "--setting-sources", "",
    ]  # fmt: skip
    if model:
        command += ["--model", model]
    try:
        result = subprocess.run(command, cwd=work, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"no answer within {timeout} seconds"
    output = f"{result.stdout}\n{result.stderr}".strip()
    try:
        envelope = json.loads(result.stdout)
        record = envelope.get("structured_output")
        if result.returncode == 0 and not envelope.get("is_error") and isinstance(record, dict):
            return record, output
    except (json.JSONDecodeError, TypeError):
        pass
    return None, output


def store(conn: sqlite3.Connection, video_id: str, record: dict) -> None:
    now = time.time()
    with conn:
        conn.execute(
            "INSERT INTO summaries_old SELECT id, record, model, created_at, ? FROM summaries WHERE id = ?",
            (now, video_id),
        )
        conn.execute(
            "INSERT OR REPLACE INTO summaries (id, record, model, created_at) VALUES (?, ?, ?, ?)",
            (video_id, json.dumps(record, ensure_ascii=False), BATCH_MODEL, now),
        )
        conn.execute("DELETE FROM batch_tries WHERE id = ?", (video_id,))


def fail(conn: sqlite3.Connection, video_id: str, message: str) -> None:
    with conn:
        conn.execute(
            """INSERT INTO batch_tries (id, tries, last_error) VALUES (?, 1, ?)
               ON CONFLICT(id) DO UPDATE SET tries = tries + 1, last_error = excluded.last_error""",
            (video_id, message[-1500:]),
        )


def run_batch(conn: sqlite3.Connection, root: Path, *, count: int = 3, claude: str | None = None,
              model: str = "", log=print, timeout: int = 1200) -> int:
    ids = queue(conn, count)
    if not ids:
        log("Nothing left to summarise.")
        return 0
    claude = find_claude(claude)
    done = 0
    for video_id in ids:
        source = root / "cases" / video_id
        frames = sorted(p.name for p in (source / "frames").glob("*.jpg"))
        row = conn.execute("SELECT caption, transcript FROM videos WHERE id = ?", (video_id,)).fetchone()
        started = time.monotonic()
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            (work / "caption.txt").write_text(row["caption"], encoding="utf-8")
            (work / "transcript.txt").write_text(row["transcript"] or "(no speech found)", encoding="utf-8")
            (work / "frames").mkdir()
            for name in frames:
                shutil.copy(source / "frames" / name, work / "frames" / name)
            record, output = ask(claude, work, model, frames, timeout)
        if record is None and any(sign in output.lower() for sign in STOP_SIGNS):
            log(f"{video_id}: stopping, account or network problem, not counted as a try: {output[-300:]!r}")
            break
        errors = ["no usable answer"] if record is None else validate(record, frames)
        if errors:
            fail(conn, video_id, "; ".join(errors) + "\n" + output[-800:])
            log(f"{video_id}: rejected ({'; '.join(errors)[:300]})")
            continue
        store(conn, video_id, record)
        done += 1
        log(f"{video_id}: saved in {time.monotonic() - started:.0f}s, {len(record['frames_viewed'])}/{len(frames)} "
            f"pictures, quality {record['transcript_quality']}: {record['takeaway'][:100]}")
    return done

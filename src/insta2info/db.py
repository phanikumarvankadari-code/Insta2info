"""SQLite storage: one row per saved item, with a status for each processing stage."""
import os
import sqlite3
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    type TEXT,
    saved_at TEXT,
    caption TEXT NOT NULL DEFAULT '',
    hashtags TEXT NOT NULL DEFAULT '',
    owner TEXT NOT NULL DEFAULT '',
    owner_name TEXT NOT NULL DEFAULT '',
    collections TEXT NOT NULL DEFAULT '',
    trial INTEGER NOT NULL DEFAULT 0,
    -- pending, done, no_video, unavailable or error
    fetch_status TEXT NOT NULL DEFAULT 'pending',
    fetch_error TEXT NOT NULL DEFAULT '',
    fetch_attempts INTEGER NOT NULL DEFAULT 0,
    attempted_at REAL,
    duration REAL,
    -- pending, done or error
    frames_status TEXT NOT NULL DEFAULT 'pending',
    -- pending, done, no_audio or error
    transcript_status TEXT NOT NULL DEFAULT 'pending',
    language TEXT NOT NULL DEFAULT '',
    transcript TEXT NOT NULL DEFAULT '',
    process_error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS summaries (
    id TEXT PRIMARY KEY,
    record TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
-- Numbers describing a text, used to group items by subject.
CREATE TABLE IF NOT EXISTS vectors (
    key TEXT PRIMARY KEY,
    vector BLOB NOT NULL
);
-- M* keeps Telugu and Devanagari vowel signs inside words.
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
    id UNINDEXED, caption, hashtags, owner, collections, transcript,
    tokenize = "unicode61 categories 'L* M* N* Co'"
);
"""


def data_dir() -> Path:
    return Path(os.environ.get("INSTA2INFO_DATA") or PROJECT / "data")


def connect(root: Path | None = None) -> sqlite3.Connection:
    root = root or data_dir()
    root.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(root / "insta2info.db", timeout=60)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def index(conn: sqlite3.Connection, video_id: str) -> None:
    """Refresh the search entry of one item. The caller commits."""
    conn.execute("DELETE FROM search WHERE id = ?", (video_id,))
    conn.execute(
        "INSERT INTO search (id, caption, hashtags, owner, collections, transcript) "
        "SELECT id, caption, hashtags, owner || ' ' || owner_name, collections, transcript "
        "FROM videos WHERE id = ?",
        (video_id,),
    )

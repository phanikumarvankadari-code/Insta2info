"""Step 1: read saved links from an extract file or a plain list of URLs."""
import json
import re
import sqlite3
from pathlib import Path

from . import db

POST_URL = re.compile(r"https?://(?:www\.)?instagram\.com/(?:[\w.]+/)?(p|reel|reels|tv)/([A-Za-z0-9_-]+)")


def _item(raw: dict) -> dict | None:
    match = POST_URL.search(str(raw.get("url") or ""))
    if not match:
        return None
    kind, short_code = match.groups()
    owner = raw.get("owner") or {}
    return {
        "id": short_code,
        "url": f"https://www.instagram.com/{'reel' if kind == 'reels' else kind}/{short_code}/",
        "type": raw.get("type") or ("post" if kind == "p" else "reel"),
        "saved_at": raw.get("saved_at"),
        "caption": raw.get("caption") or "",
        "hashtags": " ".join(raw.get("hashtags") or []),
        "owner": owner.get("username") or "",
        "owner_name": owner.get("name") or "",
    }


def read_items(path: Path) -> tuple[list[dict], int]:
    """Return unique items and the number of entries without a usable post link."""
    text = path.read_text(encoding="utf-8-sig")
    collections: dict[str, set[str]] = {}
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        entries = list(data.get("saved_posts") or [])
        for collection in data.get("saved_collections") or []:
            for media in collection.get("media") or []:
                entries.append(media)
                match = POST_URL.search(str(media.get("url") or ""))
                if match:
                    collections.setdefault(match.group(2), set()).add(collection.get("name") or "")
    else:
        entries = [{"url": line} for line in text.splitlines() if line.strip()]

    items: dict[str, dict] = {}
    skipped = 0
    for raw in entries:
        item = _item(raw)
        if item is None:
            skipped += 1
        elif item["id"] not in items:  # saved_posts comes first and has the fuller entry
            items[item["id"]] = item
    for video_id, item in items.items():
        item["collections"] = ", ".join(sorted(collections.get(video_id, set())))
    return list(items.values()), skipped


def import_file(conn: sqlite3.Connection, path: Path) -> dict:
    """Add new items and refresh details of known ones. Processing status is never reset."""
    items, skipped = read_items(path)
    new = 0
    with conn:
        for item in items:
            new += conn.execute("SELECT 1 FROM videos WHERE id = ?", (item["id"],)).fetchone() is None
            # Empty values (for example from a plain URL list) never overwrite known details.
            conn.execute(
                """
                INSERT INTO videos (id, url, type, saved_at, caption, hashtags, owner, owner_name, collections)
                VALUES (:id, :url, :type, :saved_at, :caption, :hashtags, :owner, :owner_name, :collections)
                ON CONFLICT (id) DO UPDATE SET
                    saved_at = COALESCE(excluded.saved_at, saved_at),
                    caption = COALESCE(NULLIF(excluded.caption, ''), caption),
                    hashtags = COALESCE(NULLIF(excluded.hashtags, ''), hashtags),
                    owner = COALESCE(NULLIF(excluded.owner, ''), owner),
                    owner_name = COALESCE(NULLIF(excluded.owner_name, ''), owner_name),
                    collections = COALESCE(NULLIF(excluded.collections, ''), collections)
                """,
                item,
            )
            db.index(conn, item["id"])
    return {"read": len(items), "new": new, "skipped": skipped}

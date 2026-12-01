"""Videos about workouts and exercises: one page, plus a folder of the videos with readable names."""
import json
import os
import re
import shutil
import sqlite3
from pathlib import Path

from .fetch import media_file
from .report import plain

WORDS = re.compile(
    r"(?i)(?<![a-z])(work-?outs?|exercises?|gym|yoga|stretch(?:es|ing)?|push[- ]?ups?|pull[- ]?ups?|squats?|"
    r"planks?|abs|cardio|deadlifts?|fitness|calisthenics|mobility|posture|glutes?|biceps?|triceps?|hiit)(?![a-z])"
)
# Words inside hashtags are often joined together, as in "homeworkout" or "gymmotivation".
TAG_PARTS = ("workout", "exercise", "gym", "yoga", "fitness", "calisthenics", "stretching")


def why(caption: str, hashtags: str, transcript: str, record: dict | None) -> str:
    """The reason an item counts as exercise content, or an empty string."""
    if record is not None and record.get("exercises"):
        return "the summary lists exercises"
    found = {m.lower() for m in WORDS.findall(caption)}
    found |= {part for tag in hashtags.lower().split() for part in TAG_PARTS if part in tag}
    spoken = {m.lower() for m in WORDS.findall(transcript)}
    # One passing word in speech ("a good exercise for founders") is too weak on its own.
    if found or len(spoken) >= 2:
        return "words: " + ", ".join(sorted(found | spoken)[:6])
    return ""


def write_workouts(conn: sqlite3.Connection, root: Path) -> tuple[Path, int, int]:
    """Return the page, the number of matching items and how many of them have their video."""
    rows = conn.execute(
        """SELECT v.*, s.record FROM videos v LEFT JOIN summaries s ON s.id = v.id ORDER BY v.saved_at DESC"""
    ).fetchall()
    folder = root / "workouts"
    folder.mkdir(parents=True, exist_ok=True)
    entries = []
    for row in rows:
        record = json.loads(row["record"]) if row["record"] else None
        reason = why(row["caption"], row["hashtags"], row["transcript"], record)
        if reason:
            entries.append((row, record, reason, media_file(root, row["id"])))

    have = sum(video is not None for *_, video in entries)
    lines = [
        "# Workouts and exercises", "",
        f"{len(entries)} saved items, {have} with the video on this computer (also in `workouts/`).",
        "Matched by words until summaries exist, so some may not belong and some may be missing.", "",
    ]  # fmt: skip
    for row, record, reason, video in entries:
        creator = re.sub(r"[^\w.]", "", row["owner"])
        title = plain(record["takeaway"]) if record else plain(row["caption"])[:90] or row["id"]
        lines += [f"## {title}", "", f"@{creator} · saved {(row['saved_at'] or '')[:10]} · <{row['url']}>", ""]
        if video is None:
            lines += ["*Video not downloaded yet.*", ""]
        else:
            name = f"{(row['saved_at'] or '')[:10]}_{creator}_{row['id']}{video.suffix}"
            copy = folder / name
            if not copy.exists():
                try:
                    os.link(video, copy)  # a second name for the same file: no extra disk space
                except OSError:
                    shutil.copy2(video, copy)
            lines += [f"[Watch the video](workouts/{name})", ""]
        for exercise in (record or {}).get("exercises") or []:
            detail = ", ".join(plain(exercise[k]) for k in ("sets_reps", "how_to", "time") if exercise.get(k))
            lines.append(f"- **{plain(exercise.get('name', ''))}** {detail}")
        lines += ["", f"*Listed because of {reason}.*", ""]
    path = root / "workouts.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path, len(entries), have

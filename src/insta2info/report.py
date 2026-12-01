"""Markdown pages showing what has been collected for each video."""
import json
import os
import re
import sqlite3
from pathlib import Path

from .fetch import media_file


def _block(text: str) -> list[str]:
    """Show text from strangers literally, so that links or markup in it stay inactive."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return [f"{fence}text", text.strip(), fence, ""]


def write_report(conn: sqlite3.Connection, root: Path) -> tuple[Path, int]:
    tested = {case.name for case in (root / "agy_test" / "cases").glob("*/")}
    rows = [
        row
        for row in conn.execute("SELECT * FROM videos ORDER BY saved_at DESC")
        if row["fetch_status"] == "done" or row["id"] in tested
    ]
    # The ones with most to show come first.
    rows.sort(key=lambda r: not (r["transcript"] or r["id"] in tested))
    lines = ["# Results so far", "", f"{len(rows)} videos. Summaries are not made yet.", ""]
    for row in rows:
        # Videos from the first agy test keep their pictures and transcript in its own folder.
        cases = [root / "cases" / row["id"], root / "agy_test" / "cases" / row["id"]]
        case = next((c for c in cases if any(c.glob("frames/*.jpg"))), cases[0])
        transcript = row["transcript"]
        if not transcript and (case / "transcript.txt").exists():
            transcript = (case / "transcript.txt").read_text(encoding="utf-8")
        creator = re.sub(r"[^\w.]", "", row["owner"])
        lines += [f"## @{creator} · {(row['saved_at'] or '')[:10]} · {row['id']}", "", f"<{row['url']}>", ""]
        pictures = sorted(case.glob("frames/*.jpg"))
        if pictures:
            lines += [
                " ".join(
                    f'<img src="{Path(os.path.relpath(p, root)).as_posix()}" width="150">' for p in pictures
                ),
                "",
            ]
        else:
            lines += ["*Pictures not ready yet.*", ""]
        lines += ["**Caption**", ""] + (_block(row["caption"]) if row["caption"] else ["*None*", ""])
        lines += ["**Transcript**", ""] + (_block(transcript) if transcript.strip() else ["*Not ready or no speech*", ""])
    path = root / "results.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path, len(rows)


def plain(value) -> str:
    """One line of model output, with anything that could act as markup or a link removed."""
    return re.sub(r"[<>\[\]`]", "", " ".join(str(value).split())).replace("://", ":\u200b//")


def write_summaries(conn: sqlite3.Connection, root: Path) -> tuple[Path, int]:
    rows = conn.execute(
        """SELECT v.id, v.url, v.owner, v.saved_at, s.record, s.model FROM summaries s JOIN videos v ON v.id = s.id
           ORDER BY v.saved_at DESC"""
    ).fetchall()
    lines = ["# Summaries", "", f"{len(rows)} videos. Claims are the creators' own.", ""]
    for row in rows:
        record = json.loads(row["record"])
        lines += [
            f"## {plain(record.get('takeaway', ''))}",
            "",
            f"*Written by {plain(row['model']) or 'agy'}.*",
            "",
            f"<{row['url']}> by @{re.sub(r'[^\w.]', '', row['owner'])}, saved {(row['saved_at'] or '')[:10]}",
            "",
            *([f"[Watch the video](media/{video.name})", ""] if (video := media_file(root, row["id"])) else []),
            f"**Type:** {plain(record.get('content_type', ''))} · "
            f"**Topics:** {plain(', '.join(record.get('topics') or []))}",
            "",
        ]
        sections = (
            ("Points", "claims", lambda c: "; ".join(
                [c.get("claim", "")]
                + [f"why: {r}" for r in c.get("reasons") or []]
                + [f"example: {e}" for e in c.get("examples") or []]
            ) + f" ({c.get('source', '')} {c.get('time', '')})"),
            ("Steps", "steps", lambda s: f"{s.get('text', '')} ({s.get('source', '')} {s.get('time', '')})"),
            ("Items", "list_items", lambda i: f"{i.get('name', '')}: {i.get('note', '')}"),
            ("Exercises", "exercises", lambda x: f"{x.get('name', '')}: {x.get('sets_reps', '')} {x.get('how_to', '')}"),
            ("You could", "suggested_actions", str),
            ("Quotes", "original_quotes", lambda q: f"{q.get('quote', '')} = {q.get('english', '')}"),
            ("Missing", "missing_information", str),
        )  # fmt: skip
        for title, key, show in sections:
            if record.get(key):
                lines += [f"**{title}**", ""] + [f"- {plain(show(item))}" for item in record[key]] + [""]
    path = root / "summaries_agy.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path, len(rows)

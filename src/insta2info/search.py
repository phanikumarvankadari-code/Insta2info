"""Keyword search over captions, hashtags, creators, collections and transcripts."""
import re
import sqlite3


def _query(terms: list[str], joiner: str) -> str:
    # Each term is quoted so that user input is never read as search syntax.
    return joiner.join(f'"{t}"*' for t in terms)


def search(conn: sqlite3.Connection, text: str, limit: int = 10) -> list[sqlite3.Row]:
    terms = [t for t in re.split(r"\s+", text.replace('"', " ")) if t]
    if not terms:
        return []
    sql = """
        SELECT v.id, v.url, v.owner, v.saved_at,
               snippet(search, -1, '[', ']', '...', 18) AS snippet
        FROM search JOIN videos v ON v.id = search.id
        WHERE search MATCH ? ORDER BY bm25(search) LIMIT ?
    """
    # All words first; if nothing has them all, any of them.
    return conn.execute(sql, (_query(terms, " AND "), limit)).fetchall() or conn.execute(
        sql, (_query(terms, " OR "), limit)
    ).fetchall()

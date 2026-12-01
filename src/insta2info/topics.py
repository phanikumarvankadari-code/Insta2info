"""Step 6: group saved items by what they are about, with a free model that runs on this computer.

Each item is turned into numbers from its caption, speech and (when there is one) summary. Items with
close numbers form a topic, and the topic is named after the words that set it apart. Nothing is sent
anywhere; only the model itself is downloaded, once.
"""
import collections
import hashlib
import json
import math
import re
import sqlite3
from pathlib import Path

import numpy as np

from .fetch import media_file
from .report import plain

REPO = "intfloat/multilingual-e5-small"
REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
MIN_TEXT = 20  # shorter than this says nothing about the subject
MAX_TOPICS = 60
MARKER = "<!-- made by insta2info topics; rewritten on every run -->"

# Requests to the viewer say nothing about the subject.
FILLER = re.compile(
    r"(?i)\bcomment\b\s*(?:down\s+)?[\"'“”‘’]*\w+[\"'“”‘’]*|\bfollow\b[^.!?\n]{0,40}?\bfor more\b[^.!?\n]*|"
    r"\blink(?:s)?\s+(?:is\s+|are\s+)?in\s+(?:my\s+|the\s+)?bio\b|https?://\S+|@[\w.]+|"
    r"#\w*(?:viral|fyp|foryou|explore|trending|reels?\b|reelsinstagram|instagram|instareels?)\w*"
)
# Words too common to name a topic, on top of the usual English list: platform talk and Hindi/Telugu in Latin script.
EXTRA_STOPWORDS = frozenset(
    """comment comments follow followers share save saved send dm link links bio video videos reel reels post
    instagram free guide full complete page new use using used just like make makes made know need want way ways
    day days time thing things people really actually going good great best better let look say says right start
    stop don doesn didn isn aren wasn won ll ve re im dont cant youre
    viral fyp explore explorepage trending reelsinstagram instagramreels foryou
    ka ke ki ko hai hain se me mein aur nahi bhi ye yeh woh kya jo to ho tha thi par apne aap hum mera meri
    ani lo ni ga ee mee meeru kani""".split()
)


class Embedder:
    """multilingual-e5-small through onnxruntime: one unit-length vector per text."""

    name = f"{REPO}@{REVISION}"

    def __init__(self) -> None:
        self._session = None

    def _load(self) -> None:
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        def get(file: str) -> str:
            return hf_hub_download(REPO, f"onnx/{file}", revision=REVISION)

        self._tokenizer = Tokenizer.from_file(get("tokenizer.json"))
        self._tokenizer.enable_truncation(512)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 3  # leave room for a download run working alongside
        self._session = ort.InferenceSession(get("model.onnx"), options, providers=["CPUExecutionProvider"])

    def __call__(self, text: str) -> np.ndarray:
        if self._session is None:
            self._load()
        encoded = self._tokenizer.encode("query: " + text)
        feed = {
            "input_ids": encoded.ids,
            "attention_mask": encoded.attention_mask,
            "token_type_ids": [0] * len(encoded.ids),
        }
        wanted = {i.name for i in self._session.get_inputs()}
        output = self._session.run(None, {k: np.array([v], np.int64) for k, v in feed.items() if k in wanted})
        return unit(output[0][0].mean(axis=0))


def unit(vector: np.ndarray) -> np.ndarray:
    length = np.linalg.norm(vector, axis=-1, keepdims=True)
    return vector / np.where(length > 0, length, 1)


def clean(text: str) -> str:
    return " ".join(FILLER.sub(" ", text).split())


def texts(row: sqlite3.Row) -> list[str]:
    """What an item says, one text per source. Sources that say too little are left out."""
    found = [clean(f"{row['caption']} {' '.join('#' + t for t in row['hashtags'].split() if t not in row['caption'])}")]
    # Telugu often comes out in the wrong script, which would group by script rather than by subject.
    if row["language"] in ("en", "hi"):
        found.append(clean(re.sub(r"\[[\d.]+s\]", " ", row["transcript"])))
    if row["record"]:
        record = json.loads(row["record"])
        found.append(clean(" ".join([record.get("takeaway", ""), *(record.get("topics") or [])])))
    return [t for t in found if len(t) >= MIN_TEXT]


def vector(conn: sqlite3.Connection, text: str, embedder) -> np.ndarray:
    """The numbers for a text, computed once and then kept in the database."""
    key = hashlib.sha256(f"{embedder.name}\n{text}".encode()).hexdigest()
    kept = conn.execute("SELECT vector FROM vectors WHERE key = ?", (key,)).fetchone()
    if kept:
        return np.frombuffer(kept[0], np.float32)
    made = np.asarray(embedder(text), np.float32)
    with conn:
        conn.execute("INSERT OR REPLACE INTO vectors (key, vector) VALUES (?, ?)", (key, made.tobytes()))
    return made


def group(vectors: np.ndarray, count: int) -> tuple[np.ndarray, np.ndarray]:
    """Return a topic number per item and how well each item fits its topic."""
    from sklearn.cluster import KMeans

    # Removing what all items share makes the differences between them count.
    centred = unit(vectors - vectors.mean(axis=0))
    model = KMeans(n_clusters=count, n_init=10, random_state=0).fit(centred)
    fit = (centred * unit(model.cluster_centers_)[model.labels_]).sum(axis=1)
    return model.labels_, fit


def words(text: str) -> set[str]:
    from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

    text = re.sub(r"['’][a-z]+", "", text.lower())  # "I'll" and "don't" must not leave "ll" and "t"
    found = set(re.findall(r"[a-z][a-z0-9]{1,24}", text))
    return found - ENGLISH_STOP_WORDS - EXTRA_STOPWORDS


def name_topics(documents: list[set[str]], labels: np.ndarray, size: int = 4) -> dict[int, str]:
    """Name each topic after words that are common inside it and rarer elsewhere."""
    overall = collections.Counter(w for d in documents for w in d)
    names = {}
    for label in sorted(set(labels.tolist())):
        members = [d for d, own in zip(documents, labels) if own == label]
        inside = collections.Counter(w for d in members for w in d)
        scores = {}
        for word, n in inside.items():
            share, usual = n / len(members), overall[word] / len(documents)
            if n >= min(2, len(members)):
                scores[word] = share * math.log(share / usual + 1e-9)
        best = sorted(scores, key=lambda w: (-scores[w], w))[:size]
        names[label] = ", ".join(best) or "mixed, no common words"
    return names


def default_count(items: int) -> int:
    return max(1, min(MAX_TOPICS, items, round(math.sqrt(items))))


def _entry(row: sqlite3.Row, root: Path) -> list[str]:
    record = json.loads(row["record"]) if row["record"] else None
    title = plain(record["takeaway"] if record else clean(row["caption"]) or row["caption"])[:160] or row["id"]
    creator = re.sub(r"[^\w.]", "", row["owner"])
    video = media_file(root, row["id"])
    watch = f" · [video](../media/{video.name})" if video else ""
    return [f"- {title}", f"  @{creator} · saved {(row['saved_at'] or '')[:10]} · <{row['url']}>{watch}"]


def write_topics(
    conn: sqlite3.Connection, root: Path, *, count: int = 0, embedder=None, log=print
) -> tuple[Path, int, int, int]:
    """Return the index page, the number of topics, items grouped and items with too little text."""
    embedder = embedder or Embedder()
    rows = conn.execute(
        """SELECT v.*, s.record FROM videos v LEFT JOIN summaries s ON s.id = v.id ORDER BY v.saved_at DESC"""
    ).fetchall()
    grouped, vectors, documents, unsorted = [], [], [], []
    for number, row in enumerate(rows, 1):
        found = texts(row)
        if not found:
            unsorted.append(row)
            continue
        grouped.append(row)
        vectors.append(unit(np.sum([vector(conn, t, embedder) for t in found], axis=0)))
        documents.append(words(" ".join(found)))
        if number % 100 == 0:
            log(f"{number}/{len(rows)} items read")

    folder = root / "topics"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.md"):
        if old.read_text(encoding="utf-8").startswith(MARKER):
            old.unlink()

    topics = []
    if grouped:
        count = min(count, len(grouped)) if count > 0 else default_count(len(grouped))
        labels, fit = group(np.array(vectors), count)
        names = name_topics(documents, labels)
        for label, name in names.items():
            members = [i for i in range(len(grouped)) if labels[i] == label]
            members.sort(key=lambda i: -fit[i])  # the most typical items come first
            topics.append((name, [grouped[i] for i in members]))
        topics.sort(key=lambda t: -len(t[1]))
    if unsorted:
        topics.append(("Not enough text yet", unsorted))

    spoken = sum(bool(r["transcript"]) for r in grouped)
    index = [
        MARKER, "# Topics", "",
        f"{len(grouped)} items grouped, {spoken} of them using speech as well as the caption. "
        f"{len(unsorted)} have too little text so far.",
        "Groups and names are made by the computer and will shift as more videos are processed.", "",
    ]  # fmt: skip
    for position, (name, members) in enumerate(topics, 1):
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60]
        page = folder / f"{position:02d}-{slug}.md"
        lines = [MARKER, f"# {name}", "", f"{len(members)} items, most typical first. [All topics](../topics.md)", ""]
        for row in members:
            lines += _entry(row, root)
        page.write_text("\n".join(lines) + "\n", encoding="utf-8")
        index += [f"## [{name}](topics/{page.name}) ({len(members)})", ""]
        index += [f"- {plain(clean(row['caption']) or row['caption'])[:110]}" for row in members[:3]] + [""]
    path = root / "topics.md"
    path.write_text("\n".join(index), encoding="utf-8")
    return path, len(topics) - bool(unsorted), len(grouped), len(unsorted)

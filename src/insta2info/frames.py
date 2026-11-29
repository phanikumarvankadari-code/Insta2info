"""Step 4: pictures at scene changes and even intervals, without near-identical repeats."""
import re
import subprocess
from pathlib import Path

MAX_FRAMES = 10
EVEN_FRAMES = 8
# Mean grey-level difference (0-255) below which two pictures count as the same. Kept low so that
# slides that differ only in their text are not dropped.
SAME_PICTURE = 2.0


def _run(args: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(args, check=True, capture_output=True, timeout=600, **kwargs)


def probe_duration(video: Path) -> float:
    out = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)])
    return float(out.stdout.decode().strip())


def scene_times(video: Path) -> list[float]:
    result = _run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-i", str(video), "-an",
         "-vf", "select='gt(scene,0.3)',showinfo", "-f", "null", "-"]
    )  # fmt: skip
    # Half a second after a cut avoids transition frames.
    return [float(t) + 0.5 for t in re.findall(r"pts_time:([\d.]+)", result.stderr.decode(errors="replace"))]


def _thumbnail(picture: Path) -> bytes:
    return _run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(picture), "-vf", "scale=64:64,format=gray",
         "-f", "rawvideo", "-"]
    ).stdout  # fmt: skip


def difference(a: bytes, b: bytes) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / max(len(a), 1)


def spread(items: list, count: int) -> list:
    """Pick `count` items spaced evenly through the list, keeping both ends."""
    if len(items) <= count:
        return items
    return [items[round(i * (len(items) - 1) / (count - 1))] for i in range(count)]


def extract_frames(video: Path, out_dir: Path, max_frames: int = MAX_FRAMES) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.jpg"):
        old.unlink()
    duration = probe_duration(video)
    times = [duration * (i + 0.5) / EVEN_FRAMES for i in range(EVEN_FRAMES)]
    times += [t for t in spread(scene_times(video), 24) if t < duration - 0.1]

    kept: list[tuple[Path, bytes]] = []
    for t in sorted(times):
        path = out_dir / f"at_{t:07.1f}s.jpg"
        if path.exists():
            continue
        _run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
             "-vf", "scale='min(720,iw)':-2", "-q:v", "3", str(path)]
        )  # fmt: skip
        if not path.exists():  # a time past the last video frame
            continue
        thumb = _thumbnail(path)
        if any(difference(thumb, other) < SAME_PICTURE for _, other in kept):
            path.unlink()
        else:
            kept.append((path, thumb))

    chosen = spread([p for p, _ in kept], max_frames)
    for path, _ in kept:
        if path not in chosen:
            path.unlink()
    return chosen

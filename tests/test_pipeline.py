import json
import stat
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from insta2info import db, inventory  # noqa: E402
from insta2info.cli import select_trial  # noqa: E402
from insta2info.fetch import classify, fetch  # noqa: E402
from insta2info.frames import extract_frames  # noqa: E402
from insta2info.process import process  # noqa: E402
from insta2info.report import write_report, write_summaries  # noqa: E402
from insta2info.run import run, single_run  # noqa: E402
from insta2info.search import search  # noqa: E402
from insta2info.summarize import summarize  # noqa: E402
from insta2info.workouts import why, write_workouts  # noqa: E402


def make_extract(tmp_path: Path, count: int = 5) -> Path:
    posts = [
        {
            "url": f"https://www.instagram.com/reel/ID{i}/",
            "type": "reel",
            "saved_at": f"2026-0{1 + i % 9}-01T10:00:00",
            "caption": f"caption number {i}",
            "hashtags": ["ai"],
            "owner": {"username": f"user{i}", "name": "Name"},
        }
        for i in range(count)
    ]
    posts[0]["caption"] = "ఉదయం అలవాట్లు morning habits"
    data = {
        "saved_posts": posts,
        "saved_collections": [{"name": "Marketing", "media": [{"url": posts[1]["url"]}, {"url": "nonsense"}]}],
    }
    path = tmp_path / "extract.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "data"
    conn = db.connect(root)
    inventory.import_file(conn, make_extract(tmp_path))
    return conn, root, tmp_path


def fake_downloader(tmp_path: Path, body: str) -> str:
    script = tmp_path / "fake-yt-dlp"
    script.write_text(f"#!{sys.executable}\nimport sys, pathlib\nargs = sys.argv\n{body}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


SUCCEED = (
    "out = args[args.index('-o') + 1].replace('%(ext)s', 'mp4')\n"
    "pathlib.Path(out).write_bytes(b'video')"
)


def statuses(conn):
    return dict(conn.execute("SELECT id, fetch_status FROM videos").fetchall())


def test_import_is_repeatable_and_keeps_status(library):
    conn, _, tmp_path = library
    conn.execute("UPDATE videos SET fetch_status = 'done' WHERE id = 'ID2'")
    conn.commit()
    plain = tmp_path / "links.txt"
    plain.write_text("https://www.instagram.com/p/ID2/\nhttps://example.com/x\nhttps://instagram.com/reels/NEW/\n")
    assert inventory.import_file(conn, plain) == {"read": 2, "new": 1, "skipped": 1}
    row = conn.execute("SELECT * FROM videos WHERE id = 'ID2'").fetchone()
    assert (row["fetch_status"], row["caption"], row["owner"]) == ("done", "caption number 2", "user2")
    assert conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 6
    assert conn.execute("SELECT COUNT(*) FROM search").fetchone()[0] == 6
    assert conn.execute("SELECT collections FROM videos WHERE id = 'ID1'").fetchone()[0] == "Marketing"


def test_search_handles_telugu_and_odd_input(library):
    conn = library[0]
    assert [r["id"] for r in search(conn, "ఉదయం")] == ["ID0"]
    assert [r["id"] for r in search(conn, "morning nothing")] == ["ID0"]
    assert [r["id"] for r in search(conn, "marketing")] == ["ID1"]
    assert search(conn, '" OR NOT (') == []
    assert search(conn, "   ") == []


def test_classify():
    assert classify("ERROR: There is no video in this post") == "no_video"
    assert classify("ERROR: rate-limit reached or login required") == "blocked"
    assert classify("ERROR: HTTP Error 404: Not Found") == "unavailable"
    assert classify("ERROR: something new") == "error"


def test_fetch_resumes_without_repeating(library):
    conn, root, tmp_path = library
    ok = fake_downloader(tmp_path, SUCCEED)
    assert fetch(conn, root, limit=2, delay=(0, 0), downloader=ok, log=str) == {"done": 2}
    assert fetch(conn, root, delay=(0, 0), downloader=ok, log=str) == {"done": 3}
    assert fetch(conn, root, delay=(0, 0), downloader="/nonexistent", log=str) == {}


def test_fetch_stops_when_blocked_and_keeps_attempts(library):
    conn, root, tmp_path = library
    blocked = fake_downloader(tmp_path, "sys.exit('ERROR: rate-limit reached or login required')")
    assert fetch(conn, root, delay=(0, 0), downloader=blocked, log=str) == {"blocked": 2}
    assert sorted(statuses(conn).values()) == ["error", "error", "pending", "pending", "pending"]
    assert conn.execute("SELECT SUM(fetch_attempts) FROM videos").fetchone()[0] == 0


def test_fetch_daily_cap_and_permanent_results(library):
    conn, root, tmp_path = library
    no_video = fake_downloader(tmp_path, "sys.exit('ERROR: There is no video in this post')")
    assert fetch(conn, root, daily_cap=3, delay=(0, 0), downloader=no_video, log=str) == {"no_video": 3}
    assert fetch(conn, root, daily_cap=3, delay=(0, 0), downloader=no_video, log=str) == {}


def test_trial_is_stable(library):
    conn = library[0]
    assert select_trial(conn, 3) == 3
    first = {r[0] for r in conn.execute("SELECT id FROM videos WHERE trial = 1")}
    assert {"ID0", "ID1"} <= first
    assert select_trial(conn, 3) == 3
    assert {r[0] for r in conn.execute("SELECT id FROM videos WHERE trial = 1")} == first


def make_video(path: Path, source: str, audio: bool) -> None:
    sound = ["-f", "lavfi", "-i", "sine=duration=4"] if audio else []
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", source, *sound, "-t", "4",
         "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )  # fmt: skip


def test_frames_drop_repeats(tmp_path):
    still, moving = tmp_path / "still.mp4", tmp_path / "moving.mp4"
    make_video(still, "color=c=blue:size=360x640:rate=10", audio=False)
    make_video(moving, "testsrc=size=360x640:rate=10", audio=False)
    assert len(extract_frames(still, tmp_path / "a")) == 1
    assert 1 < len(extract_frames(moving, tmp_path / "b")) <= 10


def test_process_once_and_searchable(library):
    conn, root, _ = library
    (root / "media").mkdir(parents=True)
    make_video(root / "media" / "ID0.mp4", "testsrc=size=360x640:rate=10", audio=True)
    make_video(root / "media" / "ID1.mp4", "testsrc=size=360x640:rate=10", audio=False)
    conn.execute("UPDATE videos SET fetch_status = 'done' WHERE id IN ('ID0', 'ID1')")
    conn.commit()
    calls = []

    def transcriber(video):
        calls.append(video.stem)
        return "[0.0s] spoken pineapple", "en"

    assert process(conn, root, transcriber=transcriber, log=str) == 2
    assert process(conn, root, transcriber=transcriber, log=str) == 0
    assert calls == ["ID0"]
    assert [r["id"] for r in search(conn, "pineapple")] == ["ID0"]
    assert (root / "cases" / "ID1" / "transcript.txt").read_text() == ""
    assert list((root / "cases" / "ID0" / "frames").glob("*.jpg"))


def test_report_keeps_strangers_text_inactive(library):
    conn, root, _ = library
    conn.execute("UPDATE videos SET fetch_status = 'done', caption = ? WHERE id = 'ID0'", ("``` ![x](http://e/x)",))
    conn.commit()
    frames = root / "cases" / "ID0" / "frames"
    frames.mkdir(parents=True)
    (frames / "at_1.jpg").write_bytes(b"x")
    path, count = write_report(conn, root)
    text = path.read_text(encoding="utf-8")
    assert count == 1
    assert "````text\n``` ![x](http://e/x)\n````" in text
    assert 'src="cases/ID0/frames/at_1.jpg"' in text


def video_downloader(tmp_path):
    sample = tmp_path / "sample.mp4"
    make_video(sample, "testsrc=size=360x640:rate=10", audio=True)
    return fake_downloader(
        tmp_path,
        "out = args[args.index('-o') + 1].replace('%(ext)s', 'mp4')\n"
        f"pathlib.Path(out).write_bytes(pathlib.Path({str(sample)!r}).read_bytes())",
    )


def test_run_waits_at_cap_and_does_not_loop_on_failures(library):
    conn, root, tmp_path = library
    waits = []

    class Stop(Exception):
        pass

    def sleep(seconds):
        waits.append(seconds)
        raise Stop

    def broken(video):
        raise RuntimeError("no speech model")

    with pytest.raises(Stop):
        run(conn, root, daily_cap=2, delay=(0, 0), downloader=video_downloader(tmp_path), transcriber=broken,
            sleep=sleep, log=str)
    assert sorted(statuses(conn).values()).count("done") == 2
    assert waits == [1800]


def test_run_finishes_everything(library):
    conn, root, tmp_path = library
    run(conn, root, delay=(0, 0), downloader=video_downloader(tmp_path), transcriber=lambda v: ("words", "en"),
        sleep=pytest.fail, log=str)
    done = conn.execute("SELECT COUNT(*) FROM videos WHERE transcript_status = 'done' AND frames_status = 'done'")
    assert done.fetchone()[0] == 5


def test_run_ends_when_blocked(library):
    conn, root, tmp_path = library
    blocked = fake_downloader(tmp_path, "sys.exit('ERROR: rate-limit reached or login required')")
    run(conn, root, delay=(0, 0), downloader=blocked, transcriber=lambda v: ("", ""), sleep=pytest.fail, log=str)
    assert "done" not in statuses(conn).values()


def test_only_one_run_at_a_time(tmp_path):
    with single_run(tmp_path):
        with pytest.raises(SystemExit):
            with single_run(tmp_path):
                pass


def ready_for_summary(conn, root, ids):
    for video_id in ids:
        frames = root / "cases" / video_id / "frames"
        frames.mkdir(parents=True)
        (frames / "at_1.0s.jpg").write_bytes(b"x")
        conn.execute(
            "UPDATE videos SET frames_status = 'done', transcript_status = 'done' WHERE id = ?", (video_id,)
        )
    conn.commit()


def test_summarize_saves_once_and_stops_on_failure(library, monkeypatch):
    conn, root, tmp_path = library
    monkeypatch.delenv("CLAUDECODE", raising=False)
    ready_for_summary(conn, root, ["ID0", "ID1"])
    broken = fake_downloader(tmp_path, "print('{\"status\": \"ERROR\", \"error\": \"quota\"}'); sys.exit(1)")
    assert summarize(conn, root, agy=broken, pause=0, log=str) == 0
    assert len(list((root / "logs").glob("summary_failed_*"))) == 1
    good = fake_downloader(
        tmp_path,
        "import json, os\n"
        "assert os.listdir('.') == ['at_1.0s.jpg']\n"
        "record = {'takeaway': 'see <img src=http://e/x>', 'topics': ['a'], 'suggested_actions': ['do']}\n"
        "print(json.dumps({'status': 'SUCCESS', 'structured_output': record}))",
    )
    assert summarize(conn, root, agy=good, pause=0, log=str) == 2
    assert summarize(conn, root, agy=good, pause=0, log=str) == 0
    path, count = write_summaries(conn, root)
    text = path.read_text(encoding="utf-8")
    assert count == 2 and "<img" not in text and "http://e" not in text and "- do" in text


def test_summarize_refuses_inside_a_coding_agent(library, monkeypatch):
    conn, root, _ = library
    monkeypatch.setenv("CLAUDECODE", "1")
    with pytest.raises(SystemExit, match="own terminal"):
        summarize(conn, root, agy="true", log=str)


def test_workout_words():
    assert why("5 push-ups and squats", "", "", None)
    assert why("", "homeworkout", "", None)
    assert why("a good exercise", "", "", None)
    assert not why("absolutely gymnastic startup", "ai", "a good exercise for founders", None)
    assert why("", "", "", {"exercises": [{"name": "plank"}]})


def test_workouts_page_keeps_videos(library):
    conn, root, _ = library
    conn.execute("UPDATE videos SET caption = 'leg workout' WHERE id IN ('ID0', 'ID1')")
    conn.commit()
    (root / "media").mkdir(parents=True)
    (root / "media" / "ID0.mp4").write_bytes(b"video")
    path, count, have = write_workouts(conn, root)
    assert (count, have) == (2, 1)
    assert write_workouts(conn, root)[1:] == (2, 1)
    (copy,) = (root / "workouts").iterdir()
    assert copy.read_bytes() == b"video" and f"(workouts/{copy.name})" in path.read_text(encoding="utf-8")
    assert (root / "media" / "ID0.mp4").exists()


def test_photo_posts_are_not_failures(library):
    conn, root, tmp_path = library
    conn.execute("UPDATE videos SET type = 'post' WHERE id = 'ID0'")
    conn.execute("UPDATE videos SET fetch_status = 'done' WHERE id NOT IN ('ID0', 'ID1')")
    conn.commit()
    none = fake_downloader(tmp_path, "sys.exit('ERROR: No video formats found!')")
    fetch(conn, root, delay=(0, 0), downloader=none, log=str)
    assert (statuses(conn)["ID0"], statuses(conn)["ID1"]) == ("no_video", "error")

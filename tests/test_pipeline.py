import http.client
import json
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from insta2info import db, inventory  # noqa: E402
from insta2info.cli import select_trial  # noqa: E402
from insta2info.dashboard import first_pause, plan, processed_times, server, summaries_end, write_dashboard  # noqa: E402
from insta2info.fetch import classify, fetch, seconds_until_slot  # noqa: E402
from insta2info.frames import extract_frames  # noqa: E402
from insta2info.process import process  # noqa: E402
from insta2info.report import write_report, write_summaries  # noqa: E402
from insta2info.run import run, single_run  # noqa: E402
from insta2info.schedule import ensure, install  # noqa: E402
from insta2info.search import search  # noqa: E402
from insta2info.summarize import BY_CLAUDE, done_today, summarize  # noqa: E402
from insta2info.topics import clean, write_topics  # noqa: E402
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
    # A scheduled restart must leave Instagram alone for a while.
    assert ensure(conn, root, start=lambda *a: None, log=str) == ["dashboard"]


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
    assert not why("gym workout", "gym", "", {"exercises": []})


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
    # A summary without exercises takes the item off the list, but never deletes the video.
    with conn:
        conn.execute("INSERT INTO summaries VALUES ('ID0', '{\"takeaway\": \"talk\", \"exercises\": []}', '', 0)")
    assert write_workouts(conn, root)[1:] == (1, 0)
    assert not list((root / "workouts").iterdir())
    assert (root / "media" / "ID0.mp4").read_bytes() == b"video"


def test_photo_posts_are_not_failures(library):
    conn, root, tmp_path = library
    conn.execute("UPDATE videos SET type = 'post' WHERE id = 'ID0'")
    conn.execute("UPDATE videos SET fetch_status = 'done' WHERE id NOT IN ('ID0', 'ID1')")
    conn.commit()
    none = fake_downloader(tmp_path, "sys.exit('ERROR: No video formats found!')")
    fetch(conn, root, delay=(0, 0), downloader=none, log=str)
    assert (statuses(conn)["ID0"], statuses(conn)["ID1"]) == ("no_video", "error")


def test_exercise_videos_download_first(library):
    conn, root, tmp_path = library
    with conn:
        conn.execute("UPDATE videos SET caption = 'morning stretching' WHERE id = 'ID0'")  # the oldest item
    fetch(conn, root, limit=2, delay=(0, 0), downloader=fake_downloader(tmp_path, SUCCEED), log=str)
    assert [i for i, s in statuses(conn).items() if s == "done"] == ["ID0", "ID4"]


class FakeEmbedder:
    """Numbers that follow which of two subjects a text is about."""

    name = "fake"

    def __init__(self):
        self.calls = 0

    def __call__(self, text):
        self.calls += 1
        return [text.count("squat") + 0.01, text.count("invoice") + 0.01, 0.1]


def test_topics_group_items_and_reuse_numbers(library):
    conn, root, _ = library
    captions = {
        "ID0": "squat form and squat depth for legs #fitness",
        "ID1": "squat warmup, then squat sets for legs",
        "ID2": "send every invoice early and track each invoice",
        "ID3": "invoice template: number your invoice [link](http://bad.example)",
        "ID4": "Comment “API” follow for more",
    }
    with conn:
        for video_id, caption in captions.items():
            conn.execute("UPDATE videos SET caption = ?, hashtags = '' WHERE id = ?", (caption, video_id))
    (root / "topics").mkdir(parents=True)
    (root / "topics" / "mine.md").write_text("my own note", encoding="utf-8")
    embedder = FakeEmbedder()

    path, topics, grouped, unsorted = write_topics(conn, root, count=2, embedder=embedder, log=lambda m: None)

    assert (topics, grouped, unsorted) == (2, 4, 1)
    pages = {p.name: p.read_text(encoding="utf-8") for p in (root / "topics").glob("*.md")}
    squat = next(t for n, t in pages.items() if "squat" in n)
    assert "ID0" in squat and "ID1" in squat and "ID2" not in squat
    assert "[link]" not in "".join(pages.values())
    assert "Not enough text yet" in path.read_text(encoding="utf-8")
    assert pages["mine.md"] == "my own note"

    calls = embedder.calls
    write_topics(conn, root, count=2, embedder=embedder, log=lambda m: None)
    assert embedder.calls == calls
    assert len(list((root / "topics").glob("*.md"))) == len(pages)


def test_topics_ignore_requests_to_the_viewer():
    assert clean("Comment “AGENT” and read about agents. Link in bio #viralreels @someone") == (
        "and read about agents."
    )


def test_plan_keeps_to_the_daily_cap():
    now = 1_000_000.0
    planned = plan([now - 100], [True, False, False, False], now, 10, cap=3)
    times = [t for t, _ in planned]
    assert times[:2] == [now + 10, now + 20]
    assert times[2] == now - 100 + 86400 and times[3] == now + 10 + 86400
    assert [e for _, e in planned] == [True, False, False, False]
    assert first_pause([now, *times], 3600) == (times[1], times[2])
    assert first_pause([now, now + 10], 3600) is None


def test_dashboard_counts_without_personal_text(library):
    conn, root, _ = library
    with conn:
        conn.execute("UPDATE videos SET caption = 'secret yoga </script> note' WHERE id = 'ID0'")
    (root / "topics.md").write_text("## [yoga </script>](topics/01-yoga.md) (3)\n", encoding="utf-8")
    page = write_dashboard(conn, root).read_text(encoding="utf-8")
    data = json.loads((root / "dashboard-data.js").read_text(encoding="utf-8")[len("window.insta2info("):-3])
    assert set(data["forecast"]) == {"50", "100", "150", "200"} and data["forecast"]["100"]["download"] > time.time()
    assert data["counts"]["total"] == 5 and data["counts"]["waiting"] == 5 and data["state"] == "stopped"
    assert data["plan"][0][1] is True and data["topics"]["top"] == [["yoga </script>", 3]]
    assert "secret" not in page and "instagram.com" not in page and "__DATA__" not in page
    assert page.count("</script>") == 2


def test_dashboard_server_gives_out_only_the_page(library):
    conn, root, _ = library
    write_dashboard(conn, root)
    web = server(root, 0)
    threading.Thread(target=web.serve_forever, daemon=True).start()

    def get(path, host="localhost"):
        link = http.client.HTTPConnection("127.0.0.1", web.server_port, timeout=10)
        link.request("GET", path, headers={"Host": f"{host}:{web.server_port}"})
        answer = link.getresponse()
        return answer.status, answer.read()

    try:
        assert get("/")[0] == 200 and get("/dashboard-data.js?5")[1].startswith(b"window.insta2info(")
        for path in ("/insta2info.db", "/../README.md", "/media/ID0.mp4"):
            assert get(path)[0] == 404
        assert get("/", host="evil.example")[0] == 404
        assert web.server_address[0] == "127.0.0.1"
    finally:
        web.shutdown()
        web.server_close()


def test_wait_ends_when_the_next_slot_opens(library):
    conn, _, _ = library
    now = time.time()
    with conn:
        conn.execute("UPDATE videos SET attempted_at = ? WHERE id = 'ID0'", (now - 86000,))
        conn.execute("UPDATE videos SET attempted_at = ? WHERE id = 'ID1'", (now - 100,))
    assert seconds_until_slot(conn, 3) == 0
    assert 300 < seconds_until_slot(conn, 2) <= 400
    assert 86200 < seconds_until_slot(conn, 1) <= 86300


def test_end_dates():
    now = 0.0
    assert processed_times([[100, False], [101, False]], 1, now, 10) == [10, 110, 120]
    # 5 ready now at 2 a day: batches on days 0, 1 and 2.
    assert summaries_end(5, [], 2, now) == 2 * 86400
    # A video that is ready later than the batches needs holds the end back.
    assert summaries_end(1, [3 * 86400 + 5], 50, now) == 4 * 86400
    assert summaries_end(0, [], 50, now) == now


def test_ensure_starts_only_what_is_missing(library):
    conn, root, _ = library
    started = []
    start = lambda root, arguments, log_name: started.append(arguments[0])  # noqa: E731
    with single_run(root, "dashboard"), single_run(root):
        assert ensure(conn, root, start=start, log=str) == []
    assert ensure(conn, root, start=start, log=str) == ["dashboard", "run"] and started == ["dashboard", "run"]
    with conn:
        conn.execute("UPDATE videos SET fetch_status = 'no_video'")
    assert ensure(conn, root, start=start, log=str) == ["dashboard"]


def test_schedule_keeps_other_cron_lines(tmp_path):
    table = tmp_path / "table"
    table.write_text("5 4 * * * backup\n")
    crontab = fake_downloader(
        tmp_path,
        f"table = pathlib.Path({str(table)!r})\n"
        "if args[1] == '-l': print(table.read_text(), end='')\n"
        "else: table.write_text(sys.stdin.read())",
    )
    root = tmp_path / "data"
    root.mkdir()
    install(root, True, crontab=crontab, project=tmp_path / "my project")
    install(root, True, crontab=crontab, project=tmp_path / "my project")
    text = table.read_text()
    assert text.startswith("5 4 * * * backup\n") and text.count("insta2info ensure") == 2
    assert "summarize" not in text and "agy" not in text and "my project'" in text and (root / "schedule_on").exists()
    install(root, False, crontab=crontab)
    assert table.read_text() == "5 4 * * * backup\n" and not (root / "schedule_on").exists()


def test_daily_summary_count(library):
    conn, _, _ = library
    now = time.time()
    with conn:
        conn.executemany(
            "INSERT INTO summaries (id, record, model, created_at) VALUES (?, '{}', ?, ?)",
            [("ID0", "", now), ("ID1", "some-model", now), ("ID2", BY_CLAUDE, now), ("ID3", "", now - 2 * 86400)],
        )
    assert done_today(conn, now) == 2


def batch_record(frames: list[str], **changes) -> dict:
    record = {
        "takeaway": "t", "content_type": "other", "creator_intent": "i", "topics": [], "languages": ["English"],
        "claims": [], "steps": [], "list_items": [], "suggested_actions": [], "original_quotes": [],
        "missing_information": [], "screen_text_seen": [], "frames_viewed": frames, "transcript_quality": "good",
        "exercises": [],
    }  # fmt: skip
    return record | changes


def test_batch_validation_and_queue(tmp_path):
    from insta2info import claude_batch as cb

    frames = [f"at_0000{i}.0s.jpg" for i in range(5)]
    assert cb.validate(batch_record(frames), frames) == []
    assert cb.validate(batch_record([]), frames)  # no pictures reported although some exist
    assert cb.validate(batch_record(frames + ["fake.jpg"]), frames)  # invented picture
    assert cb.validate(batch_record(frames, content_type="nonsense"), frames)
    assert cb.validate(batch_record(frames, takeaway=" "), frames)

    conn = db.connect(tmp_path)
    inventory.import_file(conn, make_extract(tmp_path, 4))
    conn.execute("UPDATE videos SET frames_status = 'done', transcript_status = 'done'")
    ids = [r["id"] for r in conn.execute("SELECT id FROM videos ORDER BY saved_at")]
    old = json.dumps(batch_record([]))
    conn.execute("INSERT INTO summaries VALUES (?, ?, ?, 0)", (ids[1], old, BY_CLAUDE))
    conn.execute("INSERT INTO summaries VALUES (?, ?, ?, 0)", (ids[2], json.dumps(batch_record(["a.jpg"])), BY_CLAUDE))
    conn.commit()
    order = cb.queue(conn, 10)
    assert order[0] == ids[1] and ids[2] not in order  # redo first; records with pictures are kept
    assert set(order) == {ids[0], ids[1], ids[3]}
    for _ in range(cb.MAX_TRIES):
        cb.fail(conn, ids[1], "boom")
    assert ids[1] not in cb.queue(conn, 10)


def test_batch_run_stores_valid_and_keeps_old(tmp_path):
    from insta2info import claude_batch as cb

    conn = db.connect(tmp_path)
    inventory.import_file(conn, make_extract(tmp_path, 2))
    conn.execute("UPDATE videos SET frames_status = 'done', transcript_status = 'done'")
    ids = [r["id"] for r in conn.execute("SELECT id FROM videos ORDER BY saved_at")]
    conn.execute("INSERT INTO summaries VALUES (?, ?, ?, 0)", (ids[0], json.dumps(batch_record([])), BY_CLAUDE))
    conn.commit()
    for video_id in ids:
        frames = tmp_path / "cases" / video_id / "frames"
        frames.mkdir(parents=True)
        for i in range(3):
            (frames / f"at_0000{i}.0s.jpg").write_bytes(b"x")
    names = [f"at_0000{i}.0s.jpg" for i in range(3)]
    good = json.dumps({"is_error": False, "structured_output": batch_record(names)})
    fake = tmp_path / "claude"
    fake.write_text(f"#!/bin/sh\ncat <<'EOF'\n{good}\nEOF\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    assert cb.run_batch(conn, tmp_path, count=5, claude=str(fake), log=lambda m: None) == 2
    assert {r["model"] for r in conn.execute("SELECT model FROM summaries")} == {cb.BATCH_MODEL}
    assert conn.execute("SELECT COUNT(*) FROM summaries_old").fetchone()[0] == 1
    assert done_today(conn) == 0  # does not count as agy work

    bad = tmp_path / "claude_bad"
    bad.write_text("#!/bin/sh\necho not json\n")
    bad.chmod(bad.stat().st_mode | stat.S_IEXEC)
    conn.execute("DELETE FROM summaries WHERE id = ?", (ids[1],))
    conn.commit()
    assert cb.run_batch(conn, tmp_path, count=5, claude=str(bad), log=lambda m: None) == 0
    assert conn.execute("SELECT tries FROM batch_tries WHERE id = ?", (ids[1],)).fetchone()[0] == 1


def test_schedule_batch_job(tmp_path):
    from insta2info.schedule import jobs

    assert not any("claude-batch" in job for job in jobs(tmp_path))
    assert any("claude-batch" in job and "*/15" in job for job in jobs(tmp_path, True))

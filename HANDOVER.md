# insta2info: handover (2026-11-29, 17:36 UTC)

The current state. `REQUIREMENTS.md` still holds the goal and background research, but its workflow,
AI choice and status sections are out of date.

## Goal
Turn saved Instagram videos (English, Telugu, Hindi) into information that can be used: search, topics
and subtopics, notes per topic, action plans. From each video: takeaway, creator's intent, claims with
reasons and examples, steps, lists, missing information, and where each point came from.

## Decisions
| Topic | Decision |
|---|---|
| Cost | Free is preferred; waiting is fine. No paid service without asking |
| Download | `yt-dlp` **without login**, 150 requests a day. Apify was planned but not needed so far |
| Transcripts, pictures | Local Whisper (`large-v3-turbo`) and `ffmpeg` |
| Summaries | `agy` (Antigravity CLI, Google AI Pro account). No Gemini API key |
| Viewing | Markdown note files, command-line search |
| Videos | Keep them. Exercise videos must stay watchable (added 2026-11-30): `./insta2info workouts` |
| Download order | Exercise items first (2026-12-01) |
| Summary target | 50 per calendar day (2026-12-01), started by the owner: `./insta2info summarize` |
| Scheduling | `./insta2info schedule on` (user crontab). Summaries are not scheduled: the owner starts them |
| Pace | One video is processed between looks at the queue; waits end when the next slot opens (2026-12-01). The limit was raised from 100 to 150 a day on 2026-12-02 |

## Rules about agy
- **Never run `agy` from Claude Code or another coding agent, and no "agy bridge" add-on.** The
  Antigravity FAQ calls such access a terms violation that can suspend the account.
- The owner runs `./insta2info summarize` in their own terminal. The FAQ allows direct scripting but says
  wrapping `agy` in third-party applications is unsupported on consumer plans; where a personal script
  falls is not stated. The owner was told of this risk.
- Use Google's own build (`~/.local/bin/agy` on the old machine). `/snap/bin/agy` is a community package.

## Progress
| Step | State |
|---|---|
| 1 List | Done: 629 items (570 reels, 59 posts) from `internetExtract/extract.json` |
| 2 Download | 67 done, 2 no video, 6 failed (so far posts, probably photo slideshows), 554 waiting |
| 3, 4 Transcripts, pictures | 62 and 62 done |
| 5 Summaries | Code built and tested with a stand-in. **Never run with the real `agy`.** 10 workout candidates summarised by Claude on 2026-12-01 (labelled in the database) |
| 6 Topics | Built: `./insta2info topics` (local `multilingual-e5-small`, k-means). 25 topics from 610 items on 2026-12-01 |
| 7 Use | Keyword search, a page per topic, and a progress page (`./insta2info dashboard --serve`). Written topic notes and action plans not built |

4 hand-written sample summaries (by Claude) are in `data/summaries.md`. Counts move while a run is
working; `./insta2info status` is the truth.

## Findings
- The export covers only 2025-11-29 to 2026-11-28. The owner expects thousands of saves, so an
  **all-time export** is needed; importing it adds new items without redoing old ones.
- `yt-dlp` 2026.03.17 failed on every link; 2026.11.23 works without login. Keep it up to date.
- **Telugu: parked by the owner (2026-11-30).** Telugu speech comes out in Tamil, Devanagari or Latin
  script. Tested `large-v3-turbo` on 3 reels: forcing `language="te"` gave Telugu script but badly garbled
  and repetitive text; one-language auto detection was readable on 1 (romanised) and still wrong-script on
  others. Neither adopted; settings unchanged. Pictures and captions can help the summaries.
- On-screen text matters: some reels carry most content in pictures. About 189 captions say "comment X"
  to get a link, so that information is not in the video.
- `faster-whisper` 1.2.1 fails with PyAV 19, so the code decodes audio with `ffmpeg`.
- Old machine: about 6 minutes per video, with other programs loading the processor heavily.

## Move to the new system
Code and notes are on GitHub: <https://github.com/phanikumarvankadari-code/Insta2info> (public when
first pushed). Progress is **not** on GitHub: `data/` and `internetExtract/` are personal and excluded.

**On the old system**, stop the run first (never run both machines on the same list), then pack the data:
```bash
pkill -f 'insta2info.cli run'            # safe: unfinished work is redone
pgrep -af 'insta2info.cli run'            # should print nothing
cd ~/tools/insta2info && tar -czf ../insta2info-data.tar.gz data internetExtract
```
The archive holds **personal data** (saved list, videos). Copy `~/tools/insta2info-data.tar.gz` directly
(USB or `scp`); never upload it anywhere public.

**On the new system** (needs Git, Python 3 and `ffmpeg`):
```bash
git clone https://github.com/phanikumarvankadari-code/Insta2info.git insta2info && cd insta2info
tar -xzf /path/to/insta2info-data.tar.gz
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q tests      # 16 passed on the old system
./insta2info status
./insta2info run                          # resumes; the Whisper model downloads again
```
For summaries, install Google's `agy`, sign in, and set the data-use preference.

## Next tasks
1. Record the new CPU, GPU, memory and disk.
2. If there is a capable NVIDIA GPU: Whisper is fixed to `device="cpu", compute_type="int8"` in
   `src/insta2info/process.py`. Make it use the GPU (needs CUDA libraries) and compare speed. Ask the
   owner whether to reconsider a local vision model for summaries.
3. Telugu transcripts: parked. Revisit only if asked (another model or service).
4. Owner runs `./insta2info summarize --limit 1`, then check the record against the video, quota use
   (`/usage` in `agy`), and whether pictures were read. Adjust `agy` options if rejected.
5. Make summaries searchable.
6. Topics: rerun as transcripts and summaries arrive; some names and mixed groups are weak. Subtopics,
   written topic notes and action plans are not built.
7. Treat "No video formats found" as "no video", so it is not retried.
8. Git: pushed to the GitHub repository above (`main`). The owner was advised to make it private. A
   second, self-hosted remote was set up on the old machine, but its SSH port could not be reached, so
   nothing was pushed there. Do not commit personal data or server addresses.

## Files
- Commands: `README.md`. Code: `src/insta2info/`. Tests: `tests/`.
- `data/`: `insta2info.db`, `media/`, `cases/<id>/` (pictures, transcript), `results.md`, `logs/`.
- `scripts/agy_test/`: earlier standalone 5-video test, now largely replaced by `summarize`.
- `scripts/agy_test/saved_*.html` (old machine only): Instagram export pages, personal and excluded from
  git. Move them to `internetExtract/` before packing if they are still wanted.

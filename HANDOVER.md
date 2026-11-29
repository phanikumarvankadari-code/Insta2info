# insta2info: handover (2026-11-29, 16:25 UTC)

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
| Download | `yt-dlp` **without login**, 100 requests a day. Apify was planned but not needed so far |
| Transcripts, pictures | Local Whisper (`large-v3-turbo`) and `ffmpeg` |
| Summaries | `agy` (Antigravity CLI, Google AI Pro account). No Gemini API key |
| Viewing | Markdown note files, command-line search |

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
| 2 Download | 62 done, 2 no video, 5 failed (posts, probably photo slideshows), 560 waiting |
| 3, 4 Transcripts, pictures | 54 and 55 done |
| 5 Summaries | Code built and tested with a stand-in. **Never run with the real `agy`.** 0 made |
| 6 Topics | Not built |
| 7 Use | Keyword search built. Topic notes and action plans not built |

4 hand-written sample summaries (by Claude) are in `data/summaries.md`. Counts move while a run is
working; `./insta2info status` is the truth.

## Findings
- The export covers only 2025-11-29 to 2026-11-28. The owner expects thousands of saves, so an
  **all-time export** is needed; importing it adds new items without redoing old ones.
- `yt-dlp` 2026.03.17 failed on every link; 2026.11.23 works without login. Keep it up to date.
- **Telugu problem:** reel `DfzYMATSehF` (Telugu speech) came out in Devanagari script, garbled and
  labelled Tamil. Cause not confirmed; `multilingual=True` per-segment language detection is suspected.
  Hindi reads well. Not yet fixed or tested with other settings.
- On-screen text matters: some reels carry most content in pictures. About 189 captions say "comment X"
  to get a link, so that information is not in the video.
- `faster-whisper` 1.2.1 fails with PyAV 19, so the code decodes audio with `ffmpeg`.
- Old machine: about 6 minutes per video, with other programs loading the processor heavily.

## Move to the new system
**On the old system**, stop the run first (never run both machines on the same list):
```bash
pkill -f 'insta2info.cli run'            # safe: unfinished work is redone
pgrep -af 'insta2info.cli run'            # should print nothing
cd ~/tools && tar --exclude=.venv --exclude=__pycache__ --exclude=.pytest_cache \
    -czf insta2info-move.tar.gz insta2info
```
The archive holds **personal data** (saved list, videos). Copy it directly (USB or `scp`).
GitHub alone is not enough: `data/` and `internetExtract/` are excluded from it.

**On the new system** (needs Python 3 and `ffmpeg`):
```bash
tar -xzf insta2info-move.tar.gz && cd insta2info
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
3. Fix Telugu transcripts: test settings or models on `DfzYMATSehF`, then redo affected videos.
4. Owner runs `./insta2info summarize --limit 1`, then check the record against the video, quota use
   (`/usage` in `agy`), and whether pictures were read. Adjust `agy` options if rejected.
5. Make summaries searchable.
6. Build topics (local multilingual embeddings), topic notes and action plans.
7. Treat "No video formats found" as "no video", so it is not retried.
8. GitHub (optional): not connected. Suggested private repository `insta2info`; needs the address and
   commit name and email. `gh` was not installed and git had no identity.

## Files
- Commands: `README.md`. Code: `src/insta2info/`. Tests: `tests/`.
- `data/`: `insta2info.db`, `media/`, `cases/<id>/` (pictures, transcript), `results.md`, `logs/`.
- `scripts/agy_test/`: earlier standalone 5-video test, now largely replaced by `summarize`.
- `scripts/agy_test/saved_*.html`: Instagram export pages (personal, excluded from git). Better moved to
  `internetExtract/`.

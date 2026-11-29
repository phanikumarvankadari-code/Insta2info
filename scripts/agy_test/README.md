# agy test on 5 videos

Checks whether `agy` can turn your reels into good records, and how much quota that uses.

## Before you start (in your own terminal)
1. `type agy` shows `~/.local/bin/agy`, installed from antigravity.google. `/snap/bin/agy` is a
   community package, not Google's; the script refuses it. `agy --version` works. Sign in once by
   running `agy`.
2. In `agy` settings, turn off use of your data if you do not want Google to use it.
3. Do not run these scripts from inside Claude Code or another coding agent.
4. If you added permission "allow" rules in `~/.gemini/antigravity-cli/settings.json`, review them: the
   captions and pictures come from strangers.

## Steps
Run from the project folder.

1. Pick 5 varied reels: Telugu, Hindi, English, and one that is mostly on-screen text. Either
   - put the links, one per line, in `data/agy_test/urls.txt` (downloaded without login), or
   - copy the video files into `data/agy_test/videos/` (optional caption: `<name>.caption.txt`).
2. `bash scripts/agy_test/prepare.sh`
3. Transcribe each `data/agy_test/cases/<name>/audio.ogg` (for example in Handy) and paste the text into
   `transcript.txt` beside it.
4. Try one call first: `LIMIT=1 bash scripts/agy_test/run.sh frames`
5. Then everything: `bash scripts/agy_test/run.sh` (10 calls: text only, then with pictures).

A rerun skips finished results. The first failure stops the run.

## If a call fails
- An unknown option: your `agy` version differs. Check `agy --help`. To drop `--mode`, use `AGY_MODE=`.
- Choose a model with `AGY_MODEL=<name from agy models>`.
- A download fails: copy the video file in by hand.
- A quota or terms-of-service message: stop, and do not retry.

## What to judge (`data/agy_test/results/`)
| Check | How |
|---|---|
| Reads pictures? | In `records.md`, compare `screen_text_seen` with the real video. A file count alone proves nothing. |
| Telugu / Hindi | Compare quotes and takeaway with what was said |
| Accuracy | Look for missed, invented or mistranslated points |
| Quota | Compare the `usage_before` and `usage_after` files. 5,000 ÷ (videos per day's quota) = days |

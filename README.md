# insta2info

Turns saved Instagram videos into searchable information. Current state, decisions and how to move to
another machine: `HANDOVER.md`. Goal and background research: `REQUIREMENTS.md`.

## Process
![Process diagram](docs/process.svg)

## Commands
Run from this folder. Everything is stored under `data/`, and every step can be stopped and rerun.

| Command | What it does |
|---|---|
| `./insta2info import internetExtract/extract.json` | Read saved links (also accepts a text file of links) |
| `./insta2info overview` | Counts, top hashtags and creators |
| `./insta2info search claude agents` | Find saved items by words in captions and transcripts |
| `./insta2info select-trial --size 50` | Mark a varied sample |
| `./insta2info fetch --trial` | Download without login, slowly (100 requests a day at most) |
| `./insta2info process --trial` | Transcripts (local Whisper) and pictures |
| `./insta2info run` | Download and process everything, waiting at the daily cap; takes days |
| `./insta2info summarize --limit 1` | Summaries with `agy`, written to `data/summaries_agy.md`. Your own terminal only |
| `./insta2info workouts` | Write `data/workouts.md` and collect exercise videos in `data/workouts/` |
| `./insta2info status` | Progress of each step |
| `./insta2info report` | Write `data/results.md` with pictures, captions and transcripts |

Leave out `--trial` to work on everything. `fetch` stops by itself if Instagram starts refusing
requests; wait some hours before running it again.

Not built yet: topics, notes and action plans.

## Summaries with agy
`./insta2info summarize --limit 1` first. It can run while `run` is working, does not redo finished
videos and stops at the first failure (for example when the quota runs out). It needs Google's own `agy`
build. Do not run it, directly or through a bridge, from Claude Code or another coding agent: Google's
terms do not allow that. Whether your own script counts as allowed use is not clearly stated.
If `agy` rejects `--mode`, put `AGY_MODE=` in front of the command.

## Summaries test with agy
See `scripts/agy_test/README.md`. Run it from your own terminal only.

## Tests
`.venv/bin/python -m pytest -q tests`

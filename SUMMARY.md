# insta2info: summary

> **Older notes.** For the current state, read [HANDOVER.md](HANDOVER.md).

## Goal
Turn thousands of saved Instagram videos (English, Telugu, Hindi) into information I can use:
search, topics, knowledge notes and action plans.

## What to capture from each video
- Main takeaway, type of video, creator's intent
- Chapters or sections
- Facts and claims, with their reasons and examples
- Tasks, steps and action plans
- Source of each point (speech, screen or caption) and its time

Only the parts that apply are filled in.

## Workflow

| Step | Action | Tool |
|---|---|---|
| 1 | List saved links | Instagram data export |
| 2 | Download video and caption | Apify |
| 3 | Transcribe speech | Whisper (local) |
| 4 | Take about 8 frames | ffmpeg |
| 5 | Create one record per video | Claude API |
| 6 | Group into topics | local clustering |
| 7 | Search, notes, action plans | script + Claude |

## Rollout
1. Request the export; get Apify and Claude API keys.
2. Test speech accuracy on 5 videos.
3. Trial steps 1–5 on 50 videos; choose models and check cost.
4. Process all videos.
5. Build topics, search and notes.

## Cost for 5,000 videos (estimates)
- Apify: about $13, plus any add-on charges
- Claude, batch: about $2.50 to $100, depending on model
- Whisper and ffmpeg: free

## Status
Planning is complete; no code yet. Work moves to a faster system.

Full details: [REQUIREMENTS.md](REQUIREMENTS.md)

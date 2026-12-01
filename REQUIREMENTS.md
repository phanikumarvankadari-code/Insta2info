# insta2info: requirements and handover

> **Older notes.** For the current workflow, AI choice and status, read [HANDOVER.md](HANDOVER.md).

## 1. Problem
I have thousands of saved Instagram videos. They may be useful for things I want, but I can't find or
use what is in them, and I don't know in advance which topics they cover.

## 2. Requirements
**Extract from each video** the key information and its nuances, using speech, on-screen content,
caption and other metadata. Capture what the creator is trying to convey:
- chapters or sections
- tasks and plans of action
- information and facts
- workouts and exercises: list them, and **keep the video** so it can be watched while training
- the reasons behind them and the examples that support them

**Use the results to:**
1. Find things on demand ("what did I save about X?")
2. Discover topics and subtopics by clustering
3. Read knowledge notes per topic
4. Get action plans

**Languages:** English, Telugu, Hindi, likely mixed.

**Processing (chosen):** hybrid. Transcription and clustering run locally; only transcript, caption,
metadata and a few frames go to a cloud model.

## 3. Approved workflow
```
Instagram export -> 1 List -> 2 Download -> 3 Listen + 4 Look -> 5 Understand -> 6 Group -> 7 Use
```

| Step | What happens | Tool | Output |
|---|---|---|---|
| 1 List | Read saved links from the export | script | links |
| 2 Download | Get video and caption | Apify | video, metadata |
| 3 Listen | Speech to text | Whisper, local | timestamped transcript |
| 4 Look | About 8 frames (scene changes, even spacing, no near-duplicates) | ffmpeg | frames |
| 5 Understand | Transcript + caption + frames | Claude API | one record per video |
| 6 Group | Local multilingual embeddings, HDBSCAN, model-named topics | script | topics |
| 7 Use | Keyword + meaning search, notes, action plans | script + Claude | answers, notes |

Order: export request and accounts, then a 5-reel speech test, a 50-video trial (steps 1-5), the full
run, then steps 6-7.

## 4. Record per video
- **Always:** takeaway, content type, creator intent, topics, entities, languages, source metadata.
- **Only when present:** claims with their reasons and examples; goal, tools and steps; list or
  recommendation items; suggested actions; timed segments for longer videos.
- **Each point:** source (speech, screen, caption or inferred), timestamp, original-language quote.
- **Flags:** missing information (such as "comment for the link"), transcript quality.
- Written in English. Empty sections stay empty. Creator statements stay separate from model inferences.

## 5. Engineering rules
- Python, SQLite, command line. Modules: inventory, fetch, frames, transcribe, schema, extract,
  topics, search, notes.
- Every step resumes after interruption without repeating work or charges: store Apify run IDs and
  Claude batch IDs.
- Show the count and estimated cost, and ask for confirmation, before any paid call. Cap Apify spend.
- Treat captions, transcripts and downloaded files as untrusted data.
- Topic IDs stay stable as videos are added; videos may have several topics, or be "unsorted".
- Search results and notes cite the source video; disagreements between creators are shown.

## 6. Checks
- Interrupt and rerun: nothing repeated.
- Hand-check at least 20 trial records for missed, invented, misattributed or mistranslated points.
- 10 test searches with expected videos.
- Review each topic's members and the unsorted share.

## 7. Research notes (checked 2026-11-29; recheck prices and APIs)
**Instagram:** no official API for saved posts was found; use the data export (JSON). Its exact file
layout is unconfirmed, so the parser should find post links in the files about saved items only (the
export also holds other data), and repair any garbled Telugu/Hindi text.

**Apify** ([actor](https://apify.com/apify/instagram-reel-scraper),
[API](https://apify.com/apify/instagram-reel-scraper/api)):
- Input: `{"username": [<reel URLs>], "includeTranscript": false, "includeDownloadedVideo": false}`
- Output includes `inputUrl`, `shortCode`, `caption`, `hashtags`, `ownerUsername`, `timestamp`,
  `videoDuration`, `videoUrl`. Downloading `videoUrl` directly may avoid the per-MB download add-on.
- Start: `POST https://api.apify.com/v2/actors/apify~instagram-reel-scraper/runs`, bearer token,
  cap with `maxTotalChargeUsd`. Items: `GET /v2/datasets/{id}/items`.
  Status: `GET /v2/actor-runs/{id}` (not verified).
- About $2.60 per 1,000 on the free plan; add-on rates not found. Public reels only.
- Unconfirmed: `/p/` links as input, and what is returned for private or deleted posts.

**Claude API:** it takes images and text, so audio is transcribed first.
- Structured output: `output_config.format` with a JSON schema (`anthropic.transform_schema` on a
  Pydantic model). Check `stop_reason` for refusal and truncation.
- Batch API is half price and rejects the `fallbacks` parameter.
- Per million input/output tokens: Haiku 5.5 $0.10/$0.50, Sonnet 5.5 $2/$10, Opus 5.5 $4/$20.
- Estimate for 5,000 videos in batch (5k input, 1k output tokens each): about $2.50, $50, $100.
  Compare the three on the trial.

**Speech:** `faster-whisper` 1.2.1 offers `multilingual=True` for mixed language; try `vad_filter=True`
for music. Compare Turbo and Large on Telugu/Hindi.
[Handy](https://handy.computer/docs/models) is useful for a manual test (Whisper models only for these
languages); no file command line, batch mode or API was found.

**Fallbacks:**
- [Sarvam](https://www.sarvam.ai/api-pricing): about ₹0.49 per audio minute, ₹100 signup credit.
- Own downloader (yt-dlp): may need login; risks account restriction.
- [Gemini video input](https://aistudio.google.com/docs/video-understanding): speech and screen in one
  call, about 100 tokens per second at low resolution; whole videos go to Google; use the paid tier.
  [Pricing](https://aistudio.google.com/docs/pricing).

## 8. Status
- Planning is done. **No source code is written yet.**
- Pending from me: Instagram data export, Apify and Anthropic API keys, 5-reel speech test.

## 9. First tasks on the new system
1. Record CPU, GPU and VRAM, RAM and free disk.
2. With a capable GPU: run Whisper on it and measure speed on the 5 reels. Local vision or extraction
   models were ruled out only because of the old hardware, so ask me whether to reconsider them.
3. Set up a fresh Python environment (`anthropic`, `pydantic`, `faster-whisper`, `pytest`) and confirm
   `ffmpeg` is installed.
4. Build steps 1-5, allowing local video files so the trial can start before the export arrives.

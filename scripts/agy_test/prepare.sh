#!/usr/bin/env bash
# Prepare test cases: optional download (no login), frames, audio and caption for each video.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-$HERE/../../data/agy_test}"
FRAMES="${FRAMES:-8}"
VIDEOS="$DATA_DIR/videos"
CASES="$DATA_DIR/cases"
mkdir -p "$VIDEOS" "$CASES"

if [[ -s "$DATA_DIR/urls.txt" ]]; then
    echo "Downloading links from urls.txt (no login, slow on purpose)"
    # Instagram changes often, so prefer the newer yt-dlp in the project's .venv over the system one.
    if [[ -z "${YTDLP:-}" ]]; then
        YTDLP="$HERE/../../.venv/bin/yt-dlp"
        [[ -x "$YTDLP" ]] || YTDLP=yt-dlp
    fi
    # --ignore-config keeps any personal yt-dlp settings, such as browser cookies, out of this run.
    "$YTDLP" --ignore-config --write-info-json --no-overwrites \
        --sleep-requests 5 --sleep-interval 10 --max-sleep-interval 30 \
        -o "$VIDEOS/%(id)s.%(ext)s" -a "$DATA_DIR/urls.txt" ||
        echo "Some downloads failed. Put those video files in $VIDEOS by hand."
fi

shopt -s nullglob nocaseglob
videos=("$VIDEOS"/*.{mp4,mov,webm,mkv})
shopt -u nocaseglob

if ((${#videos[@]} == 0)); then
    echo "No videos found. Add files to $VIDEOS or links to $DATA_DIR/urls.txt"
    exit 1
fi

for video in "${videos[@]}"; do
    name="$(basename "$video")"
    id="${name%.*}"
    dir="$CASES/$id"
    mkdir -p "$dir/frames"

    duration="$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$video")"
    if [[ ! "$duration" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
        echo "$id: cannot read duration, skipped"
        continue
    fi

    # Evenly spaced pictures; the file name carries the time in seconds.
    rm -f "$dir/frames"/*.jpg
    for ((i = 0; i < FRAMES; i++)); do
        t="$(awk -v d="$duration" -v i="$i" -v n="$FRAMES" 'BEGIN { printf "%.1f", d * (i + 0.5) / n }')"
        out="$(printf '%s/frames/frame_%02d_at_%ss.jpg' "$dir" "$((i + 1))" "$t")"
        ffmpeg -nostdin -v error -y -ss "$t" -i "$video" -frames:v 1 \
            -vf "scale='min(720,iw)':-2" -q:v 3 "$out"
    done

    if [[ -n "$(ffprobe -v error -select_streams a -show_entries stream=index -of csv=p=0 "$video")" ]]; then
        ffmpeg -nostdin -v error -y -i "$video" -vn -ac 1 -ar 16000 -c:a libopus "$dir/audio.ogg"
    else
        echo "$id: no sound track"
    fi

    # Caption: a hand-written <id>.caption.txt wins, otherwise take it from the download details.
    if [[ ! -s "$dir/caption.txt" ]]; then
        if [[ -f "$VIDEOS/$id.caption.txt" ]]; then
            cp "$VIDEOS/$id.caption.txt" "$dir/caption.txt"
        elif [[ -f "$VIDEOS/$id.info.json" ]]; then
            python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("description") or "")' \
                "$VIDEOS/$id.info.json" >"$dir/caption.txt"
        else
            : >"$dir/caption.txt"
        fi
    fi

    [[ -f "$dir/transcript.txt" ]] || : >"$dir/transcript.txt"
    echo "$id: ready (${duration%.*}s)"
done

echo
echo "Next: transcribe each cases/<id>/audio.ogg (for example in Handy)"
echo "and paste the text into cases/<id>/transcript.txt. Then run run.sh."

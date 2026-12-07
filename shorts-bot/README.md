# shorts-bot

Turn long videos (podcasts, streams, talks, vlogs) into vertical **9:16 shorts** for
TikTok, Instagram Reels and YouTube Shorts. Use it from the command line or as a Telegram bot.

## What it does

- **Finds the best moments automatically.** It scores every window of the video on audio
  energy, how much the loudness varies (lively back-and-forth beats a flat drone) and scene
  cuts, and it penalizes dead air. Clips start in a natural pause or on a cut, not mid-word.
- **Reframes to 1080×1920**, with three modes:
  - `blur` (default): the full frame sits centered over a blurred, zoomed copy of itself
  - `crop`: fills the screen. Use `--crop-x 0..1` to choose which part of the frame to keep
  - `fit`: plain black bars
- **Captions** in the usual short-form style: big, bold, outlined, 1–3 words at a time,
  with a small "pop" animation. You can generate them automatically with
  [faster-whisper](https://github.com/SYSTRAN/faster-whisper) or load them from an `.srt` file.
- **Headline/title** text burned in at the top.
- **Audio polish**: loudness normalized to -14 LUFS (the platform target) and short fades in and out.
- **Speed-up** (for example 1.15×) to tighten talking-head clips. Captions stay in sync.

## Install

Requires Python 3.10+ and **ffmpeg** (with libass and freetype; standard builds have both).

```bash
# macOS: brew install ffmpeg      Debian/Ubuntu: sudo apt install ffmpeg
cd shorts-bot
pip install -r requirements.txt        # faster-whisper is optional; remove it if you don't want captions
```

## Command line

```bash
# List the 5 best 30-second moments without rendering anything
python -m shortsbot analyze podcast.mp4 -n 5 -l 30

# Render the 3 best 30-second moments into ./shorts/, with auto captions
python -m shortsbot auto podcast.mp4 -n 3 -l 30 -o shorts --captions auto

# Render one exact range, with a headline, cropped toward the left speaker, 10% faster
python -m shortsbot clip podcast.mp4 --start 12:05 --end 12:41 \
    --mode crop --crop-x 0.3 --title "He did NOT expect that" --speed 1.1 -o best.mp4
```

Other flags: `--captions subs.srt`, `--language en`, `--whisper-model small|medium|large-v3`,
`--no-normalize`, `--size 720x1280`.

## Telegram bot

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy its token.
2. Run it:
   ```bash
   export TELEGRAM_BOT_TOKEN=123456:ABC...
   export ALLOWED_USER_IDS=11111111          # optional but recommended: only these users can use it
   python -m shortsbot.telegram_bot
   ```
3. Send the bot a video. By default it replies with 3 shorts of about 30 seconds each.

| Send / command | Effect |
|---|---|
| video with caption `auto 5 20` | 5 shorts of ~20 s |
| video with caption `clip 1:20 1:55` | one short from that range |
| video with caption `title Your headline` | sets a headline, then runs auto |
| `/auto [count] [seconds]` | re-run on the last video |
| `/clip start end` | cut an exact range from the last video |
| `/analyze` | list the best moments without rendering |
| `/mode blur\|crop\|fit`, `/captions on\|off`, `/speed 1.1`, `/title text\|off` | settings (per chat) |
| `/settings` | show the current settings |

**File size limit:** the public Telegram Bot API only lets bots download files up to **20 MB**
and upload up to 50 MB. For longer source videos, run a
[local Bot API server](https://github.com/tdlib/telegram-bot-api) (up to 2 GB) and set
`TELEGRAM_API_URL=http://localhost:8081/bot`. You can also use the CLI for big files.

## As a library

```python
from shortsbot import find_highlights, make_short, ShortOptions

for i, seg in enumerate(find_highlights("talk.mp4", count=3, length=30), 1):
    make_short("talk.mp4", f"short_{i}.mp4", seg.start, seg.end, ShortOptions(mode="blur"))
```

## Tests

```bash
pip install pytest && python -m pytest tests -q
```

## Layout

```
shortsbot/
  ffmpeg.py        probe, audio loudness per second, scene-cut detection
  highlights.py    scoring + picking non-overlapping best segments
  captions.py      faster-whisper transcription, .srt loading, styled .ass rendering
  editor.py        9:16 reframing, title, captions, speed, loudness -> mp4
  cli.py           `python -m shortsbot ...`
  telegram_bot.py  Telegram front-end
```

"""Command line interface.

  python -m shortsbot analyze talk.mp4 -n 5 -l 30
  python -m shortsbot auto    talk.mp4 -n 3 -l 30 -o shorts/ --captions auto
  python -m shortsbot clip    talk.mp4 --start 12:05 --end 12:40 -o best.mp4 --title "Wait for it"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .captions import load_srt, transcribe
from .editor import MODES, ShortOptions, make_short
from .ffmpeg import FFmpegError
from .highlights import Segment, find_highlights, parse_ts


def _add_render_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--mode", choices=MODES, default="blur",
                   help="blur (default): video over blurred fill; crop: fill frame; fit: black bars")
    p.add_argument("--crop-x", type=float, default=0.5, help="crop focus 0=left .. 1=right")
    p.add_argument("--title", help="headline text burned at the top")
    p.add_argument("--captions", metavar="auto|FILE.srt",
                   help="'auto' = transcribe with faster-whisper, or path to an .srt for the source")
    p.add_argument("--whisper-model", default="small", help="faster-whisper model size (default small)")
    p.add_argument("--language", help="spoken language code for transcription, e.g. en, he")
    p.add_argument("--speed", type=float, default=1.0, help="playback speed, e.g. 1.15")
    p.add_argument("--no-normalize", action="store_true", help="skip loudness normalization")
    p.add_argument("--size", default="1080x1920", help="output WxH (default 1080x1920)")


def _options(a: argparse.Namespace, src: str, seg: Segment) -> ShortOptions:
    w, h = (int(x) for x in a.size.lower().split("x"))
    caps = []
    if a.captions == "auto":
        caps = transcribe(src, seg.start, seg.end, a.whisper_model, a.language)
    elif a.captions:
        caps = load_srt(a.captions, seg.start, seg.end)
    return ShortOptions(mode=a.mode, crop_x=a.crop_x, width=w, height=h, title=a.title,
                        captions=caps, normalize_audio=not a.no_normalize, speed=a.speed)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="shortsbot", description="Clip long videos into vertical shorts.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    an = sub.add_parser("analyze", help="list the best moments without rendering")
    an.add_argument("video")
    an.add_argument("-n", "--count", type=int, default=5)
    an.add_argument("-l", "--length", type=float, default=30)

    au = sub.add_parser("auto", help="find the best moments and render them as shorts")
    au.add_argument("video")
    au.add_argument("-n", "--count", type=int, default=3)
    au.add_argument("-l", "--length", type=float, default=30, help="seconds per short (default 30)")
    au.add_argument("-o", "--out", default="shorts", help="output directory")
    _add_render_args(au)

    cl = sub.add_parser("clip", help="render one short from a time range you choose")
    cl.add_argument("video")
    cl.add_argument("--start", required=True, help="e.g. 75, 1:15, 00:01:15.5")
    cl.add_argument("--end", required=True)
    cl.add_argument("-o", "--out", default=None, help="output file (default <video>_short.mp4)")
    _add_render_args(cl)

    a = ap.parse_args(argv)
    try:
        if a.cmd == "analyze":
            for i, seg in enumerate(find_highlights(a.video, a.count, a.length), 1):
                print(f"{i}. {seg}")
        elif a.cmd == "auto":
            segs = find_highlights(a.video, a.count, a.length)
            out_dir = Path(a.out)
            stem = Path(a.video).stem
            for i, seg in enumerate(segs, 1):
                dst = out_dir / f"{stem}_short{i:02d}.mp4"
                print(f"[{i}/{len(segs)}] {seg}  ->  {dst}", flush=True)
                make_short(a.video, dst, seg.start, seg.end, _options(a, a.video, seg))
        else:
            seg = Segment(parse_ts(a.start), parse_ts(a.end))
            dst = Path(a.out or f"{Path(a.video).with_suffix('')}_short.mp4")
            print(f"{seg}  ->  {dst}", flush=True)
            make_short(a.video, dst, seg.start, seg.end, _options(a, a.video, seg))
    except (FFmpegError, ValueError, RuntimeError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0

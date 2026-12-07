"""Render a single vertical short from a time range of a source video."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import ffmpeg
from .captions import Caption, write_ass

MODES = ("blur", "crop", "fit")


@dataclass
class ShortOptions:
    mode: str = "blur"            # blur: fit video over blurred fill | crop: fill frame | fit: black bars
    crop_x: float = 0.5           # horizontal focus for crop mode, 0 = left edge, 1 = right edge
    width: int = 1080
    height: int = 1920
    title: str | None = None      # headline burned at the top
    captions: list[Caption] = field(default_factory=list)
    caption_position: float = 0.70
    normalize_audio: bool = True  # EBU R128 to -14 LUFS (platform target)
    speed: float = 1.0            # 1.1-1.25 tightens talky clips
    crf: int = 21
    preset: str = "veryfast"


def _video_filter(o: ShortOptions, has_title: bool, has_caps: bool, font: str | None) -> str:
    W, H = o.width, o.height
    if o.mode == "blur":
        bw, bh = W // 4, H // 4
        chain = (
            f"[0:v]split=2[a][b];"
            f"[a]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
            f"boxblur=12:3,eq=brightness=-0.08,scale={W}:{H}[bg];"
            f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2"
        )
    elif o.mode == "crop":
        cx = min(1.0, max(0.0, o.crop_x))
        chain = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
                 f"crop={W}:{H}:(iw-{W})*{cx:.3f}:(ih-{H})/2")
    elif o.mode == "fit":
        chain = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                 f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black")
    else:
        raise ValueError(f"mode must be one of {MODES}")
    chain += ",setsar=1"
    if o.speed != 1.0:
        chain += f",setpts=PTS/{o.speed}"
    if has_title:
        fs = round(H * 0.035)
        fontopt = f"fontfile='{font}':" if font else ""
        chain += (f",drawtext={fontopt}textfile=title.txt:fontsize={fs}:fontcolor=white:"
                  f"box=1:boxcolor=black@0.55:boxborderw={fs // 2}:"
                  f"x=(w-text_w)/2:y=h*0.09:line_spacing={fs // 4}")
    if has_caps:
        chain += ",ass=captions.ass"
    return chain + "[v]"


def _wrap(text: str, width: int = 24) -> str:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return "\n".join(lines[:3])


def make_short(src: str | Path, out: str | Path, start: float, end: float,
               options: ShortOptions | None = None) -> Path:
    o = options or ShortOptions()
    src, out = Path(src).resolve(), Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    info = ffmpeg.probe(src)
    start = max(0.0, start)
    end = min(end, info.duration) if info.duration else end
    if end <= start:
        raise ValueError(f"empty range {start}-{end}")
    dur = end - start

    with tempfile.TemporaryDirectory(prefix="shortsbot-") as tmp:
        has_title = bool(o.title and o.title.strip())
        if has_title:
            (Path(tmp) / "title.txt").write_text(_wrap(o.title.strip()), encoding="utf-8")
        caps = o.captions
        if caps and o.speed != 1.0:
            caps = [Caption(c.start / o.speed, c.end / o.speed, c.text) for c in caps]
        if caps:
            write_ass(caps, Path(tmp) / "captions.ass", o.width, o.height,
                      position=o.caption_position)
        vf = _video_filter(o, has_title, bool(caps), ffmpeg.find_font() if has_title else None)

        args = ["-y", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(src),
                "-filter_complex", vf, "-map", "[v]"]
        if info.has_audio:
            af = []
            if o.speed != 1.0:
                af.append(f"atempo={o.speed}")
            if o.normalize_audio:
                af.append("loudnorm=I=-14:TP=-1.5:LRA=11")
            out_dur = dur / o.speed
            af.append("afade=t=in:d=0.15")
            af.append(f"afade=t=out:st={max(0.0, out_dur - 0.3):.3f}:d=0.3")
            af.append("aresample=48000")
            args += ["-map", "0:a:0", "-af", ",".join(af), "-c:a", "aac", "-b:a", "160k"]
        args += ["-c:v", "libx264", "-preset", o.preset, "-crf", str(o.crf),
                 "-pix_fmt", "yuv420p", "-r", f"{min(info.fps, 60):.3f}",
                 "-movflags", "+faststart", str(out)]
        ffmpeg.run(args, cwd=tmp)
    return out

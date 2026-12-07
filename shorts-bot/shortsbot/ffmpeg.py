"""Thin wrappers around the ffmpeg / ffprobe binaries."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class FFmpegError(RuntimeError):
    pass


def _require(binary: str) -> str:
    path = shutil.which(binary)
    if not path:
        raise FFmpegError(f"'{binary}' not found on PATH. Install ffmpeg first.")
    return path


def run(args: list[str], cwd: str | Path | None = None) -> subprocess.CompletedProcess:
    """Run ffmpeg with the given args; raise FFmpegError with stderr tail on failure."""
    cmd = [_require("ffmpeg"), "-hide_banner", "-nostdin", *args]
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, errors="replace")
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise FFmpegError(f"ffmpeg failed ({proc.returncode}):\n{tail}")
    return proc


@dataclass
class MediaInfo:
    duration: float
    width: int
    height: int
    has_audio: bool
    fps: float


def probe(path: str | Path) -> MediaInfo:
    cmd = [
        _require("ffprobe"), "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise FFmpegError(f"ffprobe could not read {path}: {proc.stderr.strip()}")
    data = json.loads(proc.stdout)
    video = next((s for s in data["streams"] if s.get("codec_type") == "video"), None)
    if video is None:
        raise FFmpegError(f"{path} has no video stream")
    has_audio = any(s.get("codec_type") == "audio" for s in data["streams"])
    duration = float(data["format"].get("duration") or video.get("duration") or 0)
    num, _, den = (video.get("avg_frame_rate") or "30/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    w, h = int(video["width"]), int(video["height"])
    # Respect rotation metadata (phone videos).
    rotation = 0
    for sd in video.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(sd["rotation"])
    if abs(rotation) in (90, 270):
        w, h = h, w
    return MediaInfo(duration=duration, width=w, height=h, has_audio=has_audio, fps=fps or 30.0)


def loudness_per_second(path: str | Path, duration: float) -> list[float]:
    """Return RMS level in dBFS for each 1-second window of the audio track."""
    sr = 8000
    af = (
        f"aresample={sr},pan=mono|c0=c0,asetnsamples=n={sr}:p=0,"
        "astats=metadata=1:reset=1,"
        "ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file=-"
    )
    cmd = [_require("ffmpeg"), "-hide_banner", "-nostdin", "-i", str(path),
           "-vn", "-af", af, "-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if proc.returncode != 0:
        raise FFmpegError("audio analysis failed:\n" + proc.stderr[-1500:])
    levels: list[float] = []
    for m in re.finditer(r"RMS_level=(-?inf|[-\d.]+)", proc.stdout):
        v = m.group(1)
        levels.append(-90.0 if "inf" in v else max(-90.0, float(v)))
    n = int(duration) + 1
    return (levels + [-90.0] * n)[:n]


def scene_changes(path: str | Path, threshold: float = 0.3) -> list[float]:
    """Return timestamps (s) of hard cuts, using a downscaled copy for speed."""
    vf = f"scale=160:-2,select='gt(scene,{threshold})',showinfo"
    cmd = [_require("ffmpeg"), "-hide_banner", "-nostdin", "-i", str(path),
           "-an", "-vf", vf, "-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if proc.returncode != 0:
        return []
    return [float(t) for t in re.findall(r"pts_time:([\d.]+)", proc.stderr)]


def find_font() -> str | None:
    """Locate a bold sans font for drawtext / captions."""
    fc = shutil.which("fc-match")
    if fc:
        out = subprocess.run([fc, "-f", "%{file}", "sans:bold"], capture_output=True, text=True)
        if out.returncode == 0 and Path(out.stdout).exists():
            return out.stdout
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
              "C:/Windows/Fonts/arialbd.ttf"):
        if Path(p).exists():
            return p
    return None

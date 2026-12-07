"""Pick the most "clip-worthy" moments of a long video.

Heuristic, no ML required:
  * audio energy  - loud, lively stretches (laughs, reactions, emphasis) score high
  * dynamics      - variation in loudness (back-and-forth talk beats a flat hum)
  * visual pace   - scene cuts inside the window add a small bonus
Start points are nudged to the quietest nearby second so clips don't begin mid-word,
and end points snap to a scene cut / quiet second when one is close.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from pathlib import Path

from . import ffmpeg


@dataclass
class Segment:
    start: float
    end: float
    score: float = 0.0

    @property
    def duration(self) -> float:
        return self.end - self.start

    def __str__(self) -> str:
        return f"{fmt_ts(self.start)} -> {fmt_ts(self.end)} ({self.duration:.0f}s, score {self.score:.2f})"


def fmt_ts(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    frac = seconds - int(seconds)
    base = f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:d}:{s:02d}"
    return base + (f".{int(round(frac * 10))}" if frac >= 0.05 else "")


def parse_ts(value: str | float | int) -> float:
    """Accept 90, '90', '1:30', '00:01:30.5'."""
    if isinstance(value, (int, float)):
        return float(value)
    parts = value.strip().split(":")
    total = 0.0
    for p in parts:
        total = total * 60 + float(p)
    return total


def _zscores(values: list[float]) -> list[float]:
    if len(values) < 2:
        return [0.0] * len(values)
    mu = statistics.fmean(values)
    sd = statistics.pstdev(values) or 1.0
    return [(v - mu) / sd for v in values]


def find_highlights(
    path: str | Path,
    count: int = 3,
    length: float = 30.0,
    min_gap: float = 5.0,
    use_scenes: bool = True,
) -> list[Segment]:
    """Return up to `count` non-overlapping segments of ~`length` seconds, best first."""
    info = ffmpeg.probe(path)
    dur = info.duration
    if dur <= length + 1:
        return [Segment(0.0, dur, 1.0)]

    win = max(1, int(round(length)))
    if info.has_audio:
        loud = ffmpeg.loudness_per_second(path, dur)
    else:
        loud = [-30.0] * (int(dur) + 1)
    cuts = ffmpeg.scene_changes(path) if use_scenes else []

    # Silence (-90 dB) shouldn't dominate statistics; clamp to a floor.
    floor = -60.0
    loud = [max(floor, v) for v in loud]
    last_start = int(dur - length)

    energy, dynamics, pace = [], [], []
    for s in range(0, last_start + 1):
        w = loud[s:s + win]
        energy.append(statistics.fmean(w))
        dynamics.append(statistics.pstdev(w) if len(w) > 1 else 0.0)
        pace.append(sum(1 for c in cuts if s <= c < s + win))
    ez, dz, pz = _zscores(energy), _zscores(dynamics), _zscores(pace)
    # Penalise windows containing long silences (dead air kills retention).
    silence = [sum(1 for v in loud[s:s + win] if v <= -50) / win for s in range(last_start + 1)]
    scores = [
        1.0 * e + 0.5 * d + (0.3 * p if cuts else 0.0) - 2.0 * sil
        for e, d, p, sil in zip(ez, dz, pz, silence)
    ]

    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    picked: list[Segment] = []
    for i in order:
        if len(picked) >= count:
            break
        start = float(i)
        if any(start < p.end + min_gap and start + length > p.start - min_gap for p in picked):
            continue
        seg = _refine(Segment(start, start + length, scores[i]), loud, cuts, dur)
        picked.append(seg)
    return picked


def _refine(seg: Segment, loud: list[float], cuts: list[float], dur: float) -> Segment:
    # Nudge start to the quietest second in [-2, +1] (likely a pause between phrases),
    # or to a scene cut if one lies within 1.5 s.
    near_cut = [c for c in cuts if abs(c - seg.start) <= 1.5]
    if near_cut:
        start = min(near_cut, key=lambda c: abs(c - seg.start))
    else:
        lo, hi = max(0, int(seg.start) - 2), min(len(loud) - 1, int(seg.start) + 1)
        start = float(min(range(lo, hi + 1), key=lambda k: loud[k]))
    end = start + seg.duration
    near_cut = [c for c in cuts if abs(c - end) <= 1.5]
    if near_cut:
        end = min(near_cut, key=lambda c: abs(c - end))
    else:
        lo, hi = max(0, int(end) - 1), min(len(loud) - 1, int(end) + 2)
        if hi >= lo:
            end = float(min(range(lo, hi + 1), key=lambda k: loud[k]))
    end = min(end, dur)
    return Segment(round(start, 2), round(end, 2), seg.score)

"""Captions: transcribe with faster-whisper (optional) or load an .srt, then render to .ass
in the punchy short-form style (big, bold, outlined, a few words at a time)."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import ffmpeg


@dataclass
class Caption:
    start: float
    end: float
    text: str


# --------------------------------------------------------------------------- sources

def whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


_MODEL_CACHE: dict[str, object] = {}


def transcribe(path: str | Path, start: float, end: float, model_size: str = "small",
               language: str | None = None, max_words: int = 3) -> list[Caption]:
    """Speech-to-text for [start, end] of `path`; times are relative to `start`."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:  # pragma: no cover - depends on optional install
        raise RuntimeError("Captions need faster-whisper: pip install faster-whisper") from e

    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "clip.wav"
        ffmpeg.run(["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(path),
                    "-vn", "-ac", "1", "-ar", "16000", str(wav)])
        model = _MODEL_CACHE.get(model_size)
        if model is None:
            model = WhisperModel(model_size, device="auto", compute_type="int8")
            _MODEL_CACHE[model_size] = model
        segments, _ = model.transcribe(str(wav), language=language, word_timestamps=True,
                                       vad_filter=True)
        words = [(w.start, w.end, w.word.strip()) for seg in segments for w in (seg.words or [])]
    return group_words(words, max_words=max_words)


def group_words(words: list[tuple[float, float, str]], max_words: int = 3,
                max_gap: float = 0.6, max_len: float = 1.6) -> list[Caption]:
    """Chunk word timings into short caption cards."""
    out: list[Caption] = []
    cur: list[tuple[float, float, str]] = []
    for w in words:
        if not w[2]:
            continue
        if cur and (len(cur) >= max_words or w[0] - cur[-1][1] > max_gap
                    or w[1] - cur[0][0] > max_len or cur[-1][2][-1:] in ".?!,"):
            out.append(Caption(cur[0][0], cur[-1][1], " ".join(x[2] for x in cur)))
            cur = []
        cur.append(w)
    if cur:
        out.append(Caption(cur[0][0], cur[-1][1], " ".join(x[2] for x in cur)))
    return out


_SRT_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def load_srt(path: str | Path, start: float = 0.0, end: float | None = None) -> list[Caption]:
    """Parse an .srt and return captions overlapping [start, end], shifted to clip time."""
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    caps: list[Caption] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.strip().splitlines()
        for i, line in enumerate(lines):
            m = _SRT_TIME.search(line)
            if m:
                g = [int(x) for x in m.groups()]
                a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                body = " ".join(lines[i + 1:]).strip()
                body = re.sub(r"<[^>]+>", "", body)
                if body and b > start and (end is None or a < end):
                    lo = max(a, start) - start
                    hi = (min(b, end) if end is not None else b) - start
                    caps.append(Caption(lo, hi, body))
                break
    return caps


# --------------------------------------------------------------------------- rendering

def _ass_time(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _ass_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", "\\N")


def font_family() -> str:
    fc = shutil.which("fc-match")
    if fc:
        out = subprocess.run([fc, "-f", "%{family[0]}", "sans:bold"], capture_output=True, text=True)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    return "Arial"


def write_ass(captions: list[Caption], out_path: str | Path, width: int = 1080,
              height: int = 1920, uppercase: bool = True, position: float = 0.70) -> Path:
    """Write an .ass file. `position` is the vertical anchor (0 = top, 1 = bottom)."""
    size = round(height * 0.042)       # ~80px at 1920
    outline = max(2, round(size / 14))
    margin_v = round(height * (1 - position))
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font_family()},{size},&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{outline},2,2,60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for c in captions:
        txt = c.text.upper() if uppercase else c.text
        # Quick "pop" in: scale 85% -> 100% over 80 ms.
        pop = r"{\fscx85\fscy85\t(0,80,\fscx100\fscy100)}"
        lines.append(f"Dialogue: 0,{_ass_time(c.start)},{_ass_time(c.end)},Cap,,0,0,0,,{pop}{_ass_escape(txt)}")
    p = Path(out_path)
    p.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return p

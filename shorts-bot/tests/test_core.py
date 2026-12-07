"""Run with:  python -m pytest tests -q   (needs ffmpeg on PATH)."""

import subprocess
from pathlib import Path

import pytest

from shortsbot import ShortOptions, find_highlights, make_short
from shortsbot.captions import Caption, group_words, load_srt
from shortsbot.ffmpeg import probe
from shortsbot.highlights import parse_ts


@pytest.fixture(scope="session")
def sample(tmp_path_factory) -> Path:
    """90 s landscape video, quiet except a loud burst at 40-55 s."""
    p = tmp_path_factory.mktemp("media") / "sample.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25:duration=90",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=90",
        "-af", "volume='if(between(t,40,55),1.0,0.02)':eval=frame",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(p),
    ], check=True)
    return p


def test_parse_ts():
    assert parse_ts("1:30") == 90
    assert parse_ts("00:01:30.5") == 90.5
    assert parse_ts(12) == 12


def test_highlights_find_loud_part(sample):
    segs = find_highlights(sample, count=2, length=15)
    assert segs, "no segments"
    best = segs[0]
    assert 36 <= best.start <= 44, best
    assert 13 <= best.duration <= 17, best
    assert len(segs) == 2 and (segs[1].end <= best.start or segs[1].start >= best.end)


@pytest.mark.parametrize("mode", ["blur", "crop", "fit"])
def test_render_modes(sample, tmp_path, mode):
    out = make_short(sample, tmp_path / f"{mode}.mp4", 10, 16, ShortOptions(mode=mode))
    info = probe(out)
    assert (info.width, info.height) == (1080, 1920)
    assert 5.5 <= info.duration <= 6.5
    assert info.has_audio


def test_render_title_captions_speed(sample, tmp_path):
    caps = [Caption(0.0, 1.5, "this is"), Caption(1.5, 3.0, "a test: {braces} ok?")]
    opts = ShortOptions(title="Wait for it: the loud part!", captions=caps, speed=1.25)
    out = make_short(sample, tmp_path / "full.mp4", 38, 48, opts)
    info = probe(out)
    assert (info.width, info.height) == (1080, 1920)
    assert 7.5 <= info.duration <= 8.5  # 10 s at 1.25x


def test_group_words():
    words = [(0, .2, "Hello"), (.2, .4, "there,"), (.4, .6, "how"), (.6, .8, "are"),
             (.8, 1.0, "you"), (1.0, 1.2, "doing"), (3.0, 3.2, "Later")]
    caps = group_words(words, max_words=3)
    assert [c.text for c in caps] == ["Hello there,", "how are you", "doing", "Later"]


def test_load_srt(tmp_path):
    srt = tmp_path / "a.srt"
    srt.write_text("1\n00:00:05,000 --> 00:00:08,000\nfirst\n\n"
                   "2\n00:00:20,000 --> 00:00:22,500\n<i>second</i>\n")
    caps = load_srt(srt, start=6, end=21)
    assert [(c.start, c.end, c.text) for c in caps] == [(0, 2, "first"), (14, 15, "second")]

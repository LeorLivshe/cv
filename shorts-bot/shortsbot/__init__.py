"""shortsbot: turn long videos into vertical shorts (TikTok / Reels / YouTube Shorts)."""

from .editor import ShortOptions, make_short
from .highlights import Segment, find_highlights

__all__ = ["ShortOptions", "make_short", "Segment", "find_highlights"]
__version__ = "0.1.0"

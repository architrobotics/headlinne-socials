"""The words around a reel when it goes out as a YouTube Short.

Instagram has one caption. YouTube wants a title as well, shows it far more than
the description, and refuses either one if it contains < or >.
"""

from __future__ import annotations

import re

from ..config import INSTAGRAM_HANDLE, YOUTUBE_TITLE_LIMIT

# YouTube's own category numbers.
_NEWS, _EDUCATION = "25", "27"

# Shorter than this and a line leans on the picture beside it: "The House voted
# 331 to 0." says nothing in a list of titles.
_TITLE_MIN = 40


def _clean(text: str) -> str:
    return text.replace("<", "").replace(">", "").strip()


def title_for(reel) -> str:
    """Our own opening sentence if it fits, then the opening beat, then the headline."""
    paragraph = reel.caption.strip().split("\n", 1)[0]
    # A full stop after a single letter is an initial ("U.S. Senate"), not an end.
    sentence = re.split(r"(?<!\b[A-Za-z]\.)(?<=[.!?])\s+", paragraph, maxsplit=1)[0]
    opening = reel.beats[0].caption if reel.beats else ""
    for line in (sentence, opening):
        line = _clean(line)
        if line.endswith(".") and not re.search(r"\b[A-Za-z]\.$", line):
            line = line[:-1]
        if _TITLE_MIN <= len(line) <= YOUTUBE_TITLE_LIMIT:
            return line
    title = _clean(reel.title) or _clean(reel.hook)
    if len(title) <= YOUTUBE_TITLE_LIMIT:
        return title
    return title[:YOUTUBE_TITLE_LIMIT - 3].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."


def description_for(reel) -> str:
    """The caption with all its tags, minus what only makes sense on Instagram."""
    text = f"{reel.caption.strip()}\n\n{reel.first_comment.strip()}".strip()
    # The handle would link to whoever holds that name on YouTube.
    text = text.replace(f"Follow {INSTAGRAM_HANDLE}", "Subscribe")
    text = re.sub(r" ?#LearnOnInstagram\b", "", text)
    return _clean(text)


def category_for(reel) -> str:
    return _EDUCATION if reel.kind == "education" else _NEWS

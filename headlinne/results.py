"""How did each post do, and which of Pip's voices does better?

`python -m headlinne results` reads the publish records in `content/`, asks Buffer
what each post earned, and compares the reels by who read them. The silent reels
from before Pip had a voice are the baseline.

**Privacy.** This repository is public, and so are its action logs. On GitHub, and
in `state/results.json`, every figure is therefore written against the account's
own typical reel (1.0 is typical), which is all a comparison needs. The real
numbers are printed only when the command runs on your own machine.

**When to believe it.** One reel that takes off moves an average, so the middle
reel is compared instead, and nothing is called until each voice has had
`ENOUGH` reels and wins `CLEAR` of the head-to-head pairs.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from statistics import median

from .config import CONTENT_DIR, STATE_DIR
from .scheduling import today_ist

# Buffer's name for each figure, and ours.
FIGURES = {
    "views": "views",
    "reach": "reach",
    "averageTimeWatched": "seconds watched",
    "shares": "shares",
    "saves": "saves",
}
FORMATS = {"reel_1": "reel", "reel_2": "reel", "instagram_1": "carousel",
           "instagram_2": "carousel", "story_card": "story card"}

SETTLED_DAYS = 2      # younger than this and the figures are still climbing
ENOUGH = 10
CLEAR = 0.75


@dataclass
class Post:
    day: date
    slot: str
    id: str
    voice: str = ""                      # "" on a silent reel, or not a reel
    sensitive: bool = False
    earned: dict[str, float] = field(default_factory=dict)

    @property
    def format(self) -> str:
        return FORMATS[self.slot]


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def sent_posts(days: int = 60, today: date | None = None,
               root: Path | None = None) -> list[Post]:
    """Every Instagram post old enough to judge, oldest first."""
    today, root = today or today_ist(), Path(root or CONTENT_DIR)
    out = []
    for back in range(days, SETTLED_DAYS - 1, -1):
        day = today - timedelta(days=back)
        folder = root / day.isoformat()
        reels = {r.get("slot"): r for r in _read(folder / "reels.json") or []}
        for slot in FORMATS:
            record = _read(folder / "published" / f"{slot}.json") or {}
            post_id = (record.get("buffer") or {}).get("id")
            if post_id:
                reel = reels.get(slot, {})
                out.append(Post(day, slot, str(post_id), reel.get("voice") or "",
                                bool((reel.get("story") or {}).get("sensitive"))))
    return out


def collect(client, **where) -> list[Post]:
    """The posts Buffer has figures for."""
    posts = sent_posts(**where)
    earned = client.results([p.id for p in posts])
    for post in posts:
        post.earned = earned.get(post.id, {})
    return [p for p in posts if p.earned]


def middle(posts: list[Post], figure: str) -> float | None:
    values = [p.earned[figure] for p in posts if figure in p.earned]
    return median(values) if values else None


def by_voice(posts: list[Post]) -> dict[str, list[Post]]:
    """The reels each voice read. Sad stories always get one voice, so they would
    tilt the comparison and are left out."""
    out: dict[str, list[Post]] = {}
    for post in posts:
        if post.format == "reel" and not post.sensitive:
            out.setdefault(post.voice or "silent", []).append(post)
    return out


def verdict(posts: list[Post], figure: str = "views") -> str:
    """One sentence on the two voices that have read the most reels."""
    voices = {v: [p.earned[figure] for p in ps if figure in p.earned]
              for v, ps in by_voice(posts).items() if v not in ("silent", "backup")}
    voices = {v: got for v, got in voices.items() if got}
    if len(voices) < 2:
        return "Too early: both voices need reels with results first."
    a, b = sorted(voices, key=lambda v: -len(voices[v]))[:2]
    fewest = min(len(voices[a]), len(voices[b]))
    if fewest < ENOUGH:
        return (f"Too early to call: {a} has {len(voices[a])} reels and {b} has "
                f"{len(voices[b])}. Each needs {ENOUGH}.")
    pairs = [(x > y) + (x == y) / 2 for x in voices[a] for y in voices[b]]
    wins = sum(pairs) / len(pairs)
    if wins < 0.5:
        a, b, wins = b, a, 1 - wins
    if wins < CLEAR:
        return f"No clear winner on {figure}: {a} beats {b} in {wins:.0%} of pairs."
    return f"{a} is ahead on {figure}: it beats {b} in {wins:.0%} of pairs."


def summary(posts: list[Post], *, private: bool) -> dict:
    """The figures for every format and voice. `private` keeps the real ones out."""
    usual = {f: middle([p for p in posts if p.format == "reel"], f) for f in FIGURES}

    def row(group: list[Post]) -> dict:
        out: dict = {"posts": len(group)}
        for figure, name in FIGURES.items():
            value = middle(group, figure)
            if value is None or (private and not usual[figure]):
                continue
            out[name] = round(value / usual[figure], 2) if private else round(value, 1)
        return out

    formats: dict[str, list[Post]] = {}
    for post in posts:
        formats.setdefault(post.format, []).append(post)
    return {
        "through": max(p.day for p in posts).isoformat() if posts else None,
        "figures": "1.0 is this account's typical reel" if private else "real",
        "formats": {name: row(group) for name, group in formats.items()},
        "voices": {name: row(group) for name, group in by_voice(posts).items()},
        "verdict": verdict(posts),
    }


def as_table(report: dict) -> str:
    """Markdown, which GitHub shows as a table and a terminal shows legibly."""
    names = ["posts", *FIGURES.values()]
    lines = [f"### Post results (middle post, {report['figures']})", ""]
    for title, rows in (("Format", report["formats"]), ("Reel voice", report["voices"])):
        lines += [f"| {title} | " + " | ".join(names) + " |",
                  "|---|" + "---|" * len(names)]
        lines += [f"| {name} | " + " | ".join(str(row.get(n, "-")) for n in names) + " |"
                  for name, row in rows.items()]
        lines.append("")
    return "\n".join([*lines, report["verdict"]])


def save(report: dict, path: Path | None = None) -> Path:
    path = path or STATE_DIR / "results.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return path

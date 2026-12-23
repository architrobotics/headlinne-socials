"""Custom per-story assets: art made for one video, dropped into the studio.

The studio's sets and devices are a closed vocabulary, which keeps every reel
on brand but makes every reel look like a cousin of the last one. A custom
asset is the escape hatch: a PNG (or a folder of PNG frames, for an asset that
animates) drawn for a single story - a price chart, an ownership pie, a cut-out
of the thing the story is about - and placed where a device would go.

Two places take one:

* a reel beat with ``graphic="asset"`` and ``data={"image": path}`` (or
  ``{"frames": folder}``) draws it on the set's board, and
* a carousel slide with ``asset=path`` draws it in the slide's open space.

The asset is responsible for its own look. The brand rules it should follow
are the ones the rest of the studio already follows: cream card, ink type,
torn edges, a little tape, the marigold accent, no invented numbers.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import Image

from ...logging_setup import get_logger
from ..motion import clamp01, ease_out_back, ease_out_cubic

log = get_logger("render.studio.assets")


@lru_cache(maxsize=64)
def load(path: str) -> Image.Image | None:
    p = Path(path)
    if not p.is_file():
        log.warning("custom asset missing: %s", path)
        return None
    return Image.open(p).convert("RGBA")


@lru_cache(maxsize=16)
def frames_in(folder: str) -> tuple[str, ...]:
    p = Path(folder)
    if not p.is_dir():
        log.warning("custom asset frames missing: %s", folder)
        return ()
    return tuple(str(f) for f in sorted(p.glob("*.png")))


def fit(img: Image.Image, w: int, h: int) -> Image.Image:
    """Scale `img` to fit inside w x h, keeping its shape."""
    r = min(w / img.width, h / img.height)
    if abs(r - 1) < 0.01:
        return img
    return img.resize((max(1, int(img.width * r)), max(1, int(img.height * r))),
                      Image.LANCZOS)


def pick(data: dict, t: float) -> Image.Image | None:
    """The asset image for progress `t`: a frame of a sequence, or the still."""
    folder = data.get("frames")
    if folder:
        names = frames_in(str(folder))
        if names:
            i = min(len(names) - 1, int(clamp01(t) * len(names)))
            return load(names[i])
    image = data.get("image")
    return load(str(image)) if image else None


def draw_asset(canvas: Image.Image, t: float, *, area, accent=None,
               data: dict) -> None:
    """The `asset` device: the custom piece drops onto the board and settles.

    A still pops in with a small overshoot; a frame sequence plays its own
    animation, so it only fades in.
    """
    x0, y0, x1, y1 = area
    t = clamp01(t)
    animated = bool(data.get("frames"))
    img = pick(data, t if animated else 1.0)
    if img is None:
        raise ValueError("no image or frames for the asset device")
    img = fit(img, x1 - x0, y1 - y0)
    if animated:
        alpha = ease_out_cubic(clamp01(t * 6))
        scale = 1.0
    else:
        alpha = ease_out_cubic(clamp01(t * 3))
        scale = 0.82 + 0.18 * ease_out_back(clamp01(t * 2.2))
    if scale != 1.0:
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))),
                         Image.BILINEAR)
    if alpha < 1:
        img = img.copy()
        img.putalpha(img.getchannel("A").point(lambda a: int(a * alpha)))
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    drop = int((1 - alpha) * 40)
    canvas.alpha_composite(img, (cx - img.width // 2, cy - img.height // 2 - drop))

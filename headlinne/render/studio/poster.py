"""Still posts that read at thumbnail size: the story card and carousel slides.

The first studio slides were rooms with a page of text in them. On a phone the
headline was a few millimetres tall, the set behind it was blurred and brown,
and two of the five swipes were spent on a caption about sourcing and a web
address. These are posters instead, and each has one thing on it:

  headline   heavy condensed capitals, a paper strip per line, the words that
             carry the surprise on terracotta - legible at grid size
  Pip        close up, reacting, cropped by the headline rather than standing
             at the back of the room
  receipts   the outlets' own headlines pinned to a board, which is the one
             thing nobody else in the feed can show
  question   one worth answering, its two honest answers, and what happens next

It never asks for a like, a share, a tag or a comment. Instagram's
recommendation rules drop posts that do, and an account this size lives on
being recommended.

Nothing here decides what is true. Figures are checked in generate/, the strip
is still the strict agreement record, and a sensitive story still loses Pip,
the highlight, the choices and the stamp.
"""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache

from PIL import Image, ImageDraw, ImageEnhance, ImageOps

from ...config import INSTAGRAM_HANDLE, SLIDE_H, SLIDE_W, WEBSITE
from .. import fonts, pip as _pip, receipt as receipt_mod, theme
from . import direction, overlay, paper, sets, voxel

CREAM = overlay.CREAM_PAPER
INK = overlay.INK
SOFT = (92, 80, 68)
HOT = (208, 84, 44)
HOT_TEXT = (255, 246, 232)

EDGE = 44

# Flat grounds for the slides that are not scenes. Bright on purpose: the feed
# is dark photographs, and a wall of one colour is what separates from it. Every
# one carries cream type at 4.5:1 or better.
# No terracotta among them: that is Pip's jacket and the swipe tab.
GROUNDS = ((22, 96, 78), (28, 78, 156), (112, 44, 96), (12, 88, 116))
SOBER_GROUND = (44, 48, 58)

_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]")


# --------------------------------------------------------------------------- #
# Type
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=128)
def display(size: int):
    """Anton: condensed, heavy, and already bundled for the reel's chyron."""
    return fonts.chyron_font(size)


def _cap_height(font) -> tuple[int, int]:
    box = font.getbbox("H")
    return box[1], box[3] - box[1]


def fit_display(text: str, width: int, height: int, *, start: int, minimum: int,
                max_lines: int, gap: float = 0.42):
    """The largest setting of `text` whose lines fit the box, evenly broken."""
    size = start
    while True:
        font = display(size)
        lines = overlay._balanced(font, text, width)
        _top, cap = _cap_height(font)
        step = int(cap * (1 + gap))
        widest = max(fonts.text_width(font, ln) for ln in lines)
        # The wrapper chops a word that is too wide. Shrinking comes first.
        whole = " ".join(lines).split() == text.split()
        if (whole and len(lines) <= max_lines and len(lines) * step <= height
                and widest <= width) or size <= minimum:
            return font, lines, step
        size -= 4


def _key(word: str) -> str:
    return re.sub(r"[^\w%€£$]", "", word).lower()


def _accented(words: list[str], accent: str) -> list[bool]:
    """Which words of the headline belong to the highlighted phrase."""
    phrase = [_key(w) for w in accent.split() if _key(w)]
    flags = [False] * len(words)
    if not phrase:
        return flags
    keys = [_key(w) for w in words]
    for i in range(len(keys) - len(phrase) + 1):
        if keys[i:i + len(phrase)] == phrase:
            for j in range(i, i + len(phrase)):
                flags[j] = True
            break
    return flags


def headline_strips(text: str, accent: str = "", *, width: int, height: int,
                    start: int = 190, minimum: int = 64, max_lines: int = 4,
                    centre: bool = False) -> Image.Image:
    """The headline, one torn paper strip per line, the key words on terracotta."""
    text = " ".join(text.upper().split())
    pad_x = 26
    font, lines, step = fit_display(text, width - 2 * pad_x, height, start=start,
                                    minimum=minimum, max_lines=max_lines)
    top, cap = _cap_height(font)
    pad_y = int(cap * 0.19)
    space = fonts.text_width(font, " ")
    flags = _accented(text.split(), accent)
    out = Image.new("RGBA", (width + 60, len(lines) * step + 90), (0, 0, 0, 0))
    y, k = 24, 0
    for n, line in enumerate(lines):
        words = line.split()
        lw = fonts.text_width(font, line)
        w, h = lw + 2 * pad_x, cap + 2 * pad_y
        mask = paper.torn_mask(w, h, key=("strip", line, n), jag=4, edges="tblr", step=22)
        strip = overlay._crumple(paper.cut(mask, CREAM, key=("strip", line)), line)
        d = ImageDraw.Draw(strip)
        # Runs of highlighted words get one piece of colour behind them.
        x, runs, cx = pad_x, [], pad_x
        for i, word in enumerate(words):
            ww = fonts.text_width(font, word)
            if k + i < len(flags) and flags[k + i]:
                if runs and runs[-1][2] == i - 1:
                    runs[-1][1], runs[-1][2] = cx + ww, i
                else:
                    runs.append([cx, cx + ww, i])
            cx += ww + space
        for x0, x1, _i in runs:
            x0, x1 = max(0, x0 - 16), min(w, x1 + 16)
            patch = paper.cut(paper.torn_mask(int(x1 - x0), h, key=("hot", line, x0),
                                              jag=3, edges="tblr", step=22),
                              HOT, key=("hot", line))
            strip.alpha_composite(patch, (int(x0), 0))
        for i, word in enumerate(words):
            d.text((x, pad_y - top), word, font=font,
                   fill=HOT_TEXT if k + i < len(flags) and flags[k + i] else INK)
            x += fonts.text_width(font, word) + space
        k += len(words)
        piece = paper.rotated(paper.shadowed(strip, offset=(4, 9), blur=8, strength=0.5),
                              (-0.7, 0.5, -0.4, 0.6)[n % 4])
        px = (out.width - piece.width) // 2 if centre else \
            30 - paper.pad_for((4, 9), 8)
        out.alpha_composite(piece, (max(0, px), max(0, y - paper.pad_for((4, 9), 8))))
        y += step
    return out


def _para(text: str, width: int, height: int, *, start: int, minimum: int,
          weight: int = 600, leading: float = 1.28):
    """Body type at the largest size that shows every word. Never cuts one."""
    size = start
    while True:
        font = fonts.label_font(size, weight)
        lines = fonts.wrap_text(font, text, width)
        lh = int(size * leading)
        if len(lines) * lh <= height or size <= minimum:
            return font, lines, lh
        size -= 1


# --------------------------------------------------------------------------- #
# Grounds
# --------------------------------------------------------------------------- #
def scene(spec: sets.SetSpec, *, height: int = SLIDE_H, top: int = 250) -> Image.Image:
    """A band of the set, lit for a still: brighter than the reel's, not blurred."""
    built = sets.build(spec)
    full = built.back.copy()
    crop_h = int(sets.SET_W * height / SLIDE_W)
    top = min(top, sets.SET_H - crop_h)
    band = full.crop((0, top, sets.SET_W, top + crop_h)).convert("RGB")
    band = band.resize((SLIDE_W, height), Image.LANCZOS)
    if not spec.sober:
        # Lifted from the shadows. Multiplying blew the map and the lamps out.
        band = ImageEnhance.Color(band).enhance(1.2).point(
            [int(255 * (v / 255) ** 0.74) for v in range(256)] * 3)
    return band.convert("RGBA")


def ground(when: str, offset: int = 0, *, sober: bool = False) -> Image.Image:
    """A flat colour that turns with the day, so no two days in the grid match.

    `offset` keeps one day's surfaces apart: the card is 0, the carousel's
    number slide 1 and its question 3.
    """
    try:
        day = date.fromisoformat((when or "")[:10]).toordinal()
    except ValueError:
        day = 0
    rgb = SOBER_GROUND if sober else GROUNDS[(day + offset) % len(GROUNDS)]
    img = paper.textured(SLIDE_W, SLIDE_H, rgb, key=("ground", rgb)).convert("RGBA")
    if not sober:
        # A soft lift behind the subject, falling off past every edge so it
        # never draws a line across the slide the way a smaller circle did.
        fall = ImageOps.invert(Image.radial_gradient("L")).point(lambda v: int(v * 0.5))
        lift = Image.new("L", img.size, 0)
        size = int(SLIDE_H * 1.7)
        lift.paste(fall.resize((size, size), Image.BICUBIC),
                   ((SLIDE_W - size) // 2, int(SLIDE_H * 0.36) - size // 2))
        img.paste(Image.new("RGBA", img.size, (*paper.shade(rgb, 1.45), 255)), (0, 0), lift)
    return img


# --------------------------------------------------------------------------- #
# Pieces
# --------------------------------------------------------------------------- #
# Poses that already carry something over his head. A hat lands on the thing
# rather than on him, so these go without.
_BAREHEADED = frozenset(("puzzled", "thinking", "money", "chart_up", "chart_down",
                         "breaking", "investigate", "waiting", "sleepy", "cheer",
                         "urgent"))


def big_pip(canvas: Image.Image, pose: str, *, centre: int, head: int,
            cell: int = 34, hat: str = "") -> tuple[int, int, int, int] | None:
    """Pip close up, placed by the top of his head so the face is never what is
    cropped. Whatever is drawn after him, or the frame, crops the rest."""
    if not pose:
        return None
    if pose in _BAREHEADED:
        hat = ""
    grid = _pip.SPRITES.get(pose) or (
        theme.CYCLES[pose]()[0] if pose in theme.CYCLES else _pip.SPRITES["idle"])
    fig = voxel.figure(grid, cell=cell, hat=hat)
    x, y = centre - fig.width // 2, head
    lit = paper.shadowed(fig, offset=(10, 14), blur=18, strength=0.45)
    pad = paper.pad_for((10, 14), 18)
    # alpha_composite refuses a negative origin, and he is often part off-frame.
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    layer.paste(lit, (x - pad, y - pad))
    canvas.alpha_composite(layer)
    return x, y, x + fig.width, y + fig.height


def note_height(text: str, width: int, limit: int, *, start: int, minimum: int,
                label: bool = False) -> int:
    """How tall a note has to be for its words, so none is mostly blank paper."""
    head = 24 + (62 if label else 0)
    _font, lines, lh = _para(text, width - 56, limit - head - 20,
                             start=start, minimum=minimum)
    return min(limit, head + len(lines) * lh + 30)


def note(text: str, *, width: int, height: int, key, label: str = "",
         number: int = 0, start: int = 40, minimum: int = 24,
         angle: float = 0.0) -> Image.Image:
    """A small taped note: an optional numbered label, then a few words."""
    mask = paper.torn_mask(width, height, key=("note", key), jag=4, edges="tblr", step=22)
    sheet = overlay._crumple(paper.cut(mask, CREAM, key=("note", key)), key)
    d = ImageDraw.Draw(sheet)
    x, y = 28, 24
    if label:
        lx = x
        if number:
            d.ellipse([x, y, x + 46, y + 46], fill=HOT)
            d.text((x + 23, y + 23), str(number), font=fonts.label_font(28, 800),
                   fill=HOT_TEXT, anchor="mm")
            lx = x + 60
        d.text((lx, y + 23), label.upper(), font=fonts.label_font(27, 800),
               fill=HOT, anchor="lm")
        y += 62
    font, lines, lh = _para(text, width - 2 * x, height - y - 20,
                            start=start, minimum=minimum)
    for line in lines:
        d.text((x, y), line, font=font, fill=INK)
        y += lh
    return paper.rotated(paper.shadowed(sheet, offset=(4, 9), blur=9, strength=0.42), angle)


def _lay(canvas: Image.Image, piece: Image.Image, x: int, y: int,
         offset=(4, 9), blur: int = 9) -> None:
    pad = paper.pad_for(offset, blur)
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    layer.paste(piece, (int(x - pad), int(y - pad)))
    canvas.alpha_composite(layer)


def tag(canvas: Image.Image, right: str = "") -> None:
    """The brand, small, top left, and the date or the count opposite."""
    d = ImageDraw.Draw(canvas)
    b = overlay.badge(62)
    canvas.alpha_composite(b, (EDGE, 36))
    font = fonts.label_font(31, 800)
    shade = (0, 0, 0, 150)
    x, y = EDGE + b.width + 14, 36 + b.height // 2
    for dx, dy, fill in ((2, 3, shade), (0, 0, (*CREAM, 255))):
        d.text((x + dx, y + dy), "HEADLINNE", font=font, fill=fill, anchor="lm")
        if right:
            d.text((SLIDE_W - EDGE + dx, y + dy), right, font=fonts.label_font(28, 700),
                   fill=fill, anchor="rm")


def swipe(canvas: Image.Image, y: int = 1262) -> None:
    """A tab at the right edge that says there is more."""
    font = fonts.label_font(30, 800)
    w = fonts.text_width(font, "SWIPE") + 104
    tab = paper.rect(w, 62, HOT, key=("swipe",), radius=0)
    d = ImageDraw.Draw(tab)
    d.text((26, 31), "SWIPE", font=font, fill=HOT_TEXT, anchor="lm")
    ax = w - 56
    d.line([(ax, 31), (ax + 28, 31)], fill=HOT_TEXT, width=6)
    d.polygon([(ax + 20, 17), (ax + 42, 31), (ax + 20, 45)], fill=HOT_TEXT)
    paper.lay(canvas, tab, SLIDE_W - w, y, offset=(0, 6), blur=7)


def kicker(text: str, *, fill=HOT, colour=HOT_TEXT, size: int = 40) -> Image.Image:
    text = text.upper()
    font = fonts.label_font(size, 800)
    w, h = fonts.text_width(font, text) + 52, int(size * 1.75)
    piece = paper.cut(paper.torn_mask(w, h, key=("kick", text), jag=3, edges="tblr",
                                      step=18), fill, key=("kick", text))
    ImageDraw.Draw(piece).text((26, h // 2), text, font=font, fill=colour, anchor="lm")
    return paper.rotated(paper.shadowed(piece, offset=(3, 6), blur=6, strength=0.45), -1.2)


def verdict(story) -> str:
    """The board's verdict, from the strict record only.

    Empty when the strict match found one outlet but others plainly ran it too:
    "one source so far" would be untrue, and a larger count is not one this
    system has checked.
    """
    record = receipt_mod.agreement_of(story)
    if record.reported <= 1:
        return "" if story.reports else "ONE SOURCE SO FAR"
    if record.state == "disputed":
        return "THEY DISAGREE"
    if record.state == "unanimous":
        return f"{record.agree} OF {record.reported} AGREE"
    return f"{record.reported} OUTLETS ON IT"


def source_words(story, limit: int, text: str = "") -> str:
    """The credit line: the strict label, or just the names when that is thin.

    `text` is what the post prints. An outlet whose figure is in it is named.
    """
    record = receipt_mod.agreement_of(story)
    names = receipt_mod.named(story, limit)
    if record.reported <= 1 and story.reports:
        used = receipt_mod.credited(story, text)[:limit]
        return f"Source{'s' if len(used) > 1 else ''}: {', '.join(used)}"
    return f"{receipt_mod.short_label(story)}  ·  {names}"


def clean_headline(text: str, limit: int = 96) -> str:
    """An outlet's headline as it ran, minus emoji, cut only with an ellipsis."""
    text = " ".join(_EMOJI.sub("", text or "").split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",.:; ") + "…"


def receipts_of(story, limit: int = 4, text: str = "") -> list[tuple[str, str]]:
    """(outlet, its headline): ours, the strict record's, and any outlet whose
    figure the post prints."""
    if story is None:
        return []
    named = [*receipt_mod.outlets(story), *receipt_mod.credited(story, text)]
    rows = [(story.source, clean_headline(story.title))]
    rows += [(r["source"], clean_headline(r["title"])) for r in story.reports
             if r["source"] in named and r["source"] != story.source]
    return rows[:limit]


# --------------------------------------------------------------------------- #
# The reel's two-sided board
# --------------------------------------------------------------------------- #
SIDES = (HOT, (28, 78, 156))


@lru_cache(maxsize=32)
def _side(title: str, text: str, w: int, h: int, i: int) -> Image.Image:
    mask = paper.torn_mask(w, h, key=("side", title, i), jag=4, edges="tblr", step=22)
    sheet = overlay._crumple(paper.cut(mask, CREAM, key=("side", title)), text or title)
    d = ImageDraw.Draw(sheet)
    top = 24
    if title:
        band = Image.new("L", (w, h), 0)
        band.paste(mask.crop((0, 0, w, 104)), (0, 0))
        sheet.paste(Image.new("RGBA", (w, h), (*SIDES[i % 2], 255)), (0, 0), band)
        font, lines, _s = fit_display(title.upper(), w - 44, 70, start=66, minimum=34,
                                      max_lines=1)
        d.text((w // 2, 54), lines[0], font=font, fill=HOT_TEXT, anchor="mm")
        top = 122
    font, lines, lh = _para(text, w - 52, h - top - 24, start=56, minimum=30, weight=700,
                            leading=1.18)
    y = top + (h - top - 20 - len(lines) * lh) // 2
    for line in lines:
        d.text((w // 2, y), line, font=font, fill=INK, anchor="ma")
        y += lh
    return paper.shadowed(sheet, offset=(4, 9), blur=9, strength=0.42)


def versus(canvas: Image.Image, t: float, *, area, data: dict) -> None:
    """One contrast as two cards side by side, one from each edge.

    The stacked panels this replaces set their sentences at 26px, on a board in
    a video watched on a phone.
    """
    x0, y0, x1, y1 = area
    gap = 26
    w, h = (x1 - x0 - gap) // 2, y1 - y0
    pad = paper.pad_for((4, 9), 9)
    for i, side in enumerate(("left", "right")):
        p = max(0.0, min(1.0, (t - 0.18 * i) / 0.5))
        if p <= 0:
            continue
        e = 1 - (1 - p) ** 3
        piece = _side(str(data.get(f"{side}_title") or "").strip(),
                      str(data.get(f"{side}_text") or "").strip(), w, h, i)
        if e < 1:
            piece = piece.copy()
            piece.putalpha(piece.getchannel("A").point(lambda a: int(a * e)))
        x = x0 + i * (w + gap) + int((1 - e) * (160 if i else -160))
        layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        layer.paste(piece, (x - pad, y0 - pad))
        canvas.alpha_composite(layer)
    if t > 0.7:
        cx, cy = (x0 + x1) // 2, y0 + 52
        d = ImageDraw.Draw(canvas)
        d.ellipse([cx - 40, cy - 40, cx + 40, cy + 40], fill=INK)
        d.text((cx, cy), "VS", font=display(42), fill=HOT_TEXT, anchor="mm")


# --------------------------------------------------------------------------- #
# The story card
# --------------------------------------------------------------------------- #
HERO_H = 742


def story_card(card, story=None, *, date_text: str = "") -> Image.Image:
    """One image: the headline as a poster, the four stops as notes below it."""
    sober = bool(getattr(story, "sensitive", False))
    text = " ".join(filter(None, [getattr(story, "title", ""),
                                  getattr(story, "summary", ""), card.headline]))
    name = direction.classify(text, card.category)
    if sober and name not in sets.SOBER_SETS:
        name = "maproom"
    spec = sets.SetSpec(name=name, time="dusk" if name in direction._EXTERIOR else "night",
                        accent=HOT, trend=direction._trend(text), sober=sober,
                        variant=len(card.headline) % 97)
    canvas = ground(card.scheduled_time, sober=sober)
    canvas.alpha_composite(scene(spec, height=HERO_H, top=430), (0, 0))

    strips = headline_strips(card.headline, "" if sober else card.accent,
                             width=SLIDE_W - 2 * EDGE, height=330 if not sober else 460,
                             start=170, max_lines=3)
    top = HERO_H - strips.height + 76
    if not sober:
        disputed = story is not None and receipt_mod.state(story) == "disputed"
        big_pip(canvas, "puzzled" if disputed else card.pose or "shocked",
                centre=SLIDE_W // 2 + 60,
                head=52, cell=24, hat=direction._SET_HAT.get(name, ""))
    canvas.alpha_composite(strips, (EDGE - 30, top))
    tag(canvas, date_text)

    gap, y0 = 22, HERO_H + 44
    w = (SLIDE_W - 2 * EDGE - gap) // 2
    h = (SLIDE_H - 84 - y0 - gap) // 2
    for i, step in enumerate(card.steps[:4]):
        piece = note(step.text, width=w, height=h, key=(card.headline, i),
                     label=step.label, number=i + 1, start=33, minimum=22,
                     angle=(-0.5, 0.4, 0.5, -0.4)[i])
        _lay(canvas, piece, EDGE + (i % 2) * (w + gap), y0 + (i // 2) * (h + gap))
    _footer(canvas, story, " ".join([card.headline, *(s.text for s in card.steps)]))
    return canvas


def _footer(canvas: Image.Image, story, text: str = "") -> None:
    d = ImageDraw.Draw(canvas)
    y = SLIDE_H - 38
    font = fonts.label_font(25, 700)
    d.text((SLIDE_W - EDGE, y), WEBSITE.lower(), font=font, fill=CREAM, anchor="rm")
    if story is None:
        return
    x = EDGE
    filled, hollow = receipt_mod.ticks(story)
    if filled + hollow < 2:
        filled = hollow = 0
    for i in range(filled + hollow):
        box = [x, y - 14, x + 9, y + 14]
        d.rectangle(box, fill=CREAM if i < filled else None, outline=CREAM, width=2)
        x += 15
    room = SLIDE_W - 2 * EDGE - fonts.text_width(font, WEBSITE.lower()) - (x - EDGE) - 60
    for limit in (3, 2, 1):
        line = source_words(story, limit, text)
        if fonts.text_width(font, line) <= room:
            break
    d.text((x + (10 if filled else 0), y), line, font=font, fill=CREAM, anchor="lm")


# --------------------------------------------------------------------------- #
# Carousel slides
# --------------------------------------------------------------------------- #
def cover(slide, carousel, story, spec, picture=None) -> Image.Image:
    canvas = scene(spec, top=300)
    sober = spec.sober
    strips = headline_strips(slide.headline, "" if sober else slide.accent,
                             width=SLIDE_W - 2 * EDGE, height=560, start=210,
                             max_lines=4)
    sub_h = 0
    sub = None
    if slide.subtitle:
        font, _lines, lh = _para(slide.subtitle, 760, 100, start=36, minimum=26, weight=700)
        lines = overlay._balanced(font, slide.subtitle, 760)
        w = max(fonts.text_width(font, ln) for ln in lines) + 52
        sub_h = len(lines) * lh + 30
        sub = paper.cut(paper.torn_mask(w, sub_h, key=("sub", slide.subtitle), jag=3,
                                        edges="tblr", step=20), INK, key=("sub",))
        d = ImageDraw.Draw(sub)
        for i, line in enumerate(lines):
            d.text((26, 14 + i * lh), line, font=font, fill=CREAM)
    bottom = SLIDE_H - 62
    top = bottom - sub_h - strips.height + 64
    if slide.pose and not sober:
        big_pip(canvas, slide.pose, centre=SLIDE_W // 2 + 70, head=70, cell=36,
                hat=direction._SET_HAT.get(spec.name, ""))
    canvas.alpha_composite(strips, (EDGE - 30, top))
    if sub is not None:
        paper.lay(canvas, sub, EDGE, bottom - sub_h, offset=(3, 6), blur=6)
    tag(canvas, "SOURCES DISAGREE" if story is not None
        and receipt_mod.state(story) == "disputed" else "")
    swipe(canvas)
    return canvas


# Where the words may sit on a slide that carries nothing else.
BARE_TOP, BARE_BOTTOM = 150, 1220


def _middle(height: int, top: int = BARE_TOP, bottom: int = BARE_BOTTOM) -> int:
    """Where to start a block so it sits in the middle of an empty slide."""
    return top + max(0, (bottom - top - height) // 2)


def scale(slide, carousel, story, spec, picture=None) -> Image.Image:
    """One number the size of the slide, and what it means in a sentence."""
    canvas = ground(carousel.scheduled_time, 1, sober=spec.sober)
    label = kicker(slide.kicker or "HOW BIG", fill=CREAM, colour=INK)
    canvas.alpha_composite(label, (EDGE - 16, 40))
    y = 150
    if slide.figure:
        font, lines, _step = fit_display(slide.figure.upper(), SLIDE_W - 2 * EDGE, 470,
                                         start=520, minimum=120, max_lines=1)
        top, cap = _cap_height(font)
        d = ImageDraw.Draw(canvas)
        x = (SLIDE_W - fonts.text_width(font, lines[0])) // 2
        d.text((x + 8, y + 12 - top), lines[0], font=font,
               fill=paper.shade(canvas.getpixel((20, SLIDE_H - 20))[:3], 0.45))
        d.text((x, y - top), lines[0], font=font, fill=CREAM)
        y += cap + 34
        if slide.unit:
            uf, ul, ustep = fit_display(slide.unit.upper(), SLIDE_W - 2 * EDGE, 110,
                                        start=96, minimum=48, max_lines=1)
            d.text((SLIDE_W // 2, y + ustep // 2), ul[0], font=uf, fill=CREAM, anchor="mm")
            y += ustep + 26
    room = SLIDE_H - y - 90
    text = slide.explanation or slide.headline
    has_plate = picture is not None
    # A story about deaths has no Pip and no giant figure. With no photo either,
    # the sentence is the slide, so it is set like one.
    bare = not (slide.figure or has_plate or slide.pose)
    start = 52 if slide.figure or has_plate else 104 if bare else 72
    nh = note_height(text, SLIDE_W - 2 * EDGE,
                     min(340, room - 40) if has_plate or slide.figure
                     else min(980 if bare else 620, room),
                     start=start, minimum=32)
    if bare:
        y = _middle(nh)
    piece = note(text, width=SLIDE_W - 2 * EDGE, height=nh, key=("scale", text),
                 start=start, minimum=32, angle=-0.4)
    _lay(canvas, piece, EDGE, y)
    y += nh + 24
    if has_plate and SLIDE_H - y > 260:
        _picture_at(canvas, picture, y)
    elif slide.pose and SLIDE_H - y > 260:
        big_pip(canvas, slide.pose, centre=SLIDE_W // 2 - 100, head=y + 6, cell=26)
    swipe(canvas)
    return canvas


def _picture_at(canvas: Image.Image, picture: Image.Image, y: int) -> None:
    """A photo or a custom asset in the space under the words, above the tab."""
    room = SLIDE_H - y - 24
    r = min(1.0, room / picture.height, (SLIDE_W - 2 * EDGE) / picture.width)
    picture = picture.resize((int(picture.width * r), int(picture.height * r)),
                             Image.LANCZOS)
    x = EDGE if picture.width < 760 else (SLIDE_W - picture.width) // 2
    canvas.alpha_composite(picture, (x, y + (room - picture.height) // 2))


def twist(slide, carousel, story, spec, picture=None) -> Image.Image:
    """The part worth sending: a line, a sentence, and Pip's face."""
    canvas = scene(spec, top=420)
    sober = spec.sober
    label = kicker(slide.kicker or "THE CATCH")
    canvas.alpha_composite(label, (EDGE - 16, 40))
    bare = picture is None and (sober or not slide.pose)
    strips = headline_strips(slide.headline, "" if sober else slide.accent,
                             width=SLIDE_W - 2 * EDGE, height=600 if bare else 430,
                             start=190 if bare else 150, max_lines=4)
    size = 68 if bare else 46
    nh = note_height(slide.explanation, SLIDE_W - 2 * EDGE, 440 if bare else 320,
                     start=size, minimum=30) if slide.explanation else 0
    y = _middle(strips.height - 40 + nh, 128) if bare else 128
    canvas.alpha_composite(strips, (EDGE - 30, y))
    y += strips.height - 40
    if slide.explanation:
        piece = note(slide.explanation, width=SLIDE_W - 2 * EDGE, height=nh,
                     key=("twist", slide.headline), start=size, minimum=30, angle=0.4)
        _lay(canvas, piece, EDGE, y)
        y += nh
    if picture is not None and SLIDE_H - y > 260:
        _picture_at(canvas, picture, y + 20)
    elif slide.pose and not sober:
        big_pip(canvas, slide.pose, centre=360, head=y + 26, cell=32,
                hat=direction._SET_HAT.get(spec.name, ""))
    swipe(canvas)
    return canvas


def receipts(slide, carousel, story, spec, picture=None) -> Image.Image:
    """Each outlet's own headline, pinned up. The proof, not a sentence about it."""
    built = sets.build(sets.SetSpec(name="board", time="day", accent=HOT, variant=1))
    cork = built.back.crop((0, 0, sets.SET_W, 560)).resize((SLIDE_W, 509), Image.LANCZOS)
    canvas = Image.new("RGBA", (SLIDE_W, SLIDE_H))
    for i, y in enumerate(range(0, SLIDE_H, 509)):
        canvas.paste(cork if i % 2 == 0 else cork.transpose(Image.FLIP_TOP_BOTTOM), (0, y))
    canvas = ImageEnhance.Brightness(canvas.convert("RGB")).enhance(1.12).convert("RGBA")
    canvas.alpha_composite(kicker(slide.kicker or "THE RECEIPTS"), (EDGE - 16, 36))
    printed = " ".join(f"{s.headline} {s.subtitle} {s.figure} {s.explanation}"
                       for s in carousel.slides)
    rows = receipts_of(story, text=printed)
    # The count is the strict record's. With more pinned up than it counted, the
    # clippings speak for themselves.
    words = verdict(story) if story is not None else ""
    if words and len(rows) <= max(1, receipt_mod.agreement_of(story).reported):
        seal = kicker(words, fill=CREAM, colour=INK)
        canvas.alpha_composite(seal, (SLIDE_W - EDGE + 16 - seal.width, 36))

    foot = 176 if slide.explanation else 60
    top = 140
    room = SLIDE_H - top - foot - 40
    n = max(1, len(rows))
    gap = 26
    ch = min({1: 460, 2: 340}.get(n, 300), (room - gap * (n - 1)) // n)
    cw = SLIDE_W - 2 * EDGE - 60
    if n < 3 and slide.pose and not spec.sober:
        # Few enough clippings to leave a gap, so he stands under them.
        big_pip(canvas, slide.pose, centre=SLIDE_W - 300, head=top + n * (ch + gap) - 16,
                cell=24, hat="press")
    d = ImageDraw.Draw(canvas)
    for i, (outlet, headline) in enumerate(rows):
        x = EDGE + (0 if i % 2 == 0 else 60)
        y = top + i * (ch + gap)
        _lay(canvas, _clipping(outlet, headline, cw, ch, i), x, y)
        px, py = x + cw // 2, y + 12
        d.ellipse([px - 13, py - 8, px + 18, py + 23], fill=(120, 100, 84))
        d.ellipse([px - 16, py - 16, px + 16, py + 16], fill=(214, 46, 40))
        d.ellipse([px - 9, py - 11, px, py - 2], fill=(255, 176, 160))

    if slide.explanation:
        font, _lines, lh = _para(slide.explanation, SLIDE_W - 2 * EDGE - 240, 130,
                                 start=36, minimum=26, weight=700)
        lines = overlay._balanced(font, slide.explanation, SLIDE_W - 2 * EDGE - 240)
        w = max(fonts.text_width(font, ln) for ln in lines) + 56
        h = len(lines) * lh + 34
        strip = paper.cut(paper.torn_mask(w, h, key=("foot", slide.explanation), jag=3,
                                          edges="tblr", step=20), INK, key=("foot",))
        sd = ImageDraw.Draw(strip)
        for i, line in enumerate(lines):
            sd.text((28, 16 + i * lh), line, font=font, fill=CREAM)
        paper.lay(canvas, strip, EDGE, SLIDE_H - h - 44, offset=(3, 7), blur=7)
    swipe(canvas)
    return canvas


def _clipping(outlet: str, headline: str, w: int, h: int, i: int) -> Image.Image:
    white = (250, 247, 240)
    mask = paper.torn_mask(w, h, key=("clip", outlet, headline), jag=5, edges="tb", step=18)
    sheet = overlay._crumple(paper.cut(mask, white, key=("clip", outlet)), headline)
    d = ImageDraw.Draw(sheet)
    d.text((34, 46), outlet.upper(), font=fonts.label_font(30, 800), fill=HOT, anchor="lm")
    d.line([(34, 74), (w - 34, 74)], fill=(206, 196, 180), width=3)
    font, lines, lh = _para(headline, w - 68, h - 74 - 40, start=60, minimum=28,
                            weight=800, leading=1.16)
    y = 74 + max(16, (h - 74 - len(lines) * lh) // 2 - 4)
    for line in lines:
        d.text((34, y), line, font=font, fill=INK)
        y += lh
    return paper.rotated(paper.shadowed(sheet, offset=(4, 9), blur=9, strength=0.42),
                         (-1.1, 0.9, -0.7, 1.0)[i % 4])


def question(slide, carousel, story, spec, picture=None) -> Image.Image:
    """The last swipe: something to answer, and what happens now."""
    sober = spec.sober
    canvas = ground(carousel.scheduled_time, 3, sober=sober)
    tag(canvas)
    ask = slide.headline or slide.subtitle or "Every source on this story, side by side."
    bare = sober or not slide.pose
    strips = headline_strips(ask, "" if sober else slide.accent,
                             width=SLIDE_W - 2 * EDGE, height=560 if bare else 430,
                             start=200 if bare else 170, max_lines=4)
    size = 64 if bare else 46
    y = 128
    if sober:
        # Nothing to vote on and no Pip: the line and what happens next are the
        # whole slide, so they sit in the middle of it rather than up at the top.
        below = note_height(slide.explanation, SLIDE_W - 2 * EDGE, 330, start=size,
                            minimum=28, label=True) if slide.explanation else 0
        y = _middle(strips.height - 30 + below, 128, SLIDE_H - 180)
    canvas.alpha_composite(strips, (EDGE - 30, y))
    y += strips.height - 30
    choices = [] if sober else [c for c in slide.choices if c][:2]
    if len(choices) == 2:
        gap = 24
        w = (SLIDE_W - 2 * EDGE - gap) // 2
        for i, text in enumerate(choices):
            _lay(canvas, _choice(text, w, 190, i), EDGE + i * (w + gap), y)
        d = ImageDraw.Draw(canvas)
        cx, cy = SLIDE_W // 2, y + 95
        d.ellipse([cx - 42, cy - 36, cx + 46, cy + 52], fill=(40, 30, 26))
        d.ellipse([cx - 44, cy - 44, cx + 44, cy + 44], fill=HOT)
        d.text((cx, cy), "OR", font=display(42), fill=HOT_TEXT, anchor="mm")
        y += 190 + 44
    if slide.pose and not sober:
        big_pip(canvas, slide.pose, centre=262, head=y + 6, cell=27)
    x = 540 if slide.pose and not sober else EDGE
    w = SLIDE_W - EDGE - x
    if slide.explanation:
        h = note_height(slide.explanation, w, 330, start=size, minimum=28, label=True)
        piece = note(slide.explanation, width=w, height=h, key=("next", slide.explanation),
                     label="What happens next", start=size, minimum=28, angle=0.7)
        _lay(canvas, piece, x, y)
        y += h + 40
    d = ImageDraw.Draw(canvas)
    font = fonts.label_font(38, 800)
    d.text((x, SLIDE_H - 128), INSTAGRAM_HANDLE, font=font, fill=CREAM, anchor="lm")
    d.text((x, SLIDE_H - 76), f"Every source: {WEBSITE.lower()}",
           font=fonts.label_font(30, 600), fill=CREAM, anchor="lm")
    return canvas


_SLIDES = {"cover": cover, "scale": scale, "twist": twist, "sources": receipts,
           "cta": question}


def slide(item, carousel, story, spec, *, picture=None) -> Image.Image:
    """Draw one carousel slide by the job it does."""
    return _SLIDES.get(item.role, twist)(item, carousel, story, spec, picture)


def _choice(text: str, w: int, h: int, i: int) -> Image.Image:
    mask = paper.torn_mask(w, h, key=("choice", text), jag=4, edges="tblr", step=22)
    sheet = overlay._crumple(paper.cut(mask, CREAM, key=("choice", text)), text)
    d = ImageDraw.Draw(sheet)
    # The "OR" sits on the seam between the two, so each keeps clear of it.
    x0, x1 = (24, w - 48) if i == 0 else (48, w - 24)
    font, lines, lh = _para(text, x1 - x0, h - 40, start=54, minimum=26, weight=800,
                            leading=1.14)
    y = (h - len(lines) * lh) // 2
    for line in lines:
        d.text(((x0 + x1) // 2, y), line, font=font, fill=INK, anchor="ma")
        y += lh
    return paper.rotated(paper.shadowed(sheet, offset=(4, 9), blur=9, strength=0.42),
                         -0.8 if i == 0 else 0.8)

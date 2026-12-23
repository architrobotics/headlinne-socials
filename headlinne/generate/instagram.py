"""Generate the day's carousel: one story, argued across five slides.

The old generator produced a listicle - a cover, three or five unrelated stories
under identical layouts, then a sign-off. A list has no reason to be swiped past
its second entry. An argument does, because each slide answers the question the
previous one raised, and that is what carries a reader to the last slide where
the call to action lives.

Selection is the other half. The carousel gets one story a day and it has to be
worth five slides, so the choice is made against the ranker's interest score
*and* the sourcing: a well-sourced story is preferred, and a single-source one
can still win, in which case the source strip says SINGLE SOURCE on the slide
rather than the format refusing it. See config.CAROUSEL_SOURCE_BONUS.

The renderer draws everything. The model only produces the text that fills the
template, and every figure it returns is checked against the story before it is
allowed onto a slide.
"""

from __future__ import annotations

import re
from datetime import date

from ..config import (BRAND, CAROUSEL_SOURCE_BONUS,
                      CAROUSEL_SOURCE_BONUS_CAP, CATEGORY_LABELS,
                      INSTAGRAM_MAX_HASHTAGS)
from ..gemini.client import GeminiClient
from ..gemini.prompts import (PIP_MOODS, STYLE_GUIDE, carousel_prompt,
                              stories_block)
from ..logging_setup import get_logger
from ..news.ranking import same_event
from ..models import InstagramCarousel, NewsDigest, Slide, Story
from ..news.images import best_story_image
from ..quality.sanitize import sanitize
from ..render import receipt as receipt_mod
from ..scheduling import slot_iso
from . import hooks
from .common import clamp_sentences, clamp_words, lift_accent

log = get_logger("generate.instagram")

_BASE_TAGS = {
    "Technology": ["Tech", "TechNews", "AI", "Innovation"],
    "Finance": ["Finance", "Markets", "Business", "Economy"],
    "Geopolitics": ["WorldNews", "Geopolitics", "GlobalNews", "Politics"],
    "Science": ["Science", "Space", "Discovery", "Research"],
}

# Corroboration is a preference here, not a gate.
#
# It used to be a hard floor of three outlets, one above the house publishing
# bar, on the reasoning that five slides is the biggest claim the account makes
# in a day. The reasoning was sound and the arithmetic was not: measured against
# a real day's pool of 380 stories, three outlets left **three** candidates, and
# not one of the twenty most interesting stories was among them. Two outlets
# left fifteen. Corroboration is simply rare in this feed set - most stories are
# carried by one outlet, and the best ones are often carried by a specialist
# nobody else syndicates.
#
# So the format was choosing between three wire stories every day, and that is
# what a run of forgettable carousels actually was. A gate that admits 1% of the
# pool is not a standard, it is an accident of feed overlap.
#
# The bonus below is worth roughly the gap between an average story and a good
# one, so a well-sourced story beats a comparable thinly-sourced one and a
# genuinely outstanding single-source story can still take the slot. When it
# does, the fourth slide tells the truth about it: the source strip already has
# a "SINGLE SOURCE" state, its own tone, and Pip holding a magnifier. The format
# does not need protecting from a story it can describe honestly.
# Both live in config so the editorial call stays tunable without a code change.
# See config.CAROUSEL_SOURCE_BONUS for the measured trade-off behind the default.


def agreement_line(story: Story) -> str:
    """How the sourcing is described to the model, in words it can reuse."""
    record = receipt_mod.agreement_of(story)
    names = ", ".join(receipt_mod.outlets(story)[:6])
    if record.state == "disputed":
        conflicts = "; ".join(f"{c.outlet} says {c.value}"
                              for c in record.conflicts[:3])
        return (f"{record.agree} of {record.eligible} outlets agree on "
                f"{record.claim or 'the central claim'}. They disagree: "
                f"{conflicts}. Outlets: {names}.")
    return f"{record.label()}. Outlets: {names}."


def pick_story(digest: NewsDigest, *, exclude_urls: set[str] | None = None,
               exclude_stories: list[Story] | None = None) -> Story | None:
    """The one story worth five slides today.

    Ranked by the day's score with corroboration added as a bonus rather than
    imposed as a gate. The carousel's fourth slide is the source strip in full,
    so a well-sourced story is genuinely worth more here than elsewhere - but
    see CAROUSEL_SOURCE_BONUS for why that must not be a floor.
    """
    exclude = exclude_urls or set()
    taken = exclude_stories or []
    candidates = [s for stories in digest.by_category.values() for s in stories
                  if s.url not in exclude
                  and not any(same_event(s, t) for t in taken)]
    if not candidates:
        log.warning("carousel: no candidate stories today, skipping the format")
        return None

    def weight(story: Story) -> float:
        outlets = max(0, len(receipt_mod.outlets(story)) - 1)
        return story.score + CAROUSEL_SOURCE_BONUS * min(
            outlets, CAROUSEL_SOURCE_BONUS_CAP)

    best = max(candidates, key=weight)
    log.info("carousel: picked %r (score %.2f, %d outlet(s))",
             best.title[:56], best.score, len(receipt_mod.outlets(best)))
    return best


def _hashtags(category: str, model_tags: list[str]) -> list[str]:
    base = _BASE_TAGS.get(category, [])
    seen: set[str] = set()
    out: list[str] = []
    for tag in [*hooks.order_tags(base, model_tags), BRAND]:
        clean = str(tag).lstrip("#").replace(" ", "")
        key = clean.lower()
        if clean and key not in seen:
            seen.add(key)
            out.append(clean)
    return out[:INSTAGRAM_MAX_HASHTAGS]


_DIGITS = re.compile(r"\d[\d,.]*")

# A figure written the way a headline writes it: sign, digits, scale. The sign
# and the scale are part of the claim, so they are looked for in the source too.
_WRITTEN = re.compile(r"^([€£$₹¥]?)\s*(\d[\d,.]*)\s*"
                      r"(%|per cent|percent|k|m|mn|million|bn|b|billion|tn|trillion)?$",
                      re.IGNORECASE)
_SCALES = {"%": r"(?:%|per\s?cent)", "k": r"(?:k|thousand)\b",
           "m": r"(?:mn?|million)\b", "b": r"(?:bn?|billion)\b",
           "t": r"(?:tn?|trillion)\b"}


def _written_in(figure: str, text: str) -> bool:
    """Whether "€1.9bn" is what the source says, not just that it says 1.9."""
    parts = _WRITTEN.match(figure.strip())
    if not parts:
        return False
    sign, digits, scale = parts.groups()
    digits = digits.replace(",", "").rstrip(".")
    scale = (scale or "").lower()
    tail = _SCALES["%" if scale.startswith(("%", "per")) else scale[:1]] if scale else ""
    return re.search(rf"{re.escape(sign)}\s*(?<![\d.]){re.escape(digits)}(?![\d]|\.\d)\s*{tail}",
                     text.replace(",", ""), re.IGNORECASE) is not None


def verified_figure(figure: str, story: Story) -> str:
    """A figure only survives if it appears in the story text.

    The scale slide sets one number at 280px. A number that large is a factual
    claim in the most screenshot-able form this account produces, so it is
    checked character by character against the source rather than trusted.
    """
    if not figure:
        return ""
    # As written, first: a vote of 331-0 is one figure and not two numbers.
    if any(c.isdigit() for c in figure) and re.search(
            rf"(?<![\w.,]){re.escape(figure)}(?![\w]|[.,]\d)", story.material):
        return figure
    digits = _DIGITS.findall(story.material)
    normalised = {d.replace(",", "").rstrip(".") for d in digits}
    candidate = figure.replace(",", "").strip().rstrip(".")
    if candidate in normalised or _written_in(figure, story.material):
        return figure
    # Spelled-out small numbers are common and safe ("four tonnes").
    words = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
             "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10"}
    if candidate.lower() in words and words[candidate.lower()] in normalised:
        return figure
    log.warning("carousel: dropped unverified figure %r, not found in the story",
                figure)
    return ""


_DANGLING = re.compile(r"\b(?:this|that|these|those|the)\s+"
                       r"(?:number|figure|amount|total|sum)s?\b", re.IGNORECASE)


def scale_text(text: str, figure: str, story: Story) -> str:
    """The scale slide's copy, minus any talk of a figure it does not show.

    Dropping an unverified figure used to leave its sentence behind: a slide
    published on 2026-12-20 said "this number is large enough to fill a major
    sports stadium" with no number on it, and nothing in the story to check the
    stadium against. What is left is filled from the story's own summary.
    """
    text = sanitize(text)
    if not figure:
        kept = [s for s in re.split(r"(?<=[.!?])\s+", text)
                if s and not _DANGLING.search(s)]
        text = " ".join(kept) or sanitize(story.summary)
    return clamp_sentences(text, 190)


def _next(raw, story: Story) -> str:
    """What happens now, or "" if it names a date or figure the story does not."""
    text = clamp_sentences(sanitize(str(raw or "")), 100)
    known = {d.replace(",", "").rstrip(".") for d in _DIGITS.findall(story.material)}
    if any(d.replace(",", "").rstrip(".") not in known for d in _DIGITS.findall(text)):
        log.info("carousel: dropping %r, its figure is not in the source", text)
        return ""
    return text


def _choices(raw) -> list[str]:
    """The last slide's two answers, or none: one answer is not a choice."""
    if not isinstance(raw, (list, tuple)):
        return []
    out = [clamp_words(sanitize(str(c)), 26) for c in raw[:2]]
    return out if len(out) == 2 and all(out) and out[0] != out[1] else []


def _slides(data: dict, story: Story) -> list[Slide]:
    """Assemble the five slides, with a safe fallback for every field.

    Sensitive stories lose the mascot, the highlight, the giant number and the
    choices entirely. The fields stay empty, which the renderer reads as "draw
    nothing": a death toll is not a poster and grief is not a poll.
    """
    sensitive = bool(getattr(story, "sensitive", False))
    state = receipt_mod.state(story)

    def pose(name: str) -> str:
        return "" if sensitive else name

    def say(key: str, limit: int = 34) -> str:
        return "" if sensitive else clamp_words(sanitize(data.get(key, "")), limit)

    figure = "" if sensitive else verified_figure(
        str(data.get("figure") or "").strip(), story)
    unit = clamp_words(sanitize(data.get("unit", "")), 24) if figure else ""

    cover_line, cover_accent = lift_accent(data.get("cover_headline"))
    cover_headline = clamp_words(cover_line, 70) or sanitize(story.title)
    twist_line, twist_accent = lift_accent(data.get("twist_headline"))
    twist_headline = clamp_words(twist_line, 80)
    question, question_accent = lift_accent(data.get("question"))
    question = clamp_words(question, 60)
    if question and not question.endswith("?"):
        question = question.rstrip(".!") + "?"
    mood = str(data.get("mood") or "").strip().lower()
    if state == "disputed":
        mood = "puzzled"
    elif mood not in PIP_MOODS:
        mood = "shocked"

    return [
        Slide(role="cover", headline=cover_headline,
              subtitle=clamp_words(sanitize(data.get("cover_sub", "")), 90),
              kicker=receipt_mod.EYEBROW[state] if state != "unanimous"
              else (story.category or "").upper(),
              pose=pose(mood), accent="" if sensitive else cover_accent,
              say=say("cover_say"),
              image_url=story.image_url, index=1),
        Slide(role="scale", headline="",
              kicker="HOW BIG" if figure else "WHAT IT MEANS",
              figure=figure, unit=unit,
              pose=pose("money" if figure[:1] in "€£$₹¥" and figure else "idle"),
              explanation=scale_text(data.get("scale_text", ""), figure, story),
              image_url=story.image_url, index=2),
        Slide(role="twist",
              headline=twist_headline or "There is more to it than the headline.",
              kicker=(clamp_words(sanitize(data.get("twist_kicker", "")), 24)
                      or "Worth knowing").upper(),
              accent="" if sensitive else twist_accent,
              explanation=clamp_sentences(sanitize(data.get("twist_text", "")), 190),
              pose=pose("puzzled"), say=say("twist_say"), index=3),
        Slide(role="sources", headline="", kicker="THE RECEIPTS",
              explanation=clamp_sentences(sanitize(data.get("sources_text", "")), 120),
              pose=pose({"unanimous": "verified", "disputed": "puzzled"}.get(
                  state, "read")),
              say=say("sources_say") or ("" if sensitive else
                                         receipt_mod.short_label(story)),
              index=4),
        Slide(role="cta",
              headline="" if sensitive else question,
              accent="" if sensitive else question_accent,
              choices=[] if sensitive or not question else _choices(data.get("choices")),
              explanation=_next(data.get("next"), story),
              subtitle=clamp_words(sanitize(data.get("cta_sub", "")), 120)
              or "Every source on this story, side by side.",
              kicker="READ THE FULL STORY",
              pose=pose("carry"), say=say("cta_say") or
              ("" if sensitive else "Come and read it."), index=5),
    ]


def generate(client: GeminiClient, digest: NewsDigest, day: date, *,
             exclude_urls: set[str] | None = None,
             exclude_stories: list[Story] | None = None
             ) -> list[InstagramCarousel]:
    """The day's single carousel, or an empty list when nothing earns it.

    `exclude_stories` is what the reel already took. It is a separate argument
    from `exclude_urls` because two outlets file the same event under different
    URLs, and the day should not spend two of its three posts on one story.
    """
    story = pick_story(digest, exclude_urls=exclude_urls,
                       exclude_stories=exclude_stories)
    if story is None:
        return []

    label = CATEGORY_LABELS.get(story.category, story.category)
    data = client.generate_json(
        system=STYLE_GUIDE,
        prompt=carousel_prompt(stories_block([story]), label,
                               agreement_line(story)),
    )

    slides = _slides(data, story)
    ask = next((s.headline for s in slides if s.role == "cta"), "")
    caption = sanitize(data.get("caption", "")) or (
        f"One {label} story, explained." if ask else
        f"One {label} story, explained. What did you make of it?")
    opener, _, remainder = caption.partition(". ")
    if remainder:
        opener += "."
    else:
        opener, remainder = caption, ""
    caption_text, first_comment = hooks.build_caption(
        opener=opener, body=remainder.strip(),
        # The question on the last slide, so the caption is where it is answered.
        question=ask,
        hashtags=_hashtags(story.category, data.get("hashtags", [])))

    # Resolve the article photograph once. The plate ladder in render/plate.py
    # decides whether it is usable and what to draw instead when it is not.
    story.image_url = best_story_image(story) or story.image_url

    carousel = InstagramCarousel(
        slot="instagram_1", category=story.category, num_slides=len(slides),
        title=slides[0].headline, slides=slides, caption=caption_text,
        hashtags=_hashtags(story.category, data.get("hashtags", [])),
        first_comment=first_comment, scheduled_time=slot_iso(day, "instagram_1"),
        story=story, story_url=story.url)
    log.info("carousel [%s] %s (%s)", label, story.title[:56],
             receipt_mod.label(story))
    return [carousel]

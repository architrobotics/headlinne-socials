"""Build the day's two reels: one news explainer, one educational explainer.

The two exist for different reasons. The news reel is timely and rides whatever
interest the day's biggest story already has. The educational reel is evergreen,
teaches one mechanism, and is the thing that gets saved, sent to a friend and
still picked up by the algorithm three weeks later. A news account that only
posts news has nothing that compounds.

Both are assembled the same way: the model writes beats, and this module enforces
everything that has to hold every single time. Two guarantees matter most.

**Lengths.** On-screen text is drawn into a fixed frame, so captions and details
are clamped here rather than trusted to the prompt.

**Figures.** A graphic that prints a number is making a factual claim in a form
people screenshot. So numbers printed by `counter` and `bars` are checked
character by character against the source material, and anything that does not
appear there is removed. Educational reels lose printed figures entirely, since
their examples are openly hypothetical and a hypothetical number rendered as a
chart stops looking hypothetical.
"""

from __future__ import annotations

import re
import time
from datetime import date

from ..config import (BRAND, CATEGORY_LABELS, EDUCATION_TOPICS, EducationTopic)
from ..gemini.client import GeminiClient
from ..gemini.prompts import (STYLE_GUIDE, reel_daily_prompt,
                              reel_education_prompt, reel_fact_check_prompt,
                              reel_label_fix_prompt, reel_news_prompt,
                              reel_script_edit_prompt,
                              stories_block)
from ..logging_setup import get_logger
from ..models import NewsDigest, Reel, ReelBeat, Story
from ..news.images import best_story_image
from ..quality.sanitize import sanitize
from ..render.graphics import DEVICES, LABEL_ONLY_DEVICES
from ..scheduling import slot_iso
from ..render import receipt as receipt_mod
from . import hooks
from .common import clamp_words, lift_accent


def source_line(story: Story) -> str:
    """The attribution line printed under the reel's tick strip.

    Drawn from the agreement record rather than from the raw corroborating list,
    so a syndicated wire carried by six outlets is named once.
    """
    return receipt_mod.named(story, limit=4)


def credit_line(story: Story, beats: list[ReelBeat]) -> str:
    """source_line, plus any other outlet whose figure the reel says or shows."""
    said = " ".join(f"{b.chapter} {b.narration} {b.caption} {b.detail} {b.fact} "
                    f"{b.stat.get('value', '')}" for b in beats)
    listed = receipt_mod.outlets(story)
    extra = [n for n in receipt_mod.credited(story, said) if n not in listed]
    return " · ".join([source_line(story), *extra])

log = get_logger("generate.reel")

# Hard limits for burned-in text. These are set by reading speed, not by the
# space available, and that is the stricter constraint.
#
# A 28 second reel across six beats leaves roughly four seconds a cut. The big
# caption is display type taken in at a glance, call it a second, which leaves
# about three seconds for the supporting line. Comfortable silent reading of a
# line you also have to think about is around 20 characters a second, so the
# detail line has to fit in about 75. Anything longer is text the viewer sees
# but does not finish, which is worse than not writing it.
HOOK_CHARS = 46
HOOK_DETAIL_CHARS = 76
CAPTION_CHARS = 48
DETAIL_CHARS = 76
PAYOFF_CHARS = 50

# Spoken lines are capped by runtime, not by the frame. A synthetic voice reads
# at roughly 13 to 15 characters a second, so 76 characters is about five
# seconds, and seven of those plus their air lands a narrated reel in the high
# thirties.
#
# That is longer than the silent version and it is meant to be. You cannot
# explain a mechanism in twenty seconds with a voice, and a narrated explainer
# holds attention differently from a muted one. But the drop-off past about
# forty-five seconds is real, which is what this number is defending.
NARRATION_CHARS = 76

# Body beats after the hook: what happened, the mechanism, a graphic, why it
# matters. Five would fit the runtime but leaves each beat too short to land.
NEWS_BEATS = 4
EDUCATION_BEATS = 4

# Where the news reel puts photography. The rest of the beats are designed
# panels, which gives the edit a rhythm instead of six photos in a row.
_NEWS_PHOTO_BEATS = (0, 3)

_BASE_TAGS = {
    "Technology": ["TechNews", "AI", "Tech"],
    "Finance": ["Finance", "Markets", "Economy"],
    "Geopolitics": ["WorldNews", "Geopolitics", "GlobalNews"],
}


# --------------------------------------------------------------------------- #
# Number verification
# --------------------------------------------------------------------------- #
def _digits(text: str) -> list[str]:
    """Every run of digits in a string, with separators removed.

    "$2,400 by 2026" -> ["2400", "2026"]. Comparing digit runs rather than whole
    strings means "$2.4bn" still matches source text that wrote "2.4 billion".
    """
    runs: list[str] = []
    current = ""
    for ch in str(text or ""):
        if ch.isdigit():
            current += ch
        elif ch in ",. " and current:
            # Keep going: separators inside a number are not the end of it.
            continue
        elif current:
            runs.append(current)
            current = ""
    if current:
        runs.append(current)
    return runs


def _figure_is_supported(label: str, source_digits: set[str]) -> bool:
    """Whether every number in `label` appears in the source material."""
    runs = _digits(label)
    if not runs:
        return True  # nothing numeric to verify
    return all(run in source_digits for run in runs)


def verify_graphic(device: str, data: dict, source_text: str,
                   *, allow_figures: bool) -> tuple[str, dict]:
    """Strip any printed figure the source material does not support.

    Returns the device and data to actually render. A device may be downgraded
    (a `counter` with an unverifiable number is dropped entirely, since a counter
    with no number is nothing) or quietly cleaned (a `bars` payload keeps its
    shape and loses only the labels that failed).
    """
    device = (device or "").strip().lower()
    if device not in DEVICES:
        return "", {}
    data = dict(data or {})

    if device in LABEL_ONLY_DEVICES:
        return device, data

    source_digits = set(_digits(source_text))

    if device == "counter":
        label = str(data.get("value_label") or "").strip()
        if not label:
            return "", {}
        if not allow_figures or not _figure_is_supported(label, source_digits):
            log.info("dropping counter %r: figure not supported by the source", label)
            return "", {}
        return device, data

    # bars
    bars = [b for b in (data.get("bars") or []) if isinstance(b, dict)][:3]
    if not bars:
        return "", {}
    cleaned = []
    for bar in bars:
        bar = dict(bar)
        label = str(bar.get("value_label") or "").strip()
        if label and (not allow_figures
                      or not _figure_is_supported(label, source_digits)):
            log.info("dropping bar figure %r: not supported by the source", label)
            bar.pop("value_label", None)
        cleaned.append(bar)
    return device, {"bars": cleaned}


# --------------------------------------------------------------------------- #
# Shared assembly
# --------------------------------------------------------------------------- #
def _hashtags(category: str, model_tags: list[str], *, extra: list[str] | None = None,
              limit: int = 16) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for tag in [*(extra or []),
                *hooks.order_tags(_BASE_TAGS.get(category, []), model_tags), BRAND]:
        clean = str(tag).lstrip("#").replace(" ", "")
        key = clean.lower()
        if clean and key not in seen:
            seen.add(key)
            out.append(clean)
    return out[:limit]


def _beats_from(data: dict, *, source_text: str, allow_figures: bool,
                forced_device: str = "") -> list[ReelBeat]:
    """Turn the model's beat list into clamped, verified ReelBeats."""
    beats: list[ReelBeat] = []
    for raw in (data.get("beats") or []):
        if not isinstance(raw, dict):
            continue
        caption = clamp_words(sanitize(raw.get("caption", "")), CAPTION_CHARS)
        if not caption:
            continue
        detail = clamp_words(sanitize(raw.get("detail", "")), DETAIL_CHARS)
        narration = clamp_words(sanitize(raw.get("narration", "")), NARRATION_CHARS)

        chosen = str(raw.get("graphic") or "").strip().lower()
        device, payload = "", {}
        if chosen:
            # An education topic declares its own device, so the model's choice
            # only signals *which* beat carries the graphic. If the payload does
            # not fit the declared device we fall back to what the model
            # actually wrote, rather than dropping the picture entirely.
            for candidate in ([forced_device, chosen] if forced_device else [chosen]):
                device, payload = verify_graphic(candidate, raw.get("data") or {},
                                                 source_text,
                                                 allow_figures=allow_figures)
                if device:
                    break
        beats.append(ReelBeat(role="graphic" if device else "point",
                              caption=caption, detail=detail,
                              narration=narration, graphic=device, data=payload,
                              chapter=clamp_words(sanitize(str(raw.get("chapter") or "")),
                                                  CHAPTER_CHARS)))
    return beats


def _assemble(*, slot: str, kind: str, category: str, title: str, data: dict,
              beats: list[ReelBeat], day: date, sources: str = "",
              story_url: str = "", extra_tags: list[str] | None = None,
              opens_itself: bool = False) -> Reel:
    """Order the beats and write the caption.

    `opens_itself` is for a script whose first beat already is the opening. The
    daily prompt writes one, but a second was prepended regardless, from a
    "hook" field that prompt never asks for - so every daily reel opened on the
    raw wire headline, unnarrated, for five seconds, and that was the cover.
    """
    hook = clamp_words(sanitize(data.get("hook", "")), HOOK_CHARS) or title
    hook_detail = clamp_words(sanitize(data.get("hook_detail", "")),
                              HOOK_DETAIL_CHARS)
    payoff = clamp_words(sanitize(data.get("payoff", "")), PAYOFF_CHARS)

    if opens_itself and beats:
        first = beats[0]
        hook = first.chapter or clamp_words(first.caption.replace("*", ""),
                                            HOOK_CHARS)
        ordered = list(beats)
    else:
        ordered = [ReelBeat(
            role="hook", caption=hook, detail=hook_detail,
            narration=clamp_words(sanitize(data.get("hook_narration", "")),
                                  NARRATION_CHARS)), *beats]
    if payoff:
        ordered.append(ReelBeat(
            role="payoff", caption=payoff,
            narration=clamp_words(sanitize(data.get("payoff_narration", "")),
                                  NARRATION_CHARS)))

    hashtags = _hashtags(category, data.get("hashtags", []) or [], extra=extra_tags)
    caption, first_comment = hooks.build_caption(
        opener=sanitize(data.get("caption_opener", "")) or hook,
        body=sanitize(data.get("caption_body", "")),
        question=sanitize(data.get("question", "")),
        hashtags=hashtags,
    )

    reel = Reel(
        slot=slot, kind=kind, category=category, title=title, hook=hook,
        beats=ordered, caption=caption, hashtags=hashtags,
        first_comment=first_comment, sources=sources, story_url=story_url,
        scheduled_time=slot_iso(day, slot),
    )
    log.info("reel [%s/%s] %d beats, hook=%r", slot, kind, len(ordered), hook)
    return reel


# --------------------------------------------------------------------------- #
# News explainer
# --------------------------------------------------------------------------- #
# How close to the day's best a breaking story has to score to take the reel
# instead of it.
#
# This used to compare news.interest scores, and that comparison is how the
# reel came to skip the news: an election result or a court ruling always
# scored low on a wonder vocabulary, so "breaking" lost to a telescope result
# on 13 of 16 days. Ranking is news.significance now, which already puts a
# story most publishers ran near the top, so breaking only needs to be close
# to the best to win - when it is, it is fresher and people are already
# searching for it.
BREAKING_SCORE_RATIO = 0.9


def lead_story(digest: NewsDigest, *, exclude_urls: set[str] | None = None) -> Story | None:
    """The single most significant story of the day, across all categories.

    Breaking news is preferred when it scores within BREAKING_SCORE_RATIO of
    the best story; otherwise the best story leads.
    """
    exclude = exclude_urls or set()
    candidates = [s for stories in digest.by_category.values() for s in stories
                  if s.url not in exclude]
    if not candidates:
        return digest.breaking if (digest.breaking
                                   and digest.breaking.url not in exclude) else None

    best = max(candidates, key=lambda s: (s.score, s.source_count))
    breaking = digest.breaking
    if not breaking or breaking.url in exclude or breaking.url == best.url:
        return best
    if breaking.score >= best.score * BREAKING_SCORE_RATIO:
        log.info("reel: leading with the breaking story %r (%.2f against the "
                 "day's best %.2f)", breaking.title[:56], breaking.score, best.score)
        return breaking
    log.info("reel: %r (%.2f) over the breaking story %r (%.2f)",
             best.title[:56], best.score, breaking.title[:56], breaking.score)
    return best


def generate_news(client: GeminiClient, digest: NewsDigest, day: date,
                  *, exclude_urls: set[str] | None = None) -> Reel | None:
    """A reel that walks through the day's biggest story."""
    story = lead_story(digest, exclude_urls=exclude_urls)
    if story is None:
        log.warning("No story available for the news reel.")
        return None

    label = CATEGORY_LABELS.get(story.category, story.category)
    source_text = story.material

    data = client.generate_json(
        system=STYLE_GUIDE,
        prompt=reel_news_prompt(stories_block([story]),
                                hooks.hook_brief(day, "reel_1"),
                                NEWS_BEATS, label),
    )

    beats = _beats_from(data, source_text=source_text, allow_figures=True)

    # Photography goes on the hook and the "why it matters" beat. The middle of
    # the reel is designed panels, so the graphic beat lands as a change of pace.
    image = best_story_image(story)
    reel = _assemble(slot="reel_1", kind="news", category=story.category,
                     title=clamp_words(sanitize(story.title), 90), data=data,
                     beats=beats, day=day, sources=source_line(story),
                     story_url=story.url)
    if image:
        reel.beats[0].image_url = image
        for offset in _NEWS_PHOTO_BEATS:
            index = offset + 1  # the hook occupies index 0
            if index < len(reel.beats) and not reel.beats[index].graphic:
                reel.beats[index].image_url = image
    return reel


# --------------------------------------------------------------------------- #
# Educational explainer
# --------------------------------------------------------------------------- #
def topic_for(day: date) -> EducationTopic:
    """Rotate deterministically through the topic list, one per day."""
    return EDUCATION_TOPICS[day.toordinal() % len(EDUCATION_TOPICS)]


def generate_education(client: GeminiClient, day: date) -> Reel:
    """A reel that teaches one evergreen idea with a worked example."""
    topic = topic_for(day)
    data = client.generate_json(
        system=STYLE_GUIDE,
        prompt=reel_education_prompt(topic.title, topic.angle, topic.graphic,
                                     hooks.hook_brief(day, "reel_2"),
                                     EDUCATION_BEATS),
    )

    # allow_figures=False: an educational reel's examples are hypothetical by
    # design, and a hypothetical number drawn as a chart reads as a real one.
    beats = _beats_from(data, source_text="", allow_figures=False,
                        forced_device=topic.graphic)

    # If the model did not mark a graphic beat, put the topic's device on the
    # middle beat rather than shipping a reel with no picture in it.
    if beats and not any(b.graphic for b in beats):
        middle = beats[len(beats) // 2]
        log.info("no graphic beat returned, applying %r to beat %d",
                 topic.graphic, len(beats) // 2 + 1)
        middle.graphic = topic.graphic if topic.graphic in LABEL_ONLY_DEVICES else ""
        middle.role = "graphic" if middle.graphic else "point"

    return _assemble(slot="reel_2", kind="education", category=topic.category,
                     title=topic.title, data=data, beats=beats, day=day,
                     extra_tags=["Explained", "LearnOnInstagram"])


# --------------------------------------------------------------------------- #
# The daily reel
# --------------------------------------------------------------------------- #
# One reel a day, on the day's strongest story. Two reels was more than the
# speech quota comfortably carried and more than a small account needs: each post
# competes with the others for the same initial test audience, and the reel is
# the one that has to win that competition because it is the only surface that
# reaches people who do not already follow.
DAILY_BEATS = 7

# How many of those beats may carry a graphic. Two or three out of seven is the
# density the format was designed around: enough that the reel is a thing being
# shown rather than a caption being read, and few enough that the diagrams stay
# the punctuation of the argument instead of becoming the argument. A cap here
# rather than trust in the prompt, because "how visual is this account" is a
# design decision and the model does not get to drift it.
MAX_GRAPHIC_BEATS = 3
MAX_SCRIPT_EDITS = 3      # two small text requests each, and only for a weak draft
SCRIPT_BUDGET_SECONDS = 240     # a careful check can take 100 seconds on a slow day

# The studio furniture, capped like the graphics: a stat card on every beat is
# a spreadsheet, and a stamp on every beat stops meaning "this is the turn".
MAX_STAT_BEATS = 2
MAX_FACT_BEATS = 2
MAX_STAMP_BEATS = 1
STAT_LABEL_CHARS = 24
FACT_CHARS = 40
STAMP_CHARS = 10
CHAPTER_CHARS = 32
_STAMP_TONES = ("good", "bad", "neutral")


def verified_stat(raw, source_digits: set[str], *, allow_figures: bool) -> dict:
    """The stat card's payload, or {} if its figure is not in the source.

    The card prints a number at 78px and counts it up, which is the most
    screenshot-able claim a reel makes, so it is held to the same rule as the
    counter device: every digit run must appear in the story text.
    """
    if not allow_figures or not isinstance(raw, dict):
        return {}
    value = clamp_words(sanitize(str(raw.get("value") or "")), 12)
    if not value or not any(ch.isdigit() for ch in value):
        return {}
    if not all(run in source_digits for run in _digits(value)):
        log.info("reel: dropping stat %r, figure not in the source", value)
        return {}
    label = clamp_words(sanitize(str(raw.get("label") or "")), STAT_LABEL_CHARS)
    return {"value": value, "label": label}


def verified_fact(raw, source_digits: set[str], *, allow_figures: bool) -> str:
    """The lower third, or "" if it prints a figure the source does not."""
    fact = clamp_words(sanitize(str(raw or "")), FACT_CHARS)
    runs = _digits(fact)
    if runs and (not allow_figures or not all(r in source_digits for r in runs)):
        log.info("reel: dropping lower third %r, figure not in the source", fact)
        return ""
    return fact


def _scene(raw) -> dict:
    """Art direction, kept as strings; render/studio/direction.py validates it."""
    if not isinstance(raw, dict):
        return {}
    return {k: str(raw.get(k) or "").strip().lower()[:16]
            for k in ("set", "hat", "pose", "time", "trend") if raw.get(k)}


# Below this interest score the day has no story worth thirty seconds, and the
# reel teaches an evergreen idea instead. An explainer of why a rate rise reaches
# your loan keeps earning reach for as long as loans exist; a reel about a thin
# news day is worth one day and then nothing.
WEAK_DAY_SCORE = 6.0


# Lines that would fit any story, all from published or drafted scripts.
_SAYS_NOTHING = re.compile(
    r"watching (?:this |very |it )?closely|we(?:'re| are) watching|"
    r"what happens next|only time will tell|remains to be seen|"
    r"why (?:does|should) (?:this|it|that|we|you) (?:matter|care)|trouble ahead|"
    r"it(?:'s| is) official|"
    r"stay (?:tuned|informed)|this changes (?:everything|which|how)|"
    r"get the full story|here's (?:what|why|the)|did you know|"
    r"much harder|game.changer|the chain of events|officially getting", re.I)
_SENTENCES = re.compile(r"(?<=[.!?])\s+")


def script_faults(lines: list[str], material: str) -> list[str]:
    """What stops a reel's script working when it is heard, as notes to the writer.

    The prompt asks for all of this and the model skips most of it on a first
    draft. Naming the faults it actually made is what gets them fixed.
    """
    if not lines:
        return ["There is no script."]
    said = [[s for s in _SENTENCES.split(line.strip()) if s] for line in lines]
    words = [[len(s.split()) for s in group] for group in said]
    faults = []
    if words[0] and words[0][0] > 10:
        faults.append(f"Line 1 opens with a {words[0][0]}-word sentence. Ten at most.")
    if len(words[0]) < 2 or min(words[0][1:]) > 5:
        faults.append("Line 1 has no turn: follow the opening with a sentence of "
                      "2 to 5 words.")
    if not any("?" in line for line in lines[1:-1]):
        faults.append("No line in the middle asks what the viewer is thinking.")
    if sum(n <= 4 for group in words for n in group) < 2:
        faults.append("Every sentence is about the same length.")
    for n, line in enumerate(lines, 1):
        empty = _SAYS_NOTHING.search(line)
        if empty:
            faults.append(f'Line {n} says nothing: "{empty.group(0)}".')
        if len(line) > 150:
            faults.append(f"Line {n} is too long and would be cut off.")
    known, used = set(_digits(material)), {d for line in lines for d in _digits(line)}
    for figure in sorted(used - known):
        faults.append(f"{figure} is not in the material. Take it out.")
    if known and not used & known:
        faults.append("The material has figures and the script uses none.")
    return faults


def _fact_check(client: GeminiClient, lines: list[str],
                story: Story) -> list[tuple[int, str, str]]:
    """(line index, the words at fault, why) for each claim nobody reported.

    A check that cannot run finds nothing and says so in the log.
    """
    try:
        reply = client.generate_json(
            system="You check facts. You are careful, literal and brief.",
            thinking_level="high", temperature=0.0,
            prompt=reel_fact_check_prompt(stories_block([story]), lines))
        return [(int(p["line"]) - 1, str(p["claim"]), str(p.get("why", "not stated")))
                for p in reply["problems"] if 1 <= int(p["line"]) <= len(lines)]
    except Exception as exc:  # noqa: BLE001 - never costs the reel
        log.warning("reel: the words were not fact checked: %s", exc)
        return []


def unsupported_claims(client: GeminiClient, lines: list[str], story: Story) -> list[str]:
    """Anything the script says that the reporting does not, as notes to the writer.

    Asking for a punchier script is asking for invention: the first rewrites had
    two rocket stages caught "simultaneously during re-entry", which nobody
    reported.
    """
    return [f'Line {i + 1} says "{claim}", which the material does not support '
            f'({why}). Say only what it does.'
            for i, claim, why in _fact_check(client, lines, story)]


def _shown(value) -> str:
    """A label, a figure or a diagram as the words a viewer reads."""
    if isinstance(value, dict):
        return ". ".join(filter(None, map(_shown, value.values())))
    if isinstance(value, list):
        return ", then ".join(filter(None, map(_shown, value)))
    return "" if value is None else str(value)


def _same_shape(new, old) -> bool:
    if isinstance(old, dict):
        return isinstance(new, dict) and new.keys() == old.keys() \
            and all(_same_shape(new[k], old[k]) for k in old)
    if isinstance(old, list):
        return isinstance(new, list) and len(new) == len(old) \
            and all(map(_same_shape, new, old))
    return isinstance(new, str) and 0 < len(new) <= max(len(old) + 12, 24) \
        if isinstance(old, str) else True


def _check_the_screen(client: GeminiClient, data: dict, story: Story) -> None:
    """Hold the words on screen, and the post's caption, to the same reporting.

    A reel whose voice said China "may wait" ran "RETALIATION RISKS REMAIN HIGH"
    under it, because only the voice was being checked. The writer gets one try
    at a label that fails. One that fails twice comes off, since a beat works
    without its label and not with a false one. A blank title keeps the one
    before it, and a blank cover falls back to the first spoken line.
    """
    beats = [b for b in (data.get("beats") or [])[:DAILY_BEATS] if isinstance(b, dict)]
    words = [(beat, key) for beat in beats
             for key in ("chapter", "fact", "stamp", "detail", "stat", "caption", "data")
             if _shown(beat.get(key)) and (key != "data" or beat.get("graphic"))]
    sentences = [s for s in _SENTENCES.split(sanitize(str(data.get("caption") or ""))) if s]
    if not words and not sentences:
        return
    problems = _fact_check(client, [_shown(beat[key]) for beat, key in words] + sentences,
                           story)
    why = {i: f"{claim}: {reason}" for i, claim, reason in problems}

    failed = [i for i in sorted(why) if i < len(words)]
    if failed:
        old = [words[i][0][words[i][1]] for i in failed]
        try:
            fixed = client.generate_json(
                system=STYLE_GUIDE, thinking_level="medium",
                prompt=reel_label_fix_prompt(
                    stories_block([story]), list(zip(old, (why[i] for i in failed)))))["fixed"]
            fixed = fixed if len(fixed) == len(failed) else []
        except Exception as exc:  # noqa: BLE001 - the labels come off instead
            log.warning("reel: the labels could not be rewritten: %s", exc)
            fixed = []
        usable = {i: new for i, new, was in zip(failed, fixed, old) if _same_shape(new, was)}
        again = list(usable)
        still = {again[n] for n, _, _ in _fact_check(
            client, [_shown(usable[i]) for i in again], story)} if again else set()
        for i in failed:
            beat, key = words[i]
            if i in usable and i not in still:
                log.info("reel: %r is now %r", _shown(beat[key]), _shown(usable[i]))
                beat[key] = usable[i]
                continue
            log.info("reel: taking %r off (%s)", _shown(beat[key]), why[i])
            if key == "data":
                beat["graphic"], beat["data"] = "", {}
            else:
                beat[key] = {"caption": beat.get("narration", ""), "stat": {}}.get(key, "")
                if key == "chapter" and beat is beats[0]:
                    beat[key] = _SENTENCES.split(str(beat.get("narration", "")))[0]

    kept = [s for n, s in enumerate(sentences, len(words)) if n not in why]
    if kept and len(kept) < len(sentences):
        data["caption"] = " ".join(kept)


_AMOUNT = re.compile(r"([^\d]*)(\d[\d,]*(?:\.\d+)?)\s*(.*)")


def _measured_bars(payload: dict) -> dict:
    """The bars at the heights their own figures give them, or nothing.

    A height is a claim. "Nvidia" drawn half as tall again as "Other chips",
    with no figure on either, told viewers something nobody had reported.
    """
    bars = payload.get("bars") or []
    read = [_AMOUNT.fullmatch(str(b.get("value_label") or "").strip()) for b in bars]
    if len(bars) < 2 or not all(read):
        return {}
    if len({(m[1].strip(), m[3].strip().lower()) for m in read}) != 1:
        return {}                        # $2bn beside $800m, or a % beside a count
    values = [float(m[2].replace(",", "")) for m in read]
    if not max(values):
        return {}
    return {"bars": [{**b, "weight": v / max(values)} for b, v in zip(bars, values)]}


def _edit_script(client: GeminiClient, data: dict, story: Story) -> None:
    """Send a weak script back, and keep the version with the fewest faults.

    An unsupported claim outweighs any number of faults of style.

    Never costs the reel: any failure leaves the draft as it was. A sensitive
    story is read plainly, so only its facts are corrected.
    """
    until = time.monotonic() + SCRIPT_BUDGET_SECONDS
    sober = bool(getattr(story, "sensitive", False))
    # The end card types this out, so the voice has to be asking the same thing.
    question = sanitize(str(data.get("question") or "")).strip()
    beats = [b for b in (data.get("beats") or [])[:DAILY_BEATS] if isinstance(b, dict)]
    lines = [sanitize(str(b.get("narration", ""))) for b in beats]
    if not all(lines):
        return

    def review(script: list[str]) -> tuple[tuple[int, int], list[str]]:
        claims = unsupported_claims(client, script, story)
        style = [] if sober else script_faults(script, story.material)
        if question and not sober and question.lower() not in script[-1].lower():
            style.append(f'The last line must ask exactly this: "{question}"')
        return (len(claims), len(style)), [*claims, *style]

    score, faults = review(lines)
    invented: list[str] = []             # said by a rewrite that was turned down
    for _ in range(MAX_SCRIPT_EDITS):
        if not faults or time.monotonic() > until:
            break
        log.info("reel: sending the script back (%s)", " ".join(faults))
        screen = [str(b.get("chapter") or b.get("caption") or "") for b in beats]
        try:
            reply = client.generate_json(
                system=STYLE_GUIDE, thinking_level="medium",
                prompt=reel_script_edit_prompt(
                    stories_block([story]), list(zip(screen, lines)),
                    [*faults, *invented], sober=sober))
            better = [sanitize(str(line)) for line in reply["narration"]]
        except Exception as exc:  # noqa: BLE001 - the draft still works
            log.warning("reel: the script could not be rewritten: %s", exc)
            break
        if len(better) != len(lines) or not all(better) \
                or "headlinne" not in better[-1].lower():
            continue
        new_score, left = review(better)
        if new_score < score:
            lines, score, faults = better, new_score, left
        else:
            invented = [f"Your last rewrite was turned down. {claim}"
                        for claim in left[:new_score[0]]]
    for beat, line in zip(beats, lines):
        beat["narration"] = line
    log.info("reel: script settled with %d fault(s) left %s", len(faults), faults or "")


def _daily_beats(data: dict, story: Story) -> list[ReelBeat]:
    """Turn the model's beats into renderable ones.

    Every figure a graphic would print is checked against the story text first.
    Bar *heights* are a soft claim about relative size, but a number set at
    140px is a hard one in the most screenshot-able form this account produces,
    so an unverified figure loses its beat rather than its accuracy. The
    devices that print no figures - flow, split, timeline - carry no such risk
    and pass through untouched, which is why they are the ones a news story can
    almost always support.

    Sensitive stories keep the sober template: no poses, no plates, and no
    printed figures, so a death toll is never set at display size and counted
    up like a scoreboard.
    """
    source_text = story.material
    digits = set(_digits(source_text))
    sensitive = bool(getattr(story, "sensitive", False))

    # Which pose each beat holds. Rotated by position rather than authored, so
    # the character is doing something different on every cut without the model
    # having to think about it.
    poses = ("walk", "point", "present", "jump", "talk", "point", "cta")

    beats: list[ReelBeat] = []
    graphic_beats: list[int] = []
    stats = facts = stamps = 0
    raw = data.get("beats", []) or []
    for index, item in enumerate(raw[:DAILY_BEATS]):
        caption = clamp_words(sanitize(str(item.get("caption", ""))), 120)
        if not caption:
            continue
        graphic, payload = verify_graphic(
            str(item.get("graphic", "")), item.get("data") or {},
            source_text, allow_figures=not sensitive)

        if graphic == "bars":
            payload = _measured_bars(payload)
            graphic = graphic if payload else ""

        # The old counter-only field, still honoured so a model that answers in
        # the previous shape is not silently reduced to plain type.
        counter = item.get("counter")
        if not graphic and counter not in (None, "", "null"):
            raw_value = str(counter).replace(",", "").strip()
            if raw_value in digits:
                graphic, payload = "counter", {"value": raw_value}
            else:
                log.warning("reel: dropped unverified counter %r", counter)

        if graphic and len(graphic_beats) >= MAX_GRAPHIC_BEATS:
            # Density is a design decision, not the model's to make. Past this
            # many the reel stops being a story with diagrams in it.
            log.info("reel: dropping a %s beat, already at %d graphics",
                     graphic, MAX_GRAPHIC_BEATS)
            graphic, payload = "", {}
        if graphic:
            graphic_beats.append(index)

        role = "hook" if index == 0 else (
            "outro" if index == len(raw[:DAILY_BEATS]) - 1 else
            ("graphic" if graphic else "point"))

        stat = verified_stat(item.get("stat"), digits, allow_figures=not sensitive)
        if stat and stats >= MAX_STAT_BEATS:
            stat = {}
        stats += bool(stat)
        fact = verified_fact(item.get("fact"), digits, allow_figures=not sensitive)
        if fact and facts >= MAX_FACT_BEATS:
            fact = ""
        facts += bool(fact)
        # A stamp is a verdict in a joke's clothes; a story about a death
        # does not get one.
        stamp = "" if sensitive else clamp_words(
            sanitize(str(item.get("stamp") or "")), STAMP_CHARS)
        if stamp and (stamps >= MAX_STAMP_BEATS or " " in stamp.strip()):
            stamp = ""
        stamps += bool(stamp)
        tone = str(item.get("stamp_tone") or "").strip().lower()

        opening, accent = lift_accent(item.get("chapter")) if index == 0 else ("", "")
        beats.append(ReelBeat(
            role=role, accent="" if sensitive else accent,
            stat=stat, fact=fact, stamp=stamp.upper(),
            stamp_tone=tone if tone in _STAMP_TONES else "neutral",
            scene=_scene(item.get("scene")),
            # The first strip is the cover and is set large over two lines, so
            # it has room for a whole thought rather than a label.
            chapter=clamp_words(opening or sanitize(str(item.get("chapter", ""))),
                                HOOK_CHARS if index == 0 else CHAPTER_CHARS),
            caption=caption,
            detail=clamp_words(sanitize(str(item.get("detail", ""))), 70),
            narration=clamp_words(sanitize(str(item.get("narration", ""))), 150),
            graphic=graphic, data=payload,
            pose="" if sensitive else poses[index % len(poses)],
            say="", plates=[]))
    return beats


def _place_plates(beats: list[ReelBeat], story: Story) -> None:
    """Give the picture a beat of its own, roughly a third of the way in.

    Not the hook: the opening two seconds decide whether anyone watches, and a
    plate sliding in competes with the line that has to land there. Not the
    sign-off either, which needs the room for the domain.
    """
    if getattr(story, "sensitive", False):
        # Sober template. Clear rather than merely decline to add: a plate set
        # anywhere upstream must not survive into a story about a disaster, and
        # a rule this important should not depend on every caller remembering it.
        for beat in beats:
            beat.plates = []
        return
    candidates = [i for i, b in enumerate(beats)
                  if b.role not in ("hook", "outro") and not b.graphic]
    if not candidates:
        return
    beats[candidates[len(candidates) // 3]].plates = ["story"]


def generate_daily(client: GeminiClient, digest: NewsDigest, day: date, *,
                   exclude_urls: set[str] | None = None) -> Reel | None:
    """The day's reel: the top story, or an evergreen lesson on a thin day."""
    story = lead_story(digest, exclude_urls=exclude_urls)
    if story is None or story.score < WEAK_DAY_SCORE:
        if story is not None:
            log.info("reel: top story scores %.2f, below the %.1f bar - "
                     "teaching an evergreen idea instead", story.score,
                     WEAK_DAY_SCORE)
        reel = generate_education(client, day)
        reel.slot = "reel_1"
        reel.dateline = _dateline(day)
        return reel

    # The news reel is one model call, and a day that loses it loses the only
    # surface that reaches anyone who does not already follow. So a failure here
    # is not the end of the reel, it is the end of *this* reel: the evergreen
    # explainer below needs no news at all and is already the designed answer to
    # a day with nothing worth thirty seconds. Seven of thirty days published no
    # reel because this call raised and nothing caught it.
    data: dict = {}
    beats: list[ReelBeat] = []
    try:
        data = client.generate_json(
            system=STYLE_GUIDE,
            prompt=reel_daily_prompt(stories_block([story]),
                                     hooks.hook_brief(day, "reel_1"),
                                     _agreement_line(story), DAILY_BEATS),
        )
        _edit_script(client, data, story)
        _check_the_screen(client, data, story)
        beats = _daily_beats(data, story)
    except Exception as exc:  # noqa: BLE001 - the fallback is the whole point
        log.error("reel: the news reel could not be written (%s)", exc,
                  exc_info=True)

    if len(beats) < 3:
        log.error("reel: %d usable beats for %r, too thin to publish - "
                  "teaching an evergreen idea instead", len(beats),
                  story.title[:56])
        fallback = generate_education(client, day)
        fallback.slot = "reel_1"
        fallback.dateline = _dateline(day)
        return fallback

    _place_plates(beats, story)
    # The prompt used to ask for "caption" and nothing read it, so the published
    # captions were a headline and a question with nothing in between.
    data.setdefault("caption_body", data.get("caption", ""))

    reel = _assemble(slot="reel_1", kind="news", category=story.category,
                     title=clamp_words(sanitize(story.title), 90), data=data,
                     beats=beats, day=day, sources=credit_line(story, beats),
                     story_url=story.url, opens_itself=True)
    # Carried whole, as models.Reel says it is. The pipeline reads it to keep
    # the carousel and the card off the reel's story, and the renderer reads it
    # for the photo and the sober treatment. Left unset, it did none of those.
    reel.story = story
    reel.dateline = _dateline(day)
    return reel


def _dateline(day: date) -> str:
    return f"{day.strftime('%a')} {day.day} {day.strftime('%b')}".upper()


def _agreement_line(story: Story) -> str:
    from .instagram import agreement_line

    return agreement_line(story)

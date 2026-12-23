"""The still posts drawn as posters: readable, honest and never losing a word."""

from __future__ import annotations

from datetime import date

import pytest
from PIL import Image

from headlinne.config import SLIDE_H, SLIDE_W
from headlinne.generate import hooks, instagram as gen, story_card as gen_card
from headlinne.generate.common import lift_accent
from headlinne.models import (Agreement, Conflict, NewsDigest, Story, StoryCard,
                              StoryStep)
from headlinne.news import corroborate
from headlinne.render import fonts
from headlinne.render.studio import carousel as studio, poster


def _story(title="TikTok hit with record €1.9bn EU fine", *, sensitive=False,
           agree=2, reports=(), summary="The €1.9bn fine is about infinite scrolling.",
           conflicts=()):
    s = Story(title=title, summary=summary, url="http://x/1", category="Finance",
              source="Guardian", tier=1.4, published_iso="2026-12-18T06:00:00+00:00",
              sensitive=sensitive)
    s.agreement = Agreement(reported=max(agree, 1), agree=agree, conflict=len(conflicts),
                            outlets=["Guardian", "Wired", "BBC", "Reuters"][:max(agree, 1)],
                            conflicts=list(conflicts))
    s.reports = list(reports)
    return s


_COPY = {
    "cover_headline": "TikTok fined €1.9bn for being *too addictive*",
    "cover_sub": "The biggest fine yet", "mood": "shocked", "figure": "€1.9bn",
    "unit": "in one fine", "scale_text": "TikTok says it will appeal.",
    "twist_kicker": "The real target", "twist_headline": "*The scroll* broke the law",
    "twist_text": "It is not about one video.", "sources_text": "Same fine.",
    "question": "Would you miss the *endless scroll*?",
    "choices": ["Leave it alone", "Switch it off"], "next": "TikTok will appeal.",
}


# --------------------------------------------------------------------------- #
# The highlighted words
# --------------------------------------------------------------------------- #
def test_the_starred_words_become_the_accent_and_the_stars_never_print():
    assert lift_accent("Fined for being *too addictive*") == (
        "Fined for being too addictive", "too addictive")
    assert lift_accent("No stars here") == ("No stars here", "")
    assert lift_accent("*Everything is highlighted here*")[1] == ""
    assert "*" not in lift_accent("A stray * star")[0]


def test_an_accent_that_is_not_in_the_line_highlights_nothing():
    words = "TikTok fined for the scroll".split()
    assert poster._accented(words, "endless feed") == [False] * 5
    assert poster._accented(words, "the scroll") == [False, False, False, True, True]


@pytest.mark.parametrize("text", [
    "Congress bans Chinese cars until 2042",
    "OpenAI's AI agents threw a wedding, so it pulled the plug",
    "Supercalifragilisticexpialidocious infrastructure"])
def test_every_headline_word_fits_inside_the_frame(text):
    width = SLIDE_W - 2 * poster.EDGE - 52
    font, lines, _step = poster.fit_display(text.upper(), width, 560, start=210,
                                            minimum=64, max_lines=4)
    assert " ".join(lines).split() == text.upper().split()
    assert max(fonts.text_width(font, ln) for ln in lines) <= width


# --------------------------------------------------------------------------- #
# What the slides may claim
# --------------------------------------------------------------------------- #
def test_a_written_figure_must_match_its_sign_and_its_scale():
    story = _story()
    assert gen.verified_figure("€1.9bn", story) == "€1.9bn"
    assert gen.verified_figure("€1.9 billion", story) == "€1.9 billion"
    assert gen.verified_figure("€1.9m", story) == ""
    assert gen.verified_figure("$1.9bn", story) == ""
    assert gen.verified_figure("€9bn", story) == "", "9 is not 1.9"


def test_a_figure_another_outlet_reported_counts_as_sourced():
    story = _story(reports=[{"source": "Wired", "title": "A record $2 billion fine",
                             "summary": ""}])
    assert gen.verified_figure("$2bn", story) == "$2bn"


def test_what_happens_next_may_not_invent_a_date():
    assert gen._next("TikTok will appeal.", _story()) == "TikTok will appeal."
    assert gen._next("The hearing is on 14 March.", _story()) == ""


def test_one_answer_is_not_a_choice():
    assert gen._choices(["Yes", "No"]) == ["Yes", "No"]
    assert gen._choices(["Yes"]) == []
    assert gen._choices(["Yes", "Yes"]) == []
    assert gen._choices("Yes or no") == []


def test_the_board_only_says_what_the_strict_record_supports():
    assert poster.verdict(_story(agree=1)) == "ONE SOURCE SO FAR"
    # Others plainly ran it, the strict match just did not confirm them. Neither
    # "one source" nor a larger count would be true.
    seen = _story(agree=1, reports=[{"source": "Sky", "title": "t", "summary": ""}])
    assert poster.verdict(seen) == ""
    assert poster.source_words(seen, 3) == "Source: Guardian"
    disputed = _story(agree=1, conflicts=[Conflict("FT", "4,000")])
    disputed.agreement.reported = 2
    assert poster.verdict(disputed) == "THEY DISAGREE"


def test_only_outlets_on_the_strict_record_are_pinned_up():
    story = _story(reports=[
        {"source": "Wired", "title": "TikTok Hit With $2 Billion Fine", "summary": ""},
        {"source": "Sky", "title": "Something nearby", "summary": ""}])
    assert [o for o, _h in poster.receipts_of(story)] == ["Guardian", "Wired"]


def test_a_quoted_headline_is_never_silently_cut():
    long = "word " * 40
    assert poster.clean_headline(long).endswith("…")
    assert poster.clean_headline("🚨 A short one") == "A short one"


# --------------------------------------------------------------------------- #
# Drawing
# --------------------------------------------------------------------------- #
def _draw(story, data=_COPY):
    slides = gen._slides(data, story)
    from headlinne.models import InstagramCarousel

    car = InstagramCarousel("instagram_1", "Finance", 5, slides[0].headline, slides,
                            "c", [], "", story=story)
    specs = studio._sets_for(car)
    return car, [poster.slide(s, car, story, specs[s.role]) for s in slides]


def test_five_posters_draw_without_falling_back():
    _car, images = _draw(_story(reports=[
        {"source": "Wired", "title": "TikTok Hit With $2 Billion Fine", "summary": ""}]))
    assert [im.size for im in images] == [(SLIDE_W, SLIDE_H)] * 5
    # Five slides, five different pictures.
    assert len({im.resize((8, 8)).convert("RGB").tobytes() for im in images}) == 5


def test_a_sensitive_carousel_has_no_mascot_number_highlight_or_poll():
    story = _story("Earthquake kills 1.9bn", sensitive=True)
    car, images = _draw(story)
    assert len(images) == 5
    for s in car.slides:
        assert not s.pose and not s.accent and not s.choices and not s.figure, s.role


def test_an_older_saved_carousel_without_the_new_fields_still_draws():
    _car, images = _draw(_story(), {})
    assert len(images) == 5


def test_a_failed_poster_is_drawn_as_the_room_it_used_to_be(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("no")

    monkeypatch.setattr(poster, "slide", boom)
    story = _story()
    car, _ = None, None
    slides = gen._slides(_COPY, story)
    from headlinne.models import InstagramCarousel

    car = InstagramCarousel("instagram_1", "Finance", 5, "t", slides, "c", [], "",
                            story=story)
    spec = studio._sets_for(car)["twist"]
    img = studio._poster(slides[2], car, story, spec, lambda _u: None)
    assert img.size == (SLIDE_W, SLIDE_H)


def test_a_custom_asset_takes_the_space_pip_would(tmp_path):
    art = tmp_path / "a.png"
    Image.new("RGBA", (600, 400), (10, 200, 30, 255)).save(art)
    story = _story()
    slides = gen._slides(_COPY, story)
    slides[2].asset = str(art)
    picture = studio._picture(slides[2], story, lambda _u: None)
    from headlinne.models import InstagramCarousel

    car = InstagramCarousel("instagram_1", "Finance", 5, "t", slides, "c", [], "",
                            story=story)
    img = poster.slide(slides[2], car, story, studio._sets_for(car)["twist"],
                       picture=picture).convert("RGB")
    assert (10, 200, 30) in {c for _n, c in img.getcolors(maxcolors=1 << 22)}


# --------------------------------------------------------------------------- #
# The card
# --------------------------------------------------------------------------- #
def _card(text="An OpenAI worker skipped the safety rules and put a test model online."):
    return StoryCard("story_card", "Finance", "OpenAI pulled the plug on a wedding", "",
                     [StoryStep(label, text) for label in gen_card.STEP_LABELS], "", [],
                     "2026-12-22T18:00:00+05:30", accent="a wedding", pose="shocked")


def test_a_full_length_step_is_shown_whole_at_a_readable_size():
    text = ("word " * 40)[:gen_card.STEP_CHARS].strip()
    font, lines, lh = poster._para(text, 485 - 56, 230 - 106, start=33, minimum=22)
    assert " ".join(lines) == text
    assert font.size >= 28 and len(lines) * lh <= 230 - 106


def test_the_studio_card_draws_and_the_paper_card_covers_for_it(tmp_path, monkeypatch):
    from headlinne.render.story_card import render_story_card

    a = Image.open(render_story_card(_card(), tmp_path / "a.png", _story(),
                                     style="studio")).convert("RGB")
    monkeypatch.setattr(poster, "story_card", lambda *a, **k: 1 / 0)
    b = Image.open(render_story_card(_card(), tmp_path / "b.png", _story(),
                                     style="studio")).convert("RGB")
    assert a.size == b.size == (SLIDE_W, SLIDE_H)
    assert a.tobytes() != b.tobytes()


# --------------------------------------------------------------------------- #
# Reach
# --------------------------------------------------------------------------- #
class _Model:
    def __init__(self, data):
        self.data = data

    def generate_json(self, **kwargs):
        self.prompt = kwargs["prompt"]
        return self.data


def _digest(story):
    return NewsDigest("2026-12-18", {story.category: [story]}, None, {}, story.category)


def test_captions_lead_with_the_topic_and_ask_the_slides_question():
    model = _Model({**_COPY, "caption": "TikTok was fined. It will appeal.",
                    "hashtags": ["TikTok", "EU", "ScreenTime", "SocialMedia"]})
    car = gen.generate(model, _digest(_story()), date(2026, 12, 18))[0]
    assert "#TikTok #EU #ScreenTime #Finance" in car.caption
    assert car.caption.count("Would you miss the endless scroll?") == 1


def test_no_caption_asks_for_a_share_a_save_or_a_tag():
    """Instagram stops recommending posts that ask, and recommendation is reach."""
    model = _Model({**_COPY, "headline": "TikTok *loses* in court", "caption": "One. Two.",
                    "steps": [{"text": "A fact."}] * 4})
    car = gen.generate(model, _digest(_story()), date(2026, 12, 18))[0]
    card = gen_card.generate(model, _digest(_story()), date(2026, 12, 18))
    for caption in (car.caption, card.caption):
        assert not any(w in caption.lower() for w in ("save this", "send this", "share this",
                                                      "tag a", "comment below"))


def test_topic_tags_go_before_section_tags():
    assert hooks.order_tags(["Finance", "Markets"], ["TikTok", "EU", "Law", "Apps"]) == [
        "TikTok", "EU", "Law", "Finance", "Apps", "Markets"]
    assert hooks.order_tags(["Finance", "Markets"], []) == ["Finance", "Markets"]


# --------------------------------------------------------------------------- #
# Everyone's facts
# --------------------------------------------------------------------------- #
def _report(source, title, summary=""):
    return Story(title=title, summary=summary, url=f"http://{source}/x", category="Finance",
                 source=source, tier=1.0, published_iso="2026-12-18T06:00:00+00:00")


def _news_day():
    filler = [_report(f"F{i}", f"Unrelated matter number {i} about gardening {i * 7}",
                      f"Topic{i} subject{i} matter{i}") for i in range(60)]
    main = _report("Guardian", "TikTok fined over addictive scrolling by Brussels",
                   "Brussels regulators fined TikTok over addictive infinite scrolling.")
    other = _report("Sky", "Brussels fines TikTok for addictive infinite scrolling",
                    "Regulators said minors were at risk. TikTok will appeal.")
    return main, other, filler


def test_the_writer_gets_what_other_outlets_reported():
    from headlinne.gemini.prompts import stories_block

    main, other, filler = _news_day()
    corroborate.attach([main], [main, other, *filler])
    assert [r["source"] for r in main.reports] == ["Sky"]
    block = stories_block([main])
    assert "minors were at risk" in block and "OTHER OUTLETS" in block


def test_a_different_story_about_the_same_company_is_not_material():
    main, _other, filler = _news_day()
    lookalike = _report("BBC", "TikTok opens a new office in Dublin", "TikTok is hiring.")
    corroborate.attach([main], [main, lookalike, *filler])
    assert main.reports == []


def test_extra_reports_never_reach_the_source_strip():
    from headlinne.render import receipt

    main, other, filler = _news_day()
    corroborate.attach([main], [main, *filler])
    before = receipt.short_label(main)
    main.reports = [{"source": "Sky", "title": other.title, "summary": other.summary}]
    assert receipt.short_label(main) == before
    assert Story.from_dict(main.to_dict()).reports == main.reports


@pytest.mark.parametrize("category", ["Technology", "Finance", "Geopolitics", "Science",
                                      "Space", "Anything else"])
def test_a_story_with_no_photo_and_no_figures_never_loses_its_carousel(category):
    from headlinne.render import plate

    story = Story(title="Congress wants tighter export rules", summary="A bill passed.",
                  url="http://x/2", category=category, source="NPR", tier=1.0,
                  published_iso="2026-11-16T06:00:00+00:00")
    img, rung = plate.for_story(story, lambda _u: None)
    assert rung in ("scene", "none")
    if category in ("Technology", "Finance"):
        assert (img, rung) == (None, "none"), "a chart of nothing is an invented chart"


def test_the_gate_accepts_every_label_the_source_strip_can_print():
    """It rejected "3 outlets reported this" and binned the finished carousel."""
    from headlinne.quality import visual

    for agree, reported in ((1, 1), (1, 3), (2, 2), (2, 5), (3, 3)):
        story = _story(agree=agree)
        story.agreement.reported = reported
        story.agreement.outlets = [f"O{i}" for i in range(reported)]
        report = visual.VisualReport()
        visual.check_receipt(story, report)
        assert report.ok, (agree, reported, report.errors)


def test_an_outlet_whose_figure_is_printed_is_credited_and_never_counted():
    from headlinne.render import receipt

    story = _story("Police fire tear gas in France", agree=1, summary="Hundreds held.",
                   reports=[{"source": "Sky", "title": "Protests", "summary": "662 held."},
                            {"source": "BBC", "title": "Protests", "summary": "Tense."}])
    assert receipt.credited(story, "Police held 662 people.") == ["Guardian", "Sky"]
    assert receipt.credited(story, "Police held people.") == ["Guardian"]
    assert poster.source_words(story, 3, "662 held") == "Sources: Guardian, Sky"
    assert receipt.agreement_of(story).reported == 1


def test_a_slide_with_no_pip_and_no_photo_is_filled_by_its_words():
    """Serious stories carry no mascot, and theirs were two lines above a void."""
    story = _story("Earthquake kills dozens", sensitive=True)
    _car, images = _draw(story)
    for image in (images[1], images[2], images[4]):
        # Cream paper under the middle of the slide, where the words now sit.
        column = [image.convert("RGB").getpixel((90, y)) for y in range(0, SLIDE_H, 5)]
        rows = [i * 5 for i, (r, g, b) in enumerate(column) if min(r, g, b) > 190]
        assert any(abs(y - SLIDE_H // 2) < 80 for y in rows)

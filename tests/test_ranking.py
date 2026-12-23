"""Ranking is how we verify stories across sources and decide what leads.
These tests check that near-duplicate headlines merge into one corroborated
event, that more independent sources raise a story's score, and that category
strength is computed correctly."""

from __future__ import annotations

from headlinne.news.ranking import (_cluster, _low_value_penalty, _merge, _score,
                                     rank, strongest_categories)
from tests.helpers import make_story


def test_near_duplicate_headlines_cluster_together():
    stories = [
        make_story("Acme unveils powerful widget gadget", source="BBC"),
        make_story("Acme unveils a powerful widget gadget today", source="Reuters"),
        make_story("Federal Reserve holds interest rates steady", source="CNBC",
                   category="Finance"),
    ]
    clusters = _cluster(stories)
    sizes = sorted(len(c) for c in clusters)
    # The two Acme headlines merge; the Fed story stands alone.
    assert sizes == [1, 2]


def test_merge_collects_corroborating_sources():
    members = [
        make_story("Acme unveils powerful widget gadget", source="BBC", tier=1.4),
        make_story("Acme unveils powerful widget gadget", source="Reuters", tier=1.2),
        make_story("Acme unveils powerful widget gadget", source="The Verge", tier=1.1),
    ]
    merged = _merge(members)
    assert merged.source_count == 3
    # Representative is the highest-tier source.
    assert merged.source == "BBC"
    assert "Reuters" in merged.corroborating_sources
    assert "The Verge" in merged.corroborating_sources


def test_more_sources_means_higher_score():
    well_sourced = [
        make_story("Acme unveils widget gadget", source=s)
        for s in ("BBC", "Reuters", "CNBC")
    ]
    lone = [make_story("Beta reveals doohickey contraption", source="BBC")]
    digest = rank(well_sourced + lone)
    tech = digest.by_category["Technology"]
    by_title = {s.title: s for s in tech}
    strong = by_title["Acme unveils widget gadget"]
    weak = by_title["Beta reveals doohickey contraption"]
    assert strong.score > weak.score


def test_clustering_reduces_event_count():
    stories = [make_story("Acme unveils widget gadget", source=s)
               for s in ("BBC", "Reuters", "CNBC", "Wired")]
    digest = rank(stories)
    # Four reports of one event collapse to a single ranked story.
    assert len(digest.by_category["Technology"]) == 1


def test_strongest_categories_orders_by_weight_and_skips_empty():
    stories = [
        # Technology: three corroborated events -> heavy weight.
        *[make_story("Acme unveils widget gadget", source=s)
          for s in ("BBC", "Reuters", "CNBC")],
        make_story("Gamma debuts shiny appliance machine", source="Wired"),
        make_story("Delta ships clever software platform", source="The Verge"),
        # Finance: one lighter event.
        make_story("Small bank reports modest quarterly figures",
                   category="Finance", source="MarketWatch", tier=0.9),
    ]
    digest = rank(stories)
    top2 = strongest_categories(digest, 2)
    assert top2[0] == "Technology"
    assert "Finance" in top2
    # Geopolitics had no stories, so it must not appear.
    assert "Geopolitics" not in top2


def test_rank_handles_empty_input():
    digest = rank([])
    assert digest.dominant_category in ("Technology", "Finance", "Geopolitics")
    assert all(v == [] for v in digest.by_category.values())


def test_low_value_content_is_penalised():
    # An opinion/live-blog headline scores lower than a straight news headline
    # about an equally-sourced event, so genuine news leads the carousel.
    hard_news = make_story("Central bank raises interest rates", source="BBC", tier=1.4)
    soft = make_story("Opinion: live updates on why the rate move is wrong",
                      source="BBC", tier=1.4)
    assert _score(hard_news) > _score(soft)
    assert _low_value_penalty("opinion: live updates here") > 0
    assert _low_value_penalty("a normal news headline") == 0


def test_breadth_bonus_favours_well_verified_big_stories():
    # Same three-source coverage, but the reputable-outlet version earns the
    # breadth bonus and ranks above a lower-tier trio.
    trusted = [make_story("A major treaty is signed today", source=s, tier=1.4,
                          category="Geopolitics")
               for s in ("BBC", "Reuters", "AP")]
    scrappy = [make_story("A minor local dispute continues", source=s, tier=0.9,
                          category="Geopolitics")
               for s in ("BlogA", "BlogB", "BlogC")]
    digest = rank(trusted + scrappy)
    geo = digest.by_category["Geopolitics"]
    assert geo[0].title == "A major treaty is signed today"


# --------------------------------------------------------------------------- #
# Significance leads
#
# The topical-fit keyword bonus these tests used to guard is gone; ranking is
# news.significance now (see tests/test_significance.py). What stays here is
# the ranker-level promise: the day's real news outranks a vivid single-outlet
# paper, which is the founder's complaint of 2026-10-05 written as a test.
# --------------------------------------------------------------------------- #
def test_the_days_news_outranks_a_single_outlet_paper():
    election = [make_story("Brazil election goes to run-off as Flávio Bolsonaro "
                           "wins first round", source=s, category="Geopolitics",
                           tier=1.2)
                for s in ("BBC World", "Guardian World", "Al Jazeera",
                          "France 24", "Sky World")]
    paper = [make_story("Hidden X-ray phase revealed in likely neutron star "
                        "merger", source="Phys.org", category="Science",
                        tier=1.0)]
    digest = rank(election + paper)
    top = max((s for ss in digest.by_category.values() for s in ss),
              key=lambda s: s.score)
    assert top.title.startswith("Brazil election")


def test_two_outlets_wording_one_event_differently_are_one_event():
    """Pairs that both published on one day in December 2026."""
    from types import SimpleNamespace as S

    from headlinne.news.ranking import same_event

    def same(a, b):
        return same_event(S(title=a), S(title=b))

    assert same("TikTok fined $2 billion, largest yet under strict EU tech law",
                "TikTok hit with record 1.9bn EU fine over impact of app")
    assert same("Google agrees to $1 billion children's privacy settlement over AI search",
                "Google to pay record $1bn over 'pushing' AI tools on children and schools")
    assert same("US House votes to tighten AI chip exports to China amid Nvidia scandal",
                "US House unanimously passes export-control bill in emphatic rebuke")
    assert not same("BP inks $3.6 billion deal to exit North Sea production",
                    "Google agrees to $1 billion children's privacy settlement")


def test_a_country_and_its_people_are_one_subject():
    """Six outlets on one weekend of protests read as unrelated stories."""
    from headlinne.news.ranking import _by_country, same_event

    assert _by_country("French police, Chinese cars") == "France police, China cars"
    def _story(title):
        from headlinne.models import Story

        return Story(title=title, summary="", url=f"http://x/{len(title)}",
                     category="Geopolitics", source="S", tier=1.0,
                     published_iso="2026-12-20T06:00:00+00:00")

    a = _story("Hundreds arrested in French cost-of-living protests")
    b = _story("Police arrest hundreds as anti-government protests erupt across France")
    c = _story("French parliament passes 2027 budget as no-confidence measures fail")
    assert same_event(a, b)
    assert not same_event(a, c)

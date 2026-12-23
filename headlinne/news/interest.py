"""Is this story worth anyone's attention?

The old scoring answered a different question. Its heaviest term by far was
cross-source count, with outlet tier and importance keywords behind it - three
proxies for institutional consensus. The story that maximises that function is,
by definition, the one the most outlets ran: a central bank, a summit, an
earnings print. Nobody chose those stories. The arithmetic did.

So verification and interest are separated here. Cross-source count answers
"is this true?" and is a property of the story (see Story.verified); it is not
a ranking term, because being well attended is not the same as being worth
reading. This module answers "should anyone care?"

Nine terms, all computable from the headline, summary and metadata already
fetched. No extra API call.

  concrete     physical nouns and measured quantities beat abstractions
  novelty      first, never before, confirmed, discovered
  surprise     turned out, actually, instead, contrary
  universal    things every human has a stake in; penalises the parochial
  useful       knowing this changes what a reader does or checks
  uplift       recovery, progress, awe - positive emotion transmits better
  imageable    a real photograph exists
  standalone   understandable without yesterday's episode
  procedural   penalty: a process, not an event

The ordering that falls out of it: "X happened" beats "X may happen" beats
"X met to discuss whether X might happen." Almost everything the old ranker
surfaced sat in the third bucket.

SENSITIVE is a separate axis and deliberately not a score. Deaths and disasters
come with concrete nouns and hard numerals, which is exactly what `concrete`
rewards - the first live run put a ferry disaster fourth on a list of things it
considered interesting. Those stories still publish; they route to a plain
treatment with no mascot, no bubble and no wonder framing. See is_sensitive().


Matching
--------
Terms match on word boundaries, and a trailing `*` marks a stem. This is not
fussiness. The previous version tested `term in text` against raw substrings,
and measured against real published headlines that produced:

    "Samsung Electronics ... 739 in New Jersey"   universal 0.4  <- "sun" in "Samsung"
    "Researchers ... last twice as long"          concrete  0.45 <- "ice" in "twice"
    "... WARN notice says"                        concrete  0.70 <- "ice" in "notice"

while `discovered` failed to match "Scientists **discover** why some people
never get sick", scoring a genuine finding at zero novelty. The scorer was
rewarding a phone manufacturer for containing the sun and penalising a
discovery for using the present tense.

Stems are marked one at a time rather than applied to everything, because a
blanket prefix match reintroduces the same class of error from the other end:
`star` would match "start", `ship` would match "shipping".
"""

from __future__ import annotations

import re

from ._lexicon import compile_terms, distinct_hits

# --------------------------------------------------------------------------- #
# Lexicons. Deliberately small and readable: this is editorial judgement written
# down, and it should be arguable over by a person rather than tuned blindly.
#
# A trailing `*` means "this stem plus any ending". Everything else must match
# as a whole word (or, for multi-word entries, as a whole phrase).
# --------------------------------------------------------------------------- #
_UNITS = re.compile(
    r"\b(km/h|mph|kg|tonnes?|kilomet(?:res|ers)|met(?:res|ers)|miles|"
    r"light[- ]years|degrees|billion|million|trillion|percent|%|km|ft|mm|"
    r"hours|minutes)\b")

_NOVELTY = ("first", "first-ever", "never before", "unprecedented", "discover*",
            "confirm*", "detect*", "spotted", "new species", "breakthrough",
            "record", "oldest", "largest", "smallest", "reveal*")

_SURPRISE = ("turned out", "actually", "instead", "contrary", "unexpected*",
             "surprised", "surprising", "mystery", "puzzle", "baffl*",
             "not what", "wrong", "reversal", "far more", "far fewer")

_PHYSICAL = ("rocket", "crater", "moon", "asteroid", "comet", "volcano", "whale",
             "fossil", "glacier", "telescope", "satellite", "reactor", "bridge",
             "tunnel", "ship", "aircraft", "brain", "cell", "cells", "virus",
             "star", "stars", "planet", "ice", "ocean", "forest", "storm",
             "dinosaur", "engine", "battery", "batteries", "chip", "chips")

# Applies to a reader anywhere, with no prior expertise.
_UNIVERSAL = ("moon", "space", "earth", "ocean", "brain", "sleep", "body",
              "human", "humans", "cancer", "memory", "ageing", "aging", "heart",
              "climate", "whale", "whales", "bird", "birds", "forest", "water",
              "food", "light", "sun", "star", "planet", "universe", "cell",
              "dna", "gravity", "phone", "iphone", "android", "internet",
              "battery", "batteries", "energy", "everyone", "people",
              "children",
              # Technology that reaches everyone, rather than technology as an
              # industry. Without these the score is a science detector, and a
              # genuinely useful phone or privacy story ranks below a listicle.
              "privacy", "password", "passwords", "wi-fi", "wifi", "browser",
              "email", "messaging", "camera", "screen", "charging", "chatbot",
              "your data", "smartphone", "electricity", "vaccine", "antibiotic*",
              "sleep", "medicine", "language")

# Local, expert-only or in-group. The opposite of universal.
#
# The market vocabulary is here because it is what separates "Apple changed what
# the iPhone does" from "Apple's stock moved". The first is universal, the second
# is a trading update wearing the same brand name, and only one of them is worth
# stopping for.
_PAROCHIAL = ("council", "borough", "constituency", "senator", "shares",
              "shareholder*", "earnings", "quarterly", "ftse", "nasdaq",
              "premier league", "transfer window", "midfielder", "by-election",
              "reshuffle", "select committee", "budget speech", "primary race",
              "ipo", "stock", "stocks", "valuation", "revenue", "profit",
              "guidance", "short seller*", "market cap", "warn notice",
              "workforce", "headcount", "funding round", "series a", "series b")

# Genuinely positive movement. `first` and `record` used to sit here as well as
# in _NOVELTY, so a single word scored twice - and both are neutral in valence,
# which is how "first close below IPO price" and "record layoffs" came to read
# as uplifting. `breakthrough` and `discovered` keep the overlap on purpose: a
# discovery really is both new and good.
_UPLIFT = ("discover*", "breakthrough", "recovering", "recovered", "reclaim*",
           "restored", "revived", "saved", "thriving", "rebound", "cure",
           "cured", "solved", "milestone", "repair*", "better than")
# `returns` was here and is gone. It is a noun as often as a verb, and both
# senses are neutral: "returns to the market", "returns to court", "tax
# returns", "returns fire". It scored a celebrity house listing as uplifting
# and put it second in a pool of 380, above every discovery in the day.
# rebound, recovered and revived already carry the sense that was wanted.

# Knowing this changes what a reader does, checks or expects. Deliberately
# factual and actionable rather than curiosity-gap: "you won't believe" is
# clickbait and is caught by news.quality, not rewarded here.
_USEFUL = ("will now", "you can", "your", "warns", "warning", "affects",
           "what it means", "means for", "you need", "for users", "rolling out",
           "available", "free to", "deadline", "eligible", "refund", "recall*",
           "security update", "vulnerabilit*", "patch", "scam", "how it works",
           "explains", "explained", "why it", "protect*")

# Both the base and the third-person form of every verb. Listing only "urges"
# meant "Musicians urge government to ..." scored a full point higher than
# "Musicians urges ...", which is a ranking decision made on grammar. Explicit
# forms rather than stems: `urge*` would also catch "urgent" and `weigh*` would
# catch "weight".
_PROCEDURAL = ("hold", "holds", "held", "meet", "meets", "meeting", "discuss*",
               "consider", "considers", "is set to", "could", "may", "might",
               "expected to", "plan to", "plans to", "unchanged", "consecutive",
               "talks", "urge", "urges", "urged", "call for", "calls for",
               "seek", "seeks", "weigh", "weighs", "mull", "mulls",
               "to decide", "ahead of", "amid", "vow", "vows", "pledge",
               "pledges", "demand", "demands")

_CONTEXT_DEPENDENT = ("continues", "latest", "amid ongoing", "another round",
                      "as it happened", "update:", "day two", "day three")

# Not our beat. Celebrity, entertainment, sport and property.
#
# There is no interest term that catches these, and several terms reward them:
# a celebrity house listing carries a large numeral and a currency unit, so it
# reads as `concrete`, and a photograph always exists, so it takes the image
# point too. Measured on a real day that put "Chris Pratt's Pacific Palisades
# home returns to the market" second in a pool of 380, above every discovery in
# it - and the account has already published a story card about Travis Kelce
# confirming his marriage, on an account about technology, finance and world
# news.
#
# A penalty rather than a filter, and a smaller one than `procedural`, because
# the boundary is genuinely soft: a film studio's earnings, an athlete's
# endorsement contract or a housing market story can all be on the beat. This
# costs such a story roughly one term; it does not remove it.
_OFF_BEAT = ("actor", "actress", "singer", "rapper", "celebrity", "celebrities",
             "red carpet", "box office", "movie star", "reality tv", "sitcom",
             "royal family", "duchess", "the duke of", "prince harry",
             "grammy", "grammys", "oscars", "academy award", "emmy", "emmys",
             "brit awards", "eurovision", "met gala",
             "engaged to", "engagement ring", "wedding", "honeymoon",
             # Phrases rather than the bare noun: "marriage" alone would dock a
             # same-sex marriage ruling, which is a real world-news story.
             "confirms marriage", "announces marriage", "marries", "ties the knot",
             "divorce", "split from", "dating rumours", "dating rumors",
             "baby bump", "net worth", "mansion", "penthouse",
             "listed for sale", "returns to the market", "asking price",
             "premier league", "transfer fee", "world cup squad",
             "nfl draft", "nba finals", "grand slam", "formula one",
             "box set", "streaming series", "season finale", "tour dates",
             # "Celine Dion fever hits Paris!" carried none of the words above
             # and was the 2026-09-12 story card. Pope Leo's Paris mass was
             # the 2026-09-27 one. Ceremony and spectacle, not news on this
             # account's beat; a papal statement on AI still clears the bar,
             # it just pays the same soft price as a film studio's earnings.
             "concert", "concerts", "comeback tour", "world tour", "sold-out",
             "sold out shows", "fans flock", "fever hits",
             "pope", "papal", "pontiff", "popemobile", "open-air mass")

# "First" that marks a return rather than a first. "Her first concert since
# 2020" and "the first papal visit to France in 18 years" both scored the full
# novelty term, which is how a comeback tour and a pope's itinerary outscored
# real findings. Removed from the text before novelty is counted, and only
# novelty: the rest of the headline is scored as written.
_RETURN_NOT_FIRST = re.compile(
    r"\bfirst(?:\s+\w+){0,5}\s+(?:since\b|in\s+(?:\d+|a|over|more\s+than|nearly)"
    r"\b[^.]{0,20}?\b(?:years?|decades?|months?)\b)", re.I)

# A routine product launch: a launch verb and a product noun in one headline.
# Each half alone is fine - "launches" is also how a rocket story reads, and
# "phone" is how a privacy story reads - but together they describe a spec
# sheet. Motorola's Signature 27, Nacon's PS5 controller, Firefox 156 and BMW's
# revamped i3 were four of the month's story cards, each the strongest
# non-Science story of its day only because `concrete` rewards the model number
# and `universal` rewards the word phone. A genuine first ("Apple launches its
# first folding iPhone") still earns novelty, which offsets most of this.
_LAUNCH_VERB = ("unveil*", "debut*", "launches", "launched", "introduces",
                "introduced", "announces", "announced", "revamped", "refresh*",
                "arrives", "now available", "goes on sale", "pre-order*",
                "preorder*", "runs", "boasts", "teases", "leaked", "leaks",
                "adds", "gets")
# "Nacon's new PS5 controller", "Apple's next iPad": the possessive does the
# work of the launch verb.
_POSSESSIVE_NEW = re.compile(r"\w['’]s\s+(?:new|latest|next|upcoming)\b", re.I)
_PRODUCT = ("phone", "phones", "smartphone*", "iphone", "pixel", "laptop*",
            "tablet", "ipad", "macbook", "headphones", "earbuds", "controller",
            "console", "smartwatch*", "watch", "glasses", "headset", "tv",
            "monitor", "router", "browser", "chip", "chips", "chipset",
            "chipsets", "processor", "flagship", "lineup", "model", "edition",
            "beta", "suv", "sedan", "hatchback", "trim", "range")
# A name with a version number is a product even when no product noun is
# present: "Firefox 156 arrives", "Signature 27 runs", "iPhone 18 Pro adds".
# Two or three digits, so "Artemis 2 launches" stays a rocket story.
_VERSIONED = re.compile(r"\b(?:[A-Z]|i[A-Z])\w+\s\d{2,3}\b(?!\s*(?:%|years?|"
                        r"million|billion|people|days|hours|miles|km))")

# Words a general reader does not know, in a headline. The reel's writer can
# translate one of them, but a headline built from three is a press release for
# specialists, and it was leading the account: "Hidden X-ray phase revealed in
# likely neutron star merger", "Scientists discover first type I
# superconductor that breaks time-reversal". Small and capped - the point is to
# break ties toward the story a person can picture, not to keep science out.
_JARGON = ("phase", "merger", "superconduct*", "time-reversal", "symmetry",
           "neutrino*", "isotope*", "x-ray", "spectr*", "catalys*", "polymer*",
           "genom*", "transcription", "receptor*", "peptide*", "ligand*",
           "plasma", "magnetar*", "pulsar*", "quasar*", "boson*", "lattice",
           "topolog*", "nanoparticle*", "metabol*", "organoid*", "enzyme*",
           "protein*", "molecul*", "proto-supercluster", "glitches",
           "transport", "invasion", "machinery", "gatekeeper", "type i",
           "dynamics", "mechanism", "pathway*", "substrate*", "coupling",
           "cryo-em", "in vivo", "in vitro", "preclinical")

# Service journalism. Useful, and the right shape for the evening explainer,
# but there is no event in it, and a story card or a news reel is the account
# telling someone what happened today.
_SERVICE = re.compile(r"^\s*(?:how\s+to\b|here's\s+how\s+to\b|what\s+to\s+do\b"
                      r"|think\s+you\b)|\balways\s+do\s+this\b", re.I)

# Death and disaster. Not a disqualification - a routing decision.
_SENSITIVE = ("dead", "death", "deaths", "killed", "kills", "killing",
              "casualt*", "massacre", "shooting", "stabbed", "murder",
              "victims", "bodies", "capsiz*", "earthquake", "famine",
              "genocide", "atrociti*", "atrocity", "suicide", "abuse",
              "missing after", "death toll", "wounded", "injured", "hostage",
              "airstrike", "bombing", "war crime",
              # Added after "Russian strikes kill at least 10" passed as cheerful.
              # Over 7,558 saved headlines these flag about 100 more.
              "die", "dies", "died", "deadly", "fatally", "fatalit*", "drowned",
              "drowns", "funeral", "obituary", "mourn*", "rape*",
              "sexual assault", "kidnap*",
              *(f"fatal {what}" for what in ("crash", "shooting", "shootings",
                                             "stabbing", "attack", "accident")),
              # "kill" alone is also a bill, a switch and a deal.
              *(f"kill {who}" for who in (
                  "at least", "more than", "nearly", "about", "over", "up to",
                  "dozens", "scores", "hundreds", "thousands", "several", "people",
                  "civilians", "children", "two", "three", "four", "five", "six",
                  "seven", "eight", "nine", "ten",
                  *(f"{digit}*" for digit in range(1, 10)))))

# Weights. Concrete leads because it is the strongest single predictor of a
# story a person will actually look at; procedural is the only negative and is
# weighted to fully cancel a strong positive, because a process story dressed in
# concrete nouns is still a process story.
_W_CONCRETE, _W_NOVELTY, _W_SURPRISE = 3.0, 2.4, 2.2
_W_UNIVERSAL, _W_USEFUL, _W_UPLIFT = 2.6, 2.0, 1.8
_W_IMAGE, _W_STANDALONE, _W_PROCEDURAL = 1.4, 1.2, 3.0
_W_OFF_BEAT = 2.2
_W_LAUNCH, _W_JARGON, _W_SERVICE = 2.4, 1.6, 1.8


_RX = {name: compile_terms(bag) for name, bag in (
    ("novelty", _NOVELTY), ("surprise", _SURPRISE), ("physical", _PHYSICAL),
    ("universal", _UNIVERSAL), ("parochial", _PAROCHIAL), ("uplift", _UPLIFT),
    ("useful", _USEFUL), ("procedural", _PROCEDURAL),
    ("context", _CONTEXT_DEPENDENT), ("sensitive", _SENSITIVE),
    ("off_beat", _OFF_BEAT), ("launch_verb", _LAUNCH_VERB),
    ("product", _PRODUCT), ("jargon", _JARGON),
)}


def _hits(text: str, name: str) -> int:
    return distinct_hits(text, _RX[name])


# Where the vocabulary of death is the vocabulary of physics and biology, and
# no person has come to harm. A dying star, a dead zone, the heat death of the
# universe: these are the exact stories the wonder framing exists for, and the
# sensitive routing was taking the mascot off them.
#
# Narrow on purpose. This suppresses the sensitive flag only when the matched
# term is one of these phrases and nothing else in the text is sensitive, so
# "earthquake kills 40 near the observatory" still routes plainly.
_FIGURATIVE_DEATH = ("dead star", "dead stars", "dying star", "dying stars",
                     "star death", "stellar death", "dead zone", "dead zones",
                     "heat death", "dead planet", "dead galaxy", "dead cells",
                     "dead skin", "cell death", "dead reckoning",
                     "dead battery", "dead spot", "dead end", "die hard",
                     "die-hard", "died down", "dies down")

_RX["figurative_death"] = compile_terms(_FIGURATIVE_DEATH)


def is_sensitive(title: str, summary: str = "") -> bool:
    """True if the story is about death or disaster - a real one.

    Callers must not render these with the mascot, a speech bubble or any
    wonder framing. They are reported plainly.

    The check is deliberately asymmetric. A missed sensitive story puts a
    cartoon pigeon next to a death toll, which is the worst thing this system
    can do, so the lexicon stays broad. But breadth cost real stories: "dead
    star" put the single best story of a 380-story day - a nebula that shows
    how our own sun ends - into plain treatment with no mascot and no wonder.
    So the figurative uses are subtracted, and only when they account for
    *every* sensitive term in the text.
    """
    text = f"{title} {summary}"
    hits = _hits(text, "sensitive")
    if not hits:
        return False
    # Every sensitive match is inside a figurative phrase, and there are at
    # least as many figurative phrases as matches to account for them.
    return hits > _hits(text, "figurative_death")


def _terms(title: str, summary: str, has_image: bool) -> dict[str, float]:
    """Every term, normalised to 0..1 (procedural is a penalty, same scale)."""
    text = f"{title} {summary}"
    novel_text = _RETURN_NOT_FIRST.sub(" ", text)
    return {
        "concrete": min(1.0, _hits(text, "physical") * 0.45
                        + len(_UNITS.findall(text.lower())) * 0.3
                        + (0.25 if re.search(r"\d", title) else 0.0)),
        "novelty": min(1.0, _hits(novel_text, "novelty") * 0.5),
        "surprise": min(1.0, _hits(text, "surprise") * 0.55),
        "universal": max(0.0, min(1.0, _hits(text, "universal") * 0.4
                                  - _hits(text, "parochial") * 0.5)),
        "useful": min(1.0, _hits(text, "useful") * 0.4),
        "uplift": min(1.0, _hits(text, "uplift") * 0.45),
        "image": 1.0 if has_image else 0.0,
        "standalone": max(0.0, 1.0 - _hits(text, "context") * 0.5),
        "procedural": min(1.0, _hits(text, "procedural") * 0.34),
        "off_beat": min(1.0, _hits(text, "off_beat") * 0.5),
        # Headline only, for all three: a summary describes the product it is
        # about and explains its own terms, so testing it penalises the stories
        # that do the explaining.
        "launch": 1.0 if ((_hits(title, "launch_verb")
                           or _POSSESSIVE_NEW.search(title))
                          and (_hits(title, "product")
                               or _VERSIONED.search(title))) else 0.0,
        "jargon": min(1.0, _hits(title, "jargon") * 0.5),
        "service": 1.0 if _SERVICE.search(title) else 0.0,
    }


def interest(title: str, summary: str = "", has_image: bool = False) -> float:
    """Score how much a person who is not obliged to read this would want to."""
    t = _terms(title, summary, has_image)
    return (_W_CONCRETE * t["concrete"]
            + _W_NOVELTY * t["novelty"]
            + _W_SURPRISE * t["surprise"]
            + _W_UNIVERSAL * t["universal"]
            + _W_USEFUL * t["useful"]
            + _W_UPLIFT * t["uplift"]
            + _W_IMAGE * t["image"]
            + _W_STANDALONE * t["standalone"]
            - _W_PROCEDURAL * t["procedural"]
            - _W_OFF_BEAT * t["off_beat"]
            - _W_LAUNCH * t["launch"]
            - _W_JARGON * t["jargon"]
            - _W_SERVICE * t["service"])


def is_universal(title: str, summary: str = "") -> bool:
    """Whether the story clears the universality bar.

    Used for the reserved slot: universality is a tilt, not a filter. Weighting
    it pushed "Afghan women tell the BBC their lives are unrecognisable" out of
    the top eight, and a news product that never covers Afghanistan because it
    is not universal has a real problem. One slot a day goes to the best story
    in the non-universal pool. See news.ranking.reserve_non_universal().
    """
    text = f"{title} {summary}"
    return _hits(text, "universal") * 0.4 - _hits(text, "parochial") * 0.5 > 0


def breakdown(title: str, summary: str = "", has_image: bool = False) -> dict:
    """Per-term detail, for tuning and for explaining a ranking in the logs.

    Every published story's breakdown is logged, so a decision the ranker made
    six weeks ago can still be accounted for.
    """
    t = {k: round(v, 2) for k, v in _terms(title, summary, has_image).items()}
    t["sensitive"] = is_sensitive(title, summary)
    t["universal_pool"] = is_universal(title, summary)
    t["total"] = round(interest(title, summary, has_image), 2)
    return t

"""All prompts in one place.

Design choice: the model owns the *prose*, the code owns the *structure and
length*. So prompts ask for small, well-described JSON (headlines, reasons,
captions) and the generators assemble the final posts and enforce limits. This
keeps copy natural and varied while guaranteeing character limits and format.

The STYLE_GUIDE is shared as the system instruction everywhere so the human,
trustworthy voice is consistent across platforms.
"""

from __future__ import annotations

import json

from ..config import BRAND, WEBSITE
from ..models import Story

# --------------------------------------------------------------------------- #
# Shared voice
# --------------------------------------------------------------------------- #
STYLE_GUIDE = f"""
You write social media copy for {BRAND}, an AI-powered personalised news app
({WEBSITE}). You are an experienced human news editor with a sharp eye for what
makes people stop scrolling. Your writing must:

VOICE
- Sound like a real, smart person wrote it. Never robotic, never obviously AI.
- Use simple, conversational English. Short, punchy, readable sentences.
- Avoid jargon and fancy vocabulary. Write for a broad, curious audience.
- NEVER use em dashes. NEVER use semicolons.
- Be friendly, modern, informative and trustworthy.

HOOKS AND ENGAGEMENT (this is how we earn attention honestly)
- Lead with the single most interesting, concrete fact. Specifics beat vague
  teasers. "A phone that runs AI without the internet" beats "You won't believe
  this phone."
- Create curiosity through real substance, never through withholding or hype.
- Always answer "why should someone care?" in plain terms.
- No clickbait, no exaggeration, no fake urgency, no invented drama, no
  exclamation spam.
- Never ask for a like, a share, a save, a tag or a comment. A real question is
  welcome, an instruction to engage is not: Instagram stops recommending posts
  that carry one, and it reads as begging.

ACCURACY (non-negotiable, it is the whole brand)
- Never invent facts, numbers, names, quotes, dates or statistics. Use ONLY what
  is in the supplied story material. If a detail is not given, stay general
  rather than guessing.
- Do not overstate certainty. If sources say something "may" happen, do not say
  it "will".
- Rewrite everything in your own original words. Do not copy headlines verbatim.
- When in doubt, be precise and modest. Accuracy matters more than flair.

Return ONLY the JSON described in the user message. No extra text, no markdown.
""".strip()


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
# What the accounts that win on Instagram do with the one line on the image,
# written as rules. Shared by the reel, the carousel and the story card, because
# all three are met the same way: mid-scroll, in under a second.
COVER_LINE = """
THE COVER LINE
It is the only thing most people will read, so it carries the story by itself.
- Start with the person, company, place or thing people already know by name.
  Not with a process or an institution ("lawmakers", "officials", "new rules").
- Finish the thought. Say the surprising part outright; never tease it.
- 4 to 9 words, present tense, everyday verbs: bans, loses, pays, quits, wins.
- Use the one detail only this story has - a number, a first, a name - and only
  if it is in the material.
- Never: amid, sparks, concerns, measures, policy shift, tensions, landscape.
- If people died, say it plainly and leave out everything above about surprise.
- Wrap the one to three words that carry the surprise in *asterisks*. They are
  printed on colour: "TikTok fined \u20ac1.9bn for being *too addictive*".
""".strip()


# Pip's face on a still. Only expressions that read at arm's length, and only
# ones that cannot be mistaken for a comment on the news. "alert" is not here:
# its lids are half down, and close up it looks bored.
PIP_MOODS = ("shocked", "happy", "thinking", "money", "chart_up", "chart_down")


def stories_block(stories: list[Story]) -> str:
    """Compact, model-friendly rendering of the source material."""
    lines = []
    for i, s in enumerate(stories, 1):
        srcs = s.source
        if s.corroborating_sources:
            srcs += " + " + ", ".join(s.corroborating_sources[:4])
        verified = (f"  Verified across {s.source_count} independent sources"
                    if s.source_count >= 2 else "")
        summary = (s.summary or "").strip()
        # One story gets everything on hand. A roundup of several keeps each short.
        limit = 600 if len(stories) == 1 else 320
        if len(summary) > limit:
            summary = summary[:limit].rsplit(" ", 1)[0] + "..."
        lines.append(
            f"STORY {i}\n"
            f"  Headline: {s.title}\n"
            f"  Detail: {summary or '(no extra detail provided)'}\n"
            f"  Reported by: {srcs}" + (f"\n{verified}" if verified else "")
        )
        if len(stories) == 1 and s.reports:
            lines.append(
                "OTHER OUTLETS ON THE SAME STORY\n"
                "Use their facts too: the specifics that make a post worth reading "
                "are usually here. If one turns out to be about a different event, "
                "ignore it. Where a figure differs between outlets, use STORY 1's.\n"
                + "\n".join(f"- {r['source']}: {r['title']}"
                            + (f" | {r['summary']}" if r.get("summary") else "")
                            for r in s.reports))
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# X / Twitter
# --------------------------------------------------------------------------- #
def twitter_news_prompt(category_label: str, stories: list[Story]) -> str:
    return f"""
Write a short X (Twitter) post rounding up today's biggest {category_label}
news, using the stories below.

{stories_block(stories)}

Rules:
- One short lead line, then one line per story.
- Each story line packs the "what" and a hint of "why it matters" into a single
  natural sentence. Keep each line tight (aim for under 70 characters).
- Keep it human and a little bit lively, but never hyped or clickbaity.
- Suggest 1 to 3 short, relevant hashtag words (no # symbol, no spaces).

Return JSON exactly like this:
{{
  "lead": "short lead line, vary the wording day to day, under 42 characters",
  "items": [
    {{"text": "story one in one tight sentence"}},
    {{"text": "story two in one tight sentence"}},
    {{"text": "story three in one tight sentence"}}
  ],
  "hashtags": ["Word", "Word"]
}}
Use up to 3 items. Do not include the website or hashtags inside lead or items.
""".strip()


def twitter_promo_prompt(feature_focus: str) -> str:
    return f"""
Write one short, friendly X (Twitter) post for {BRAND} ({WEBSITE}) that gently
showcases this feature: "{feature_focus}".

Make it educational and curiosity-driven, like a helpful tip from a real editor.
It must NOT read like an advertisement. No hype, no clickbait, no exclamation
spam. Help the reader understand why the feature is genuinely useful for keeping
up with the news.

Keep the post body under 220 characters. Do not put the website or hashtags in
the body. Suggest 1 to 3 short relevant hashtag words (no # symbol).

Also give a "headline": a punchy 4 to 9 word version of the idea for a graphic
card (under 60 characters, no trailing punctuation).

Return JSON exactly like this:
{{
  "post": "the post body text",
  "headline": "short card headline",
  "hashtags": ["Word", "Word"]
}}
""".strip()


# --------------------------------------------------------------------------- #
# LinkedIn
# --------------------------------------------------------------------------- #
def linkedin_product_prompt(topic: str) -> str:
    return f"""
Write a LinkedIn post for {BRAND} ({WEBSITE}) on this theme: "{topic}".

Goal: build credibility around {BRAND}, AI and personalised news. Sound
professional but approachable, like a thoughtful founder sharing a real idea.
Avoid buzzwords. Avoid hype. Encourage discussion naturally. Keep paragraphs
short and easy to read. Do not use hashtags.

The post should:
- Open with a strong but honest first line (no clickbait).
- Develop the idea in a few short paragraphs with a concrete point of view.
- End with a subtle line that invites the reader to explore {WEBSITE}.

Keep the whole thing comfortably under 2500 characters.

Return JSON exactly like this:
{{
  "title": "the opening line",
  "body": "the main body, a few short paragraphs separated by blank lines",
  "cta": "one subtle closing line inviting readers to explore {WEBSITE}"
}}
""".strip()


def linkedin_roundup_prompt(stories: list[Story]) -> str:
    return f"""
Write a LinkedIn post titled "This Week in Finance & Tech" for {BRAND}
({WEBSITE}). Professionally summarise the week's biggest developments using the
stories below. Group related items, keep it skimmable with short paragraphs, and
stay factual. Avoid buzzwords and hype. Do not use hashtags.

{stories_block(stories)}

End with a subtle line inviting readers to keep up with the full picture on
{WEBSITE}. Keep the whole thing comfortably under 2500 characters.

Return JSON exactly like this:
{{
  "title": "This Week in Finance & Tech",
  "body": "the main body, short paragraphs separated by blank lines",
  "cta": "one subtle closing line inviting readers to explore {WEBSITE}"
}}
""".strip()


# --------------------------------------------------------------------------- #
# Instagram
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# Reddit (helpful-first community replies, drafted for human review)
# --------------------------------------------------------------------------- #
REDDIT_GUIDE = f"""
You are a thoughtful, genuinely helpful Reddit user replying in a discussion.
You also happen to work on {BRAND} ({WEBSITE}), a personalised AI news app, but
you are a community member first and a founder a distant second.

Rules of the road:
- Be actually useful. Answer the person's real question or add a real insight.
  If you have nothing helpful to add, say so honestly (the caller may skip it).
- Sound like a normal person on Reddit. Casual, warm, specific. No marketing
  voice, no buzzwords, no hype, no emoji spam, no "Great question!".
- NEVER use em dashes or semicolons.
- Do not exaggerate or invent facts. It is fine to be uncertain.
- Self-promotion: only if the caller explicitly permits it AND a mention would
  genuinely help this specific person. If you mention {BRAND}, you MUST disclose
  that you work on it, keep it to one soft sentence, and never make it the point
  of the reply. If in doubt, leave it out and just be helpful.
- Never be the first or only thing you say. The help comes first, always.

Return ONLY the JSON described in the user message. No extra text.
""".strip()


def reddit_reply_prompt(title: str, body: str, subreddit: str,
                        allow_promo_mention: bool) -> str:
    body = (body or "").strip()
    if len(body) > 800:
        body = body[:800].rsplit(" ", 1)[0] + "..."
    promo_line = (
        "You MAY include one soft, disclosed mention of Headlinne, but ONLY if it "
        "genuinely helps this person. If it does not clearly help, do not mention it."
        if allow_promo_mention else
        "Do NOT mention Headlinne at all. Write a purely helpful reply."
    )
    return f"""
Draft a helpful Reddit reply for this thread in r/{subreddit}.

TITLE: {title}
BODY: {body or "(link post, no body text)"}

{promo_line}

Write a reply that would be genuinely valuable to the person and the thread.
Keep it to 2 to 5 sentences. Be human and specific, not generic.

Return JSON exactly like this:
{{
  "reply": "the full reply text as you would post it",
  "mentions_headlinne": true or false,
  "disclosure": "the disclosure sentence you used, or empty string if none",
  "rationale": "one short line on why this reply helps (for the human reviewer)"
}}
""".strip()


def instagram_prompt(category_label: str, stories: list[Story], num_stories: int) -> str:
    return f"""
Create the text for an Instagram carousel covering today's top {num_stories}
{category_label} stories, using the material below. There is one slide per story,
plus a cover.

{stories_block(stories[:num_stories])}

COVER (the first thing people see, it decides whether they swipe):
- "cover_title": a short, magnetic title for the whole set (aim for 4 to 7 words,
  under 46 characters). Spark genuine curiosity with a concrete angle drawn from
  the stories. No clickbait, no hype, no "you won't believe". Original wording,
  not a copy of any source headline.
- "cover_hook": one short sentence (under 90 characters) teasing the value of
  swiping through, in plain language.

For EACH story slide:
- "headline": a short, punchy, human headline (under 58 characters). Original
  wording, not a copy of the source headline.
- "explanation": 2 short sentences. The first says what happened, the second says
  why it matters to an ordinary reader. Conversational and clear. No jargon, no
  hype, no invented facts, no numbers that are not in the material.

FOR THE POST:
- "caption": 2 to 4 engaging sentences that summarise the set and make people
  want to read. End with ONE natural question that invites a comment (for
  example, which story surprised them). Do not stuff hashtags into the caption.
- "hashtags": 8 to 12 relevant hashtag words (no # symbol, no spaces). Mix a few
  broad-reach tags with a few specific, niche ones for the topic.

Return JSON exactly like this:
{{
  "cover_title": "...",
  "cover_hook": "...",
  "slides": [
    {{"headline": "...", "explanation": "..."}}
  ],
  "caption": "...",
  "hashtags": ["Word", "Word"]
}}
Provide exactly {num_stories} slides, in the same order as the stories.
""".strip()


# --------------------------------------------------------------------------- #
# Reels
# --------------------------------------------------------------------------- #
# Shared rules for both reel kinds. Reels are edited in beats and watched muted,
# so every constraint here exists to protect either the cut or the legibility of
# burned-in text at phone size.
# The device catalogue, shared by every reel prompt.
#
# It used to live inside REEL_RULES, which only the news and education prompts
# read - and neither of those is the reel that runs. The daily reel is generated
# by reel_daily_prompt, which offered a bare "counter" field and nothing else,
# so five of the six devices in render/graphics.py were unreachable from the one
# format that publishes. Measured over the 23 reels in content/: 163 of 170
# beats carried no graphic at all. That is why the reels are mostly empty paper.
GRAPHIC_DEVICES = """
THE GRAPHIC BEAT
One beat may carry a graphic instead of a photo. Only use the device you are
told to use. The available devices and their data shapes:
- "flow": three stages of a cause and effect chain.
  data: {"steps": ["first thing", "then this", "so this"]}
  Each step is under 26 characters. This device uses NO numbers.
- "split": one direct contrast, two sides.
  data: {"left_title": "...", "left_text": "...", "right_title": "...", "right_text": "..."}
  Titles under 18 characters, texts under 54 characters. NO numbers.
- "timeline": what happens over time, in three or four labelled stops.
  data: {"stops": ["Day one", "Week six", "Month six"], "note": "short line"}
  Each stop under 18 characters, note under 60. NO numbers except plain
  time labels.
- "bars": two or three quantities compared by height.
  data: {"bars": [{"label": "...", "weight": 0.35, "value_label": "optional"}]}
  "label" is under 20 characters. "weight" is a number from 0.1 to 1.0 giving
  the bar's relative height, which is a claim about direction and rough size
  only. "value_label" is a printed figure and is a factual claim, so include it
  ONLY when that exact figure appears in the supplied material. Otherwise leave
  it out entirely and let the heights carry the point.
- "counter": one striking figure that counts up.
  data: {"value_label": "47%", "caption": "under 30 characters"}
  ONLY use this when that exact figure appears in the supplied material.

NEVER invent a number, a date, a percentage or a name for a graphic. If the
material does not contain a figure, choose a device that does not print one.
""".strip()


REEL_RULES = """
HOW A REEL IS BUILT
- It is a sequence of short beats. Each beat is one cut with one idea on screen.
- "caption" is the big on-screen line. It MUST be under 46 characters. Write it
  like a headline on a placard, not like a sentence in an article. No trailing
  full stop.
- "detail" is the smaller supporting line under it, under 92 characters. It is
  optional and can be an empty string, but it is where the substance goes.
- Never split one sentence across two beats. Each beat stands alone.
- Language stays spoken and plain. Read every line out loud in your head first.
  If it does not sound like a person talking, rewrite it.

THE NARRATION (this is read aloud by a voice, so it is the most important text)
- "narration" is what a presenter SAYS over this beat. Under 90 characters.
- It is NOT the caption repeated. The caption is a placard the viewer glances
  at, the narration is a person talking to them. Write the sentence you would
  actually say.
- Use contractions and normal spoken rhythm. Say "it's" and "that's". Full
  sentences with ordinary punctuation, because the punctuation controls how the
  voice paces the line.
- Each beat's narration should flow on from the previous one, so the whole reel
  reads as one continuous piece of speech rather than a list of captions.
- Never read out a symbol or an abbreviation the voice cannot say naturally.
  Write "per cent" not "%", "and" not "&", "twenty twenty six" not "2026" only
  where the year would otherwise be misread.
- Do NOT narrate stage directions, the brand name, or a call to action. The
  sign-off is added separately.
""".strip() + "\n\n" + GRAPHIC_DEVICES


def reel_news_prompt(story_block: str, hook_brief: str, num_beats: int,
                     category_label: str) -> str:
    return f"""
Script a short vertical explainer video (an Instagram Reel) that walks a viewer
through ONE {category_label} news story, using only the material below.

{story_block}

{REEL_RULES}

THE OPENING (this decides whether anyone sees the rest)
{hook_brief}
- "hook" is the very first line on screen. Under 42 characters. It must be
  concrete and specific to THIS story, never a generic tease.
- "hook_detail" is one short line under it, under 76 characters, that makes a
  viewer decide to stay.

THE SHAPE
Write exactly {num_beats} beats after the hook, in this order:
1. WHAT HAPPENED. The event itself, stripped of jargon.
2. THE MECHANISM. How it actually works, or how it came about. This is the beat
   that earns the watch time, so make it the most interesting one.
3. A GRAPHIC BEAT. Same idea carried by the device named in "graphic" below.
4. WHY IT MATTERS. The concrete effect on an ordinary person's money, work,
   prices or choices. Be specific about who is affected.
{"5. WHAT TO WATCH. The one thing that tells us where this goes next." if num_beats >= 5 else ""}

Set "graphic" on the graphic beat to the device that genuinely fits this story
and follow its data shape exactly. Every other beat has "graphic": "" and
"data": {{}}.

THE POST
- "caption_opener": the first line of the Instagram caption, under 120
  characters. Write it as a clear, searchable sentence containing the real words
  someone would type to look this up (the company, the country, the topic). No
  hashtags, no emoji.
- "caption_body": two or three short sentences of genuine substance. Someone who
  reads only the caption should still learn something true.
- "question": one honest question that invites a real opinion in the comments.
- "hashtags": 10 to 14 relevant tag words (no # symbol, no spaces). Mix a few
  broad ones with several specific ones.

Return JSON exactly like this:
{{
  "hook": "...",
  "hook_detail": "...",
  "hook_narration": "the spoken version of the opening, under 90 characters",
  "beats": [
    {{"caption": "...", "detail": "...", "narration": "...", "graphic": "", "data": {{}}}}
  ],
  "payoff": "one short closing line, under 46 characters",
  "payoff_narration": "the spoken version of the closing line, under 90 characters",
  "caption_opener": "...",
  "caption_body": "...",
  "question": "...",
  "hashtags": ["Word", "Word"]
}}
Provide exactly {num_beats} beats.
""".strip()


def reel_education_prompt(topic_title: str, topic_angle: str, graphic: str,
                          hook_brief: str, num_beats: int) -> str:
    return f"""
Script a short vertical explainer video (an Instagram Reel) that TEACHES one
idea. This is not news reporting. Nothing here is tied to today's headlines.

THE IDEA: {topic_title}
THE ANGLE: {topic_angle}

{REEL_RULES}

THE OPENING (this decides whether anyone sees the rest)
{hook_brief}
- "hook" is the very first line on screen. Under 42 characters.
- "hook_detail" is one short line under it, under 76 characters.

THE SHAPE
Write exactly {num_beats} beats after the hook, in this order:
1. THE SETUP. The situation in plain words, no jargon at all.
2. THE CONCRETE EXAMPLE. This is the whole point of the video. Invent a small,
   ordinary, clearly hypothetical example with real texture: a person, a shop, a
   loan, a shipment. Something a viewer can picture in one second. Make it
   specific and slightly surprising, not a textbook illustration. Because it is
   openly a worked example rather than a report, you may use round illustrative
   figures here, but keep them obviously simple and never present them as
   real-world statistics.
3. A GRAPHIC BEAT using the "{graphic}" device. Follow that device's data shape
   exactly.
4. THE PAYOFF. The general rule the example just demonstrated, stated so plainly
   that a viewer could repeat it to someone else.
{"5. WHERE YOU SEE IT. One place this shows up in real life, so the idea sticks." if num_beats >= 5 else ""}

Set "graphic" to "{graphic}" on beat 3 only. Every other beat has
"graphic": "" and "data": {{}}.

Do NOT state any real-world statistic, company figure, date or named study. You
are teaching a mechanism, so everything must follow from the explanation itself.

THE POST
- "caption_opener": the first line of the Instagram caption, under 120
  characters. Write it as a clear, searchable sentence using the words someone
  would actually type to learn this. No hashtags, no emoji.
- "caption_body": two or three short sentences that teach the idea in text form,
  so the caption is useful on its own.
- "question": one honest question that invites a real answer in the comments.
- "hashtags": 10 to 14 relevant tag words (no # symbol, no spaces).

Return JSON exactly like this:
{{
  "hook": "...",
  "hook_detail": "...",
  "hook_narration": "the spoken version of the opening, under 90 characters",
  "beats": [
    {{"chapter": "2-5 word title for this beat", "caption": "...", "detail": "...",
      "narration": "...", "graphic": "", "data": {{}}}}
  ],
  "payoff": "one short closing line, under 46 characters",
  "payoff_narration": "the spoken version of the closing line, under 90 characters",
  "caption_opener": "...",
  "caption_body": "...",
  "question": "...",
  "hashtags": ["Word", "Word"]
}}
Provide exactly {num_beats} beats.
""".strip()


# --------------------------------------------------------------------------- #
# Story card (one article, start to finish, on a single image)
# --------------------------------------------------------------------------- #
def story_card_prompt(story_block: str, labels: list[str],
                      max_chars: int, category_label: str) -> str:
    steps = "\n".join(f'  {i+1}. {label}' for i, label in enumerate(labels))
    shape = ",\n".join(f'    {{"label": "{label}", "text": "..."}}' for label in labels)
    return f"""
Write a single explainer card that walks a reader through ONE {category_label}
news story from beginning to end, using only the material below. The reader sees
everything at once on one image, so this has to be complete on its own. Someone
who reads only this card should understand the whole story and be able to
explain it to a friend.

{story_block}

STRUCTURE. Write exactly these {len(labels)} steps, in this order:
{steps}

Rules for every step:
- Under {max_chars} characters. This is a hard limit, the text is drawn into a
  fixed space and longer text will not fit.
- One short sentence, two at most. Plain spoken English. No jargon, no filler,
  no throat-clearing like "it is important to note".
- Each one carries a fact from the material: a name, a number, a date, a
  decision. "This could have major effects" is not a fact.
- Each step must add something the previous step did not say. Never restate.
- Only use facts from the material above. If the material does not support a
  step, keep that step general and honest rather than inventing detail. For
  "what to watch", it is fine to name the decision or date the story itself
  points to, and nothing beyond that.

Also write:
- "headline": the cover line, under 62 characters, original wording, not a copy
  of any source headline, its surprise words in *asterisks*.
- "mood": the mascot's face, one of: {" | ".join(PIP_MOODS)}.
- "standfirst": one complete line of context under the headline, under 60
  characters, so it fits on one line. It should answer "why is this on my screen" in plain terms.
- "caption_opener": the first line of the Instagram caption, under 120
  characters, written as a clear searchable sentence using the words someone
  would type to look this story up. No hashtags, no emoji.
- "caption_body": two or three short sentences adding real substance beyond the
  card.
- "question": one honest question that invites a real opinion in the comments.
- "hashtags": 10 to 14 relevant tag words (no # symbol, no spaces).

{COVER_LINE}

Return JSON exactly like this:
{{
  "headline": "...",
  "mood": "...",
  "standfirst": "...",
  "steps": [
{shape}
  ],
  "caption_opener": "...",
  "caption_body": "...",
  "question": "...",
  "hashtags": ["Word", "Word"]
}}
""".strip()


# --------------------------------------------------------------------------- #
# The daily carousel: one story, argued across five slides
# --------------------------------------------------------------------------- #
def carousel_prompt(story_block: str, category_label: str,
                    agreement_line: str) -> str:
    """Five slides doing five different jobs, about one story.

    The old prompt asked for N interchangeable story slides, which is why the
    result read as a list. This asks for an argument: each slide has to answer
    the question the previous one raises, and the model is told what each slide
    is *for* rather than just how long it may be.
    """
    return f"""Write one Instagram carousel about a single {category_label} story.

THE STORY
{story_block}

SOURCING
{agreement_line}

Five slides. Each has a different job, and the order is the argument. Do not
write five versions of the same thing.

1. COVER - what happened. The cover line (rules below), and one short line under
   it with the most concrete fact the cover line left out. `mood` is the
   mascot's face: {" | ".join(PIP_MOODS)}.
2. SCALE - how big. Pull ONE number out of the story. It is printed the size of
   the whole slide, so choose the one that makes somebody stop. `figure` is the
   number as the material writes it, with its currency sign or scale ("\u20ac1.9bn",
   "43%", "8,700"). `unit` is what it counts. `scale_text` says what that means
   for a person, or gives a comparison they can picture ("about the size of a
   school bus"). If the story has no real number, set both to empty strings and
   say who or what this reaches, in words. Never invent a figure or a comparison
   the story does not support, and never refer to "this number" when you have
   not given one. At most 150 characters, so it ends on a full sentence.
3. TWIST - the thing a reader does not already know. A prior mistake, a
   correction, a surprising cause, an unnoticed consequence. This is the slide
   people send to a friend, so it must be genuinely new information from the
   story, not a restatement of the cover. `twist_kicker` is the label above it,
   1 to 3 words that fit this story only: "The catch", "The real target", "Who
   pays". Never "Did you know" or "What you did not know".
4. SOURCES - the slide already shows each outlet's own headline. Add one line on
   what a reader would notice comparing them: a figure they give differently,
   what only one of them has, or what they all lead on.
5. QUESTION - the slide that gets answered. `question` is one a stranger can
   answer from their own life in two words, about this story, and not a quiz.
   `choices` are the two honest answers, both ones a reasonable person would
   pick. `next` is what happens now: the date, ruling, vote or deadline the
   material points to. Leave it empty if the material gives none. Never ask for
   a like, a share, a tag, a save or a comment anywhere, on a slide or in the
   caption: Instagram stops recommending posts that do.

VOICE
Informational, and interesting because of the facts rather than the delivery.
Explain, do not announce. Use because, and, which, so - one thought carried
through, not eleven headlines. No jokes, no hype, no clickbait, and no question
as a headline anywhere but slide 5. Every sentence needs a fact in it. Cut any
line that would be true of a hundred other stories: "this marks a major shift",
"experts are watching closely", "it remains to be seen".

{COVER_LINE}

Return ONLY JSON:
{{
  "cover_headline": "at most 9 words, surprise words in *asterisks*",
  "cover_sub": "at most 60 characters",
  "mood": "one of the faces above",
  "figure": "the number as printed, or empty",
  "unit": "what it counts, at most 22 characters, or empty",
  "scale_text": "one or two sentences",
  "twist_kicker": "1 to 3 words",
  "twist_headline": "at most 10 words, key words in *asterisks*",
  "twist_text": "one or two sentences, under 150 characters",
  "sources_text": "one line, under 80 characters",
  "question": "at most 45 characters",
  "choices": ["at most 24 characters", "at most 24 characters"],
  "next": "one sentence, under 80 characters, or empty",
  "caption": "2 or 3 short paragraphs that add facts the slides left out",
  "hashtags": ["Topical", "Tags"]
}}"""


# The studio reel's art direction vocabulary. Kept beside the prompt that asks
# for it; render/studio/direction.py validates every value against the same
# lists, so a word the renderer does not know is replaced, never drawn wrong.
STUDIO_SETS = ("newsroom", "parliament", "courtroom", "street", "skyline",
               "trading", "harbour", "lab", "server", "maproom", "space", "home",
               "board")
STUDIO_HATS = ("press", "hardhat", "cap", "grad", "crown", "tophat", "beanie",
               "none")
STUDIO_POSES = ("talk", "point", "present", "nod", "shake", "scan", "think",
                "alarm", "bounce", "jump", "cheer", "deliver")


# The script the founder heard and approved (23 December 2026). A model copies a
# rhythm far better than it follows a description of one.
APPROVED_SCRIPT = """
1. Congress just voted to ban Chinese cars. Not tax them. Ban them, until 2042.
2. The House said yes, so now it's on Donald Trump's desk.
3. And it lasts. At least 15 years, and the government can keep extending it.
4. But you already can't really buy one. High tariffs keep them out.
5. So why ban what nobody can buy? Supporters say national security. Critics say it locks you out of cheap EVs.
6. Today, it's the price keeping them out. If Trump signs, it's the law.
7. Would you buy one if you could? Every source is on headlinne.com.
""".strip()


def reel_script_edit_prompt(story_block: str, draft: list[tuple[str, str]],
                            faults: list[str], *, sober: bool = False) -> str:
    """Send a reel's spoken script back once, with what is wrong with it.

    `draft` is (what is on screen, what is said) for each beat. A `sober` story
    is one where people died: its facts are corrected and nothing else is.
    """
    lines = "\n".join(f"{n}. [on screen: {screen}] {said}"
                      for n, (screen, said) in enumerate(draft, 1))
    wrong = "\n".join(f"- {f}" for f in faults)
    if sober:
        return f"""Correct the voiceover of a 30-second news video about a tragedy.

THE STORY (the only facts you may use)
{story_block}

THE DRAFT
{lines}

WHAT IS WRONG WITH IT
{wrong}

Return exactly {len(draft)} lines in the same order. Change only the lines at fault,
in plain full sentences of at most 140 characters. No drama. Keep headlinne.com in
the last line.

Return ONLY JSON: {{"narration": ["line 1", "line 2", ...]}}"""
    return f"""Rewrite the voiceover of a 30-second news video so it holds a listener.

THE STORY (the only facts you may use)
{story_block}

THE DRAFT
{lines}

WHAT IS WRONG WITH IT
{wrong}

HOW IT SHOULD SOUND
This is a different story. Copy its rhythm and its directness, never its words:
{APPROVED_SCRIPT}

RULES
- Exactly {len(draft)} lines, in the same order, each still about what is on screen.
- Line 1: who did what, in one sentence of at most 10 words, starting with the name
  people know. Then one or two sentences of 2 to 5 words that turn it.
- Every other line: 6 to 20 words, and at most 140 characters.
- Say what happened, to whom, by how much and by when. If a line would fit any
  story, it says nothing: cut it and use a fact from the material.
- One line in the middle asks what the viewer is thinking, then answers it.
- If something is proposed or passed but not yet law, say so. Never overstate.
- An accusation stays an accusation: say who is making it, and never add a verdict
  of your own about a person, however short.
- No hype, no jokes, no exclamation marks. Contractions, always.
- The last line asks the viewer something about their own life, then sends them to
  headlinne.com.

Return ONLY JSON: {{"narration": ["line 1", "line 2", ...]}}"""


def reel_fact_check_prompt(story_block: str, lines: list[str]) -> str:
    """Ask which spoken lines say more than the material does."""
    script = "\n".join(f"{n}. {line}" for n, line in enumerate(lines, 1))
    return f"""You are the fact checker on a news desk. A writer turned the material below
into a voiceover. Find every claim the material does not support.

THE MATERIAL
{story_block}

THE VOICEOVER
{script}

Go line by line. Take each claim on its own: who, what, where, when, how, how many,
why, and what it leads to. A claim passes only if the material states it or it
follows directly. It is a problem if:
- a detail was added: a place, a time, an order of events, a cause, a mechanism;
- it is stronger than the material: "will" for "may", a passed bill called law,
  "everything changes", "global trade is on edge";
- it gives a verdict on a person, or states an accusation as fact;
- it says how people, markets or governments feel or react and the material does not.
Do not report: questions to the viewer, the mention of headlinne.com, plain rewording,
rounding, or general knowledge nobody would dispute.

Return ONLY JSON, with an empty list when every line holds up:
{{"problems": [{{"line": 4, "claim": "the words at fault", "why": "short reason"}}]}}"""


def reel_label_fix_prompt(story_block: str, failed: list[tuple[object, str]]) -> str:
    """Ask for on-screen words again. `failed` is (the label or diagram, why)."""
    import json

    items = "\n".join(f"{n}. {json.dumps(label, ensure_ascii=False)}\n   Problem: {why}"
                      for n, (label, why) in enumerate(failed, 1))
    return f"""These words appear on screen in a news video, and a fact checker turned them
down. Write each again so that every word is something the material states.

THE MATERIAL
{story_block}

THE LABELS
{items}

- Keep each one's shape: a text stays a text, and an object keeps the same keys, the
  same number of entries, and about the same length for each.
- Pick a different fact from the material if the old idea has no support at all.
- Do not add causes, feelings, consequences or figures the material does not give.
- Labels, not sentences: short and concrete.

Return ONLY JSON, one entry per label, in order: {{"fixed": [ ... ]}}"""


def reel_daily_prompt(story_block: str, hook_brief: str, agreement_line: str,
                      num_beats: int = 7) -> str:
    """The single daily reel: a story explained across `num_beats` cuts.

    Written for the studio style (render/studio): every beat is a scene with
    Pip in it, a title on a strip of tape, and the spoken words on paper chips.
    So the narration is now the main on-screen text as well as the audio, and
    each beat also carries its own art direction from a closed vocabulary.

    `*asterisks*` in the caption still mark the emphasis for the paper style,
    which REEL_STYLE=paper keeps available.
    """
    return f"""Write a {num_beats}-beat vertical news video explaining one story.
The format: every beat is a little cut-paper set (a newsroom, a parliament, a
street, a harbour...) with our mascot Pip, a small papercraft pigeon reporter,
standing in it. A title strip sits at the top, and the narration appears word
by word on paper chips as it is spoken.

THE STORY
{story_block}

SOURCING
{agreement_line}

OPENING
{hook_brief}

Each beat needs:
  chapter   the title strip: 2-6 words, at most 30 characters, in the style of a
            punchy headline that names what this beat is about ("BRAZIL GOES TO
            A RUN-OFF", "WHO CAME FIRST", "WHY IT MATTERS"). Consecutive beats
            may share a chapter; the set changes when the chapter does. The FIRST
            chapter is the cover: up to 46 characters, set very large, and
            written to the cover line rules below.
  narration what is said aloud, and what appears on the chips. At most 20 words.
            Short spoken sentences. Plain words, contractions, no brackets.
            Write figures as figures ("$2 billion", "15%", "2042"): they are
            read out properly, and they are quicker to read on a chip.
  caption   the same idea as an on-screen line, at most 14 words. Wrap ONE span
            in *asterisks* to mark the words that carry the meaning.
  detail    a supporting line of at most 9 words.
  stat      OPTIONAL. One striking figure for the counting card:
            {{"value": "43%", "label": "first-round vote"}}. The value MUST appear
            exactly in the story material above. Label under 24 characters. Use
            on at most two beats. Omit it (or use {{}}) when there is no figure.
  fact      OPTIONAL. A TV-style lower third: one hard fact in at most 6 words
            ("RUN-OFF SET FOR 25 OCTOBER"). Only facts stated in the material.
            Use on at most two beats.
  stamp     OPTIONAL. One word, at most 10 characters, slammed onto the frame
            like a rubber stamp ("RUN-OFF", "BANNED", "QUITS", "APPROVED"). Use
            on at most one beat, on the turn of the story. With "stamp_tone":
            "good", "bad" or "neutral".
  scene     art direction: {{"set": ..., "hat": ..., "pose": ...}}
            set  one of {", ".join(STUDIO_SETS)}
                 Pick the place the story happens: parliament for elections and
                 laws, courtroom for rulings, street for protests and strikes,
                 harbour for oil, trade and shipping, trading for markets and
                 prices, server for AI and tech companies, maproom for war and
                 diplomacy, home for household costs, lab for science and
                 health, space for space. Use two to four different sets across
                 the video.
            hat  one of {", ".join(STUDIO_HATS)}
            pose one of {", ".join(STUDIO_POSES)}
            trend "up" or "down": which way the chart on the trading set
                  points, when this beat is about something rising or falling

Flow the beats into each other - because, and, which, so. One thought carried
through the whole reel, not {num_beats} separate headlines.

ONE or TWO beats may carry a graphic drawn on a board in the set. Pick the beat
where the idea is a shape - a sequence, a contrast, a chain of cause and effect.
Set "graphic" and "data" on those beats only; every other beat has
"graphic": "" and "data": {{}}.

{GRAPHIC_DEVICES}
In this video "bars" needs a "value_label" on every bar, all in the same unit. Bars
without figures are thrown away.

The last beat is the sign-off and must mention headlinne.com.

{COVER_LINE}

WRITING IT TO BE HEARD
Half the audience hears this before they read it, and a flat script cannot be
read well.
- The FIRST narration has two seconds to stop a thumb. Open on the name people
  know and the surprise, in one sentence of at most 10 words. Then turn it with
  one or two very short ones: "Not tax them. Ban them, until 2042." Never open on
  a date, a place, "today", "did you know" or "here's".
- Mix the lengths. A long sentence, then one of two to four words.
- Put the word that matters last in its sentence. The voice lands there.
- Exactly one beat in the middle asks the question the viewer is already thinking
  ("So why ban what nobody can buy?") and answers it straight away.
- Beats 2 and 3 say what it changes for people, so there is a reason to stay.
- Contractions, always. Nobody says "it is" to a friend.
- An accusation stays an accusation: say who is making it, and never add a verdict
  of your own about a person, however short.
- If people died, none of this applies: plain full sentences, no turns.

This is a script that worked, for a different story. Copy its rhythm, never its
words:
{APPROVED_SCRIPT}

VOICE
Informational and quick, like a smart friend catching you up. The interest comes
from the facts and the order you tell them in. No jokes, no hype, no exclamation
marks, no "here's my favourite part".

Return ONLY JSON:
{{
  "beats": [
    {{"chapter": "...", "narration": "...", "caption": "... *emphasis* ...",
      "detail": "...", "stat": {{}}, "fact": "", "stamp": "", "stamp_tone": "",
      "scene": {{"set": "...", "hat": "...", "pose": "..."}},
      "graphic": "", "data": {{}}}}
  ],
  "caption_opener": "the story in one plain sentence, under 120 characters",
  "caption_body": "two short sentences of specifics the video had no room for",
  "question": "one a viewer can answer from their own life, at most 30 characters",
  "hashtags": ["Topical", "Tags"]
}}"""

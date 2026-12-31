"""Reels on YouTube: the words around them, finding the channel, and two places
that never cost each other a post."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from headlinne import config, pipeline, storage
from headlinne.models import Reel, ReelBeat
from headlinne.publish import buffer as buf
from headlinne.publish import youtube

DAY = date(2026, 12, 31)


def _reel(caption="Meta was ordered to stop selling its smart glasses in Holland.",
          beat="", **extra) -> Reel:
    fields = dict(slot="reel_1", kind="news", category="World",
                  title="The outlet's own headline", hook="h",
                  beats=[ReelBeat(role="hook", caption=beat)] if beat else [],
                  caption=caption, hashtags=[], scheduled_time="")
    return Reel(**{**fields, **extra})


# -- words ------------------------------------------------------------------ #
def test_the_title_is_our_opening_sentence():
    assert youtube.title_for(_reel("The U.S. House voted 331 to 0 to tighten chip rules. "
                                   "It is on his desk.\n\nMore.")) == (
        "The U.S. House voted 331 to 0 to tighten chip rules")


def test_a_long_sentence_gives_way_to_the_opening_beat_then_the_headline():
    beat = "Trump defends his military strikes on Cuba."
    assert youtube.title_for(_reel("word " * 30, beat)) == beat[:-1]
    assert youtube.title_for(_reel("word " * 30, "It passed.")) == "The outlet's own headline"


def test_a_title_always_fits_and_never_has_what_youtube_refuses():
    title = youtube.title_for(_reel("word " * 30, title="<b>" + "headline " * 20))
    assert len(title) <= 100 and title.endswith("headline...")
    assert "<" not in title and ">" not in title


def test_the_description_keeps_the_tags_and_drops_the_instagram_parts():
    text = youtube.description_for(_reel(
        "Prices rose >5%.\n\nFollow @headlinnedotcom for a daily brief.\n\n#News",
        first_comment="#World #LearnOnInstagram #Economy"))
    assert text == ("Prices rose 5%.\n\nSubscribe for a daily brief.\n\n#News\n\n"
                    "#World #Economy")


# -- Buffer ----------------------------------------------------------------- #
class _Client(buf.BufferClient):
    def __init__(self, channels=()):
        super().__init__(token="x")
        self.channels, self.posts = list(channels), []

    def _graphql(self, query, variables):
        if "organizations" in query:
            return {"data": {"account": {"organizations": [{"id": "org"}]}}}
        if "channels(" in query:
            assert variables == {"input": {"organizationId": "org"}}
            return {"data": {"channels": self.channels}}
        self.posts.append(variables["input"])
        return {"data": {"createPost": {"post": {"id": "1"}}}}


def _channel(cid, service="youtube", **state):
    return {"id": cid, "service": service, "isDisconnected": False,
            "isLocked": False, **state}


def _secrets(monkeypatch, youtube_id=""):
    monkeypatch.setattr(buf, "SECRETS", SimpleNamespace(
        buffer_token="x", buffer_channel_youtube=youtube_id))


def test_a_short_goes_to_the_channel_buffer_has(monkeypatch):
    _secrets(monkeypatch)
    client = _Client([_channel("ig", "instagram"), _channel("yt")])
    client.post_youtube_short("http://v", "Title", "Words", "25")
    post, = client.posts
    assert post["channelId"] == "yt" and post["text"] == "Words"
    assert post["assets"] == [{"video": {"url": "http://v"}}]
    assert post["metadata"] == {"youtube": {
        "type": "short", "title": "Title", "categoryId": "25",
        "privacy": "public", "madeForKids": False}}


def test_a_chosen_channel_is_not_looked_up(monkeypatch):
    _secrets(monkeypatch, "mine")
    client = _Client()
    client.post_youtube_short("http://v", "t", "d", "25")
    assert client.posts[0]["channelId"] == "mine"


@pytest.mark.parametrize("channels, reason", [
    ([], "no youtube channel"),
    ([_channel("a", isDisconnected=True)], "reconnect"),
    ([_channel("a"), _channel("b")], "BUFFER_CHANNEL_ID_YOUTUBE"),
])
def test_no_channel_or_two_is_an_error_that_says_what_to_do(channels, reason):
    with pytest.raises(buf.BufferError, match=reason):
        _Client(channels).find_channel("youtube")


# -- two places ------------------------------------------------------------- #
@pytest.fixture
def sent(monkeypatch, tmp_path):
    """Publishing with both networks replaced; returns what was sent where."""
    monkeypatch.setattr(storage, "content_dir_for", lambda day: tmp_path)
    monkeypatch.setattr(config, "YOUTUBE_ENABLED", True)
    monkeypatch.setattr("headlinne.publish.get_image_host",
                        lambda: SimpleNamespace(url_for=lambda p: "http://v"))
    storage.save_reels(DAY, [_reel()])
    video = storage.reel_video_path(DAY, "reel_1")
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"mp4")
    log = SimpleNamespace(calls=[], broken=set())

    def sender(name):
        def send(reel, url, day):
            log.calls.append(name)
            if name in log.broken:
                raise buf.BufferError(f"{name} is down")
            return {"id": name}
        return send
    monkeypatch.setattr(pipeline, "_reel_to_instagram", sender("instagram"))
    monkeypatch.setattr(pipeline, "_reel_to_youtube", sender("youtube"))
    return log


def test_a_reel_goes_to_both_once(sent):
    pipeline.publish("reel-1", DAY)
    pipeline.publish("reel-1", DAY)
    assert sent.calls == ["instagram", "youtube"]


def test_a_reel_already_on_instagram_only_goes_to_youtube(sent):
    storage.mark_published(DAY, "reel_1", {})
    pipeline.publish("reel-1", DAY)
    assert sent.calls == ["youtube"]


@pytest.mark.parametrize("down", ["instagram", "youtube"])
def test_one_being_down_costs_the_other_nothing_and_a_rerun_finishes(sent, down):
    sent.broken = {down}
    with pytest.raises(buf.BufferError, match=down):
        pipeline.publish("reel-1", DAY)
    sent.broken = set()
    pipeline.publish("reel-1", DAY)
    assert sent.calls == ["instagram", "youtube", down]


def test_youtube_can_be_switched_off(sent, monkeypatch):
    monkeypatch.setattr(config, "YOUTUBE_ENABLED", False)
    pipeline.publish("reel-1", DAY)
    assert sent.calls == ["instagram"]

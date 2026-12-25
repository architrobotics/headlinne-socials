"""Music under a reel: found through Buffer, and never at the cost of the post."""

from __future__ import annotations

import json
from types import SimpleNamespace

from headlinne.models import Reel, Story
from headlinne.publish import buffer as buf

TRACK = {"id": "77", "title": "Soft Loop", "displayArtist": "Someone",
         "duration": 95000, "type": "music"}


class _Client(buf.BufferClient):
    """Answers GraphQL from a script instead of the network."""

    def __init__(self, search=None, refuse_audio=None):
        super().__init__(token="x")
        self.search, self.refuse_audio, self.posts = search, refuse_audio, []

    def _graphql(self, query, variables):
        if "searchInstagramAudio" in query:
            if isinstance(self.search, Exception):
                raise self.search
            return {"data": {"searchInstagramAudio": self.search}}
        post = variables["input"]
        self.posts.append(post)
        if self.refuse_audio and "audio" in post["metadata"]["instagram"]:
            raise self.refuse_audio
        return {"data": {"createPost": {"post": {"id": "1"}}}}


def _with_channel(fn):
    saved = buf.SECRETS
    buf.SECRETS = SimpleNamespace(buffer_channel_instagram="chan",
                                  buffer_token="x")
    try:
        return fn()
    finally:
        buf.SECRETS = saved


def _found(*tracks):
    return {"__typename": "SearchInstagramAudioSuccess", "audio": list(tracks)}


def test_a_track_is_shaped_the_way_buffer_attaches_it():
    client = _Client(_found({**TRACK, "id": "9", "duration": 5000}, TRACK))
    audio = _with_channel(lambda: client.find_music("lofi", volume=12))
    assert audio == {"audioId": "77", "title": "Soft Loop", "duration": 95000,
                     "type": "music", "displayArtist": "Someone",
                     "audioVolume": 12, "videoVolume": 100}


def test_no_music_is_never_an_error():
    for search in (buf.BufferError("down"), _found(), None,
                   {"__typename": "ChannelRefreshRequired", "message": "m"}):
        assert _with_channel(lambda: _Client(search).find_music("lofi")) is None


def test_a_refused_track_costs_the_music_and_not_the_reel():
    client = _Client(refuse_audio=buf.BufferRejected("audio not allowed"))
    _with_channel(lambda: client.post_instagram_reel("http://v", "c",
                                                     audio={"audioId": "77"}))
    assert ["audio" in p["metadata"]["instagram"] for p in client.posts] == [True, False]


def test_an_unclear_failure_is_not_retried_into_a_double_post():
    client = _Client(refuse_audio=buf.BufferError("timed out"))
    try:
        _with_channel(lambda: client.post_instagram_reel("http://v", "c",
                                                         audio={"audioId": "77"}))
    except buf.BufferError:
        pass
    assert len(client.posts) == 1


def test_a_sensitive_reel_gets_no_music():
    from datetime import date

    from headlinne import config, pipeline

    saved, config.REEL_MUSIC = config.REEL_MUSIC, True
    try:
        # Through a save and a load: publishing is a separate job, and it only
        # knows what the morning's run wrote down.
        story = Story(title="t", summary="s", url="http://x", category="World",
                      source="BBC", tier=1.0, sensitive=True,
                      published_iso="2026-12-13T00:00:00+00:00")
        reel = Reel(slot="reel_1", kind="news", category="World", title="t",
                    hook="h", beats=[], caption="c", hashtags=[],
                    scheduled_time="", story=story)
        reel = Reel.from_dict(json.loads(json.dumps(reel.to_dict())))
        assert pipeline._reel_music(None, reel, date(2026, 12, 13)) is None
    finally:
        config.REEL_MUSIC = saved


def test_a_reel_without_music_says_so_on_the_run_page(monkeypatch, capsys):
    from datetime import date

    from headlinne import pipeline

    reel = Reel(slot="reel_1", kind="news", category="World", title="t", hook="h",
                beats=[], caption="c", hashtags=[], scheduled_time="")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    refused = _Client({"__typename": "ChannelRefreshRequired", "message": "m"})
    assert _with_channel(lambda: pipeline._reel_music(refused, reel, date(2026, 12, 26))) is None
    assert "Link Account to" in capsys.readouterr().out
    found = _with_channel(lambda: pipeline._reel_music(_Client(_found(TRACK)), reel,
                                                       date(2026, 12, 26)))
    assert found["audioId"] == "77" and "Soft Loop" in capsys.readouterr().out

"""Music under a reel: our own mixed into the video, or Instagram's through
Buffer. Never both, never on a sad story, and never at the cost of the post."""

from __future__ import annotations

import json
import math
import struct
import subprocess
import wave
from array import array
from datetime import date
from types import SimpleNamespace

import pytest

from headlinne import config, pipeline
from headlinne.models import Reel, Story
from headlinne.publish import buffer as buf
from headlinne.render import motion, music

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


def _reel(sensitive=False, **extra) -> Reel:
    # Through a save and a load: publishing is a separate job, and it only knows
    # what the morning's run wrote down.
    story = Story(title="t", summary="s", url="http://x", category="World",
                  source="BBC", tier=1.0, sensitive=sensitive,
                  published_iso="2026-12-13T00:00:00+00:00")
    reel = Reel(slot="reel_1", kind="news", category="World", title="t", hook="h",
                beats=[], caption="c", hashtags=[], scheduled_time="", story=story,
                **extra)
    return Reel.from_dict(json.loads(json.dumps(reel.to_dict())))


def _instagram(reel, search=None):
    client = _Client(search or _found(TRACK))
    return _with_channel(lambda: pipeline._reel_music(client, reel, date(2026, 12, 26)))


@pytest.fixture
def from_instagram(monkeypatch):
    monkeypatch.setattr(config, "REEL_MUSIC", True)
    monkeypatch.setattr(config, "REEL_MUSIC_SOURCE", "instagram")


@pytest.fixture
def our_own(monkeypatch):
    monkeypatch.setattr(config, "REEL_MUSIC", True)
    monkeypatch.setattr(config, "REEL_MUSIC_SOURCE", "own")


def test_instagram_music_skips_sad_stories_and_reels_that_have_their_own(from_instagram):
    assert _instagram(_reel())["audioId"] == "77"
    assert _instagram(_reel(sensitive=True)) is None
    assert _instagram(_reel(music="birds")) is None


def test_instagram_is_left_alone_when_the_music_is_our_own(our_own):
    # Even for a reel whose mix failed: the founder asked for one kind of music.
    assert _instagram(_reel()) is None


def test_a_reel_without_instagram_music_says_so(from_instagram, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert _instagram(_reel(), {"__typename": "ChannelRefreshRequired",
                                "message": "m"}) is None
    assert "Link Account to" in capsys.readouterr().out
    assert _instagram(_reel()) and "Soft Loop" in capsys.readouterr().out


def test_the_run_page_names_our_track_or_warns(our_own, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    pipeline._report_music(_reel(music="birds"))
    assert "::notice title=Reel music::birds" in capsys.readouterr().out
    pipeline._report_music(_reel())
    assert "::warning title=Reel has no music" in capsys.readouterr().out
    pipeline._report_music(_reel(sensitive=True))     # none on purpose
    assert capsys.readouterr().out == ""


def test_each_voice_gets_every_track(our_own):
    start = date(2026, 12, 26).toordinal()
    days = [(d % 2, music.track_for(d).stem) for d in range(start, start + 6)]
    assert {t for _, t in days} == {"birds", "doodles", "walking-away"}
    assert len(set(days)) == 6
    assert all(a[1] != b[1] for a, b in zip(days, days[1:]))


def test_no_track_of_our_own_when_it_is_not_wanted(our_own, monkeypatch):
    assert music.track_for(1, sensitive=True) is None
    monkeypatch.setattr(config, "REEL_MUSIC_SOURCE", "instagram")
    assert music.track_for(1) is None
    monkeypatch.setattr(config, "REEL_MUSIC_SOURCE", "own")
    monkeypatch.setattr(config, "REEL_MUSIC", False)
    assert music.track_for(1) is None


needs_ffmpeg = pytest.mark.skipif(not motion.ffmpeg_available(), reason="no ffmpeg")


@needs_ffmpeg
def test_every_track_is_stored_at_the_loudness_the_mixer_expects():
    for track in music.tracks():
        heard = subprocess.run(
            [motion.ffmpeg_binary(), "-hide_banner", "-nostdin", "-i", str(track),
             "-af", "ebur128", "-f", "null", "-"], check=True, capture_output=True,
            text=True, errors="replace", timeout=60).stderr
        loudness = float(heard.rsplit("I:", 1)[1].split("LUFS")[0])
        assert abs(loudness - music.STORED_LUFS) < 1, track.name


def _voice(path, seconds, talking):
    """A tone at speaking level, but only while `talking(t)`."""
    rate = 24000
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1), wf.setsampwidth(2), wf.setframerate(rate)
        wf.writeframes(b"".join(struct.pack("<h", int(
            9000 * math.sin(2 * math.pi * 300 * n / rate) * talking(n / rate)))
            for n in range(int(rate * seconds))))
    return path


def _levels(path) -> list[float]:
    """The loudness of each tenth of a second, in dB."""
    with wave.open(str(path), "rb") as wf:
        rate, channels = wf.getframerate(), wf.getnchannels()
        heard = array("h", wf.readframes(wf.getnframes()))
    step = rate * channels // 10
    return [20 * math.log10(max(1e-5, math.sqrt(sum(s * s for s in heard[i:i + step])
                                                / step) / 32768))
            for i in range(0, len(heard) - step + 1, step)]


@needs_ffmpeg
def test_the_music_runs_to_the_end_and_makes_way_for_the_voice(tmp_path):
    # Long enough to outlast any buffering: a music layer that stops part way
    # leaves a file of the right length that sounds fine at the start.
    voice = _voice(tmp_path / "v.wav", 20, lambda t: t % 4 < 2)
    for track in music.tracks():
        mixed = music.lay_under(voice, track, 21.0, tmp_path / f"{track.stem}.wav")
        got = _levels(mixed)
        assert abs(len(got) - 210) <= 1
        for pause in (3, 11, 19):                      # start, middle and end
            assert max(got[pause * 10:pause * 10 + 9]) > -38, (track.stem, pause)
        assert got[-1] < -40                           # faded, not cut off
        talking = sum(got[161:179]) / 18
        # The voice as it was: one channel shared by two speakers is 3 dB less in
        # each, which is what the encoder does to a reel without music as well.
        assert abs(talking - 20 * math.log10(9000 / 32768 / 2)) < 0.5


@needs_ffmpeg
def test_a_track_that_cannot_be_mixed_is_left_out(tmp_path):
    broken = tmp_path / "broken.mp3"
    broken.write_bytes(b"not music")
    voice = _voice(tmp_path / "v.wav", 1, lambda t: 1)
    assert music.lay_under(voice, broken, 1.0, tmp_path / "out.wav") is None
    assert not (tmp_path / "out.wav").exists()


@pytest.mark.parametrize("sensitive, works, expected", [
    (False, True, "mixed"), (True, True, "voice"), (False, False, "voice")])
def test_the_reel_is_encoded_with_the_right_sound(our_own, monkeypatch, tmp_path,
                                                  sensitive, works, expected):
    from headlinne.render import reel as renderer

    voice, encoded = tmp_path / "voice.wav", []
    voice.write_bytes(b"voice")

    def lay_under(_voice, _track, _seconds, out):
        if works:
            out.write_bytes(b"mixed")
            return out

    def encode(_scenes, _out, *, audio_path, **_):
        encoded.append(audio_path.read_bytes().decode())
        return 30.0

    monkeypatch.setattr(music, "lay_under", lay_under)
    monkeypatch.setattr(motion, "render_scenes", encode)
    monkeypatch.setattr(motion, "save_cover", lambda *a, **k: None)
    monkeypatch.setattr(renderer, "reel_frames",
                        lambda *a, **k: SimpleNamespace(duration=30.0))
    monkeypatch.setattr(renderer, "cover_offset_ms", lambda _reel: 0)
    reel = _reel(sensitive=sensitive, music="left over")
    renderer.render_reel(reel, tmp_path, None, audio_path=voice, voiceover=True)
    assert encoded == [expected]
    assert bool(reel.music) == (expected == "mixed")
    assert not list(tmp_path.glob("*.mixed.wav"))

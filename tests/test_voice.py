"""Reel narration.

The guarantees that matter: the audio and the cuts stay in sync (because the
cuts are built from the audio, not guessed alongside it), and a speech failure
costs the reel its voice rather than costing the day its reel.

Nothing here talks to Gemini. A stub client returns silence of a known length,
which is exactly what the timing logic consumes.
"""

from __future__ import annotations

import tempfile
import wave
from pathlib import Path

from headlinne.config import (REEL_VOICE_LEAD_IN,
                              REEL_VOICE_NEWS, REEL_VOICE_TAIL,
                              TTS_SAMPLE_RATE)
from headlinne.gemini.tts import pcm_seconds, silence
from headlinne.models import Reel, ReelBeat
from headlinne.render.voice import (MIN_BEAT_SECONDS, VoiceTrack,
                                    build_voice_track, voice_for)


class StubVoice:
    """Returns silence of a fixed length per call, and records what it was asked."""

    def __init__(self, seconds: float = 3.0, fail_on: int | None = None):
        self.seconds = seconds
        self.fail_on = fail_on
        self.calls: list[tuple[str, str, str]] = []

    def synthesize(self, text, *, voice, style=""):
        self.calls.append((text, voice, style))
        if self.fail_on is not None and len(self.calls) == self.fail_on:
            return None
        return silence(self.seconds)


def _reel(kind: str = "news") -> Reel:
    return Reel(
        slot="reel_1" if kind == "news" else "reel_2", kind=kind,
        category="Technology", title="A title", hook="A hook",
        beats=[
            ReelBeat(role="hook", caption="A hook", detail="Under it.",
                     narration="Here is the spoken opening line."),
            ReelBeat(role="point", caption="What happened",
                     detail="A short supporting line.",
                     narration="Here is what actually happened today."),
            ReelBeat(role="graphic", caption="The chain", graphic="flow",
                     data={"steps": ["One", "Two", "Three"]},
                     narration="The chain runs in three steps."),
            ReelBeat(role="payoff", caption="That is the mechanism",
                     narration="And that is the whole mechanism."),
        ],
        caption="Caption.", hashtags=["Tech"],
        scheduled_time="2026-08-10T09:30:00+05:30")


# --------------------------------------------------------------------------- #
# Format arithmetic
# --------------------------------------------------------------------------- #
def test_pcm_length_is_arithmetic_not_a_probe():
    assert abs(pcm_seconds(silence(2.5)) - 2.5) < 0.01
    assert pcm_seconds(b"") == 0.0


def test_silence_is_whole_samples_at_the_expected_rate():
    pcm = silence(1.0)
    assert len(pcm) == TTS_SAMPLE_RATE * 2  # 16-bit mono


# --------------------------------------------------------------------------- #
# Track assembly
# --------------------------------------------------------------------------- #
def test_the_whole_reel_costs_exactly_one_speech_request():
    # It used to be one per beat plus one for the sign-off - five calls for this
    # reel, spaced 21 seconds apart to survive the free tier's three-per-minute
    # limit. Speech is the binding constraint on the whole pipeline, so the
    # script goes in one request.
    stub = StubVoice(seconds=3.0)
    with tempfile.TemporaryDirectory() as tmp:
        track = build_voice_track(_reel(), Path(tmp) / "v.wav", client=stub)
    assert len(stub.calls) == 1, f"expected 1 request, made {len(stub.calls)}"
    assert track.requests == 1

    # And the one request carries every line, including the sign-off.
    script = stub.calls[0][0]
    for beat in _reel().beats:
        assert beat.narration in script
    assert "Follow Headline" in script   # spelled as it sounds


def test_the_beats_divide_the_measured_audio_between_them():
    # Per-clip measurement is gone with the per-clip requests. Beat lengths are
    # now shares of the one measured stream, apportioned by word count, and they
    # must still add up to it - otherwise the cuts drift away from the voice.
    stub = StubVoice(seconds=12.0)
    with tempfile.TemporaryDirectory() as tmp:
        track = build_voice_track(_reel(), Path(tmp) / "v.wav", client=stub)
    budget = REEL_VOICE_LEAD_IN + 12.0 + REEL_VOICE_TAIL
    assert abs(track.total_seconds - budget) < 0.6, track.beat_seconds


def test_a_longer_line_is_held_longer_than_a_shorter_one():
    stub = StubVoice(seconds=12.0)
    reel = _reel()
    reel.beats[0].narration = "One."
    reel.beats[1].narration = " ".join(["word"] * 40)
    with tempfile.TemporaryDirectory() as tmp:
        track = build_voice_track(reel, Path(tmp) / "v.wav", client=stub)
    assert track.beat_seconds[1] > track.beat_seconds[0]


def test_a_very_short_line_still_gets_a_moment_to_land():
    stub = StubVoice(seconds=0.2)
    with tempfile.TemporaryDirectory() as tmp:
        track = build_voice_track(_reel(), Path(tmp) / "v.wav", client=stub)
    assert all(s >= MIN_BEAT_SECONDS for s in track.beat_seconds)


def test_the_wav_is_as_long_as_the_pacing_it_reports():
    # This is the sync guarantee: if the file and the cut list disagree, the
    # narration drifts away from the visuals over the course of the reel.
    stub = StubVoice(seconds=2.0)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "v.wav"
        track = build_voice_track(_reel(), path, client=stub)
        with wave.open(str(path), "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getframerate() == TTS_SAMPLE_RATE
            assert wf.getsampwidth() == 2
            actual = wf.getnframes() / float(wf.getframerate())
    assert abs(actual - track.total_seconds) < 0.05


def test_the_spoken_line_falls_back_to_the_on_screen_text():
    reel = _reel()
    reel.beats[1].narration = ""
    stub = StubVoice()
    with tempfile.TemporaryDirectory() as tmp:
        build_voice_track(reel, Path(tmp) / "v.wav", client=stub)
    script = stub.calls[0][0]
    assert "What happened" in script
    assert "A short supporting line" in script


def test_emphasis_markers_are_never_read_aloud():
    # The asterisks are a rendering instruction for the kinetic type.
    reel = _reel()
    reel.beats[1].narration = ""
    reel.beats[1].caption = "It struck at *8,700 km/h*"
    stub = StubVoice()
    with tempfile.TemporaryDirectory() as tmp:
        build_voice_track(reel, Path(tmp) / "v.wav", client=stub)
    assert "*" not in stub.calls[0][0]


def test_the_voices_take_turns():
    names = [v.strip() for v in REEL_VOICE_NEWS.split(",")]
    assert names == ["Puck", "Algieba"]          # the founder's two, picked by ear
    week = [voice_for(_reel("news"), turn=day) for day in range(8)]
    assert week[:2] in (names, names[::-1])
    assert all(a != b for a, b in zip(week, week[1:]))
    # Two reels in a day are read by one each, and a rerun does not swap them.
    second = _reel("education")
    second.slot = "reel_2"
    assert voice_for(second, turn=5) != voice_for(_reel("news"), turn=5)
    # A sad story always gets the same one.
    assert {voice_for(_reel("news"), sober=True, turn=d) for d in range(4)} == {"Algieba"}


def test_a_single_name_keeps_one_voice(monkeypatch):
    from headlinne.render import voice as module

    monkeypatch.setattr(module, "REEL_VOICE_NEWS", "Puck")
    assert {voice_for(_reel("news"), turn=d) for d in range(3)} == {"Puck"}


def test_the_reel_remembers_who_read_it():
    reel, stub = _reel(), StubVoice()
    with tempfile.TemporaryDirectory() as tmp:
        build_voice_track(reel, Path(tmp) / "v.wav", client=stub, turn=1)
        assert reel.voice == stub.calls[0][1] == voice_for(reel, turn=1)
        build_voice_track(reel, Path(tmp) / "v.wav", client=StubVoice(fail_on=1))
    assert reel.voice == ""


def test_the_style_direction_matches_the_format():
    stub = StubVoice()
    with tempfile.TemporaryDirectory() as tmp:
        build_voice_track(_reel("education"), Path(tmp) / "v.wav", client=stub)
    assert {call[2] for call in stub.calls} == {"education"}


# --------------------------------------------------------------------------- #
# Failure
# --------------------------------------------------------------------------- #
def test_a_failed_request_abandons_the_track():
    # All or nothing. A reel that narrates half of itself and then goes quiet
    # reads as broken, and a failure here is almost always systemic - a missing
    # key, an exhausted quota - rather than specific to one line.
    stub = StubVoice(fail_on=1)
    with tempfile.TemporaryDirectory() as tmp:
        assert build_voice_track(_reel(), Path(tmp) / "v.wav", client=stub) is None


def test_a_reel_that_already_signs_off_is_not_made_to_do_it_twice():
    # The daily reel's last beat IS the call to action. Appending the stock
    # sign-off to it would have the voice ask twice.
    reel = _reel()
    reel.beats[-1].role = "outro"
    reel.beats[-1].narration = "The full story is on headlinne dot com."
    stub = StubVoice()
    with tempfile.TemporaryDirectory() as tmp:
        track = build_voice_track(reel, Path(tmp) / "v.wav", client=stub)
    assert stub.calls[0][0].count("Headlinne") <= 1
    assert track.outro_seconds == 0.0
    assert len(track.beat_seconds) == len(reel.beats)


def test_a_rate_limit_hint_is_honoured_instead_of_guessing():
    # The free tier allows three speech requests a minute and a reel needs
    # seven, so 429s are normal operation. The server says how long its window
    # has left to run, and waiting that long beats an exponential guess.
    from headlinne.gemini.tts import _is_rate_limit, _retry_after

    body = ("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': "
            "'You exceeded your current quota'}, 'details': [{'@type': "
            "'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '11s'}]}")
    exc = RuntimeError(body)
    assert _is_rate_limit(exc)
    assert _retry_after(exc) == 11.0
    # A plain failure has no hint and falls back to exponential backoff.
    assert _retry_after(RuntimeError("connection reset")) is None
    assert not _is_rate_limit(RuntimeError("connection reset"))


def test_a_rate_limited_model_falls_through_to_the_next_one():
    """Quota is counted per model, so a second model is a second allowance.

    On the free tier this is the difference between narration working and not:
    one model's daily cap does not cover a day's fourteen lines.
    """
    from headlinne.gemini.tts import TTSClient

    class _Models:
        def __init__(self, working):
            self.working = working
            self.tried: list[str] = []

        def generate_content(self, *, model, contents, config):
            self.tried.append(model)
            if model != self.working:
                raise RuntimeError("429 RESOURCE_EXHAUSTED 'retryDelay': '2s'")
            part = type("P", (), {"inline_data": type("D", (), {"data": b"\x00" * 480})()})()
            content = type("C", (), {"parts": [part]})()
            return type("R", (), {"candidates": [type("X", (), {"content": content})()]})()

    client = TTSClient(api_key="x", min_interval=0,
                       fallback_models=("model-b", "model-c"))
    client.models = ["model-a", "model-b", "model-c"]
    fake = _Models("model-b")
    client._client = type("C", (), {"models": fake})()
    client._ensure_client = lambda: True

    assert client.synthesize("hello", voice="Kore") is not None
    assert fake.tried == ["model-a", "model-b"]      # no wasted waiting
    # The working model becomes sticky, so the next line does not rediscover it.
    fake.tried.clear()
    client.synthesize("again", voice="Kore")
    assert fake.tried == ["model-b"]


def test_a_malformed_request_does_not_burn_the_other_models(monkeypatch):
    # Another model will not fix a malformed request, so there is no point
    # spending its quota, or a minute of waiting, finding that out.
    from headlinne.gemini import tts

    tried, waited = [], []
    monkeypatch.setattr(tts.time, "sleep", waited.append)

    class _Models:
        def generate_content(self, *, model, **_kw):
            tried.append(model)
            raise _Refusal(400)

    client = tts.TTSClient(api_key="x", model="a", min_interval=0,
                           fallback_models=("b", "c"))
    client._client = type("C", (), {"models": _Models()})()
    client._ensure_client = lambda: True
    assert client.synthesize("hello", voice="Kore") is None
    assert (tried, waited) == (["a"], [])


class _Refusal(Exception):
    def __init__(self, code):
        super().__init__(f"{code} refused")
        self.code = code


class _Speech:
    """A stand-in SDK client. `replies` maps a model to audio or an exception."""

    def __init__(self, replies):
        self.replies, self.asked = replies, []
        self.interactions = self.models = self

    def _answer(self, model, request):
        self.asked.append((model, request))
        reply = self.replies[model]
        if isinstance(reply, Exception):
            raise reply
        return reply

    def create(self, *, model, **request):
        audio = type("A", (), {"data": self._answer(model, request)})()
        return type("I", (), {"output_audio": audio})()

    def generate_content(self, *, model, contents, config):
        data = self._answer(model, contents)
        part = type("P", (), {"inline_data": type("D", (), {"data": data})()})()
        content = type("C", (), {"parts": [part]})()
        return type("R", (), {"candidates": [type("X", (), {"content": content})()]})()


def _speaking(replies):
    from headlinne.gemini.tts import TTSClient

    client = TTSClient(api_key="x", min_interval=0)
    client.models = list(replies)
    client._client = _Speech(replies)
    client._ensure_client = lambda: True
    return client


def test_speech_is_pinned_to_the_api_version_that_serves_it():
    """google-genai 3.0 moved its default to v1, where every speech model is a
    404. Forty-six reels went out silent before anyone noticed."""
    import sys
    from types import ModuleType

    from headlinne.gemini.tts import TTSClient

    built = {}
    fake, google = ModuleType("google.genai"), ModuleType("google")
    fake.Client = lambda **kw: built.update(kw) or object()
    google.genai = fake
    saved = {k: sys.modules.get(k) for k in ("google", "google.genai")}
    sys.modules.update({"google": google, "google.genai": fake})
    try:
        assert TTSClient(api_key="x")._ensure_client()
    finally:
        for key, module in saved.items():
            sys.modules.pop(key, None)
            if module is not None:
                sys.modules[key] = module
    assert built["http_options"] == {"api_version": "v1beta"}


def test_a_new_model_is_never_sent_the_direction_as_words_to_read():
    import base64

    client = _speaking({"gemini-3.8-flash-tts": base64.b64encode(b"\1\0").decode()})
    assert client.synthesize("Hello.", voice="Puck", style="news") == b"\1\0"
    part = client._client.asked[0][1]["input"][0]["content"][0]
    assert part["text"] == "Hello."
    assert "conversational" in part["annotations"][0]["style"]


def test_a_missing_model_moves_on_at_once_and_a_dead_end_does_not_wait():
    import time

    client = _speaking({"gemini-3.8-flash-tts": _Refusal(404),
                        "gemini-3.1-flash-tts-preview": b"\1\0"})
    assert client.synthesize("Hi.", voice="Puck") == b"\1\0"
    assert client.model == "gemini-3.1-flash-tts-preview"

    start = time.monotonic()
    dead = _speaking({"gemini-3.8-flash-tts": _Refusal(404),
                      "gemini-3.1-flash-tts-preview": _Refusal(404)})
    assert dead.synthesize("Hi.", voice="Puck") is None
    assert time.monotonic() - start < 1, "it waited for a retired model"


def test_a_wav_reply_is_unwrapped_rather_than_played_as_a_click():
    import io

    from headlinne.gemini.tts import _as_pcm

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(TTS_SAMPLE_RATE)
        wf.writeframes(b"\1\0" * 50)
    assert _as_pcm(buf.getvalue()) == b"\1\0" * 50


def test_pip_does_not_read_a_story_he_is_kept_out_of():
    stub = StubVoice()
    with tempfile.TemporaryDirectory() as tmp:
        build_voice_track(_reel(), Path(tmp) / "v.wav", client=stub, sober=True)
    _text, voice, style = stub.calls[0]
    assert (voice, style) == ("Algieba", "sober")


def test_calls_are_paced_so_the_quota_is_not_hit_in_the_first_place():
    import time

    from headlinne.gemini.tts import TTSClient

    client = TTSClient(api_key="x", min_interval=0.4)
    client._ensure_client = lambda: False   # no network, just exercise pacing
    start = time.monotonic()
    client._last_call = time.monotonic()
    client._wait_for_slot()
    assert time.monotonic() - start >= 0.35

    # Pacing is off entirely on a paid key, where it would only add minutes.
    fast = TTSClient(api_key="x", min_interval=0)
    fast._last_call = time.monotonic()
    start = time.monotonic()
    fast._wait_for_slot()
    assert time.monotonic() - start < 0.05


def test_a_beat_with_nothing_to_say_abandons_the_track():
    reel = _reel()
    reel.beats[1].caption = reel.beats[1].detail = reel.beats[1].narration = ""
    with tempfile.TemporaryDirectory() as tmp:
        assert build_voice_track(reel, Path(tmp) / "v.wav", client=StubVoice()) is None


# --------------------------------------------------------------------------- #
# The edit follows the audio
# --------------------------------------------------------------------------- #
def _no_photos(_src):
    return None


# The narration-driven edit is asserted in tests/test_reels.py against
# render.reel.plan_durations, which is where the beat lengths are now set.


def test_a_narration_that_ends_early_does_not_cost_the_reel():
    """-shortest closed ffmpeg's input when the voice ran out before the
    picture, and the render died writing the last two frames."""
    import time

    from PIL import Image

    from headlinne.render import motion
    from headlinne.render.voice import _write_wav

    if not motion.ffmpeg_available():
        return

    class _Slow(motion.Scene):
        duration = 2.0

        def frame(self, t):
            # Frames arrive slowly, as they do in a real render. Written all at
            # once they sit in the pipe and hide the problem.
            if t > 0.5:
                time.sleep(0.04)
            return Image.new("RGBA", (540, 960), (20, 20, 20, 255))

    with tempfile.TemporaryDirectory() as tmp:
        track = Path(tmp) / "v.wav"
        _write_wav(track, silence(1.5))
        out = Path(tmp) / "r.mp4"
        assert motion.render_scenes([_Slow()], out, size=(540, 960), fps=30,
                                    audio_path=track) == 2.0
        assert out.stat().st_size > 0

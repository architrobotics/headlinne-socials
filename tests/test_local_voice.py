"""Pip's own voice: what he is told to say, and what happens when he cannot."""

from __future__ import annotations

import math
import struct
import sys
import tempfile
import types
import wave
from pathlib import Path

import pytest

from headlinne.config import (REEL_VOICE_GAP, REEL_VOICE_LEAD_IN,
                              REEL_VOICE_TAIL, TTS_SAMPLE_RATE)
from headlinne.gemini.tts import pcm_seconds, silence
from headlinne.render import local_voice, voice
from headlinne.render.local_voice import LocalVoice, say_as, word_starts
from tests.test_voice import StubVoice, _reel


def _tone(seconds: float) -> bytes:
    n = int(seconds * TTS_SAMPLE_RATE)
    return struct.pack(f"<{n}h", *(int(9000 * math.sin(i / 9)) for i in range(n)))


class Speaker:
    """Stands in for the model: a tone for each line, or a refusal."""

    def __init__(self, seconds=(3.0, 4.0, 2.5, 3.5, 2.0), fails=False):
        self.seconds, self.fails, self.asked = seconds, fails, []

    def speak(self, lines, *, deliveries=None, sober=False):
        self.asked.append((list(lines), sober))
        self.deliveries = deliveries
        if self.fails:
            return None
        return [_tone(self.seconds[i % len(self.seconds)]) for i in range(len(lines))]


# --------------------------------------------------------------------------- #
# Saying it right
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("written, spoken", [
    ("Every source is on headlinne.com.", "Every source is on headline dot com."),
    ("Follow @headlinnedotcom", "Follow headline dot com"),
    ("Follow Headlinne for more.", "Follow Headline for more."),
    ("fined $2bn", "fined 2 billion dollars"),
    ("a record €1.9bn fine", "a record 1.9 billion euro fine"),
    ("It costs $1", "It costs 1 dollar"),
    ("It costs £45.50.", "It costs 45 pounds 50."),
    ("until 2042.", "until 20 42."),
    ("in 2005", "in 2005"),                       # two thousand five, not 20 05
    ("2,042 people", "2,042 people"),
    ("up 15%", "up 15 percent"),
    ("It passed 331-0.", "It passed 331 to 0."),
    ("GPT-5 is out", "GPT-5 is out"),
    ("cheap EVs", "cheap E V's"),
    ("*Ban* them", "Ban them"),
])
def test_lines_are_respelled_the_way_they_sound(written, spoken):
    assert say_as(written) == spoken


# --------------------------------------------------------------------------- #
# The track
# --------------------------------------------------------------------------- #
def test_each_cut_is_as_long_as_its_own_line(monkeypatch):
    _no_gemini(monkeypatch)
    reel, speaker = _reel(), Speaker()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "v.wav"
        track = voice.build_voice_track(reel, path, speaker=speaker)
        with wave.open(str(path)) as wf:
            audio = wf.getnframes() / wf.getframerate()
    assert track.beat_seconds == pytest.approx(
        [REEL_VOICE_LEAD_IN + 3.0 + REEL_VOICE_GAP, 4.0 + REEL_VOICE_GAP,
         2.5 + REEL_VOICE_GAP, 3.5 + REEL_VOICE_GAP], abs=0.01)
    # This script has no sign-off of its own, so one was added and measured too.
    assert track.outro_seconds == pytest.approx(2.0 + REEL_VOICE_TAIL, abs=0.01)
    assert audio == pytest.approx(track.total_seconds, abs=0.01)
    assert track.requests == 0


def _no_gemini(monkeypatch):
    dead = StubVoice(fail_on=1)
    monkeypatch.setattr(voice, "TTSClient", lambda: dead)
    return dead


def test_gemini_reads_first_and_the_backup_waits(monkeypatch):
    gemini, speaker = StubVoice(seconds=20.0), Speaker()
    monkeypatch.setattr(voice, "TTSClient", lambda: gemini)
    with tempfile.TemporaryDirectory() as tmp:
        track = voice.build_voice_track(_reel(), Path(tmp) / "v.wav", speaker=speaker)
    assert track.requests == 1 and len(gemini.calls) == 1 and speaker.asked == []


def test_the_backup_reads_when_gemini_cannot_and_silence_is_last(monkeypatch):
    dead = _no_gemini(monkeypatch)
    with tempfile.TemporaryDirectory() as tmp:
        assert voice.build_voice_track(_reel(), Path(tmp) / "v.wav",
                                       speaker=Speaker()).requests == 0
        dead.fail_on = 2
        assert voice.build_voice_track(_reel(), Path(tmp) / "v.wav",
                                       speaker=Speaker(fails=True)) is None


def test_the_order_can_be_turned_round(monkeypatch):
    monkeypatch.setattr(voice, "REEL_VOICE_ENGINE", "local")
    gemini, speaker = StubVoice(seconds=20.0), Speaker()
    monkeypatch.setattr(voice, "TTSClient", lambda: gemini)
    with tempfile.TemporaryDirectory() as tmp:
        assert voice.build_voice_track(_reel(), Path(tmp) / "v.wav", speaker=speaker)
    assert len(speaker.asked) == 1 and gemini.calls == []


class Model:
    """Kokoro's shape without Kokoro: a voice is 256 numbers, by name."""

    voices = {"am_fenrir": 3.0, "am_adam": 1.0, "bm_george": 2.0, "bf_emma": 9.0}

    def __init__(self):
        self.asked = []

    def get_voices(self):
        return sorted(self.voices)

    def get_voice_style(self, name):
        import numpy as np

        return np.full((4, 1, 256), self.voices[name], "float32")

    def create(self, text, *, voice, speed, lang):
        import numpy as np

        self.asked.append((voice, speed, lang))
        return np.zeros(2400, "float32"), TTS_SAMPLE_RATE


def _speaker():
    pytest.importorskip("numpy")
    speaker = LocalVoice()
    speaker._model = Model()
    return speaker, speaker._model.asked


def test_a_sensitive_story_is_read_evenly_and_not_by_pip():
    speaker, asked = _speaker()
    speaker.speak(["One."], deliveries=["hook"])
    speaker.speak(["One.", "Two."], deliveries=["hook", "turn"], sober=True)
    assert asked[0][0] == "am_fenrir" and asked[0][2] == "en-us"
    assert asked[1:] == [("bf_emma", 0.98, "en-gb")] * 2


def test_the_opening_the_turn_and_the_question_are_performed_differently(monkeypatch):
    _no_gemini(monkeypatch)
    reel = _reel()
    reel.beats[2].stamp = "BANNED"
    speaker = Speaker()
    with tempfile.TemporaryDirectory() as tmp:
        voice.build_voice_track(reel, Path(tmp) / "v.wav", speaker=speaker)
    # Four beats and a sign-off that was added because the script had none.
    assert speaker.deliveries == ["hook", "tell", "turn", "tell", "ask"]
    assert set(speaker.deliveries) == set(local_voice.DELIVERY)
    reel.beats[3].role = "outro"
    assert voice.deliveries_for(reel, 4) == ["hook", "tell", "turn", "ask"]


# --------------------------------------------------------------------------- #
# Directing Gemini
# --------------------------------------------------------------------------- #
def test_the_script_carries_its_own_pauses_and_says_our_name():
    reel = _reel()
    reel.beats = reel.beats[:3]
    lines = ["Congress banned them. Not taxed. Banned, until 2042.",
             "The House said yes. It is on his desk.", "More on headlinne.com."]
    text = voice.transcript(reel, lines)
    first, second, third = text.split("\n\n")
    assert first == ("Congress banned them. Not taxed. <short pause> Banned, "
                     "until 2042. <short pause>")
    assert second == "The House said yes. It is on his desk. <short pause>"
    assert third == "More on headline dot com."
    # A story about deaths gets the pauses between cuts and none for effect.
    assert voice.transcript(reel, lines, sober=True).count("<short pause>") == 2


def test_an_older_model_is_never_sent_the_pause_marks():
    from tests.test_voice import _speaking

    client = _speaking({"gemini-3.1-flash-tts-preview": b"\1\0"})
    client.models = ["gemini-3.1-flash-tts-preview"]
    client._speak("gemini-3.1-flash-tts-preview", "One. <short pause> Two.", "Puck", "")
    assert "<" not in str(client._client.asked) and "One. Two." in str(client._client.asked)


def test_one_reading_is_cut_where_the_voice_pauses():
    pytest.importorskip("numpy")
    lines = ["Congress just voted to ban Chinese cars. Banned, until 2042.",
             "The House said yes.", "Would you buy one if you could?"]
    # A breath inside the first line, then a longer pause at each cut.
    pcm = b"".join([_tone(2.4), silence(0.2), _tone(1.6), silence(0.5), _tone(1.3),
                    silence(0.45), _tone(2.0)])
    clips = voice.split_takes(lines, pcm)
    assert b"".join(clips) == pcm                    # nothing lost, nothing added
    assert [pcm_seconds(c) for c in clips] == pytest.approx([4.64, 1.75, 2.06], abs=0.03)
    assert voice.split_takes(lines, _tone(8.0)) is None
    # The pause that ends a line is not part of its last word.
    assert word_starts(lines[1], clips[1])[-1] < 1.3


CAR_BAN = [
    "Congress just voted to ban Chinese cars. Not tax them. Ban them, until 2042.",
    "The House said yes, so now it's on Donald Trump's desk.",
    "And it lasts. At least 15 years, and the government can keep extending it.",
    "But you already can't really buy one. High tariffs keep them out.",
    "So why ban what nobody can buy? Supporters say national security. "
    "Critics say it locks you out of cheap EVs.",
    "Today, it's the price keeping them out. If Trump signs, it's the law.",
    "Would you buy one if you could? Every source is on headlinne.com.",
]
# Two real Gemini readings of it: where the voice went quiet, how long the take
# was, and where each line after the first really starts. Both pause for effect
# inside "Ban them, until 2042", which used to be taken for the end of the line.
READINGS = {
    "Puck": ([
        (1.35, 1.48), (2.01, 2.13), (3.27, 3.77), (4.46, 5.1), (5.7, 6.19),
        (7.92, 8.53), (11.04, 11.15), (11.17, 11.72), (16.18, 17.2), (17.32,
        17.47), (18.08, 18.23), (18.47, 18.62), (19.52, 20.12), (21.31,
        22.07), (22.37, 22.53), (23.55, 23.81), (24.94, 25.83), (27.77,
        28.44), (31.28, 32.08), (33.72, 34.33), (35.25, 35.46), (36.07,
        36.81), (38.07, 38.68),
    ], 40.28, [8.53, 11.72, 17.2, 22.07, 32.08, 36.81]),
    "Sadachbia": ([
        (0.8, 0.92), (1.61, 1.71), (1.98, 2.23), (2.79, 2.99), (3.96, 4.4),
        (5.04, 5.64), (5.95, 6.48), (6.74, 6.84), (7.77, 8.44), (8.66, 8.96),
        (11.33, 12.43), (13.16, 13.71), (14.63, 15.05), (16.55, 17.46), (17.6,
        17.85), (19.51, 19.94), (20.92, 21.75), (22.0, 22.23), (24.08, 24.99),
        (26.7, 27.05), (29.05, 29.86), (29.87, 30.26), (31.78, 32.4), (33.21,
        33.47), (33.99, 34.62), (34.66, 35.1), (35.92, 36.49),
    ], 37.91, [8.96, 12.43, 17.85, 21.75, 30.26, 35.1]),
}


@pytest.mark.parametrize("name", READINGS)
def test_real_readings_are_cut_where_each_line_starts(name):
    pytest.importorskip("numpy")
    pauses, total, starts = READINGS[name]
    pcm, at = b"", 0.0
    for start, end in [*pauses, (total, total)]:
        pcm += _tone(round(start - at, 2)) + silence(round(end - start, 2))
        at = end
    clips = voice.split_takes(CAR_BAN, pcm)
    cuts = [sum(pcm_seconds(c) for c in clips[:i]) for i in range(1, len(clips))]
    # A breath before the first word may be on either side of the cut.
    assert all(-0.6 < cut - start < 0.05 for cut, start in zip(cuts, starts))


def test_dead_air_is_shortened_and_words_are_not():
    np = pytest.importorskip("numpy")
    clip = _tone(1.0) + silence(1.2) + _tone(0.8) + silence(0.3) + _tone(0.5) + silence(0.9)
    short = voice.tighten(clip, 0.55)
    assert pcm_seconds(short) == pytest.approx(1.0 + 0.55 + 0.8 + 0.3 + 0.5 + 0.55, abs=0.04)
    loud = lambda b: int((np.abs(np.frombuffer(b, "<i2")) > 400).sum())
    assert loud(short) == loud(clip)
    assert voice.tighten(short, 0.55) == short


def test_a_gemini_reel_is_timed_to_its_own_pauses(monkeypatch):
    pytest.importorskip("numpy")
    reel = _reel()
    pcm = b"".join(_tone(s) + silence(0.5) for s in (2.6, 3.0, 2.4, 2.5, 2.2))

    class Reader(StubVoice):
        def synthesize(self, text, *, voice, style=""):
            super().synthesize(text, voice=voice, style=style)
            return pcm

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "v.wav"
        track = voice.build_voice_track(reel, path, client=Reader())
        with wave.open(str(path)) as wf:
            audio = wf.getnframes() / wf.getframerate()
    assert track.beat_seconds == pytest.approx([3.29, 3.5, 2.9, 3.0], abs=0.05)
    assert audio == pytest.approx(track.total_seconds, abs=0.02)
    assert all(len(b.word_starts) == len(b.narration.split()) for b in reel.beats)


def test_the_breath_goes_before_the_last_sentence():
    pytest.importorskip("numpy")
    from headlinne.render.local_voice import hold_before_the_last

    clip = _tone(1.0) + silence(0.3) + _tone(1.0) + silence(0.3) + _tone(1.0)
    line = "They voted. Not to tax them. To ban them."
    held = hold_before_the_last(line, clip, 0.2)
    assert pcm_seconds(held) == pytest.approx(pcm_seconds(clip) + 0.2, abs=0.001)
    assert held[:len(_tone(2.3))] == clip[:len(_tone(2.3))]
    # The chips are timed from the clip after the breath went in.
    assert word_starts(line, held)[-3] == pytest.approx(2.8, abs=0.03)
    assert hold_before_the_last("Just one sentence.", clip, 0.2) == clip
    assert hold_before_the_last("One. Two.", _tone(2.0), 0.2) == _tone(2.0)


def test_a_missing_package_or_a_broken_model_is_not_a_crash(monkeypatch):
    monkeypatch.setitem(sys.modules, "kokoro_onnx", None)
    assert LocalVoice().speak(["Hello."]) is None

    def broken(*_a):
        raise RuntimeError("bad file")

    monkeypatch.setitem(sys.modules, "kokoro_onnx",
                        types.SimpleNamespace(Kokoro=broken))
    monkeypatch.setattr(local_voice, "model_files", lambda: (Path("a"), Path("b")))
    assert LocalVoice().speak(["Hello."]) is None


def test_a_download_that_is_not_the_model_is_thrown_away(monkeypatch, tmp_path):
    import requests

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def raise_for_status(self):
            pass

        def iter_content(self, _size):
            yield b"not the model"

    monkeypatch.setattr(requests, "get", lambda *a, **k: Reply())
    monkeypatch.setattr(local_voice, "KOKORO_DIR", str(tmp_path))
    monkeypatch.setattr(local_voice, "_ALSO_AT", ())
    assert local_voice.model_files() is None
    assert list(tmp_path.iterdir()) == []


# --------------------------------------------------------------------------- #
# Words on their beat
# --------------------------------------------------------------------------- #
def test_a_new_sentence_starts_where_the_breath_ends():
    pytest.importorskip("numpy")
    clip = _tone(2.0) + silence(0.4) + _tone(1.0)
    starts = word_starts("Congress voted to ban them. Not tax them.", clip)
    assert len(starts) == 8
    assert starts[0] == 0.0
    assert starts[5] == pytest.approx(2.4, abs=0.03)
    assert starts == sorted(starts) and starts[-1] < pcm_seconds(clip)


def test_no_breath_to_find_still_places_every_word():
    pytest.importorskip("numpy")
    starts = word_starts("One. Two. Three.", _tone(3.0))
    assert len(starts) == 3 and starts == sorted(starts)


def test_the_chips_follow_the_measured_words():
    from headlinne.render.studio.frames import StudioFrames
    from tests.test_studio import _reel as studio_reel, _story

    reel = studio_reel(_story())
    reel.has_voiceover = True
    line = reel.beats[1].narration
    reel.beats[1].word_starts = [round(0.2 * i, 2) for i in range(len(line.split()))]
    frames = StudioFrames(reel, reel.story)
    begins = frames._beat_span(1)[0]
    groups = frames._timed_groups(1)
    said = 0
    for at, words in groups:
        assert at == pytest.approx(begins + 0.2 * said)
        said += len(words)
    # Times left over from a different script are ignored, not trusted.
    reel.beats[1].word_starts = [0.0, 9.0]
    assert frames._timed_groups(1)[-1][0] < frames._beat_span(1)[1]


def test_the_finish_makes_a_quiet_recording_loud_and_keeps_its_length(tmp_path):
    path = tmp_path / "v.wav"
    quiet = struct.pack("<96000h", *(int(900 * math.sin(i / 9)) for i in range(96000)))
    voice._write_wav(path, quiet)
    assert voice.finish(path)
    peak, seconds = voice._peak_and_seconds(path)
    assert peak > 2000 and seconds == pytest.approx(4.0, abs=0.02)
    assert [p.name for p in tmp_path.iterdir()] == ["v.wav"]


def test_the_finish_keeps_loud_words_louder_than_quiet_ones(tmp_path):
    """A normaliser that rides the level would flatten the delivery."""
    path = tmp_path / "v.wav"
    parts = [(6000, 48000), (1500, 48000)]
    voice._write_wav(path, b"".join(
        struct.pack(f"<{n}h", *(int(a * math.sin(i / 9)) for i in range(n)))
        for a, n in parts))
    assert voice.finish(path)
    with wave.open(str(path)) as wf:
        samples = struct.unpack(f"<{wf.getnframes()}h", wf.readframes(wf.getnframes()))
    half = len(samples) // 2
    loud, soft = max(samples[4800:half - 4800]), max(samples[half + 24000:-4800])
    assert loud > 1.8 * soft


def test_silence_or_a_missing_encoder_leaves_the_recording_alone(tmp_path, monkeypatch):
    """The loudness filter turns silence into NaN, which once cost a whole reel."""
    path = tmp_path / "v.wav"
    voice._write_wav(path, silence(2.0))
    before = path.read_bytes()
    assert voice.finish(path) is False and path.read_bytes() == before

    voice._write_wav(path, _tone(2.0))
    before = path.read_bytes()
    monkeypatch.setattr(voice, "VOICE_FINISH", "nosuchfilter")
    assert voice.finish(path) is False and path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["v.wav"]

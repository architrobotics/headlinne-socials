"""Build a reel's narration track, and let it drive the edit.

Gemini reads the script. If it cannot, a small model on this machine does
(local_voice.py), and only if both fail does the reel go out silent.

This inverts how the silent reel is timed. Without narration, a beat lasts as
long as its text takes to read, which is a guess. With narration, a beat lasts
exactly as long as the voice needs, which is not. The audio is therefore built
*before* the frames, and the durations it produces are what the renderer lays
out against.

**One request per reel.**

This used to be one request per beat plus one for the sign-off - eight calls for
a seven-beat reel. Speech is rate limited far more tightly than text: the Gemini
free tier allows three requests a minute, so those eight had to be spaced 21
seconds apart, and a day's narration became four minutes of deliberate waiting.
It was also eight chances to hit a quota wall, and a failure at beat six wasted
the five calls before it.

So the whole script is now sent as one request and comes back as one PCM stream,
which also sounds better: a person does not start afresh at every cut.

The script carries a pause mark at each cut, so the cuts are found by listening
for those pauses (split_takes). If they cannot be found, beat lengths fall back
to word-count proportion, which drifts by a fraction of a second at most.

The track is assembled in Python rather than with ffmpeg filters. The clip comes
back in a known PCM format, so padding is a byte operation and the whole thing is
written once as a WAV that ffmpeg takes as a plain second input.

**All or nothing.** If the request fails, the track is abandoned and the reel
falls back to silence with reading-speed pacing. A reel that narrates half of
itself and then goes quiet reads as broken, and a failure here is almost always
systemic - a missing key, an exhausted quota - rather than specific to one line.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
import wave
from array import array
from dataclasses import dataclass, field
from pathlib import Path

from ..config import (REEL_VOICE_EDUCATION, REEL_VOICE_LEAD_IN, REEL_VOICE_NEWS,
                      REEL_VOICE_ENGINE, REEL_VOICE_GAP,
                      REEL_VOICE_LONGEST_PAUSE, REEL_VOICE_SOBER,
                      REEL_VOICE_TAIL, TTS_CHANNELS, TTS_SAMPLE_RATE,
                      TTS_SAMPLE_WIDTH)
from ..gemini.tts import TTSClient, pcm_seconds, silence
from ..logging_setup import get_logger
from ..models import Reel
from .local_voice import LocalVoice, _pauses, _quiet, say_as, say_name, word_starts

log = get_logger("render.voice")

# What the sign-off says out loud, when the script does not already end with one.
# Spoken calls to action convert better than ones only shown, and this is the one
# moment the reel asks for anything.
OUTRO_LINE = "Follow Headlinne for a daily brief."

# Floor for a beat even when its line is very short, so a two-word payoff still
# gets a moment to land rather than snapping straight to the next cut.
MIN_BEAT_SECONDS = 2.0

# Joined between lines in the batched request. A full stop and a line break is
# what makes the model place a real pause at a cut rather than running two beats
# into one breath.
SCRIPT_JOIN = "\n\n"


@dataclass
class VoiceTrack:
    """A rendered narration track and the pacing it implies."""

    path: Path
    beat_seconds: list[float] = field(default_factory=list)
    outro_seconds: float = 0.0
    # How many speech requests this track cost. One, unless something changes.
    requests: int = 1

    @property
    def total_seconds(self) -> float:
        return sum(self.beat_seconds) + self.outro_seconds


def voice_for(reel: Reel, *, sober: bool = False, turn: int = 0) -> str:
    """Whose turn it is, except on a story Pip is kept out of (deaths, disasters).

    `turn` is the day's number, so the voices alternate with nothing to remember
    and a reel rendered twice sounds the same both times. The second reel of a day
    gets the other voice.
    """
    if sober:
        return REEL_VOICE_SOBER
    names = REEL_VOICE_NEWS if reel.kind == "news" else REEL_VOICE_EDUCATION
    voices = [v.strip() for v in names.split(",") if v.strip()] or ["Puck"]
    return voices[(turn + (reel.slot == "reel_2")) % len(voices)]


def _spoken_line(beat) -> str:
    """What this beat says out loud.

    Falls back to the on-screen text when the model gave no separate narration,
    which reads acceptably even though a line written to be *shown* is rarely the
    best line to *say*. Emphasis markers are stripped: the asterisks are a
    rendering instruction and would otherwise be read aloud.
    """
    if beat.narration.strip():
        return beat.narration.strip()
    parts = [beat.caption.replace("*", "").strip(), beat.detail.strip()]
    return ". ".join(p.rstrip(".") for p in parts if p).strip()


def script_for(reel: Reel) -> tuple[list[str], bool]:
    """Every line the reel says, and whether a sign-off was appended.

    The sign-off is only added when the script does not already end with one.
    The daily reel's last beat *is* the call to action, so appending OUTRO_LINE
    there would have the voice ask twice.
    """
    lines = [_spoken_line(beat) for beat in reel.beats]
    if any(not line for line in lines):
        return [], False
    has_outro = bool(reel.beats) and reel.beats[-1].role == "outro"
    if has_outro:
        return lines, False
    return [*lines, OUTRO_LINE], True


def _split_by_words(lines: list[str], total: float) -> list[float]:
    """Divide `total` seconds across `lines` in proportion to their word counts.

    Word count rather than character count: speech rate is far more stable per
    word than per character, so "Danuri repositioned" and "it went up" take
    similar time despite one being nearly twice as long in characters.

    The floor is applied afterwards and the result is *not* rescaled back down.
    Rescaling would push another beat under the floor and the fix would chase
    itself; the caller pads the audio instead, which cannot fail.
    """
    counts = [max(1, len(line.split())) for line in lines]
    words = sum(counts)
    return [max(MIN_BEAT_SECONDS, round(total * count / words, 2))
            for count in counts]


def _announce_silence(slot: str) -> None:
    """Put a lost voice on the run's summary page, not only in its log.

    The run still succeeds, because a silent reel beats no reel. But green with
    nothing said is how six weeks of silent reels went out unnoticed.
    """
    if os.getenv("GITHUB_ACTIONS"):
        print(f"::warning title=Reel has no voice::{slot} could not be narrated "
              f"and will publish silent. Search this log for 'TTS' for the "
              f"reason.", flush=True)


def deliveries_for(reel: Reel, count: int) -> list[str]:
    """How each spoken line is performed. See DELIVERY in local_voice.py."""
    out = []
    for i, beat in enumerate(reel.beats):
        if i == 0:
            out.append("hook")
        elif beat.role == "outro":
            out.append("ask")
        else:
            out.append("turn" if beat.stamp else "tell")
    return [*out, "ask"][:count]        # the added sign-off has no beat


# A sentence end with another sentence after it.
_LAST_SENTENCE = re.compile(r"([.!?])\s+(?=[^.!?]+[.!?]?\s*$)")


def transcript(reel: Reel, lines: list[str], *, sober: bool = False) -> str:
    """The script as Gemini should perform it, with its own pause marks.

    The marks are the documented way to place a pause. Asking for pauses in the
    style line instead is what makes it drift.
    """
    out = []
    for line, how in zip(lines, deliveries_for(reel, len(lines))):
        line = say_name(line)
        if how in ("hook", "turn") and not sober:
            line = _LAST_SENTENCE.sub(r"\1 <short pause> ", line)
        out.append(line)
    return f" <short pause>{SCRIPT_JOIN}".join(out)


# How far a line may run from the length its words suggest before the cuts are not
# believed. A factor either way: lively readers really do vary by half.
_IMPLAUSIBLE = math.log(2.4)


def split_takes(lines: list[str], pcm: bytes) -> list[bytes] | None:
    """Cut one continuous reading into the piece that belongs to each line.

    Every sentence is matched to the pause that ends it, all at once: the set where
    each comes out about as long as its words suggest, preferring longer pauses.
    Placing one cut at a time got 5 of 36 wrong on the first real recordings,
    because a dramatic "Ban them... until 2042" looks like the end of a line. This
    got all 36, with the short sentences as its anchors.

    Returns None when nothing believable fits, and the caller falls back to
    counting words.
    """
    try:
        gaps = _pauses(pcm)
    except ImportError:                  # numpy arrives with the local voice
        return None
    total = pcm_seconds(pcm)
    ends = [*gaps, (total, total)]
    spoken, quiet = {-1: 0.0}, 0.0       # seconds of actual speech before each gap
    for j, (start, end) in enumerate(ends):
        spoken[j] = start - quiet
        quiet += end - start

    sentences = [(i, len(say_as(part)) + 1) for i, line in enumerate(lines)
                 for part in re.split(r"(?<=[.!?])\s+", line.strip())]
    count, whole = len(sentences), len(gaps)
    rate = spoken[whole] / sum(n for _, n in sentences)

    # best[(j, s)]: the cheapest way for sentence s to start after gap j, and the
    # gaps that end each line on the way there.
    best = {(-1, 0): (0.0, ())}
    for s in range(count):
        for (k, at), (cost, cuts) in list(best.items()):
            if at != s:
                continue
            expected = 0.0
            for e in range(s, count):    # sentences s..e run together, unpaused
                expected += sentences[e][1] * rate
                last = e == count - 1
                ends_line = last or sentences[e + 1][0] != sentences[e][0]
                for j in [whole] if last else range(k + 1, whole):
                    took = max(spoken[j] - spoken[k], 0.01)
                    price = (cost + math.log(took / expected) ** 2 + 0.3 * (e - s)
                             - 0.7 * (ends[j][1] - ends[j][0]))
                    if (j, e + 1) not in best or price < best[j, e + 1][0]:
                        best[j, e + 1] = (price, (*cuts, j) if ends_line else cuts)
                if ends_line:
                    break
    if (whole, count) not in best:
        return None
    chosen = best[whole, count][1]
    for i, (k, j) in enumerate(zip((-1, *chosen), chosen)):
        expected = rate * sum(n for line, n in sentences if line == i)
        if abs(math.log(max(spoken[j] - spoken[k], 0.01) / expected)) > _IMPLAUSIBLE:
            return None

    # Just before the voice comes back, so the picture cuts on the word.
    marks = [0, *(int(max(gaps[j][0], gaps[j][1] - 0.06) * TTS_SAMPLE_RATE)
                  * TTS_SAMPLE_WIDTH for j in chosen[:-1]), len(pcm)]
    return [pcm[a:b] for a, b in zip(marks, marks[1:])]


def tighten(clip: bytes, longest: float) -> bytes:
    """Shorten every silence longer than `longest`, the way an editor would.

    Gemini leaves up to 1.3 seconds between lines, which on a reel is dead air. The
    start and the end of a pause are kept, since that is where the voice trails off
    and breathes in, and what goes is taken from between them.
    """
    try:
        pauses = _quiet(clip)
    except ImportError:
        return clip
    samples = array("h", clip)
    fade = int(0.008 * TTS_SAMPLE_RATE)  # joins the two sides without a click
    out, at = array("h"), 0
    for start, end in pauses:
        if end - start > longest:
            leave = int((start + longest * 0.4) * TTS_SAMPLE_RATE)
            back = int((end - longest * 0.6) * TTS_SAMPLE_RATE)
            out.extend(samples[at:leave])
            out.extend(array("h", (
                int(samples[leave + n] * (1 - n / fade) + samples[back + n] * n / fade)
                for n in range(fade))))
            at = back + fade
    out.extend(samples[at:])
    return out.tobytes()


def _lay_out(reel: Reel, lines: list[str], clips: list[bytes], appended_outro: bool,
             out_path: Path, *, gap: float, requests: int) -> VoiceTrack:
    """Write the track from one clip per cut, and time the edit to it."""
    audio, seconds = [], []
    for i, (line, clip) in enumerate(zip(lines, clips)):
        lead = REEL_VOICE_LEAD_IN if i == 0 else 0.0
        after = REEL_VOICE_TAIL if i == len(lines) - 1 else gap
        after = max(after, MIN_BEAT_SECONDS - lead - pcm_seconds(clip))
        piece = b"".join([silence(lead), clip, silence(after)])
        audio.append(piece)
        seconds.append(pcm_seconds(piece))
        if i < len(reel.beats) and reel.beats[i].narration.strip():
            reel.beats[i].word_starts = [round(lead + s, 3)
                                         for s in word_starts(line, clip)]
    _write_wav(out_path, b"".join(audio))
    finish(out_path)
    outro = seconds.pop() if appended_outro else 0.0
    return VoiceTrack(path=out_path, beat_seconds=seconds, outro_seconds=outro,
                      requests=requests)


def _local_track(reel: Reel, lines: list[str], appended_outro: bool,
                 out_path: Path, speaker, *, sober: bool) -> VoiceTrack | None:
    """The backup voice, one clip per cut."""
    clips = speaker.speak(lines, deliveries=deliveries_for(reel, len(lines)),
                          sober=sober)
    if not clips:
        return None
    reel.voice = "backup"
    return _lay_out(reel, lines, clips, appended_outro, out_path,
                    gap=REEL_VOICE_GAP, requests=0)


def _gemini_track(reel: Reel, lines: list[str], appended_outro: bool,
                  out_path: Path, client: TTSClient, *,
                  sober: bool, turn: int) -> VoiceTrack | None:
    """The whole script in one continuous reading, then cut at its pauses."""
    style = "sober" if sober else ("news" if reel.kind == "news" else "education")
    voice = voice_for(reel, sober=sober, turn=turn)
    pcm = client.synthesize(transcript(reel, lines, sober=sober),
                            voice=voice, style=style)
    if not pcm:
        return None
    reel.voice = voice
    # Cut first: the long pauses are the best clue to where the lines end. A sad
    # story then keeps the room it was given.
    clips = split_takes(lines, pcm)
    if clips and not sober:
        clips = [tighten(clip, REEL_VOICE_LONGEST_PAUSE) for clip in clips]
    if clips:
        return _lay_out(reel, lines, clips, appended_outro, out_path, gap=0.0,
                        requests=1)

    log.info("no clear pauses in %s, timing its cuts by word count", reel.slot)
    budget = REEL_VOICE_LEAD_IN + pcm_seconds(pcm) + REEL_VOICE_TAIL
    segments = _split_by_words(lines, budget)
    # The floors, and the rounding above, can push the video slightly past the
    # audio. Pad the tail so the two end together rather than letting ffmpeg's
    # -shortest clip the final cut.
    shortfall = sum(segments) - budget
    _write_wav(out_path, b"".join([
        silence(REEL_VOICE_LEAD_IN), pcm, silence(REEL_VOICE_TAIL),
        silence(max(0.0, shortfall))]))
    finish(out_path)
    outro = segments.pop() if appended_outro else 0.0
    return VoiceTrack(path=out_path, beat_seconds=segments, outro_seconds=outro,
                      requests=1)


def build_voice_track(reel: Reel, out_path: Path,
                      client: TTSClient | None = None, *,
                      sober: bool = False, speaker=None,
                      turn: int = 0) -> VoiceTrack | None:
    """Narrate the reel, or return None for silence.

    Gemini first and the local voice if it cannot, or the other way round with
    REEL_VOICE_ENGINE=local. Passing a `client` asks for Gemini and nothing else.
    """
    for beat in reel.beats:
        beat.word_starts = []            # a second render must not reuse them
    reel.voice = ""
    lines, appended_outro = script_for(reel)
    if not lines:
        log.error("%s has a beat with nothing to say, dropping the voiceover.",
                  reel.slot)
        _announce_silence(reel.slot)
        return None

    engines = ["local", "gemini"] if REEL_VOICE_ENGINE == "local" else \
        ["gemini", "local"]
    for engine in ["gemini"] if client is not None else engines:
        if engine == "gemini":
            track = _gemini_track(reel, lines, appended_outro, out_path,
                                  client or TTSClient(), sober=sober, turn=turn)
        else:
            track = _local_track(reel, lines, appended_outro, out_path,
                                 speaker or LocalVoice(), sober=sober)
        if track is not None:
            log.info("narrated %s with the %s voice: %d lines, %.1fs total",
                     reel.slot, engine, len(lines), track.total_seconds)
            return track
        log.warning("the %s voice could not narrate %s", engine, reel.slot)

    log.error("could not narrate %s, falling back to silence.", reel.slot)
    _announce_silence(reel.slot)
    return None


# Low rumble off, a little warmth, a little lift where consonants live so words
# survive a phone speaker, and the quiet syllables brought up. Then the whole
# thing is turned up by ONE amount to the usual loudness for social video. A
# normaliser that rides the level as it goes would undo the delivery.
VOICE_FINISH = ("highpass=f=75,equalizer=f=170:t=q:w=0.8:g=1.5,"
                "equalizer=f=3800:t=q:w=0.9:g=2.5,"
                "acompressor=threshold=-20dB:ratio=2:attack=12:release=160")
VOICE_LUFS = -14.0
_LOUDNESS = re.compile(r"I:\s+(-?\d+(?:\.\d+)?) LUFS")


def _peak_and_seconds(path: Path) -> tuple[int, float]:
    with wave.open(str(path), "rb") as wf:
        samples = array("h", wf.readframes(wf.getnframes()))
        seconds = wf.getnframes() / wf.getframerate()
    return max((abs(s) for s in samples), default=0), seconds


def finish(path: Path) -> bool:
    """Polish the narration in place, or leave it exactly as it was.

    Its own step rather than a filter on the video encode, where one odd file
    would cost the whole reel. Loudness filters turn pure silence into NaN.
    """
    from .motion import ffmpeg_binary

    done = path.with_suffix(".finished.wav")
    try:
        peak, seconds = _peak_and_seconds(path)
        binary = ffmpeg_binary()
        if peak < 200 or not binary:
            return False
        heard = subprocess.run(
            [binary, "-hide_banner", "-nostdin", "-i", str(path),
             "-af", f"{VOICE_FINISH},ebur128", "-f", "null", "-"],
            check=True, capture_output=True, text=True, errors="replace",
            timeout=120).stderr
        gain = max(-20.0, min(30.0, VOICE_LUFS - float(_LOUDNESS.findall(heard)[-1])))
        subprocess.run([binary, "-y", "-loglevel", "error", "-nostdin",
                        "-i", str(path), "-af",
                        f"{VOICE_FINISH},volume={gain:.1f}dB,"
                        "alimiter=limit=0.82:level=0:attack=3:release=60",
                        "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(done)],
                       check=True, capture_output=True, timeout=120)
        new_peak, new_seconds = _peak_and_seconds(done)
        if new_peak < 2000 or abs(new_seconds - seconds) > 0.1:
            raise RuntimeError(f"came back {new_seconds:.2f}s long, peak {new_peak}")
        done.replace(path)
        return True
    except Exception as exc:  # noqa: BLE001 - the plain recording is fine
        log.warning("could not polish the narration, using it as recorded: %s", exc)
        done.unlink(missing_ok=True)
        return False


def _write_wav(path: Path, pcm: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(TTS_CHANNELS)
        wf.setsampwidth(TTS_SAMPLE_WIDTH)
        wf.setframerate(TTS_SAMPLE_RATE)
        wf.writeframes(pcm)

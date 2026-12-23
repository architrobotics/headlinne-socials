"""The backup voice, made on the machine that renders the reel.

Kokoro is a small open speech model (Apache 2.0). It needs no key and has no
quota, so a reel is never silent because an API was down: one SDK release once
left six weeks of them that way.

It is the backup because it sounds like a machine. The founder heard it in three
versions and said so, and listeners in blind tests agree by a wide margin. Pushing
its intonation past what was recorded made that worse, so it is left alone.

Everything here returns None on failure and never raises.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

from ..config import (KOKORO_DIR, PIP_VOICE, PIP_VOICE_SOBER,
                      PIP_VOICE_SOBER_SPEED, PIP_VOICE_SPEED, TTS_SAMPLE_RATE)
from ..logging_setup import get_logger

log = get_logger("render.local_voice")

_RELEASE = ("https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
            "model-files-v1.0/")
# name -> (bytes, sha256). A download that does not match is thrown away.
_FILES = {
    "kokoro-v1.0.onnx": (
        325532387, "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"),
    "voices-v1.0.bin": (
        28214398, "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
}
# Another tool on the founder's machine keeps the same files.
_ALSO_AT = (Path.home() / ".cache/hyperframes/tts/models",
            Path.home() / ".cache/hyperframes/tts/voices")


# --------------------------------------------------------------------------- #
# Saying it right
# --------------------------------------------------------------------------- #
_SCALE = {"k": "thousand", "m": "million", "mn": "million", "bn": "billion",
          "b": "billion", "tn": "trillion", "thousand": "thousand",
          "million": "million", "billion": "billion", "trillion": "trillion"}
_COIN = {"$": ("dollar", "dollars"), "€": ("euro", "euros"),
         "£": ("pound", "pounds"), "¥": ("yen", "yen"), "₹": ("rupee", "rupees")}
_MONEY = re.compile(r"([$€£¥₹])\s?(\d[\d,]*(?:\.\d+)?)"
                    r"(?:\s?(thousand|million|billion|trillion|bn|mn|tn|[kmb])\b)?",
                    re.IGNORECASE)
_BARE_SCALE = re.compile(r"\b(\d[\d,]*(?:\.\d+)?)\s?(bn|mn|tn)\b", re.IGNORECASE)
_YEAR = re.compile(r"(?<![\d$€£¥₹,.])(19\d\d|20[1-9]\d)(?![\d,%]|\.\d)")
_SCORE = re.compile(r"\b(\d{1,4})\s?[-–]\s?(\d{1,4})\b")
_PLURAL_LETTERS = re.compile(r"\b([A-Z]{2,4})s\b")
_DOMAIN = re.compile(r"\b([\w-]+)\.(com|org|net|gov)\b", re.IGNORECASE)

# Names the model spells out phonetically and gets wrong, as they should sound.
_NAMES = (
    (r"Xi Jinping", "Shee Jin-ping"),
    (r"\bXi\b", "Shee"),
    (r"\bBYD\b", "B Y D"),
    (r"\bKyiv\b", "Keev"),
    (r"\b24/7\b", "twenty-four seven"),
    (r"(\d)\s?mph\b", r"\1 miles an hour"),
    (r"(\d)\s?km/h\b", r"\1 kilometres an hour"),
)
_NAMES = tuple((re.compile(p), r) for p, r in _NAMES)


def say_name(text: str) -> str:
    """Our own name as it is pronounced. Every voice needs this one."""
    text = re.sub(r"@?headlinne\s?(?:\.|dot)\s?com", "headline dot com", text or "",
                  flags=re.IGNORECASE)
    return re.sub(r"@?headlinne", "Headline", text, flags=re.IGNORECASE)


# "a $2bn fine" is a two billion dollar fine; "fined $2bn" is two billion dollars.
_DESCRIBES = re.compile(r"\b(?:an?|the|this|that|its|their|record|new)\s+$", re.IGNORECASE)


def _money(match: re.Match) -> str:
    one, many = _COIN[match.group(1)]
    number, scale = match.group(2), (match.group(3) or "").lower()
    before = match.string[:match.start()]
    noun_next = re.match(r"[ -][a-z]", match.string[match.end():])
    coin = one if number == "1" and not scale or \
        (noun_next and _DESCRIBES.search(before)) else many
    if scale:
        return f"{number} {_SCALE[scale]} {coin}"
    whole, dot, cents = number.partition(".")
    if dot and len(cents) == 2:
        return f"{whole} {one if whole == '1' else many}" + \
            (f" {int(cents)}" if int(cents) else "")
    return f"{number} {coin}"


def say_as(text: str) -> str:
    """The line as it should be spoken. What is on screen is never changed.

    The model reads "$2bn" as "dollar two b n", "EVs" as "ev", and our own name
    as "hedlin", so those are spelled the way they sound first.
    """
    text = say_name(text).replace("*", "")
    text = _DOMAIN.sub(r"\1 dot \2", text)
    for pattern, spoken in _NAMES:
        text = pattern.sub(spoken, text)
    # Years before money, or "$1950" becomes nineteen fifty dollars.
    text = _YEAR.sub(lambda m: f"{m[1][:2]} {m[1][2:]}", text)
    text = _MONEY.sub(_money, text)
    text = _BARE_SCALE.sub(lambda m: f"{m[1]} {_SCALE[m[2].lower()]}", text)
    text = _SCORE.sub(r"\1 to \2", text)
    text = re.sub(r"(\d)\s?%", r"\1 percent", text)
    text = _PLURAL_LETTERS.sub(lambda m: f"{' '.join(m[1][:-1])} {m[1][-1]}'s", text)
    return re.sub(r"\s+", " ", text).strip()


# --------------------------------------------------------------------------- #
# The model
# --------------------------------------------------------------------------- #
def _fetch(name: str, target: Path) -> bool:
    import requests

    size, digest = _FILES[name]
    part = target.with_suffix(target.suffix + ".part")
    log.info("fetching %s (%d MB), once", name, size // 1_000_000)
    seen = hashlib.sha256()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with requests.get(_RELEASE + name, stream=True, timeout=(15, 60)) as reply:
            reply.raise_for_status()
            with open(part, "wb") as out:
                for block in reply.iter_content(1 << 20):
                    seen.update(block)
                    out.write(block)
        if seen.hexdigest() != digest:
            raise ValueError("it is not the file we expect")
        part.replace(target)
        return True
    except Exception as exc:  # noqa: BLE001 - the caller has another voice
        log.warning("could not fetch %s: %s", name, exc)
        part.unlink(missing_ok=True)
        return False


def model_files() -> tuple[Path, Path] | None:
    """Where the model and its voices are, fetching them the first time."""
    found = []
    for name, (size, _digest) in _FILES.items():
        home = Path(KOKORO_DIR).expanduser() / name
        for path in (home, *(folder / name for folder in _ALSO_AT)):
            if path.is_file() and path.stat().st_size == size:
                found.append(path)
                break
        else:
            if not _fetch(name, home):
                return None
            found.append(home)
    return found[0], found[1]


@dataclass(frozen=True)
class Delivery:
    """How one line is performed."""

    pace: float = 1.0      # against PIP_VOICE_SPEED
    breath: float = 0.0    # seconds held before the last sentence


DELIVERY = {
    "hook": Delivery(1.03, 0.14),
    "turn": Delivery(0.96, 0.18),
    "tell": Delivery(),
    "ask": Delivery(0.97),
}


class LocalVoice:
    """Speaks lines with Kokoro. One instance loads the model once."""

    def __init__(self) -> None:
        self._model = None

    def _ensure(self) -> bool:
        if self._model is not None:
            return True
        try:
            import kokoro_onnx
        except ImportError:
            log.warning("kokoro-onnx is not installed, so Pip's own voice is not "
                        "available here.")
            return False
        files = model_files()
        if files is None:
            return False
        try:
            self._model = kokoro_onnx.Kokoro(str(files[0]), str(files[1]))
        except Exception as exc:  # noqa: BLE001
            log.warning("the voice model did not load: %s", exc)
            return False
        return True

    def _style(self, voice: str):
        """A voice name, or a blend such as "am_fenrir:0.7+am_puck:0.3"."""
        if ":" not in voice:
            return voice
        parts = [p.split(":") for p in voice.split("+")]
        return sum(float(w) * self._model.get_voice_style(n.strip()) for n, w in parts)

    def speak(self, lines: list[str], *, deliveries: list[str] | None = None,
              voice: str = "", speed: float = 0.0,
              sober: bool = False) -> list[bytes] | None:
        """One clip of 24 kHz mono PCM per line, or None if any line failed.

        `deliveries` names an entry of DELIVERY for each line. A story Pip is
        kept out of is read at one even pace.

        All or nothing for the reason voice.py gives: a reel that narrates half
        of itself reads as broken.
        """
        voice = voice or (PIP_VOICE_SOBER if sober else PIP_VOICE)
        speed = speed or (PIP_VOICE_SOBER_SPEED if sober else PIP_VOICE_SPEED)
        if not self._ensure():
            return None
        try:
            import numpy as np

            style, clips = self._style(voice), []
            for i, line in enumerate(lines):
                how = Delivery() if sober or not deliveries else DELIVERY[deliveries[i]]
                # The first letter of a voice is its accent: b for British.
                audio, rate = self._model.create(
                    say_as(line), voice=style,
                    speed=speed * how.pace,
                    lang="en-gb" if voice.startswith("b") else "en-us")
                if rate != TTS_SAMPLE_RATE or not len(audio):
                    raise RuntimeError(f"{len(audio)} samples at {rate} Hz")
                clip = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
                clips.append(hold_before_the_last(line, clip, how.breath))
            return clips
        except Exception as exc:  # noqa: BLE001 - the caller has another voice
            log.warning("Pip's voice failed (%s): %s", voice, exc)
            return None


# --------------------------------------------------------------------------- #
# Where each word falls
# --------------------------------------------------------------------------- #
_SENTENCE_END = re.compile(r"[.!?][\"'”’)\]]*$")
_FRAME = TTS_SAMPLE_RATE // 100          # 10 ms


def _quiet(pcm: bytes) -> list[tuple[float, float]]:
    """Every quiet stretch of a clip long enough to be a breath, edges included."""
    import numpy as np

    samples = np.frombuffer(pcm, "<i2").astype("float32")
    count = len(samples) // _FRAME
    if not count:
        return []
    level = np.sqrt((samples[:count * _FRAME].reshape(count, _FRAME) ** 2).mean(axis=1))
    quiet = level < level.max() * 0.02
    out, start = [], None
    for i, still in enumerate([*quiet, False]):
        if still and start is None:
            start = i
        elif not still and start is not None:
            if i - start >= 9:
                out.append((start / 100, i / 100))
            start = None
    return out


def _pauses(pcm: bytes) -> list[tuple[float, float]]:
    """The quiet stretches between words, without the ones at either end."""
    last = len(pcm) / 2 / TTS_SAMPLE_RATE - 0.02
    return [(a, b) for a, b in _quiet(pcm) if a > 0 and b < last]


def hold_before_the_last(line: str, pcm: bytes, seconds: float) -> bytes:
    """Lengthen the breath before a line's last sentence, so the point lands."""
    sentences = len(re.findall(r"[.!?](?=\s+\S)", line))
    pauses = _pauses(pcm) if seconds > 0 and sentences else []
    # The longest ones are the sentence breaks; commas are shorter.
    breaks = sorted(sorted(pauses, key=lambda p: p[0] - p[1])[:sentences])
    if len(breaks) < sentences or not breaks:
        return pcm
    start, end = breaks[-1]
    at = int((start + end) / 2 * TTS_SAMPLE_RATE) * 2
    return pcm[:at] + bytes(int(seconds * TTS_SAMPLE_RATE) * 2) + pcm[at:]


def word_starts(line: str, pcm: bytes) -> list[float]:
    """When each on-screen word of `line` is said, in seconds into the clip.

    Sentences are placed by the breaths between them, which are easy to hear.
    Words inside a sentence are placed by how long each is to say. That is an
    estimate, but it can only drift for the length of one sentence.
    """
    from .studio.frames import words_of

    words, ends = [], []
    for raw in line.replace("*", "").split():
        if words_of(raw):
            words.append(raw)
            ends.append(bool(_SENTENCE_END.search(raw)))
        elif words and _SENTENCE_END.search(raw):
            ends[-1] = True
    if not words:
        return []
    opening, total = 0.0, len(pcm) / 2 / TTS_SAMPLE_RATE
    for a, b in _quiet(pcm):             # quiet at the ends is not speech
        if a == 0:
            opening = b
        elif b >= total - 0.02:
            total = a
    breaks = [i + 1 for i, end in enumerate(ends[:-1]) if end]
    longest = sorted(_pauses(pcm), key=lambda p: p[0] - p[1])[:len(breaks)]
    if len(longest) < len(breaks):
        breaks, longest = [], []
    edges = sorted(longest)
    spans = list(zip([opening, *(b for _a, b in edges)], [*(a for a, _b in edges), total]))

    out: list[float] = []
    for first, last, (start, end) in zip([0, *breaks], [*breaks, len(words)], spans):
        weights = [len(say_as(w)) + 1 for w in words[first:last]]
        done = 0
        for weight in weights:
            out.append(round(start + (end - start) * done / sum(weights), 3))
            done += weight
    return out

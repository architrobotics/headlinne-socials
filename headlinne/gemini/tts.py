"""Gemini text-to-speech, for reel narration.

Kept separate from ``gemini.client`` because the shape is different: that client
asks for JSON and parses it, this one asks for audio and hands back raw PCM. They
share nothing but the API key.

Two design choices worth knowing:

**Failures return None rather than raising.** A reel with no narration is a
worse reel. A run that dies because a speech endpoint was busy is a lost day. So
every failure here is recoverable by the caller, which falls back to a silent
track and still ships the video.

**The style direction is data, and where it goes depends on the model.** Without
one, Gemini reads news copy with an advertisement's cadence. The 3.8 models take
it as `speech_metadata.style` beside a transcript they read *verbatim*; the
older ones take it as a line of prose above the script. Sending a 3.8 model the
old shape would have it read the stage direction aloud, so each family has its
own request below. The words live in ``config.REEL_VOICE_STYLE``.

**The API version is pinned, on purpose.** Speech only exists on ``v1beta``.
google-genai 3.0.0 (6 Nov 2026) moved the SDK's default to ``v1``, requirements
asked for any version, and from the next morning every speech call was a 404 and
every reel went out silent for six weeks on a green build.
"""

from __future__ import annotations

import base64
import io
import re
import time
import wave

from ..config import (REEL_TTS_FALLBACK_MODELS, REEL_TTS_MAX_RETRIES,
                      REEL_TTS_MIN_INTERVAL, REEL_TTS_MODEL, REEL_VOICE_STYLE,
                      SECRETS, TTS_CHANNELS, TTS_SAMPLE_RATE, TTS_SAMPLE_WIDTH)
from ..logging_setup import get_logger

log = get_logger("gemini.tts")

# See the module docstring: the SDK's own default serves no speech models.
API_VERSION = "v1beta"

_BYTES_PER_SECOND = TTS_SAMPLE_RATE * TTS_SAMPLE_WIDTH * TTS_CHANNELS

# Quota detection lives in client.py so the text and speech clients cannot
# disagree about what "out of quota" looks like. It was written here first.
from .client import is_rate_limit as _is_rate_limit  # noqa: E402
from .client import retry_after as _retry_after  # noqa: E402


def _status(exc: Exception) -> int:
    """The HTTP status an SDK error carries, or 0 when it has none.

    The two halves of the SDK raise different classes (`code` on one,
    `status_code` on the other), and both print the number first.
    """
    for name in ("code", "status_code"):
        value = getattr(exc, name, None)
        if isinstance(value, int):
            return value
    match = re.match(r"\D{0,24}([45]\d\d)\b", str(exc))
    return int(match.group(1)) if match else 0


def _is_permanent(exc: Exception) -> bool:
    """A refusal that waiting cannot fix: a retired model, a bad request."""
    return 400 <= _status(exc) < 500 and not _is_rate_limit(exc)


def speaks_interactions(model: str) -> bool:
    """Whether a model takes the Interactions request (Gemini 3.8 and later)."""
    match = re.match(r"gemini-(\d+)(?:\.(\d+))?", model or "")
    return bool(match) and (int(match.group(1)), int(match.group(2) or 0)) >= (3, 8)


def pcm_seconds(pcm: bytes) -> float:
    """Length of a raw PCM buffer in seconds.

    The format is fixed and known, so this is arithmetic rather than a probe.
    """
    return len(pcm) / float(_BYTES_PER_SECOND)


def silence(seconds: float) -> bytes:
    """A run of silence in the same PCM format, for padding between lines."""
    frames = max(0, int(round(seconds * TTS_SAMPLE_RATE)))
    return b"\x00" * (frames * TTS_SAMPLE_WIDTH * TTS_CHANNELS)


class TTSClient:
    """Turns a line of script into spoken PCM."""

    def __init__(self, api_key: str | None = None, model: str = REEL_TTS_MODEL,
                 min_interval: float = REEL_TTS_MIN_INTERVAL,
                 fallback_models: tuple[str, ...] = REEL_TTS_FALLBACK_MODELS):
        # Quota is per model, so the fallbacks are extra allowance rather than
        # merely extra chances. Order matters: best voice first.
        self.models = [model, *(m for m in fallback_models if m and m != model)]
        self.min_interval = max(0.0, float(min_interval))
        self._api_key = api_key or SECRETS.gemini_api_key
        self._client = None
        self._last_call = 0.0
        # Once a model starts refusing it will keep refusing for the rest of the
        # run, so remember where we got to and start there next time instead of
        # rediscovering it line by line.
        self._model_index = 0

    @property
    def model(self) -> str:
        """The model currently in use."""
        return self.models[min(self._model_index, len(self.models) - 1)]

    def _wait_for_slot(self) -> None:
        """Space calls out so we do not walk into the quota in the first place.

        Reacting to 429s alone is not enough: a burst of seven requests against
        a three-per-minute limit spends most of its retries being refused, and
        the run gives up before it finishes the reel. Pacing up front turns a
        likely failure into a slow success.
        """
        if self.min_interval <= 0:
            return
        elapsed = time.monotonic() - self._last_call
        if self._last_call and elapsed < self.min_interval:
            wait = self.min_interval - elapsed
            log.debug("pacing TTS, waiting %.1fs for the next slot", wait)
            time.sleep(wait)

    def _ensure_client(self) -> bool:
        if self._client is not None:
            return True
        if not self._api_key:
            log.warning("GEMINI_API_KEY is not set, so reels will have no voiceover.")
            return False
        try:
            from google import genai  # imported lazily
        except ImportError:  # pragma: no cover - dependency is in requirements
            log.warning("google-genai is not installed, so reels will have no voiceover.")
            return False
        self._client = genai.Client(api_key=self._api_key,
                                    http_options={"api_version": API_VERSION})
        return True

    def _speak(self, model: str, text: str, voice: str,
               direction: str) -> bytes | None:
        """One request to one model, in the shape that model expects."""
        if speaks_interactions(model):
            part: dict = {"type": "text", "text": text}
            if direction:
                part["annotations"] = [{"type": "speech_metadata",
                                        "style": direction}]
            reply = self._client.interactions.create(
                model=model,
                input=[{"type": "user_input", "content": [part]}],
                response_format={"type": "audio", "mime_type": "audio/l16",
                                 "sample_rate": TTS_SAMPLE_RATE},
                generation_config={"speech_config": [{"voice": voice}]},
            )
            return _as_pcm(getattr(getattr(reply, "output_audio", None),
                                   "data", None))

        from google.genai import types

        # The older models read the 3.8 pause marks out loud.
        text = re.sub(r"\s*<[a-z -]+>", "", text)
        config = types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)
                )
            ),
        )
        prompt = f"{direction}\n\n{text}" if direction else text
        return _as_pcm(_extract_audio(self._client.models.generate_content(
            model=model, contents=prompt, config=config)))

    def synthesize(self, text: str, *, voice: str, style: str = "") -> bytes | None:
        """Speak one line. Returns raw PCM, or None if it could not be produced.

        `style` is a key into ``config.REEL_VOICE_STYLE``, not the direction
        itself, so every reel stays consistent with whatever is configured there.
        """
        text = (text or "").strip()
        if not text:
            return None
        if not self._ensure_client():
            return None

        direction = REEL_VOICE_STYLE.get(style, "")
        last_err: Exception | None = None
        # Models that refused for a reason no wait will change.
        gone: set[str] = set()
        for round_number in range(1, REEL_TTS_MAX_RETRIES + 1):
            waits: list[float] = []

            # One pass across every model still worth trying. A refusal from one
            # is not a reason to wait, because the next model has its own quota,
            # so we move on immediately and only sleep once nothing is left.
            for index in range(self._model_index, len(self.models)):
                model = self.models[index]
                if model in gone:
                    continue
                self._wait_for_slot()
                try:
                    pcm = self._speak(model, text, voice, direction)
                    self._last_call = time.monotonic()
                    if pcm:
                        if index != self._model_index:
                            log.info("TTS now using %s", model)
                            self._model_index = index
                        return pcm
                    last_err = RuntimeError("response carried no audio")
                except Exception as exc:  # noqa: BLE001 - try the next model
                    self._last_call = time.monotonic()
                    last_err = exc

                if _is_rate_limit(last_err):
                    waits.append(_retry_after(last_err) or 30.0)
                    log.info("%s is rate limited", model)
                    continue
                if _is_permanent(last_err):
                    log.warning("%s refused outright, not retrying it: %s",
                                model, last_err)
                    gone.add(model)
                    if _status(last_err) != 404:
                        # A request it calls malformed is malformed for every
                        # model that takes the same shape. A missing model says
                        # nothing about the next one, so 404 only rules out one.
                        gone.update(m for m in self.models
                                    if speaks_interactions(m)
                                    == speaks_interactions(model))
                    continue
                break  # a server or network fault: wait, then try again

            if gone.issuperset(self.models[self._model_index:]):
                break
            if round_number >= REEL_TTS_MAX_RETRIES:
                break

            # Everything available is refusing, so now the wait is worth it. Use
            # the shortest window any model offered rather than guessing.
            wait = (min(waits) + 1.0) if waits else min(2 ** round_number, 30)
            log.warning("all TTS models unavailable (%s), waiting %.0fs",
                        "rate limited" if waits else "error", wait)
            time.sleep(wait)

        log.error("TTS failed for %r across %d model(s): %s",
                  text[:60], len(self.models), last_err)
        return None


def _as_pcm(data) -> bytes | None:
    """Raw 24 kHz mono PCM, whatever wrapper the audio arrived in.

    The newer endpoint returns base64 text, and a WAV file when it ignores the
    format we asked for. A RIFF header written into the track as samples is an
    audible click, and a different rate is Pip at the wrong speed.
    """
    if not data:
        return None
    if isinstance(data, str):
        data = base64.b64decode(data)
    if not data.startswith(b"RIFF"):
        return data
    with wave.open(io.BytesIO(data), "rb") as wf:
        shape = (wf.getframerate(), wf.getsampwidth(), wf.getnchannels())
        if shape != (TTS_SAMPLE_RATE, TTS_SAMPLE_WIDTH, TTS_CHANNELS):
            raise RuntimeError(f"unexpected audio format {shape}")
        return wf.readframes(wf.getnframes())


def _extract_audio(response) -> bytes | None:
    """Pull the PCM out of a generate_content response.

    Walks the parts rather than indexing the first one, because a response can
    carry a text part alongside the audio.
    """
    try:
        parts = response.candidates[0].content.parts
    except (AttributeError, IndexError, TypeError):
        return None
    for part in parts or []:
        inline = getattr(part, "inline_data", None)
        data = getattr(inline, "data", None)
        if data:
            return data
    return None

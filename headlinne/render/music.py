"""Lo-fi under Pip, mixed into the video itself.

Instagram's own library needs a Facebook link in Buffer. These tracks live in
assets/music and need nothing: they are in the file wherever it goes. All are by
HoliznaCC0 and dedicated to the public domain (CC0), see
assets/music/README.md: no credit owed, no licence to lapse.

The voice is never touched. The music is cut to the length of the video, thinned
where speech lives, and turned down further whenever Pip is talking.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from .. import config
from ..logging_setup import get_logger

log = get_logger("render.music")

MUSIC_DIR = Path(__file__).resolve().parents[2] / "assets" / "music"

# The files are all stored at this loudness, so one setting fits every track.
STORED_LUFS = -20.0
# A reel that lost its voice has only this to hear.
ALONE_LUFS = -16.0
FADE_OUT = 1.6

# A dip where consonants are, so the words stay on top on a phone speaker.
_THIN = "equalizer=f=1900:t=q:w=0.5:g=-5,equalizer=f=3600:t=q:w=0.9:g=-3"
# Down about 5 dB under a word and back up inside a pause, slow enough not to pump.
_DUCK = "sidechaincompress=threshold=0.03:ratio=2.2:attack=25:release=420:knee=5"


def tracks() -> list[Path]:
    return sorted(MUSIC_DIR.glob("*.mp3"))


def track_for(day_ordinal: int, *, sensitive: bool = False) -> Path | None:
    """The day's tune, or None: switched off, left to Instagram, or a sad story.

    The two voices alternate every day, so an odd number of tracks lets each
    voice be heard with each of them.
    """
    if sensitive or not config.REEL_MUSIC or config.REEL_MUSIC_SOURCE == "instagram":
        return None
    found = tracks()
    if not found:
        log.warning("no music: there are no tracks in %s", MUSIC_DIR)
        return None
    return found[day_ordinal % len(found)]


def lay_under(voice: Path | None, track: Path, seconds: float, out_path: Path) -> Path | None:
    """Write `voice` with `track` beneath it, `seconds` long. None if it could not.

    With no voice the music plays alone. A failure costs the music, never the reel.
    """
    from .motion import ffmpeg_binary

    binary = ffmpeg_binary()
    if not binary:
        return None
    level = (config.REEL_MUSIC_LEVEL if voice else ALONE_LUFS) - STORED_LUFS
    bed = (f"atrim=0:{seconds:.3f},asetpts=PTS-STARTPTS,aresample=48000,"
           f"aformat=channel_layouts=stereo,{_THIN + ',' if voice else ''}volume={level:.1f}dB,"
           f"afade=t=in:d=0.12,afade=t=out:st={max(0.0, seconds - FADE_OUT):.3f}:d={FADE_OUT}")
    if voice:
        inputs = ["-i", str(voice), "-stream_loop", "-1", "-i", str(track)]
        graph = (f"[0:a]aresample=48000,aformat=channel_layouts=stereo,"
                 f"apad=whole_dur={seconds:.3f},asplit[v][key];[1:a]{bed}[m];"
                 f"[m][key]{_DUCK}[low];[v][low]amix=inputs=2:normalize=0:duration=first,"
                 f"alimiter=limit=0.86:level=0:attack=3:release=60[out]")
    else:
        inputs = ["-stream_loop", "-1", "-i", str(track)]
        graph = f"[0:a]{bed}[out]"
    try:
        subprocess.run([binary, "-y", "-loglevel", "error", "-nostdin", *inputs,
                        "-filter_complex", graph, "-map", "[out]", "-t", f"{seconds:.3f}",
                        "-c:a", "pcm_s16le", str(out_path)],
                       check=True, capture_output=True, timeout=120)
        if out_path.stat().st_size < seconds * 48000 * 4 * 0.98:
            raise RuntimeError("the mix came out short")
        log.info("music: %s under %s", track.stem, voice.name if voice else "a silent reel")
        return out_path
    except Exception as exc:  # noqa: BLE001 - the reel goes out without music
        log.warning("no music: %s could not be mixed in: %s", track.stem, exc)
        out_path.unlink(missing_ok=True)
        return None

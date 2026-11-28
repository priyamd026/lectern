"""Text to speech. Every clip ends up as a 24 kHz mono WAV so they can be joined exactly."""
import asyncio
import shutil
import subprocess
import sys
import wave
from pathlib import Path

from .config import settings

RATE = 24000


def ffmpeg_exe() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg  # bundles an ffmpeg binary, so no brew install is needed

    return imageio_ffmpeg.get_ffmpeg_exe()


def to_wav(src: Path, dst: Path) -> None:
    subprocess.run(
        [ffmpeg_exe(), "-v", "error", "-y", "-i", str(src), "-ac", "1", "-ar", str(RATE), "-sample_fmt", "s16", str(dst)],
        check=True,
    )


def wav_duration(path: Path) -> float:
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def silence(path: Path, seconds: float) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"\x00\x00" * int(RATE * seconds))


def _edge(text: str, voice: str, mp3: Path) -> None:
    import edge_tts

    async def run():
        await edge_tts.Communicate(text, voice, rate=settings.tts_rate).save(str(mp3))

    asyncio.run(run())


def _say(text: str, voice: str, aiff: Path) -> None:
    subprocess.run(["say", "-o", str(aiff), text], check=True, timeout=120)


def synthesize(text: str, voice: str, out_wav: Path) -> tuple[float, str]:
    """Speak `text` into out_wav. Returns (length in seconds, engine used).

    Tries the configured engine, then falls back (edge -> macOS say -> silent timing track),
    so a lecture always renders even offline.
    """
    engines = {"edge": ["edge", "say", "silent"], "say": ["say", "silent"], "silent": ["silent"]}
    errors = []
    for engine in engines.get(settings.tts_engine, ["edge", "say", "silent"]):
        try:
            if engine == "edge":
                tmp = out_wav.with_suffix(".mp3")
                for attempt in range(3):
                    try:
                        _edge(text, voice, tmp)
                        break
                    except Exception:  # noqa: BLE001  (transient network errors)
                        if attempt == 2:
                            raise
                to_wav(tmp, out_wav)
                tmp.unlink(missing_ok=True)
            elif engine == "say":
                if sys.platform != "darwin":
                    continue
                tmp = out_wav.with_suffix(".aiff")
                _say(text, voice, tmp)
                to_wav(tmp, out_wav)
                tmp.unlink(missing_ok=True)
            else:
                silence(out_wav, max(1.5, len(text.split()) / 2.6))  # ~156 words per minute
            return wav_duration(out_wav), engine
        except Exception as e:  # noqa: BLE001
            errors.append(f"{engine}: {e}")
    raise RuntimeError("Text to speech failed: " + "; ".join(errors))


def join_wavs(parts: list[Path], out: Path) -> None:
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        for p in parts:
            with wave.open(str(p)) as r:
                w.writeframes(r.readframes(r.getnframes()))

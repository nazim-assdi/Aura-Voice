import math
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg


def process_audio(
    audio: bytes,
    *,
    pitch_semitones: float = 0.0,
    clarity: float = 0.0,
) -> bytes:
    """Apply real FFmpeg pitch and presence processing and return an MP3."""
    if not audio:
        raise ValueError("Audio input is empty.")
    if not -6.0 <= pitch_semitones <= 6.0:
        raise ValueError("Pitch adjustment must be between -6 and +6 semitones.")
    if not 0.0 <= clarity <= 1.0:
        raise ValueError("Clarity amount must be between 0 and 1.")
    if abs(pitch_semitones) < 0.001 and clarity < 0.001:
        return audio

    factor = math.pow(2.0, pitch_semitones / 12.0)
    clarity_db = clarity * 5.0
    filters = [
        "aresample=44100",
        f"asetrate=44100*{factor:.8f}",
        "aresample=44100",
        f"atempo={1.0 / factor:.8f}",
        "highpass=f=75",
        f"equalizer=f=2800:t=q:w=1.1:g={clarity_db:.2f}",
        "acompressor=threshold=-22dB:ratio=2.0:attack=18:release=120",
        "alimiter=limit=0.96",
    ]
    with tempfile.TemporaryDirectory(prefix="aura-audio-") as folder:
        source = Path(folder) / "source.bin"
        output = Path(folder) / "processed.mp3"
        source.write_bytes(audio)
        result = subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error",
                "-y", "-i", str(source), "-af", ",".join(filters),
                "-codec:a", "libmp3lame", "-b:a", "192k", str(output),
            ],
            capture_output=True, timeout=180,
        )
        if result.returncode != 0 or not output.exists():
            raise RuntimeError("Audio processing failed. Check that the uploaded file is valid audio.")
        processed = output.read_bytes()
        if not processed:
            raise RuntimeError("Audio processing returned an empty result.")
        return processed

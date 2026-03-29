from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any


def _extract_audio_with_ffmpeg(media_path: Path, sample_rate: int = 16000) -> Path:
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is required but not installed or not in PATH.")
    tmp_dir = Path(tempfile.mkdtemp(prefix="yt_clip_audio_"))
    wav_path = tmp_dir / "audio.wav"
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(media_path),
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        str(wav_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg audio extraction failed: {proc.stderr[-500:]}")
    return wav_path


def _load_whisper_model(model_name: str) -> Any:
    try:
        import whisper  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Whisper package is required for fallback transcription. "
            "Install with: pip install openai-whisper"
        ) from exc
    return whisper.load_model(model_name)


def transcribe_media_with_whisper(
    media_path: str,
    language: str = "ja",
    model_name: str = "base",
) -> list[dict[str, Any]]:
    path = Path(media_path)
    if not path.exists():
        raise FileNotFoundError(f"Media not found: {media_path}")

    wav_path = _extract_audio_with_ffmpeg(path)
    model = _load_whisper_model(model_name)
    result = model.transcribe(str(wav_path), language=language, task="transcribe")

    segments = []
    for seg in result.get("segments", []):
        start = float(seg.get("start", 0.0))
        end = float(seg.get("end", start))
        text = str(seg.get("text", "")).strip()
        segments.append({"start": round(start, 3), "end": round(end, 3), "text": text})
    return segments

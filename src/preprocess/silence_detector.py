from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path


SILENCE_START_PATTERN = re.compile(r"silence_start:\s*([0-9.]+)")
SILENCE_END_PATTERN = re.compile(r"silence_end:\s*([0-9.]+)")


def detect_silence_segments(
    media_path: str,
    noise_db: int = -35,
    min_silence_duration: float = 0.4,
) -> list[dict[str, float | str]]:
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is required but not installed or not in PATH.")
    if not Path(media_path).exists():
        raise FileNotFoundError(f"Media not found: {media_path}")

    cmd = [
        "ffmpeg",
        "-i",
        media_path,
        "-af",
        f"silencedetect=noise={noise_db}dB:d={min_silence_duration}",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    stderr = proc.stderr
    # silencedetectはstderrに解析結果を出す。ffmpeg自体の終了コードは成功でも0/非0がありうる。
    starts = [float(m.group(1)) for m in SILENCE_START_PATTERN.finditer(stderr)]
    ends = [float(m.group(1)) for m in SILENCE_END_PATTERN.finditer(stderr)]

    segments: list[dict[str, float | str]] = []
    for index, start in enumerate(starts):
        end = ends[index] if index < len(ends) else start
        segments.append(
            {"start": round(start, 3), "end": round(end, 3), "text": ""}
        )
    return segments

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def extract_thumbnail(
    input_video: str,
    output_image: str,
    timestamp_sec: float = 1.0,
) -> None:
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is required but not found in PATH.")
    if not Path(input_video).exists():
        raise FileNotFoundError(f"Input video not found: {input_video}")

    Path(output_image).parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        str(timestamp_sec),
        "-i",
        input_video,
        "-frames:v",
        "1",
        output_image,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"Thumbnail extraction failed: {proc.stderr[-500:]}")

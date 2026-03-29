from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def burn_subtitles(
    input_video: str,
    subtitle_file: str,
    output_video: str,
    font_size: int = 22,
) -> None:
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is required but not found in PATH.")
    if not Path(input_video).exists():
        raise FileNotFoundError(f"Input video not found: {input_video}")
    if not Path(subtitle_file).exists():
        raise FileNotFoundError(f"Subtitle file not found: {subtitle_file}")

    Path(output_video).parent.mkdir(parents=True, exist_ok=True)
    # Windows向けにパス区切りをエスケープする。
    subtitle_arg = subtitle_file.replace("\\", "\\\\").replace(":", "\\:")
    subtitle_filter = (
        f"subtitles='{subtitle_arg}':force_style='FontSize={font_size},"
        "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2'"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        input_video,
        "-vf",
        subtitle_filter,
        "-c:a",
        "copy",
        output_video,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"Subtitle burn failed: {proc.stderr[-500:]}")

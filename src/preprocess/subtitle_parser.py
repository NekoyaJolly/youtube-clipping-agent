from __future__ import annotations

import html
import re
from pathlib import Path

TIMESTAMP_PATTERN = re.compile(
    r"(?P<start>\d{2}:\d{2}:\d{2}\.\d{3})\s+-->\s+(?P<end>\d{2}:\d{2}:\d{2}\.\d{3})"
)
TAG_PATTERN = re.compile(r"<[^>]+>")


def _timestamp_to_seconds(value: str) -> float:
    hours, minutes, seconds = value.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _normalize_text(value: str) -> str:
    text = TAG_PATTERN.sub("", value)
    text = html.unescape(text)
    text = text.replace("\u200b", "").strip()
    return " ".join(text.split())


def parse_vtt_subtitle(path: str | Path) -> list[dict[str, float | str]]:
    subtitle_path = Path(path)
    blocks = re.split(r"\r?\n\r?\n+", subtitle_path.read_text(encoding="utf-8"))
    segments: list[dict[str, float | str]] = []
    for block in blocks:
        lines = [line.strip("\ufeff") for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        timestamp_line = ""
        text_lines: list[str] = []
        for line in lines:
            if TIMESTAMP_PATTERN.search(line):
                timestamp_line = line
                continue
            if line == "WEBVTT" or line.startswith("Kind:") or line.startswith("Language:"):
                continue
            text_lines.append(line)
        if not timestamp_line or not text_lines:
            continue
        match = TIMESTAMP_PATTERN.search(timestamp_line)
        if match is None:
            continue
        start = _timestamp_to_seconds(match.group("start"))
        end = _timestamp_to_seconds(match.group("end"))
        text = _normalize_text(" ".join(text_lines))
        if not text:
            continue
        if segments and segments[-1]["text"] == text:
            continue
        segments.append({"start": round(start, 3), "end": round(end, 3), "text": text})
    return segments

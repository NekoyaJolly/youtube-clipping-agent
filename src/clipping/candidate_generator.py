from __future__ import annotations

from typing import Any


def generate_candidate_windows(
    transcript_segments: list[dict[str, Any]],
    min_seconds: float,
    max_seconds: float,
    source_video_id: str,
) -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []
    n = len(transcript_segments)
    clip_seq = 1
    for i in range(n):
        start = float(transcript_segments[i].get("start", 0.0))
        end = start
        texts: list[str] = []
        for j in range(i, n):
            seg = transcript_segments[j]
            end = float(seg.get("end", end))
            text = str(seg.get("text", "")).strip()
            if text:
                texts.append(text)
            duration = end - start
            if duration < min_seconds:
                continue
            if duration > max_seconds:
                break
            windows.append(
                {
                    "clip_id": f"clip_{clip_seq:04d}",
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "duration": round(duration, 3),
                    "text": " ".join(texts).strip(),
                    "source_video_id": source_video_id,
                }
            )
            clip_seq += 1
    return windows


def remove_context_broken_candidates(
    windows: list[dict[str, Any]],
    min_text_length: int = 15,
) -> list[dict[str, Any]]:
    return [w for w in windows if len(str(w.get("text", "")).strip()) >= min_text_length]


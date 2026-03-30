from __future__ import annotations

from typing import Any


def _join_text(segments: list[dict[str, Any]], *, max_chars: int = 1200) -> str:
    text = " ".join(str(seg.get("text", "")).strip() for seg in segments if str(seg.get("text", "")).strip())
    return text[:max_chars]


def _split_by_time_gap(
    transcript_segments: list[dict[str, Any]],
    *,
    gap_threshold_seconds: float,
) -> list[list[dict[str, Any]]]:
    if not transcript_segments:
        return []
    groups: list[list[dict[str, Any]]] = []
    current_group: list[dict[str, Any]] = [transcript_segments[0]]
    prev_end = float(transcript_segments[0].get("end", 0.0))

    for segment in transcript_segments[1:]:
        start = float(segment.get("start", 0.0))
        if start - prev_end >= gap_threshold_seconds:
            groups.append(current_group)
            current_group = [segment]
        else:
            current_group.append(segment)
        prev_end = float(segment.get("end", start))
    groups.append(current_group)
    return groups


def _merge_short_groups(
    groups: list[list[dict[str, Any]]],
    *,
    min_topic_seconds: float,
) -> list[list[dict[str, Any]]]:
    if not groups:
        return []
    merged: list[list[dict[str, Any]]] = []
    for group in groups:
        start = float(group[0].get("start", 0.0))
        end = float(group[-1].get("end", start))
        duration = end - start
        if duration >= min_topic_seconds or not merged:
            merged.append(group)
            continue
        merged[-1].extend(group)
    return merged


def _split_group_by_fixed_seconds(
    group: list[dict[str, Any]],
    *,
    chunk_seconds: float,
) -> list[list[dict[str, Any]]]:
    if not group or chunk_seconds <= 0:
        return [group]
    chunks: list[list[dict[str, Any]]] = []
    current_chunk: list[dict[str, Any]] = []
    chunk_start = float(group[0].get("start", 0.0))
    for segment in group:
        seg_start = float(segment.get("start", 0.0))
        if current_chunk and (seg_start - chunk_start) >= chunk_seconds:
            chunks.append(current_chunk)
            current_chunk = [segment]
            chunk_start = seg_start
            continue
        current_chunk.append(segment)
    if current_chunk:
        chunks.append(current_chunk)
    return chunks


def _build_windows_from_chunk(
    chunk: list[dict[str, Any]],
    *,
    min_topic_seconds: float,
    max_topic_seconds: float,
) -> list[tuple[float, float, str]]:
    windows: list[tuple[float, float, str]] = []
    n = len(chunk)
    for i in range(n):
        start = float(chunk[i].get("start", 0.0))
        texts: list[str] = []
        end = start
        for j in range(i, n):
            segment = chunk[j]
            end = float(segment.get("end", end))
            text = str(segment.get("text", "")).strip()
            if text:
                texts.append(text)
            duration = end - start
            if duration < min_topic_seconds:
                continue
            if duration > max_topic_seconds:
                break
            windows.append((round(start, 3), round(end, 3), " ".join(texts).strip()))
    return windows


def build_topic_candidates(
    *,
    transcript_segments: list[dict[str, Any]],
    source_video_id: str,
    min_topic_seconds: float,
    max_topic_seconds: float,
    gap_threshold_seconds: float,
    min_text_length: int,
    force_split_seconds: float,
    max_candidates_per_chunk: int,
    hook_keywords: list[str],
    cta_keywords: list[str],
) -> list[dict[str, Any]]:
    groups = _split_by_time_gap(
        transcript_segments=transcript_segments,
        gap_threshold_seconds=gap_threshold_seconds,
    )
    groups = _merge_short_groups(groups, min_topic_seconds=min_topic_seconds)

    chunked_groups: list[list[dict[str, Any]]] = []
    for group in groups:
        chunked_groups.extend(
            _split_group_by_fixed_seconds(
                group,
                chunk_seconds=force_split_seconds,
            )
        )

    candidates: list[dict[str, Any]] = []
    clip_seq = 1
    for chunk in chunked_groups:
        if not chunk:
            continue
        windows = _build_windows_from_chunk(
            chunk,
            min_topic_seconds=min_topic_seconds,
            max_topic_seconds=max_topic_seconds,
        )
        if not windows:
            start = float(chunk[0].get("start", 0.0))
            end = float(chunk[-1].get("end", start))
            if end - start >= min_topic_seconds:
                text = _join_text(chunk)
                windows = [(round(start, 3), round(min(end, start + max_topic_seconds), 3), text)]
        scored_windows: list[tuple[float, tuple[float, float, str], str]] = []
        for start, end, text in windows:
            if len(text.strip()) < min_text_length:
                continue
            score, reason = score_topic_hook(
                text=text,
                duration=max(0.1, end - start),
                hook_keywords=hook_keywords,
                cta_keywords=cta_keywords,
            )
            scored_windows.append((score, (start, end, text), reason))
        if not scored_windows:
            continue
        scored_windows.sort(key=lambda item: item[0], reverse=True)
        for score, (start, end, text), reason in scored_windows[: max(1, max_candidates_per_chunk)]:
            candidates.append(
                {
                    "clip_id": f"topic_{clip_seq:04d}",
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "duration": round(end - start, 3),
                    "text": text,
                    "source_video_id": source_video_id,
                    "topic_score": score,
                    "topic_reason": reason,
                }
            )
            clip_seq += 1
    return candidates


def score_topic_hook(
    *,
    text: str,
    duration: float,
    hook_keywords: list[str],
    cta_keywords: list[str],
) -> tuple[float, str]:
    normalized = text.lower()
    hook_hits = sum(1 for keyword in hook_keywords if keyword.lower() in normalized)
    cta_hits = sum(1 for keyword in cta_keywords if keyword.lower() in normalized)
    density = min(1.0, len(text) / max(1.0, duration * 28.0))
    score_100 = min(100.0, 35.0 + (hook_hits * 10.0) + (cta_hits * 8.0) + (density * 25.0))
    score = round(max(0.0, min(1.0, score_100 / 100.0)), 4)
    reason = f"hook_hits={hook_hits}, cta_hits={cta_hits}, density={density:.2f}"
    return score, reason

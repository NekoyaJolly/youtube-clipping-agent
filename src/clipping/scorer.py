from __future__ import annotations

from typing import Any


def _overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def _silence_penalty(
    start: float,
    end: float,
    silence_segments: list[dict[str, Any]],
    max_allowed_silence_ratio: float,
) -> tuple[float, str]:
    duration = max(0.001, end - start)
    silence_sum = 0.0
    for seg in silence_segments:
        s = float(seg.get("start", 0.0))
        e = float(seg.get("end", s))
        silence_sum += _overlap(start, end, s, e)
    ratio = silence_sum / duration
    if ratio <= max_allowed_silence_ratio:
        return 0.0, f"無音比率 {ratio:.2f} は許容範囲"
    penalty = min(0.8, (ratio - max_allowed_silence_ratio) * 2.5)
    return penalty, f"無音比率 {ratio:.2f} が閾値超過"


def score_candidate(
    candidate: dict[str, Any],
    silence_segments: list[dict[str, Any]],
    emphasis_keywords: list[str],
    max_allowed_silence_ratio: float,
) -> tuple[float, str]:
    text = str(candidate.get("text", ""))
    duration = float(candidate.get("duration", 0.0))
    start = float(candidate.get("start", 0.0))
    end = float(candidate.get("end", 0.0))

    base = 0.45
    density = min(0.35, (len(text) / max(duration, 1.0)) / 80.0)
    keyword_hits = sum(1 for kw in emphasis_keywords if kw.lower() in text.lower())
    keyword_bonus = min(0.2, keyword_hits * 0.05)
    penalty, silence_reason = _silence_penalty(
        start, end, silence_segments, max_allowed_silence_ratio
    )
    score = max(0.0, min(1.0, base + density + keyword_bonus - penalty))
    reason = (
        f"文字密度寄与={density:.2f}, 強調語ヒット={keyword_hits}, "
        f"ペナルティ={penalty:.2f}, {silence_reason}"
    )
    return round(score, 4), reason


from __future__ import annotations

from typing import Any


def _normalize_text(value: str) -> str:
    return " ".join(value.strip().split())


def _contains_prohibited_word(title: str, prohibited_words: list[str]) -> str:
    lower = title.lower()
    for word in prohibited_words:
        if word and word.lower() in lower:
            return word
    return ""


def validate_title_candidates(
    *,
    raw_candidates: list[dict[str, Any]],
    max_chars: int,
    prohibited_words: list[str],
    min_count: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    for idx, item in enumerate(raw_candidates):
        title = _normalize_text(str(item.get("title", "")))
        style = _normalize_text(str(item.get("style", "未分類")))
        reason = _normalize_text(str(item.get("reason", "")))
        if not title:
            rejected.append(
                {
                    "id": f"title_{idx + 1:03d}",
                    "title": title,
                    "style": style,
                    "reason": reason,
                    "status": "rejected",
                    "violation": "empty_title",
                }
            )
            continue
        title_key = title.lower()
        if title_key in seen_titles:
            rejected.append(
                {
                    "id": f"title_{idx + 1:03d}",
                    "title": title,
                    "style": style,
                    "reason": reason,
                    "status": "rejected",
                    "violation": "duplicate_title",
                }
            )
            continue
        if len(title) > max_chars:
            rejected.append(
                {
                    "id": f"title_{idx + 1:03d}",
                    "title": title,
                    "style": style,
                    "reason": reason,
                    "status": "rejected",
                    "violation": f"exceeds_max_chars:{max_chars}",
                }
            )
            continue
        word = _contains_prohibited_word(title, prohibited_words)
        if word:
            rejected.append(
                {
                    "id": f"title_{idx + 1:03d}",
                    "title": title,
                    "style": style,
                    "reason": reason,
                    "status": "rejected",
                    "violation": f"prohibited_word:{word}",
                }
            )
            continue

        seen_titles.add(title_key)
        accepted.append(
            {
                "id": f"title_{len(accepted) + 1:03d}",
                "title": title,
                "style": style,
                "reason": reason,
                "char_count": len(title),
                "status": "accepted",
            }
        )

    if len(accepted) < min_count:
        for item in accepted:
            item["warning"] = f"accepted_count_below_minimum:{min_count}"

    return accepted, rejected

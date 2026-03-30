from __future__ import annotations

import re


def normalize_comment(comment: str) -> str:
    normalized = comment.strip()
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    normalized = re.sub(r"[ \t]+", " ", normalized)
    normalized = re.sub(r"\n{2,}", "\n", normalized)
    normalized = normalized.replace("　", " ")
    return normalized.strip()


def extract_keywords(text: str, *, max_keywords: int = 12) -> list[str]:
    cleaned = re.sub(r"[^\wぁ-んァ-ヶー一-龠 ]+", " ", text.lower())
    tokens = [token.strip() for token in cleaned.split() if len(token.strip()) >= 2]
    unique: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        if token in seen:
            continue
        seen.add(token)
        unique.append(token)
        if len(unique) >= max_keywords:
            break
    return unique

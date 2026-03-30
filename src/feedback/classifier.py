from __future__ import annotations

from typing import Any


def _match_by_keywords(text: str, mapping: dict[str, list[str]], default_value: str) -> str:
    lowered = text.lower()
    best_label = default_value
    best_score = 0
    for label, keywords in mapping.items():
        score = 0
        for keyword in keywords:
            if keyword.lower() in lowered:
                score += 1
        if score > best_score:
            best_score = score
            best_label = label
    return best_label


def classify_feedback(
    *,
    normalized_comment: str,
    status: str,
    rules: dict[str, Any],
) -> dict[str, str]:
    phase7_rules = rules.get("phase7", {})
    classification_rules = rules.get("classification", {})
    stage_keywords = classification_rules.get("stage_keywords", {})
    category_keywords = classification_rules.get("category_keywords", {})

    default_stage = str(phase7_rules.get("default_stage", "other"))
    default_category = str(phase7_rules.get("default_category", "other"))
    severity_map = phase7_rules.get("severity_by_status", {})

    stage = _match_by_keywords(
        normalized_comment,
        {str(k): [str(v) for v in values] for k, values in stage_keywords.items()},
        default_stage,
    )
    category = _match_by_keywords(
        normalized_comment,
        {str(k): [str(v) for v in values] for k, values in category_keywords.items()},
        default_category,
    )
    severity = str(severity_map.get(status, "medium"))
    return {"stage": stage, "category": category, "severity": severity}

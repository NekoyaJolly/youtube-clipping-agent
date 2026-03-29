from __future__ import annotations

from typing import Any


CLIP_RANKER_SYSTEM_PROMPT = """
You are a Japanese content strategist for short-form clipping videos.
Evaluate each clip candidate for publishing quality and engagement.
""".strip()

TITLE_GENERATOR_SYSTEM_PROMPT = """
You are a Japanese YouTube title copywriter.
Create concise, high-impact title candidates without misinformation.
""".strip()

THUMBNAIL_SYSTEM_PROMPT = """
You are a thumbnail reviewer for Japanese YouTube short clips.
Score visual attractiveness and suggest short overlay texts.
""".strip()


def build_clip_ranker_user_prompt(
    *,
    source_title: str,
    source_description: str,
    candidate_rows: list[dict[str, Any]],
    scoring_weights: dict[str, float],
) -> str:
    return (
        "Source video context:\n"
        f"- title: {source_title}\n"
        f"- description: {source_description[:500]}\n\n"
        "Candidates:\n"
        f"{candidate_rows}\n\n"
        "Scoring dimensions: hook, completeness, emotion, density, title_fit, thumbnail_fit.\n"
        f"Weights: {scoring_weights}\n\n"
        "Return JSON schema:\n"
        "{\n"
        '  "evaluations": [\n'
        "    {\n"
        '      "clip_id": "string",\n'
        '      "ai_score": 0-100,\n'
        '      "dimension_scores": {\n'
        '        "hook": 0-100,\n'
        '        "completeness": 0-100,\n'
        '        "emotion": 0-100,\n'
        '        "density": 0-100,\n'
        '        "title_fit": 0-100,\n'
        '        "thumbnail_fit": 0-100\n'
        "      },\n"
        '      "reason": "string"\n'
        "    }\n"
        "  ]\n"
        "}"
    )


def build_title_generator_prompt(
    *,
    clip_context: dict[str, Any],
    channel_title: str,
    source_title: str,
    min_count: int,
    max_chars: int,
    prohibited_words: list[str],
    style_labels: list[str],
) -> str:
    return (
        "Context:\n"
        f"- channel: {channel_title}\n"
        f"- source_title: {source_title}\n"
        f"- clip: {clip_context}\n\n"
        f"Generate at least {min_count} title candidates in Japanese.\n"
        f"Each title must be <= {max_chars} characters.\n"
        f"Do not include prohibited words: {prohibited_words}\n"
        f"Use styles from: {style_labels}\n\n"
        "Return JSON schema:\n"
        "{\n"
        '  "candidates": [\n'
        "    {\n"
        '      "title": "string",\n'
        '      "style": "string",\n'
        '      "reason": "string"\n'
        "    }\n"
        "  ]\n"
        "}"
    )


def build_thumbnail_prompt(
    *,
    clip_title: str,
    title_candidates: list[dict[str, Any]],
    frame_items: list[dict[str, Any]],
    min_count: int,
) -> str:
    return (
        "Clip context:\n"
        f"- clip_title: {clip_title}\n"
        f"- title_candidates: {title_candidates}\n"
        f"- frames: {frame_items}\n\n"
        f"Generate at least {min_count} thumbnail candidates.\n"
        "Each candidate should reference frame_name, provide visual_score(0-100), "
        "hook_text(max 14 Japanese chars), and reason.\n\n"
        "Return JSON schema:\n"
        "{\n"
        '  "candidates": [\n'
        "    {\n"
        '      "frame_name": "string",\n'
        '      "visual_score": 0-100,\n'
        '      "hook_text": "string",\n'
        '      "reason": "string"\n'
        "    }\n"
        "  ]\n"
        "}"
    )

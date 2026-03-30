from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

from src.ai.clients import GeminiVisionModelClient


def _extract_excerpt(
    transcript_segments: list[dict[str, Any]],
    start: float,
    end: float,
    *,
    max_chars: int = 450,
) -> str:
    texts: list[str] = []
    for segment in transcript_segments:
        seg_start = float(segment.get("start", 0.0))
        seg_end = float(segment.get("end", 0.0))
        if seg_end < start or seg_start > end:
            continue
        text = str(segment.get("text", "")).strip()
        if text:
            texts.append(text)
    return " ".join(texts)[:max_chars]


def _extract_frame(
    *,
    source_video_path: str,
    timestamp_sec: float,
    output_path: str,
) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        str(max(0.0, timestamp_sec)),
        "-i",
        source_video_path,
        "-frames:v",
        "1",
        output_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg frame extraction failed: {proc.stderr[-400:]}")


def _evaluate_candidate(
    *,
    client: GeminiVisionModelClient,
    source_title: str,
    source_description: str,
    candidate: dict[str, Any],
    transcript_segments: list[dict[str, Any]],
    source_video_path: str,
    frame_samples_per_candidate: int,
    frame_dir: str,
) -> dict[str, Any]:
    start = float(candidate.get("start", 0.0))
    end = float(candidate.get("end", start))
    duration = max(0.1, end - start)
    sample_points = [0.2, 0.5, 0.8][: max(1, frame_samples_per_candidate)]
    image_paths: list[str] = []
    for idx, ratio in enumerate(sample_points, start=1):
        ts = start + (duration * ratio)
        out_path = str(Path(frame_dir) / f"{candidate.get('clip_id','clip')}_{idx}.jpg")
        _extract_frame(source_video_path=source_video_path, timestamp_sec=ts, output_path=out_path)
        image_paths.append(out_path)

    excerpt = _extract_excerpt(transcript_segments, start, end)
    system_prompt = (
        "You are an expert video clipping evaluator for Japanese social video editing. "
        "Assess if a candidate segment attracts viewers to watch the original full video."
    )
    user_prompt = (
        "Evaluate this candidate and return JSON only.\n"
        f"- source_title: {source_title}\n"
        f"- source_description: {source_description[:400]}\n"
        f"- clip_id: {candidate.get('clip_id','')}\n"
        f"- start: {start}\n"
        f"- end: {end}\n"
        f"- transcript_excerpt: {excerpt}\n\n"
        "Return schema:\n"
        "{\n"
        '  "ai_score": 0-100,\n'
        '  "reason": "string",\n'
        '  "hook_moment": "string"\n'
        "}"
    )
    result = client.generate_json(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        image_paths=image_paths,
        temperature=0.2,
        max_retries=2,
    )
    return {
        "ai_score": float(result.get("ai_score", 0.0)),
        "reason": str(result.get("reason", "")),
        "hook_moment": str(result.get("hook_moment", "")),
        "excerpt": excerpt,
    }


def rerank_with_multimodal_ai(
    *,
    candidates: list[dict[str, Any]],
    transcript_segments: list[dict[str, Any]],
    source_video_path: str,
    source_title: str,
    source_description: str,
    api_key: str,
    vision_model: str,
    fallback_vision_models: list[str],
    max_candidates_for_ai: int,
    frame_samples_per_candidate: int,
    rule_score_weight: float,
    ai_score_weight: float,
    progress_callback: Callable[[str], None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is required for multimodal clipping but not found.")
    if not Path(source_video_path).exists():
        raise FileNotFoundError(f"source video not found: {source_video_path}")
    if not api_key.strip():
        raise RuntimeError("GEMINI_API_KEY is required for multimodal clipping.")

    client = GeminiVisionModelClient(
        api_key=api_key,
        model=vision_model,
        fallback_models=fallback_vision_models,
    )
    sorted_candidates = sorted(
        candidates,
        key=lambda item: float(item.get("score", 0.0)),
        reverse=True,
    )
    target_candidates = sorted_candidates[: max(1, max_candidates_for_ai)]
    ai_by_clip_id: dict[str, dict[str, Any]] = {}

    with tempfile.TemporaryDirectory(prefix="clip-mm-") as frame_dir:
        total = len(target_candidates)
        for idx, candidate in enumerate(target_candidates, start=1):
            clip_id = str(candidate.get("clip_id", ""))
            if not clip_id:
                continue
            if progress_callback is not None:
                progress_callback(f"multimodal評価 {idx}/{total}: {clip_id}")
            ai_by_clip_id[clip_id] = _evaluate_candidate(
                client=client,
                source_title=source_title,
                source_description=source_description,
                candidate=candidate,
                transcript_segments=transcript_segments,
                source_video_path=source_video_path,
                frame_samples_per_candidate=frame_samples_per_candidate,
                frame_dir=frame_dir,
            )

    merged_candidates: list[dict[str, Any]] = []
    for candidate in candidates:
        merged = dict(candidate)
        rule_score_01 = float(merged.get("score", 0.0))
        rule_score_100 = max(0.0, min(100.0, rule_score_01 * 100.0))
        ai_result = ai_by_clip_id.get(str(candidate.get("clip_id", "")))
        ai_score = rule_score_100 if ai_result is None else float(ai_result.get("ai_score", rule_score_100))
        combined_100 = (rule_score_100 * rule_score_weight) + (ai_score * ai_score_weight)
        merged["rule_score"] = round(rule_score_01, 4)
        merged["ai_score"] = round(ai_score, 2)
        merged["score"] = round(max(0.0, min(1.0, combined_100 / 100.0)), 4)
        if ai_result is not None:
            merged["multimodal_reason"] = ai_result.get("reason", "")
            merged["hook_moment"] = ai_result.get("hook_moment", "")
            merged["excerpt"] = ai_result.get("excerpt", "")
        merged_candidates.append(merged)

    merged_candidates.sort(key=lambda item: float(item.get("score", 0.0)), reverse=True)
    evaluation_payload = {
        "schema_version": "1.0.0",
        "multimodal_enabled": True,
        "vision_model": vision_model,
        "fallback_vision_models": fallback_vision_models,
        "evaluated_count": len(ai_by_clip_id),
        "weights": {
            "rule_score_weight": rule_score_weight,
            "ai_score_weight": ai_score_weight,
        },
        "evaluations": [
            {
                "clip_id": clip_id,
                "ai_score": result.get("ai_score", 0.0),
                "reason": result.get("reason", ""),
                "hook_moment": result.get("hook_moment", ""),
            }
            for clip_id, result in ai_by_clip_id.items()
        ],
    }
    return merged_candidates, evaluation_payload

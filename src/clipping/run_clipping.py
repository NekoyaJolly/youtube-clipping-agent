from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from candidate_generator import (
    generate_candidate_windows,
    remove_context_broken_candidates,
)
from multimodal_selector import rerank_with_multimodal_ai
from scorer import score_candidate
from topic_selector import build_topic_candidates, score_topic_hook


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _load_rules(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _load_dotenv(dotenv_path: Path = PROJECT_ROOT / ".env") -> None:
    if not dotenv_path.exists():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = value


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase3 切り抜き候補抽出CLI")
    parser.add_argument("--transcript", default="outputs/transcript.json")
    parser.add_argument("--silence", default="outputs/silence_segments.json")
    parser.add_argument("--rules", default="configs/clipping_rules.yaml")
    parser.add_argument("--source-video-id", default="unknown_video")
    parser.add_argument("--source-video-path", default="")
    parser.add_argument("--source-title", default="")
    parser.add_argument("--source-description", default="")
    parser.add_argument("--vision-model", default="")
    parser.add_argument("--fallback-vision-models", default="")
    parser.add_argument("--output-profile", default="")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--output", default="outputs/clip_candidates.json")
    return parser.parse_args()


def main() -> int:
    started_at = time.perf_counter()

    def log_progress(message: str) -> None:
        elapsed = time.perf_counter() - started_at
        print(f"[Phase3][+{elapsed:.1f}s] {message}", flush=True)

    _load_dotenv()
    args = parse_args()
    log_progress("開始: クリップ候補抽出")
    transcript_payload = _read_json(Path(args.transcript))
    silence_payload = _read_json(Path(args.silence))
    rules = _load_rules(Path(args.rules))

    transcript_segments = transcript_payload.get("segments", [])
    silence_segments = silence_payload.get("segments", [])
    if not transcript_segments:
        transcript_errors = transcript_payload.get("errors", [])
        detailed_reason = (
            f"transcript errors: {transcript_errors}"
            if transcript_errors
            else "transcript segments are empty"
        )
        payload = {
            "schema_version": "1.0.0",
            "generated_at": _utc_now_iso(),
            "count": 0,
            "candidates": [],
            "errors": [
                detailed_reason,
                "Run Phase2 first and ensure outputs/transcript.json contains non-empty segments.",
                'Phase2 example: python src/preprocess/transcript_loader.py --media-path "C:/path/to/input.mp4" --language ja',
            ],
        }
        _write_json(Path(args.output), payload)
        print("No transcript segments found. Check outputs/transcript.json errors.")
        return 1

    candidate_cfg = rules.get("candidate", {})
    score_cfg = rules.get("score", {})
    multimodal_cfg = rules.get("multimodal", {})
    long_form_cfg = rules.get("long_form", {})
    topic_cfg = rules.get("topic_selection", {})
    output_profile_cfg = rules.get("output_profile", {})
    min_sec = float(candidate_cfg.get("min_seconds", 20))
    max_sec = float(candidate_cfg.get("max_seconds", 60))
    min_text_length = int(candidate_cfg.get("min_text_length", 15))
    max_silence_ratio = float(score_cfg.get("max_silence_ratio", 0.25))
    emphasis_keywords = score_cfg.get("emphasis_keywords", [])
    source_duration = float(transcript_segments[-1].get("end", 0.0))
    log_progress(
        f"入力読込: transcript_segments={len(transcript_segments)} silence_segments={len(silence_segments)} source_duration={source_duration:.1f}s"
    )
    if source_duration >= float(long_form_cfg.get("min_source_duration_seconds", 600)):
        min_sec = float(long_form_cfg.get("target_min_clip_seconds", min_sec))
        max_sec = float(long_form_cfg.get("target_max_clip_seconds", max_sec))

    active_profile = args.output_profile.strip() or str(output_profile_cfg.get("active", "")).strip()
    profile_applied: dict[str, Any] = {}
    if active_profile:
        profiles = output_profile_cfg.get("profiles", {})
        profile_cfg = profiles.get(active_profile, {}) if isinstance(profiles, dict) else {}
        if isinstance(profile_cfg, dict) and profile_cfg:
            profile_min = float(profile_cfg.get("min_seconds", min_sec))
            profile_max = float(profile_cfg.get("max_seconds", max_sec))
            ratio = float(profile_cfg.get("source_ratio", 0.0))
            min_sec = profile_min
            max_sec = profile_max
            if ratio > 0 and source_duration > 0:
                target = source_duration * ratio
                dynamic_min = max(profile_min, target * 0.7)
                dynamic_max = min(profile_max, target * 1.3)
                if dynamic_max >= dynamic_min:
                    min_sec = dynamic_min
                    max_sec = dynamic_max
            profile_applied = {
                "name": active_profile,
                "min_seconds": round(min_sec, 2),
                "max_seconds": round(max_sec, 2),
                "source_ratio": ratio,
            }
            log_progress(
                f"出力プロファイル適用: {active_profile} ({min_sec:.1f}s - {max_sec:.1f}s)"
            )
    use_topic_mode = bool(topic_cfg.get("enabled", True)) and source_duration >= float(
        topic_cfg.get("min_source_duration_seconds", 600)
    )

    candidates: list[dict[str, Any]] = []
    candidate_mode = "window"
    if use_topic_mode:
        candidate_mode = "topic"
        log_progress("候補生成モード: topic")
        topic_candidates = build_topic_candidates(
            transcript_segments=transcript_segments,
            source_video_id=args.source_video_id,
            min_topic_seconds=max(float(topic_cfg.get("min_topic_seconds", min_sec)), min_sec),
            max_topic_seconds=max(float(topic_cfg.get("max_topic_seconds", max_sec)), max_sec),
            gap_threshold_seconds=float(topic_cfg.get("gap_threshold_seconds", 2.8)),
            min_text_length=min_text_length,
            force_split_seconds=float(topic_cfg.get("force_split_seconds", 180.0)),
            max_candidates_per_chunk=int(topic_cfg.get("max_candidates_per_chunk", 1)),
            hook_keywords=[str(item) for item in topic_cfg.get("hook_keywords", [])],
            cta_keywords=[str(item) for item in topic_cfg.get("cta_keywords", [])],
        )
        for topic in topic_candidates:
            score = float(topic.get("topic_score", 0.0))
            reason = str(topic.get("topic_reason", ""))
            candidates.append(
                {
                    "clip_id": topic["clip_id"],
                    "start": topic["start"],
                    "end": topic["end"],
                    "score": score,
                    "reason": f"topic_hook: {reason}",
                    "source_video_id": topic["source_video_id"],
                }
            )
        log_progress(f"topic候補生成完了: raw_candidates={len(candidates)}")
    else:
        log_progress("候補生成モード: window")
        windows = generate_candidate_windows(
            transcript_segments=transcript_segments,
            min_seconds=min_sec,
            max_seconds=max_sec,
            source_video_id=args.source_video_id,
        )
        windows = remove_context_broken_candidates(windows, min_text_length=min_text_length)
        log_progress(f"window候補生成完了: filtered_windows={len(windows)}")
        for window in windows:
            score, reason = score_candidate(
                candidate=window,
                silence_segments=silence_segments,
                emphasis_keywords=emphasis_keywords,
                max_allowed_silence_ratio=max_silence_ratio,
            )
            candidates.append(
                {
                    "clip_id": window["clip_id"],
                    "start": window["start"],
                    "end": window["end"],
                    "score": score,
                    "reason": reason,
                    "source_video_id": window["source_video_id"],
                }
            )
        log_progress(f"windowスコアリング完了: candidates={len(candidates)}")
    multimodal_payload: dict[str, Any] = {"multimodal_enabled": False, "evaluated_count": 0}
    enable_multimodal = bool(multimodal_cfg.get("enabled", False))
    multimodal_min_source = float(multimodal_cfg.get("min_source_duration_seconds", 600))
    if (
        enable_multimodal
        and args.source_video_path.strip()
        and source_duration >= multimodal_min_source
        and candidates
    ):
        log_progress("multimodal再ランキング開始")
        api_key = args.api_key.strip() or os.getenv("GEMINI_API_KEY", "").strip()
        vision_model = args.vision_model.strip() or str(
            multimodal_cfg.get("vision_model", "gemini-3-flash-preview")
        )
        fallback_vision_models_raw = (
            args.fallback_vision_models.strip()
            or ",".join(
                multimodal_cfg.get(
                    "fallback_vision_models",
                    ["gemini-3.1-flash-lite-preview", "gemini-2.5-flash-lite"],
                )
            )
        )
        fallback_vision_models = [
            item.strip() for item in fallback_vision_models_raw.split(",") if item.strip()
        ]
        candidates, multimodal_payload = rerank_with_multimodal_ai(
            candidates=candidates,
            transcript_segments=transcript_segments,
            source_video_path=args.source_video_path,
            source_title=args.source_title,
            source_description=args.source_description,
            api_key=api_key,
            vision_model=vision_model,
            fallback_vision_models=fallback_vision_models,
            max_candidates_for_ai=int(multimodal_cfg.get("max_candidates_for_ai", 30)),
            frame_samples_per_candidate=int(multimodal_cfg.get("frame_samples_per_candidate", 3)),
            rule_score_weight=float(multimodal_cfg.get("rule_score_weight", 0.4)),
            ai_score_weight=float(multimodal_cfg.get("ai_score_weight", 0.6)),
            progress_callback=log_progress,
        )
        log_progress(
            f"multimodal再ランキング完了: evaluated={multimodal_payload.get('evaluated_count', 0)}"
        )
    candidates.sort(key=lambda x: x["score"], reverse=True)
    notes: list[str] = []
    if not candidates:
        notes.append(
            "No clip candidates generated. Consider loosening configs/clipping_rules.yaml thresholds."
        )
        notes.append(
            "Check transcript quality and silence detection outputs before rerunning Phase3."
        )

    payload = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now_iso(),
        "count": len(candidates),
        "candidates": candidates,
        "source_duration_seconds": source_duration,
        "windowing": {
            "min_seconds": min_sec,
            "max_seconds": max_sec,
        },
        "output_profile": profile_applied,
        "multimodal": multimodal_payload,
        "candidate_mode": candidate_mode,
        "notes": notes,
    }
    _write_json(Path(args.output), payload)
    log_progress(f"出力完了: candidates={len(candidates)} output={args.output}")
    print(f"Generated {len(candidates)} clip candidates.")
    return 0 if candidates else 1


if __name__ == "__main__":
    raise SystemExit(main())

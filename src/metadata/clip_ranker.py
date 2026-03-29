from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ai.clients import GeminiTextModelClient, ModelClientError
from src.ai.prompt_templates import (
    CLIP_RANKER_SYSTEM_PROMPT,
    build_clip_ranker_user_prompt,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _load_dotenv(dotenv_path: Path) -> None:
    if not dotenv_path.exists():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _load_rules(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _extract_transcript_excerpt(
    transcript_segments: list[dict[str, Any]],
    start: float,
    end: float,
    *,
    max_chars: int = 450,
) -> str:
    texts: list[str] = []
    for seg in transcript_segments:
        seg_start = float(seg.get("start", 0))
        seg_end = float(seg.get("end", 0))
        if seg_end < start or seg_start > end:
            continue
        text = str(seg.get("text", "")).strip()
        if text:
            texts.append(text)
    joined = " ".join(texts).strip()
    return joined[:max_chars]


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _evaluate_candidates_with_ai(
    *,
    client: GeminiTextModelClient,
    source_title: str,
    source_description: str,
    candidates: list[dict[str, Any]],
    transcript_segments: list[dict[str, Any]],
    scoring_weights: dict[str, float],
    temperature: float,
    max_retries: int,
) -> list[dict[str, Any]]:
    candidate_rows: list[dict[str, Any]] = []
    for item in candidates:
        start = _safe_float(item.get("start"))
        end = _safe_float(item.get("end"))
        candidate_rows.append(
            {
                "clip_id": item.get("clip_id", ""),
                "start": start,
                "end": end,
                "rule_score": _safe_float(item.get("score")),
                "reason": item.get("reason", ""),
                "excerpt": _extract_transcript_excerpt(transcript_segments, start, end),
            }
        )
    user_prompt = build_clip_ranker_user_prompt(
        source_title=source_title,
        source_description=source_description,
        candidate_rows=candidate_rows,
        scoring_weights=scoring_weights,
    )
    payload = client.generate_json(
        system_prompt=CLIP_RANKER_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        temperature=temperature,
        max_retries=max_retries,
    )
    evaluations = payload.get("evaluations", [])
    if not isinstance(evaluations, list):
        raise ModelClientError("Invalid AI response: 'evaluations' must be a list.")
    return [item for item in evaluations if isinstance(item, dict)]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase5A AI再ランキングCLI")
    parser.add_argument("--clip-candidates", required=True)
    parser.add_argument("--transcript", required=True)
    parser.add_argument("--selected-video", required=True)
    parser.add_argument("--rules", default="configs/metadata_rules.yaml")
    parser.add_argument("--output-ranked", required=True)
    parser.add_argument("--output-evaluation", required=True)
    parser.add_argument("--api-key", default="")
    parser.add_argument("--text-model", default="gemini-2.0-flash")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    project_root = Path(__file__).resolve().parents[2]
    _load_dotenv(project_root / ".env")

    rules = _load_rules(Path(args.rules))
    phase5a_cfg = rules.get("phase5a", {})
    scoring_cfg = phase5a_cfg.get("scoring", {})
    weight_rule = float(scoring_cfg.get("rule_score_weight", 0.35))
    weight_ai = float(scoring_cfg.get("ai_score_weight", 0.65))
    temperature = float(phase5a_cfg.get("temperature", 0.2))
    max_retries = int(phase5a_cfg.get("max_retries", 2))
    max_candidates = int(phase5a_cfg.get("max_candidates_for_ai", 10))
    scoring_weights = phase5a_cfg.get(
        "dimension_weights",
        {
            "hook": 0.2,
            "completeness": 0.2,
            "emotion": 0.15,
            "density": 0.15,
            "title_fit": 0.15,
            "thumbnail_fit": 0.15,
        },
    )

    candidates_payload = _read_json(Path(args.clip_candidates))
    transcript_payload = _read_json(Path(args.transcript))
    selected_video_payload = _read_json(Path(args.selected_video))

    candidates = candidates_payload.get("candidates", [])
    if not isinstance(candidates, list) or not candidates:
        print("No clip candidates available for AI ranking.")
        return 1
    clipped_candidates = candidates[:max_candidates]

    transcript_segments = transcript_payload.get("segments", [])
    source_title = str(selected_video_payload.get("title", ""))
    source_description = str(selected_video_payload.get("description", ""))

    api_key = args.api_key.strip() or os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("GEMINI_API_KEY is required for Phase5A.")
        return 1
    client = GeminiTextModelClient(api_key=api_key, model=args.text_model)

    try:
        ai_evaluations = _evaluate_candidates_with_ai(
            client=client,
            source_title=source_title,
            source_description=source_description,
            candidates=clipped_candidates,
            transcript_segments=transcript_segments
            if isinstance(transcript_segments, list)
            else [],
            scoring_weights={
                str(k): float(v) for k, v in scoring_weights.items() if isinstance(k, str)
            },
            temperature=temperature,
            max_retries=max_retries,
        )
    except Exception as exc:  # noqa: BLE001
        error_payload = {
            "schema_version": "1.0.0",
            "generated_at": _utc_now_iso(),
            "status": "failed",
            "error": str(exc),
        }
        _write_json(Path(args.output_evaluation), error_payload)
        print(f"Phase5A failed: {exc}")
        return 1

    ai_by_clip_id = {
        str(item.get("clip_id", "")): item for item in ai_evaluations if item.get("clip_id")
    }
    ranked_items: list[dict[str, Any]] = []
    for candidate in candidates:
        clip_id = str(candidate.get("clip_id", ""))
        rule_score = _safe_float(candidate.get("score"))
        ai_item = ai_by_clip_id.get(clip_id, {})
        ai_score = _safe_float(ai_item.get("ai_score"), default=rule_score)
        total_score = (rule_score * weight_rule) + (ai_score * weight_ai)
        ranked_items.append(
            {
                "clip_id": clip_id,
                "start": candidate.get("start"),
                "end": candidate.get("end"),
                "source_video_id": candidate.get("source_video_id", ""),
                "rule_score": round(rule_score, 2),
                "ai_score": round(ai_score, 2),
                "total_score": round(total_score, 2),
                "reason": candidate.get("reason", ""),
                "ai_reason": str(ai_item.get("reason", "")),
                "dimension_scores": ai_item.get("dimension_scores", {}),
            }
        )
    ranked_items.sort(key=lambda x: float(x.get("total_score", 0.0)), reverse=True)

    ranked_payload = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now_iso(),
        "count": len(ranked_items),
        "ranking_method": "hybrid_rule_plus_ai",
        "weights": {
            "rule_score_weight": weight_rule,
            "ai_score_weight": weight_ai,
        },
        "candidates": ranked_items,
    }
    evaluation_payload = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now_iso(),
        "model": args.text_model,
        "count": len(ai_evaluations),
        "evaluations": ai_evaluations,
    }
    _write_json(Path(args.output_ranked), ranked_payload)
    _write_json(Path(args.output_evaluation), evaluation_payload)
    print(f"Phase5A completed. ranked_count={len(ranked_items)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

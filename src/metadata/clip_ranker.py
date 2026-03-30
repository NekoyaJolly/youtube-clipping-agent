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


def _format_hhmmss(seconds: float) -> str:
    total = max(0, int(seconds))
    hh = total // 3600
    mm = (total % 3600) // 60
    ss = total % 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}"


def _build_video_type_fallback(transcript_segments: list[dict[str, Any]]) -> tuple[str, str]:
    joined = " ".join(str(seg.get("text", "")).lower() for seg in transcript_segments)
    reaction_keywords = [
        "reaction",
        "wow",
        "omg",
        "lol",
        "hahaha",
        "草",
        "笑",
        "やば",
        "すご",
        "リアクション",
        "!",
    ]
    text_keywords = [
        "how to",
        "step",
        "guide",
        "tutorial",
        "解説",
        "方法",
        "手順",
        "ポイント",
        "まず",
        "次に",
        "最後に",
    ]
    reaction_score = sum(joined.count(item) for item in reaction_keywords)
    text_score = sum(joined.count(item) for item in text_keywords)
    if reaction_score >= max(3, int(text_score * 1.3)):
        return "reaction_based", "感情語・リアクション語が多く、反応中心の進行が目立ちます。"
    if text_score >= max(3, int(reaction_score * 1.3)):
        return "text_based", "手順・解説語が多く、情報伝達中心の構成です。"
    return "mixed", "解説要素とリアクション要素が混在しています。"


def _build_review_packet_fallback(
    *,
    transcript_segments: list[dict[str, Any]],
    ranked_items: list[dict[str, Any]],
) -> dict[str, Any]:
    source_duration = _safe_float(transcript_segments[-1].get("end")) if transcript_segments else 0.0
    if source_duration <= 0:
        source_duration = max((_safe_float(item.get("end")) for item in ranked_items), default=0.0)
    section_count = 4
    section_span = source_duration / section_count if source_duration > 0 else 0.0
    sections: list[dict[str, Any]] = []
    for idx in range(section_count):
        start = idx * section_span
        end = source_duration if idx == section_count - 1 else (idx + 1) * section_span
        excerpt = _extract_transcript_excerpt(transcript_segments, start, end, max_chars=120)
        sections.append(
            {
                "section_id": f"S{idx + 1}",
                "start": round(start, 2),
                "end": round(end, 2),
                "time_range": f"{_format_hhmmss(start)} - {_format_hhmmss(end)}",
                "summary": excerpt or "該当区間の文字起こし要約なし",
            }
        )
    video_type, video_type_reason = _build_video_type_fallback(transcript_segments)
    notes: list[dict[str, Any]] = []
    for item in ranked_items[:5]:
        start = _safe_float(item.get("start"))
        end = _safe_float(item.get("end"))
        notes.append(
            {
                "clip_id": str(item.get("clip_id", "")),
                "time_range": f"{_format_hhmmss(start)} - {_format_hhmmss(end)}",
                "position_in_structure": "",
                "why_selected": str(item.get("ai_reason", "")) or str(item.get("reason", "")),
                "review_hint": "元動画内の前後30秒も確認して、文脈の切断がないかを確認してください。",
            }
        )
    return {
        "video_type": video_type,
        "video_type_reason": video_type_reason,
        "overall_summary": "元動画を4区間に分けた構成サマリです。",
        "overall_structure": sections,
        "evaluation_policy": {
            "text_based": [
                "情報密度（学びの量）",
                "前後文脈の自己完結性",
                "タイトル/サムネとの整合",
            ],
            "reaction_based": [
                "感情ピークの明確さ",
                "初速3秒の引き",
                "オチ・リアクション回収率",
            ],
        },
        "clip_review_notes": notes,
    }


def _generate_review_packet_with_ai(
    *,
    client: GeminiTextModelClient,
    source_title: str,
    source_description: str,
    transcript_segments: list[dict[str, Any]],
    ranked_items: list[dict[str, Any]],
    temperature: float,
    max_retries: int,
) -> dict[str, Any]:
    top_items = ranked_items[:8]
    candidate_rows: list[dict[str, Any]] = []
    for item in top_items:
        start = _safe_float(item.get("start"))
        end = _safe_float(item.get("end"))
        candidate_rows.append(
            {
                "clip_id": str(item.get("clip_id", "")),
                "time_range": f"{_format_hhmmss(start)} - {_format_hhmmss(end)}",
                "start": start,
                "end": end,
                "total_score": _safe_float(item.get("total_score")),
                "rule_score": _safe_float(item.get("rule_score")),
                "ai_score": _safe_float(item.get("ai_score")),
                "reason": str(item.get("reason", "")),
                "ai_reason": str(item.get("ai_reason", "")),
                "excerpt": _extract_transcript_excerpt(transcript_segments, start, end, max_chars=180),
            }
        )
    system_prompt = (
        "あなたは動画編集レビュー支援AIです。"
        "与えられた文字起こしと候補情報から、人間レビュアー向けの評価メモをJSONのみで出力してください。"
    )
    user_prompt = (
        "次の入力をもとに、JSONでレビュー用パケットを作成してください。\n"
        "- 出力言語: 日本語\n"
        "- video_type は text_based / reaction_based / mixed のいずれか\n"
        "- overall_structure は元動画の構成を時系列で3〜6区間\n"
        "- clip_review_notes は各clip_idに対し、なぜ切り抜き対象なのかを具体的に説明\n"
        "- evaluation_policy は text_based と reaction_based それぞれの評価軸（3項目）\n\n"
        "JSON schema:\n"
        "{\n"
        '  "video_type": "text_based|reaction_based|mixed",\n'
        '  "video_type_reason": "string",\n'
        '  "overall_summary": "string",\n'
        '  "overall_structure": [\n'
        "    {\n"
        '      "section_id": "S1",\n'
        '      "time_range": "HH:MM:SS - HH:MM:SS",\n'
        '      "summary": "string"\n'
        "    }\n"
        "  ],\n"
        '  "evaluation_policy": {\n'
        '    "text_based": ["string", "string", "string"],\n'
        '    "reaction_based": ["string", "string", "string"]\n'
        "  },\n"
        '  "clip_review_notes": [\n'
        "    {\n"
        '      "clip_id": "string",\n'
        '      "time_range": "HH:MM:SS - HH:MM:SS",\n'
        '      "position_in_structure": "S1",\n'
        '      "why_selected": "string",\n'
        '      "review_hint": "string"\n'
        "    }\n"
        "  ]\n"
        "}\n\n"
        f"source_title: {source_title}\n"
        f"source_description: {source_description[:800]}\n"
        f"top_clip_candidates: {json.dumps(candidate_rows, ensure_ascii=False)}\n"
    )
    payload = client.generate_json(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=temperature,
        max_retries=max_retries,
    )
    if not isinstance(payload, dict):
        raise ModelClientError("Invalid review packet response: dict required.")
    return payload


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
    parser.add_argument("--text-model", default="gemini-3.1-flash-lite-preview")
    parser.add_argument(
        "--fallback-text-models",
        default="gemini-3-flash-preview,gemini-2.5-flash-lite",
    )
    return parser.parse_args()


def main() -> int:
    started_at = time.perf_counter()

    def log_progress(message: str) -> None:
        elapsed = time.perf_counter() - started_at
        print(f"[Phase5A][+{elapsed:.1f}s] {message}", flush=True)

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
    log_progress(
        f"入力読込: candidates={len(candidates)} ai_eval_target={len(clipped_candidates)}"
    )

    transcript_segments = transcript_payload.get("segments", [])
    source_title = str(selected_video_payload.get("title", ""))
    source_description = str(selected_video_payload.get("description", ""))

    api_key = args.api_key.strip() or os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("GEMINI_API_KEY is required for Phase5A.")
        return 1
    fallback_text_models = [
        item.strip() for item in args.fallback_text_models.split(",") if item.strip()
    ]
    client = GeminiTextModelClient(
        api_key=api_key,
        model=args.text_model,
        fallback_models=fallback_text_models,
    )

    try:
        log_progress("AI再ランキング評価を開始")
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
        log_progress(f"AI再ランキング評価が完了: evaluations={len(ai_evaluations)}")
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
    log_progress(f"ハイブリッドスコア統合完了: ranked={len(ranked_items)}")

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
    try:
        log_progress("review_packet生成を開始")
        ranked_payload["review_packet"] = _generate_review_packet_with_ai(
            client=client,
            source_title=source_title,
            source_description=source_description,
            transcript_segments=transcript_segments if isinstance(transcript_segments, list) else [],
            ranked_items=ranked_items,
            temperature=min(0.25, temperature),
            max_retries=max_retries,
        )
        log_progress("review_packet生成完了")
    except Exception:
        log_progress("review_packet生成失敗 -> fallbackを使用")
        ranked_payload["review_packet"] = _build_review_packet_fallback(
            transcript_segments=transcript_segments if isinstance(transcript_segments, list) else [],
            ranked_items=ranked_items,
        )
    evaluation_payload = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now_iso(),
        "model": args.text_model,
        "count": len(ai_evaluations),
        "evaluations": ai_evaluations,
    }
    _write_json(Path(args.output_ranked), ranked_payload)
    _write_json(Path(args.output_evaluation), evaluation_payload)
    log_progress("出力ファイル保存完了")
    print(f"Phase5A completed. ranked_count={len(ranked_items)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

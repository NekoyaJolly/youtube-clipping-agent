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

from src.ai.clients import GeminiTextModelClient
from src.ai.prompt_templates import (
    TITLE_GENERATOR_SYSTEM_PROMPT,
    build_title_generator_prompt,
)
from src.metadata.validator import validate_title_candidates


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


def _pick_transcript_excerpt(
    transcript_segments: list[dict[str, Any]],
    start: float,
    end: float,
    *,
    max_chars: int = 400,
) -> str:
    texts: list[str] = []
    for seg in transcript_segments:
        seg_start = float(seg.get("start", 0.0))
        seg_end = float(seg.get("end", 0.0))
        if seg_end < start or seg_start > end:
            continue
        text = str(seg.get("text", "")).strip()
        if text:
            texts.append(text)
    return " ".join(texts)[:max_chars]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase5B タイトル生成CLI")
    parser.add_argument("--ranked-candidates", required=True)
    parser.add_argument("--render-log", default="")
    parser.add_argument("--transcript", required=True)
    parser.add_argument("--selected-video", required=True)
    parser.add_argument("--rules", default="configs/metadata_rules.yaml")
    parser.add_argument("--output", required=True)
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
        print(f"[Phase5B][+{elapsed:.1f}s] {message}", flush=True)

    args = parse_args()
    project_root = Path(__file__).resolve().parents[2]
    _load_dotenv(project_root / ".env")

    rules = _load_rules(Path(args.rules))
    phase5b_cfg = rules.get("phase5b", {})
    max_chars = int(phase5b_cfg.get("max_chars", 45))
    min_count = int(phase5b_cfg.get("min_candidates", 3))
    temperature = float(phase5b_cfg.get("temperature", 0.3))
    max_retries = int(phase5b_cfg.get("max_retries", 2))
    prohibited_words = [
        str(item) for item in phase5b_cfg.get("prohibited_words", []) if str(item).strip()
    ]
    style_labels = [
        str(item) for item in phase5b_cfg.get("styles", ["説明型", "強調型", "問いかけ型", "要点先出し型"])
    ]
    max_target_clips = int(phase5b_cfg.get("max_target_clips", 3))

    ranked_payload = _read_json(Path(args.ranked_candidates))
    transcript_payload = _read_json(Path(args.transcript))
    selected_video_payload = _read_json(Path(args.selected_video))
    ranked_candidates = ranked_payload.get("candidates", [])
    if not isinstance(ranked_candidates, list) or not ranked_candidates:
        print("No ranked candidates found for title generation.")
        return 1
    target_candidates: list[dict[str, Any]] = []
    render_log_path = Path(args.render_log.strip()) if args.render_log.strip() else None
    rendered_clip_ids: list[str] = []
    if render_log_path is not None and render_log_path.exists():
        render_payload = _read_json(render_log_path)
        rendered_items = render_payload.get("rendered", [])
        if isinstance(rendered_items, list):
            rendered_clip_ids = [
                str(item.get("clip_id", ""))
                for item in rendered_items
                if isinstance(item, dict) and str(item.get("clip_id", "")).strip()
            ]
    if rendered_clip_ids:
        ranked_by_id = {str(item.get("clip_id", "")): item for item in ranked_candidates}
        for clip_id in rendered_clip_ids:
            picked = ranked_by_id.get(clip_id)
            if isinstance(picked, dict):
                target_candidates.append(picked)
    if not target_candidates:
        target_candidates = ranked_candidates[: max(1, max_target_clips)]
    target_candidates = target_candidates[: max(1, max_target_clips)]
    log_progress(
        f"入力読込: ranked_candidates={len(ranked_candidates)} target_clips={len(target_candidates)}"
    )
    transcript_segments = transcript_payload.get("segments", [])

    api_key = args.api_key.strip() or os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("GEMINI_API_KEY is required for Phase5B.")
        return 1
    fallback_text_models = [
        item.strip() for item in args.fallback_text_models.split(",") if item.strip()
    ]
    client = GeminiTextModelClient(
        api_key=api_key,
        model=args.text_model,
        fallback_models=fallback_text_models,
    )

    all_accepted: list[dict[str, Any]] = []
    all_rejected: list[dict[str, Any]] = []
    by_clip: list[dict[str, Any]] = []
    channel_title = str(selected_video_payload.get("channel_title", ""))
    source_title = str(selected_video_payload.get("title", ""))
    for idx, candidate in enumerate(target_candidates, start=1):
        clip_id = str(candidate.get("clip_id", ""))
        start = float(candidate.get("start", 0.0))
        end = float(candidate.get("end", 0.0))
        clip_context = {
            "clip_id": clip_id,
            "start": start,
            "end": end,
            "ai_reason": candidate.get("ai_reason", ""),
            "excerpt": _pick_transcript_excerpt(
                transcript_segments if isinstance(transcript_segments, list) else [],
                start,
                end,
            ),
        }
        user_prompt = build_title_generator_prompt(
            clip_context=clip_context,
            channel_title=channel_title,
            source_title=source_title,
            min_count=min_count,
            max_chars=max_chars,
            prohibited_words=prohibited_words,
            style_labels=style_labels,
        )
        try:
            log_progress(f"タイトル候補AI生成を開始 {idx}/{len(target_candidates)}: {clip_id}")
            ai_payload = client.generate_json(
                system_prompt=TITLE_GENERATOR_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                temperature=temperature,
                max_retries=max_retries,
            )
            log_progress(f"タイトル候補AI生成が完了 {idx}/{len(target_candidates)}: {clip_id}")
        except Exception as exc:  # noqa: BLE001
            _write_json(
                Path(args.output),
                {
                    "schema_version": "1.0.0",
                    "generated_at": _utc_now_iso(),
                    "status": "failed",
                    "error": str(exc),
                },
            )
            print(f"Phase5B failed: {exc}")
            return 1

        raw_candidates = ai_payload.get("candidates", [])
        if not isinstance(raw_candidates, list):
            raw_candidates = []
        accepted, rejected = validate_title_candidates(
            raw_candidates=[item for item in raw_candidates if isinstance(item, dict)],
            max_chars=max_chars,
            prohibited_words=prohibited_words,
            min_count=min_count,
        )
        accepted_with_clip: list[dict[str, Any]] = []
        for item_idx, item in enumerate(accepted, start=1):
            normalized = dict(item)
            normalized["id"] = f"title_{clip_id}_{item_idx:03d}"
            normalized["clip_id"] = clip_id
            accepted_with_clip.append(normalized)
            all_accepted.append(normalized)
        for item in rejected:
            normalized_rejected = dict(item)
            normalized_rejected["clip_id"] = clip_id
            all_rejected.append(normalized_rejected)
        by_clip.append(
            {
                "clip_id": clip_id,
                "accepted_count": len(accepted_with_clip),
                "rejected_count": len(rejected),
                "candidates": accepted_with_clip,
            }
        )
        log_progress(
            f"バリデーション完了 {idx}/{len(target_candidates)}: {clip_id} accepted={len(accepted_with_clip)} rejected={len(rejected)}"
        )

    payload = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now_iso(),
        "model": args.text_model,
        "input_clip_id": target_candidates[0].get("clip_id", "") if target_candidates else "",
        "input_clip_ids": [str(item.get("clip_id", "")) for item in target_candidates],
        "constraints": {
            "max_chars": max_chars,
            "min_candidates": min_count,
            "prohibited_words": prohibited_words,
        },
        "accepted_count": len(all_accepted),
        "rejected_count": len(all_rejected),
        "candidates": all_accepted,
        "rejected_candidates": all_rejected,
        "by_clip": by_clip,
    }
    _write_json(Path(args.output), payload)
    log_progress("出力ファイル保存完了")
    print(f"Phase5B completed. accepted={len(all_accepted)} rejected={len(all_rejected)}")
    return 0 if all_accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())

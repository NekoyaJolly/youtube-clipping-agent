from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.feedback.classifier import classify_feedback
from src.feedback.normalizer import extract_keywords, normalize_comment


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
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _safe_read(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return _read_json(path)
    except Exception:
        return {}


def _build_record(
    *,
    job_id: str,
    review_result: dict[str, Any],
    selected_title: dict[str, Any],
    selected_thumbnail: dict[str, Any],
    selected_video: dict[str, Any],
    rules: dict[str, Any],
) -> dict[str, Any]:
    status = str(review_result.get("status", "")).strip()
    original_comment = str(review_result.get("comment", "")).strip()
    normalized_comment = normalize_comment(original_comment)
    classification = classify_feedback(
        normalized_comment=normalized_comment,
        status=status,
        rules=rules,
    )
    keywords = extract_keywords(normalized_comment, max_keywords=16)
    title_payload = selected_title.get("selected_title", {})
    thumbnail_payload = selected_thumbnail.get("selected_thumbnail", {})
    return {
        "feedback_id": f"{job_id}:{review_result.get('updated_at', '')}",
        "job_id": job_id,
        "reviewed_at": review_result.get("updated_at", ""),
        "status": status,
        "selected_clip_id": review_result.get("selected_clip_id", ""),
        "selected_title_id": review_result.get("selected_title_id", ""),
        "selected_thumbnail_id": review_result.get("selected_thumbnail_id", ""),
        "selected_title_text": title_payload.get("title", ""),
        "selected_thumbnail_hook": thumbnail_payload.get("hook_text", ""),
        "source_video_id": selected_video.get("video_id", ""),
        "source_video_title": selected_video.get("title", ""),
        "original_comment": original_comment,
        "normalized_comment": normalized_comment,
        "stage": classification["stage"],
        "category": classification["category"],
        "severity": classification["severity"],
        "keywords": keywords,
    }


def _build_index(records: list[dict[str, Any]]) -> dict[str, Any]:
    by_stage: dict[str, int] = {}
    by_category: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for record in records:
        stage = str(record.get("stage", "other"))
        category = str(record.get("category", "other"))
        status = str(record.get("status", "unknown"))
        by_stage[stage] = by_stage.get(stage, 0) + 1
        by_category[category] = by_category.get(category, 0) + 1
        by_status[status] = by_status.get(status, 0) + 1
    return {
        "generated_at": _utc_now_iso(),
        "count": len(records),
        "by_stage": by_stage,
        "by_category": by_category,
        "by_status": by_status,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase7 フィードバック収集CLI")
    parser.add_argument("--jobs-root", default="outputs/jobs")
    parser.add_argument("--rules", default="configs/feedback_rules.yaml")
    parser.add_argument("--dataset-output", default="outputs/feedback/feedback_dataset.json")
    parser.add_argument("--index-output", default="outputs/feedback/feedback_index.json")
    parser.add_argument("--job-id", default="", help="指定時は単一jobのみ処理")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    jobs_root = (PROJECT_ROOT / args.jobs_root).resolve()
    rules = _load_rules(PROJECT_ROOT / args.rules)
    include_statuses = {
        str(status) for status in rules.get("phase7", {}).get("include_statuses", [])
    }
    if not jobs_root.exists():
        print(f"jobs_root not found: {jobs_root}")
        return 1

    records: list[dict[str, Any]] = []
    for job_dir in sorted([path for path in jobs_root.iterdir() if path.is_dir()]):
        job_id = job_dir.name
        if args.job_id.strip() and job_id != args.job_id.strip():
            continue
        review_result_path = job_dir / "review" / "review_result.json"
        if not review_result_path.exists():
            continue
        review_result = _safe_read(review_result_path)
        status = str(review_result.get("status", "")).strip()
        if include_statuses and status not in include_statuses:
            continue
        selected_title = _safe_read(job_dir / "review" / "selected_title.json")
        selected_thumbnail = _safe_read(job_dir / "review" / "selected_thumbnail.json")
        selected_video = _safe_read(job_dir / "selected_video.json")
        records.append(
            _build_record(
                job_id=job_id,
                review_result=review_result,
                selected_title=selected_title,
                selected_thumbnail=selected_thumbnail,
                selected_video=selected_video,
                rules=rules,
            )
        )

    records.sort(key=lambda item: str(item.get("reviewed_at", "")), reverse=True)
    dataset = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now_iso(),
        "count": len(records),
        "records": records,
    }
    index_payload = _build_index(records)
    _write_json(PROJECT_ROOT / args.dataset_output, dataset)
    _write_json(PROJECT_ROOT / args.index_output, index_payload)
    print(f"Phase7 completed. records={len(records)}")
    print(f"Dataset: {PROJECT_ROOT / args.dataset_output}")
    print(f"Index: {PROJECT_ROOT / args.index_output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

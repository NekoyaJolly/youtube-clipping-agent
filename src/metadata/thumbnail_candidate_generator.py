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

from src.ai.clients import GeminiVisionModelClient
from src.ai.prompt_templates import THUMBNAIL_SYSTEM_PROMPT, build_thumbnail_prompt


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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase5C サムネイル候補生成CLI")
    parser.add_argument("--ranked-candidates", required=True)
    parser.add_argument("--render-log", required=True)
    parser.add_argument("--title-candidates", required=True)
    parser.add_argument("--rules", default="configs/thumbnail_rules.yaml")
    parser.add_argument("--output", required=True)
    parser.add_argument("--api-key", default="")
    parser.add_argument("--vision-model", default="gemini-3-flash-preview")
    parser.add_argument(
        "--fallback-vision-models",
        default="gemini-3.1-flash-lite-preview,gemini-2.5-flash-lite",
    )
    return parser.parse_args()


def main() -> int:
    started_at = time.perf_counter()

    def log_progress(message: str) -> None:
        elapsed = time.perf_counter() - started_at
        print(f"[Phase5C][+{elapsed:.1f}s] {message}", flush=True)

    args = parse_args()
    project_root = Path(__file__).resolve().parents[2]
    _load_dotenv(project_root / ".env")

    rules = _load_rules(Path(args.rules))
    phase5c_cfg = rules.get("phase5c", {})
    max_frames = int(phase5c_cfg.get("max_frames", 4))
    min_candidates = int(phase5c_cfg.get("min_candidates", 3))
    max_hook_chars = int(phase5c_cfg.get("max_hook_chars", 14))
    temperature = float(phase5c_cfg.get("temperature", 0.2))
    max_retries = int(phase5c_cfg.get("max_retries", 2))

    ranked_payload = _read_json(Path(args.ranked_candidates))
    render_log = _read_json(Path(args.render_log))
    title_payload = _read_json(Path(args.title_candidates))

    ranked_candidates = ranked_payload.get("candidates", [])
    if not isinstance(ranked_candidates, list) or not ranked_candidates:
        print("No ranked clips found for thumbnail generation.")
        return 1
    top_clip_id = str(ranked_candidates[0].get("clip_id", ""))

    rendered_items = render_log.get("rendered", [])
    if not isinstance(rendered_items, list) or not rendered_items:
        print("No rendered items found for thumbnail generation.")
        return 1
    log_progress(
        f"入力読込: ranked_candidates={len(ranked_candidates)} rendered_items={len(rendered_items)}"
    )

    def collect_frames(require_top_clip: bool) -> tuple[list[dict[str, Any]], list[str]]:
        collected_items: list[dict[str, Any]] = []
        collected_paths: list[str] = []
        for item in rendered_items:
            clip_id = str(item.get("clip_id", ""))
            thumb = str(item.get("thumbnail", ""))
            if not thumb:
                continue
            if require_top_clip and top_clip_id and clip_id != top_clip_id:
                continue
            path = Path(thumb)
            if not path.exists():
                continue
            collected_items.append(
                {"clip_id": clip_id, "frame_name": path.name, "thumbnail_path": thumb}
            )
            collected_paths.append(str(path))
            if len(collected_items) >= max_frames:
                break
        return collected_items, collected_paths

    frame_items, image_paths = collect_frames(require_top_clip=True)
    if not frame_items:
        frame_items, image_paths = collect_frames(require_top_clip=False)
    if not frame_items:
        print("No valid thumbnail frames found.")
        return 1
    log_progress(f"評価対象フレーム収集完了: frames={len(frame_items)}")

    title_candidates = title_payload.get("candidates", [])
    title_context = [
        {"id": item.get("id", ""), "title": item.get("title", "")}
        for item in title_candidates
        if isinstance(item, dict) and str(item.get("clip_id", "")) == top_clip_id
    ][:5]
    if not title_context:
        title_context = [
            {"id": item.get("id", ""), "title": item.get("title", "")}
            for item in title_candidates[:5]
            if isinstance(item, dict)
        ]
    clip_title = title_context[0]["title"] if title_context else ""

    api_key = args.api_key.strip() or os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("GEMINI_API_KEY is required for Phase5C.")
        return 1
    fallback_vision_models = [
        item.strip() for item in args.fallback_vision_models.split(",") if item.strip()
    ]
    client = GeminiVisionModelClient(
        api_key=api_key,
        model=args.vision_model,
        fallback_models=fallback_vision_models,
    )
    user_prompt = build_thumbnail_prompt(
        clip_title=clip_title,
        title_candidates=title_context,
        frame_items=frame_items,
        min_count=min_candidates,
    )
    try:
        log_progress("サムネ候補AI生成を開始")
        ai_payload = client.generate_json(
            system_prompt=THUMBNAIL_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            image_paths=image_paths,
            temperature=temperature,
            max_retries=max_retries,
        )
        log_progress("サムネ候補AI生成が完了")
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
        print(f"Phase5C failed: {exc}")
        return 1

    candidates = ai_payload.get("candidates", [])
    if not isinstance(candidates, list):
        candidates = []
    frame_map = {item["frame_name"]: item for item in frame_items}

    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(candidates):
        if not isinstance(item, dict):
            continue
        frame_name = str(item.get("frame_name", ""))
        frame_info = frame_map.get(frame_name)
        if frame_info is None:
            continue
        hook_text = str(item.get("hook_text", "")).strip()
        if len(hook_text) > max_hook_chars:
            hook_text = hook_text[:max_hook_chars]
        normalized.append(
            {
                "id": f"thumb_{idx + 1:03d}",
                "clip_id": frame_info.get("clip_id", ""),
                "frame_name": frame_name,
                "thumbnail_path": frame_info.get("thumbnail_path", ""),
                "visual_score": float(item.get("visual_score", 0.0)),
                "hook_text": hook_text,
                "reason": str(item.get("reason", "")),
            }
        )

    normalized.sort(key=lambda x: float(x.get("visual_score", 0.0)), reverse=True)
    log_progress(f"正規化完了: candidates={len(normalized)}")
    payload = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now_iso(),
        "model": args.vision_model,
        "max_hook_chars": max_hook_chars,
        "count": len(normalized),
        "candidates": normalized,
    }
    _write_json(Path(args.output), payload)
    log_progress("出力ファイル保存完了")
    print(f"Phase5C completed. candidates={len(normalized)}")
    return 0 if normalized else 1


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from candidate_generator import (
    generate_candidate_windows,
    remove_context_broken_candidates,
)
from scorer import score_candidate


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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase3 切り抜き候補抽出CLI")
    parser.add_argument("--transcript", default="outputs/transcript.json")
    parser.add_argument("--silence", default="outputs/silence_segments.json")
    parser.add_argument("--rules", default="configs/clipping_rules.yaml")
    parser.add_argument("--source-video-id", default="unknown_video")
    parser.add_argument("--output", default="outputs/clip_candidates.json")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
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
    min_sec = float(candidate_cfg.get("min_seconds", 20))
    max_sec = float(candidate_cfg.get("max_seconds", 60))
    min_text_length = int(candidate_cfg.get("min_text_length", 15))
    max_silence_ratio = float(score_cfg.get("max_silence_ratio", 0.25))
    emphasis_keywords = score_cfg.get("emphasis_keywords", [])

    windows = generate_candidate_windows(
        transcript_segments=transcript_segments,
        min_seconds=min_sec,
        max_seconds=max_sec,
        source_video_id=args.source_video_id,
    )
    windows = remove_context_broken_candidates(windows, min_text_length=min_text_length)

    candidates: list[dict[str, Any]] = []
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
        "notes": notes,
    }
    _write_json(Path(args.output), payload)
    print(f"Generated {len(candidates)} clip candidates.")
    return 0 if candidates else 1


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from youtube_fetcher import (
    YouTubeFetcher,
    apply_exclusion_rules,
    build_output_payload,
)


def _load_rules(rules_path: Path) -> dict[str, Any]:
    if not rules_path.exists():
        return {}
    # YAMLファイル拡張子だが、JSON互換YAMLとして読み込む。
    with rules_path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _load_dotenv(dotenv_path: Path = Path(".env")) -> None:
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
    parser = argparse.ArgumentParser(
        description="YouTube動画候補取得CLI (keyword/channel/url)"
    )
    parser.add_argument(
        "--mode",
        required=True,
        choices=["keyword", "channel", "url"],
        help="入力モード",
    )
    parser.add_argument("--input", required=True, help="入力値")
    parser.add_argument("--limit", type=int, default=10, help="取得件数上限")
    parser.add_argument(
        "--rules",
        default="configs/acquisition_rules.yaml",
        help="除外ルールファイルパス",
    )
    parser.add_argument(
        "--output",
        default="outputs/video_candidates.json",
        help="出力JSONパス",
    )
    parser.add_argument(
        "--api-key",
        default=os.getenv("YOUTUBE_API_KEY", ""),
        help="YouTube APIキー（未指定時は YOUTUBE_API_KEY 環境変数を参照）",
    )
    parser.add_argument(
        "--min-duration-seconds",
        type=int,
        default=-1,
        help="0以上を指定すると constraints.min_duration_seconds を上書き",
    )
    parser.add_argument(
        "--video-duration",
        choices=["any", "short", "medium", "long"],
        default="long",
        help="YouTube search.list の videoDuration。既定は long。",
    )
    return parser.parse_args()


def main() -> int:
    _load_dotenv()
    args = parse_args()
    rules_path = Path(args.rules)
    output_path = Path(args.output)
    rules = _load_rules(rules_path)
    if args.min_duration_seconds >= 0:
        constraints = rules.setdefault("constraints", {})
        constraints["min_duration_seconds"] = int(args.min_duration_seconds)

    if not args.api_key:
        error_payload = {
            "schema_version": "1.0.0",
            "error": "YouTube API key is missing. Set --api-key or YOUTUBE_API_KEY.",
            "input": {"mode": args.mode, "value": args.input},
            "count": 0,
            "videos": [],
        }
        _write_json(output_path, error_payload)
        print(error_payload["error"])
        return 1

    fetcher = YouTubeFetcher(api_key=args.api_key)
    requested_limit = max(1, int(args.limit))
    fetch_limit = requested_limit
    min_duration = int(rules.get("constraints", {}).get("min_duration_seconds", 0))
    if args.mode in {"keyword", "channel"} and min_duration > 0:
        fetch_limit = min(50, max(requested_limit, requested_limit * 5))
    if args.mode == "url":
        candidates = fetcher.fetch_by_url(args.input)
    elif args.mode == "keyword":
        candidates = fetcher.fetch_by_keyword(
            args.input,
            fetch_limit,
            video_duration=args.video_duration,
        )
    else:
        candidates = fetcher.fetch_by_channel(
            args.input,
            fetch_limit,
            video_duration=args.video_duration,
        )

    candidates = apply_exclusion_rules(candidates, rules)
    candidates = candidates[:requested_limit]
    payload = build_output_payload(
        mode=args.mode,
        input_value=args.input,
        candidates=candidates,
        rules_path=str(rules_path),
    )
    _write_json(output_path, payload)
    print(f"Wrote {payload['count']} candidates to: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

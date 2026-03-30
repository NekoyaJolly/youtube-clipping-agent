from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.acquisition.asset_downloader import download_subtitle_asset, download_video_asset
from src.acquisition.video_selector import select_video_candidate
from src.acquisition.youtube_fetcher import (
    YouTubeFetcher,
    apply_exclusion_rules,
    build_output_payload,
)
from src.pipeline.artifact_manager import ArtifactManager
from src.pipeline.state_manager import PipelineStateManager
from src.preprocess.silence_detector import detect_silence_segments
from src.preprocess.subtitle_parser import parse_vtt_subtitle


def _utc_now_compact() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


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


def _load_json_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _build_job_id(mode: str) -> str:
    return f"{mode}_{_utc_now_compact()}"


def _run_step_command(
    command: list[str],
    state: PipelineStateManager,
    step_name: str,
) -> None:
    state.log("Running command: " + " ".join(command))
    proc = subprocess.run(
        command,
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
    )
    for stream_name, content in (("stdout", proc.stdout), ("stderr", proc.stderr)):
        if not content.strip():
            continue
        for line in content.splitlines():
            state.log(f"[{step_name}:{stream_name}] {line}")
    if proc.returncode != 0:
        raise RuntimeError(f"{step_name} failed with exit_code={proc.returncode}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Phase1〜4 統合実行CLI",
    )
    parser.add_argument(
        "--mode",
        required=True,
        choices=["keyword", "url", "channel"],
        help="入力モード",
    )
    parser.add_argument("--query", default="", help="キーワード検索用の入力")
    parser.add_argument("--url", default="", help="URL入力")
    parser.add_argument("--channel", default="", help="チャンネル入力")
    parser.add_argument("--select", default="", choices=["", "top1", "index", "video_id"])
    parser.add_argument("--select-index", type=int, default=0)
    parser.add_argument("--select-video-id", default="")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--language", default="")
    parser.add_argument("--whisper-model", default="")
    parser.add_argument("--max-clips", type=int, default=0)
    parser.add_argument("--output-root", default="outputs")
    parser.add_argument("--pipeline-rules", default="configs/pipeline_rules.yaml")
    parser.add_argument("--acquisition-rules", default="configs/acquisition_rules.yaml")
    parser.add_argument("--clipping-rules", default="configs/clipping_rules.yaml")
    parser.add_argument("--editing-rules", default="configs/editing_rules.yaml")
    parser.add_argument("--metadata-rules", default="configs/metadata_rules.yaml")
    parser.add_argument("--thumbnail-rules", default="configs/thumbnail_rules.yaml")
    parser.add_argument("--output-profile", default="")
    parser.add_argument("--text-model", default="")
    parser.add_argument("--vision-model", default="")
    parser.add_argument("--fallback-text-models", default="")
    parser.add_argument("--fallback-vision-models", default="")
    parser.add_argument("--skip-phase5", action="store_true")
    parser.add_argument(
        "--min-duration-seconds",
        type=int,
        default=-1,
        help="0以上を指定するとPhase1検索の最小動画長を上書き",
    )
    parser.add_argument(
        "--video-duration",
        choices=["any", "short", "medium", "long"],
        default="long",
        help="Phase1検索の videoDuration。既定は long。",
    )
    parser.add_argument(
        "--api-key",
        default="",
        help="未指定時は YOUTUBE_API_KEY 環境変数または .env を参照",
    )
    return parser.parse_args()


def _resolve_search_input(args: argparse.Namespace) -> tuple[str, str]:
    if args.mode == "keyword":
        if not args.query.strip():
            raise ValueError("--mode keyword requires --query")
        return args.query.strip(), args.query.strip()
    if args.mode == "url":
        if not args.url.strip():
            raise ValueError("--mode url requires --url")
        return args.url.strip(), args.url.strip()
    if not args.channel.strip():
        raise ValueError("--mode channel requires --channel")
    return args.channel.strip(), args.channel.strip()


def main() -> int:
    _load_dotenv()
    args = parse_args()

    pipeline_rules = _load_json_config(PROJECT_ROOT / args.pipeline_rules)
    selection_cfg = pipeline_rules.get("selection", {})
    pipeline_cfg = pipeline_rules.get("pipeline", {})

    api_key = args.api_key.strip() or os.getenv("YOUTUBE_API_KEY", "").strip()
    if not api_key:
        print("YOUTUBE_API_KEY is required for the integrated pipeline.")
        return 1

    search_input, input_value = _resolve_search_input(args)
    job_id = _build_job_id(args.mode)
    artifacts = ArtifactManager(PROJECT_ROOT / args.output_root, job_id)
    artifacts.ensure_directories()
    state = PipelineStateManager(
        job_id=job_id,
        state_path=artifacts.pipeline_state_path,
        log_path=artifacts.pipeline_log_path,
        artifacts=artifacts.artifacts_map(),
    )
    state.initialize()
    current_step = "initialized"

    try:
        current_step = "searching"
        state.update(current_step=current_step)
        state.log(f"Pipeline started with mode={args.mode}")

        acquisition_rules_path = PROJECT_ROOT / args.acquisition_rules
        acquisition_rules = _load_json_config(acquisition_rules_path)
        if args.min_duration_seconds >= 0:
            constraints = acquisition_rules.setdefault("constraints", {})
            constraints["min_duration_seconds"] = int(args.min_duration_seconds)
        search_limit = args.limit or int(pipeline_cfg.get("search_limit", 5))
        effective_search_limit = max(1, int(search_limit))
        fetch_limit = effective_search_limit
        min_duration = int(acquisition_rules.get("constraints", {}).get("min_duration_seconds", 0))
        if args.mode in {"keyword", "channel"} and min_duration > 0:
            fetch_limit = min(50, max(effective_search_limit, effective_search_limit * 5))
        fetcher = YouTubeFetcher(api_key=api_key)
        if args.mode == "url":
            candidates = fetcher.fetch_by_url(search_input)
        elif args.mode == "keyword":
            candidates = fetcher.fetch_by_keyword(
                search_input,
                fetch_limit,
                video_duration=args.video_duration,
            )
        else:
            candidates = fetcher.fetch_by_channel(
                search_input,
                fetch_limit,
                video_duration=args.video_duration,
            )

        candidates = apply_exclusion_rules(candidates, acquisition_rules)
        candidates = candidates[:effective_search_limit]
        candidates_payload = build_output_payload(
            mode=args.mode,
            input_value=input_value,
            candidates=candidates,
            rules_path=str(acquisition_rules_path),
        )
        candidates_payload["job_id"] = job_id
        artifacts.write_json(artifacts.candidate_videos_path, candidates_payload)
        state.log(f"Saved candidates: {artifacts.candidate_videos_path}")
        if not candidates_payload.get("videos"):
            raise RuntimeError("No candidate videos remained after search/exclusion.")

        current_step = "selecting"
        state.update(current_step=current_step)
        strategy = args.select or str(selection_cfg.get("strategy", "top1"))
        selected_index = args.select_index if args.select else int(selection_cfg.get("index", 0))
        selected_video_id = (
            args.select_video_id.strip()
            if args.select_video_id.strip()
            else str(selection_cfg.get("video_id", "")).strip()
        )
        selected_video, selection_reason = select_video_candidate(
            candidates_payload=candidates_payload,
            strategy=strategy,
            index=selected_index,
            video_id=selected_video_id,
        )
        selected_payload = {
            "job_id": job_id,
            "video_id": selected_video.get("video_id", ""),
            "title": selected_video.get("title", ""),
            "channel_title": selected_video.get("channel_title", ""),
            "published_at": selected_video.get("published_at", ""),
            "source_url": selected_video.get("url", ""),
            "description": selected_video.get("description", ""),
            "local_video_path": "",
            "local_audio_path": "",
            "selection_reason": selection_reason,
            "selected_at": _utc_now_compact(),
        }
        artifacts.write_json(artifacts.selected_video_path, selected_payload)
        state.log(f"Selected video_id={selected_payload['video_id']} reason={selection_reason}")

        current_step = "downloading"
        state.update(current_step=current_step)
        downloaded_path = download_video_asset(
            source_url=selected_payload["source_url"],
            output_dir=artifacts.source_dir,
            filename_base="source_video",
        )
        subtitle_path = download_subtitle_asset(
            source_url=selected_payload["source_url"],
            output_dir=artifacts.preprocess_dir,
            language=args.language or str(pipeline_cfg.get("language", "ja")),
            filename_base="source_subtitle",
        )
        selected_payload["local_video_path"] = str(downloaded_path)
        if subtitle_path is not None:
            selected_payload["subtitle_path"] = str(subtitle_path)
        artifacts.write_json(artifacts.selected_video_path, selected_payload)
        state.log(f"Downloaded source video: {downloaded_path}")
        if subtitle_path is not None:
            state.log(f"Downloaded subtitle: {subtitle_path}")

        current_step = "preprocessing"
        state.update(current_step=current_step)
        language = args.language or str(pipeline_cfg.get("language", "ja"))
        whisper_model = args.whisper_model or str(pipeline_cfg.get("whisper_model", "base"))
        if subtitle_path is not None:
            transcript_segments = parse_vtt_subtitle(subtitle_path)
            transcript_payload = {
                "schema_version": "1.0.0",
                "source": {
                    "video_id": selected_payload["video_id"],
                    "video_url": selected_payload["source_url"],
                    "media_path": str(downloaded_path),
                    "language": language,
                    "subtitle_path": str(subtitle_path),
                },
                "count": len(transcript_segments),
                "segments": transcript_segments,
                "errors": [],
            }
            silence_segments = detect_silence_segments(str(downloaded_path))
            utterance_payload = {
                "schema_version": "1.0.0",
                "count": len(transcript_segments),
                "segments": transcript_segments,
            }
            _write_json(artifacts.transcript_path, transcript_payload)
            _write_json(
                artifacts.silence_path,
                {
                    "schema_version": "1.0.0",
                    "count": len(silence_segments),
                    "segments": silence_segments,
                },
            )
            _write_json(artifacts.utterance_path, utterance_payload)
            state.log(
                f"Phase2 used yt-dlp subtitles. transcript_segments={len(transcript_segments)} silence_segments={len(silence_segments)}"
            )
            if not transcript_segments:
                raise RuntimeError("Subtitle download succeeded but transcript segments were empty.")
        else:
            _run_step_command(
                [
                    sys.executable,
                    "-u",
                    str(PROJECT_ROOT / "src" / "preprocess" / "transcript_loader.py"),
                    "--video-url",
                    selected_payload["source_url"],
                    "--media-path",
                    str(downloaded_path),
                    "--language",
                    language,
                    "--whisper-model",
                    whisper_model,
                    "--transcript-output",
                    str(artifacts.transcript_path),
                    "--silence-output",
                    str(artifacts.silence_path),
                    "--utterance-output",
                    str(artifacts.utterance_path),
                ],
                state=state,
                step_name="phase2",
            )

        current_step = "clipping"
        state.update(current_step=current_step)
        _run_step_command(
            [
                sys.executable,
                "-u",
                str(PROJECT_ROOT / "src" / "clipping" / "run_clipping.py"),
                "--transcript",
                str(artifacts.transcript_path),
                "--silence",
                str(artifacts.silence_path),
                "--rules",
                str(PROJECT_ROOT / args.clipping_rules),
                "--source-video-id",
                selected_payload["video_id"],
                "--source-video-path",
                str(downloaded_path),
                "--source-title",
                selected_payload.get("title", ""),
                "--source-description",
                selected_payload.get("description", ""),
                "--output-profile",
                args.output_profile.strip(),
                "--output",
                str(artifacts.clip_candidates_path),
            ],
            state=state,
            step_name="phase3",
        )

        current_step = "rendering"
        state.update(current_step=current_step)
        max_clips = args.max_clips or int(pipeline_cfg.get("max_clips", 1))
        _run_step_command(
            [
                sys.executable,
                "-u",
                str(PROJECT_ROOT / "src" / "editing" / "clip_renderer.py"),
                "--input-video",
                str(downloaded_path),
                "--candidates",
                str(artifacts.clip_candidates_path),
                "--rules",
                str(PROJECT_ROOT / args.editing_rules),
                "--output-dir",
                str(artifacts.rendered_dir),
                "--max-clips",
                str(max_clips),
                "--log-path",
                str(artifacts.render_log_path),
            ],
            state=state,
            step_name="phase4",
        )

        metadata_cfg = pipeline_rules.get("metadata", {})
        if not args.skip_phase5 and bool(metadata_cfg.get("enabled", True)):
            current_step = "ai_ranking"
            state.update(current_step=current_step)
            rank_command = [
                sys.executable,
                "-u",
                str(PROJECT_ROOT / "src" / "metadata" / "clip_ranker.py"),
                "--clip-candidates",
                str(artifacts.clip_candidates_path),
                "--transcript",
                str(artifacts.transcript_path),
                "--selected-video",
                str(artifacts.selected_video_path),
                "--rules",
                str(PROJECT_ROOT / args.metadata_rules),
                "--output-ranked",
                str(artifacts.ranked_clip_candidates_path),
                "--output-evaluation",
                str(artifacts.ai_clip_evaluation_path),
            ]
            text_model = args.text_model.strip() or str(
                metadata_cfg.get("text_model", "gemini-3.1-flash-lite-preview")
            )
            fallback_text_models = args.fallback_text_models.strip() or ",".join(
                metadata_cfg.get(
                    "fallback_text_models",
                    ["gemini-3-flash-preview", "gemini-2.5-flash-lite"],
                )
            )
            if text_model:
                rank_command.extend(["--text-model", text_model])
            if fallback_text_models:
                rank_command.extend(["--fallback-text-models", fallback_text_models])
            _run_step_command(rank_command, state=state, step_name="phase5a")

            current_step = "title_generation"
            state.update(current_step=current_step)
            title_command = [
                sys.executable,
                "-u",
                str(PROJECT_ROOT / "src" / "metadata" / "title_generator.py"),
                "--ranked-candidates",
                str(artifacts.ranked_clip_candidates_path),
                "--render-log",
                str(artifacts.render_log_path),
                "--transcript",
                str(artifacts.transcript_path),
                "--selected-video",
                str(artifacts.selected_video_path),
                "--rules",
                str(PROJECT_ROOT / args.metadata_rules),
                "--output",
                str(artifacts.title_candidates_path),
            ]
            if text_model:
                title_command.extend(["--text-model", text_model])
            if fallback_text_models:
                title_command.extend(["--fallback-text-models", fallback_text_models])
            _run_step_command(title_command, state=state, step_name="phase5b")

            current_step = "thumbnail_generation"
            state.update(current_step=current_step)
            thumbnail_command = [
                sys.executable,
                "-u",
                str(PROJECT_ROOT / "src" / "metadata" / "thumbnail_candidate_generator.py"),
                "--ranked-candidates",
                str(artifacts.ranked_clip_candidates_path),
                "--render-log",
                str(artifacts.render_log_path),
                "--title-candidates",
                str(artifacts.title_candidates_path),
                "--rules",
                str(PROJECT_ROOT / args.thumbnail_rules),
                "--output",
                str(artifacts.thumbnail_candidates_path),
            ]
            vision_model = args.vision_model.strip() or str(
                metadata_cfg.get("vision_model", "gemini-3-flash-preview")
            )
            fallback_vision_models = args.fallback_vision_models.strip() or ",".join(
                metadata_cfg.get(
                    "fallback_vision_models",
                    ["gemini-3.1-flash-lite-preview", "gemini-2.5-flash-lite"],
                )
            )
            if vision_model:
                thumbnail_command.extend(["--vision-model", vision_model])
            if fallback_vision_models:
                thumbnail_command.extend(["--fallback-vision-models", fallback_vision_models])
            _run_step_command(thumbnail_command, state=state, step_name="phase5c")

        render_log = {}
        if artifacts.render_log_path.exists():
            render_log = artifacts.read_json(artifacts.render_log_path)
        ranked_payload: dict[str, Any] = {}
        if artifacts.ranked_clip_candidates_path.exists():
            ranked_payload = artifacts.read_json(artifacts.ranked_clip_candidates_path)
        title_payload: dict[str, Any] = {}
        if artifacts.title_candidates_path.exists():
            title_payload = artifacts.read_json(artifacts.title_candidates_path)
        thumbnail_payload: dict[str, Any] = {}
        if artifacts.thumbnail_candidates_path.exists():
            thumbnail_payload = artifacts.read_json(artifacts.thumbnail_candidates_path)
        state.complete(
            extra_fields={
                "selected_video_id": selected_payload["video_id"],
                "local_video_path": str(downloaded_path),
                "rendered_count": render_log.get("rendered_count", 0),
                "ranked_clip_count": ranked_payload.get("count", 0),
                "title_candidate_count": title_payload.get("accepted_count", 0),
                "thumbnail_candidate_count": thumbnail_payload.get("count", 0),
            },
        )
        print(f"Pipeline completed successfully. job_id={job_id}")
        print(f"Artifacts: {artifacts.job_dir}")
        return 0
    except Exception as exc:  # noqa: BLE001
        state.fail(step=current_step, message=str(exc))
        print(f"Pipeline failed: {exc}")
        print(f"Inspect: {artifacts.pipeline_state_path}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

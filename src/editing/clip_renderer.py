from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from subtitle_burner import burn_subtitles
from thumbnail_extractor import extract_thumbnail


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _log(message: str) -> None:
    print(message, flush=True)


def _ensure_ffmpeg() -> None:
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is required but not found in PATH.")


def _print_next_steps_for_empty_candidates() -> None:
    _log("No clip candidates were found in outputs/clip_candidates.json.")
    _log("Run Phase2 and Phase3 first, then retry Phase4.")
    _log(
        '  Phase2 example: python src/preprocess/transcript_loader.py --media-path "C:/path/to/input.mp4" --language ja'
    )
    _log(
        '  Phase3 example: python src/clipping/run_clipping.py --transcript outputs/transcript.json --silence outputs/silence_segments.json --source-video-id "VIDEO_ID"'
    )
    _log("Check errors in outputs/transcript.json and outputs/clip_candidates.json.")


def _run_ffmpeg_cut(
    input_video: str,
    output_video: str,
    start: float,
    end: float,
    aspect_ratio: str,
) -> None:
    duration = max(0.1, end - start)
    vf_filters = []
    if aspect_ratio == "9:16":
        vf_filters.append("crop=ih*9/16:ih")
        vf_filters.append("scale=1080:1920")
    elif aspect_ratio == "16:9":
        vf_filters.append("scale=1920:1080")

    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        str(start),
        "-i",
        input_video,
        "-t",
        str(duration),
    ]
    if vf_filters:
        cmd += ["-vf", ",".join(vf_filters)]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", output_video]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg cut failed: {proc.stderr[-500:]}")


def _resolve_drawtext_font() -> str:
    windows_font_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates = [
        windows_font_dir / "arial.ttf",
        windows_font_dir / "meiryo.ttc",
        windows_font_dir / "msgothic.ttc",
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    raise RuntimeError("No usable font file was found for ffmpeg drawtext.")


def _add_intro_text(input_video: str, output_video: str, text: str) -> None:
    font_path = _resolve_drawtext_font()
    escaped_font_path = font_path.replace("\\", "/").replace(":", "\\:")
    drawtext = (
        "drawtext=fontfile='"
        + escaped_font_path
        + "':text='"
        + text.replace(":", "\\:").replace("'", "\\'")
        + "':x=(w-text_w)/2:y=50:fontsize=40:fontcolor=white:borderw=2"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        input_video,
        "-vf",
        drawtext,
        "-c:a",
        "copy",
        output_video,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"intro text overlay failed: {proc.stderr[-500:]}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase4 切り抜き動画編集CLI")
    parser.add_argument("--input-video", required=True, help="元動画ファイル")
    parser.add_argument("--candidates", default="outputs/clip_candidates.json")
    parser.add_argument("--rules", default="configs/editing_rules.yaml")
    parser.add_argument("--subtitle-file", default="", help="SRT/ASS字幕ファイル")
    parser.add_argument("--output-dir", default="outputs/rendered")
    parser.add_argument("--max-clips", type=int, default=1)
    parser.add_argument("--log-path", default="outputs/rendered/render_log.json")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        _ensure_ffmpeg()
    except RuntimeError as exc:
        _log(str(exc))
        return 1

    input_video_path = Path(args.input_video)
    if not input_video_path.exists():
        _log(f"Input video not found: {args.input_video}")
        return 1

    rules_path = Path(args.rules)
    candidates_path = Path(args.candidates)
    if not rules_path.exists():
        _log(f"Rules file not found: {args.rules}")
        return 1
    if not candidates_path.exists():
        _log(f"Candidates file not found: {args.candidates}")
        _print_next_steps_for_empty_candidates()
        return 1

    rules = _read_json(rules_path)
    candidates_payload = _read_json(candidates_path)
    candidates = candidates_payload.get("candidates", [])
    if not candidates:
        _print_next_steps_for_empty_candidates()
        return 1

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    _log(
        f"Phase4 started. candidates={len(candidates)} max_clips={args.max_clips} output_dir={output_dir}"
    )

    cfg = rules.get("render", {})
    aspect_ratio = cfg.get("aspect_ratio", "16:9")
    burn_subtitle = bool(cfg.get("burn_subtitle", False))
    add_intro = bool(cfg.get("add_intro_text", True))
    intro_text = str(cfg.get("intro_text", "切り抜き"))

    rendered: list[dict[str, Any]] = []
    errors: list[str] = []

    for candidate in candidates[: args.max_clips]:
        clip_id = candidate.get("clip_id", "unknown_clip")
        try:
            start = float(candidate["start"])
            end = float(candidate["end"])
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(f"{clip_id}: invalid candidate timing fields ({exc})")
            continue
        base_clip = output_dir / f"{clip_id}_base.mp4"
        final_clip = output_dir / f"{clip_id}.mp4"
        thumb_path = output_dir / f"{clip_id}.jpg"

        try:
            _log(f"[{clip_id}] 1/4 cutting ({start:.2f}s - {end:.2f}s)")
            _run_ffmpeg_cut(
                input_video=args.input_video,
                output_video=str(base_clip),
                start=start,
                end=end,
                aspect_ratio=aspect_ratio,
            )

            working_file = str(base_clip)
            if add_intro:
                _log(f"[{clip_id}] 2/4 adding intro text")
                intro_clip = output_dir / f"{clip_id}_intro.mp4"
                _add_intro_text(working_file, str(intro_clip), intro_text)
                working_file = str(intro_clip)
            else:
                _log(f"[{clip_id}] 2/4 intro text skipped")

            if burn_subtitle and args.subtitle_file:
                _log(f"[{clip_id}] 3/4 burning subtitles")
                burn_subtitles(working_file, args.subtitle_file, str(final_clip))
            else:
                _log(f"[{clip_id}] 3/4 subtitle burn skipped")
                Path(final_clip).write_bytes(Path(working_file).read_bytes())

            _log(f"[{clip_id}] 4/4 extracting thumbnail")
            extract_thumbnail(str(final_clip), str(thumb_path), timestamp_sec=1.0)
            rendered.append(
                {
                    "clip_id": clip_id,
                    "start": start,
                    "end": end,
                    "output_video": str(final_clip),
                    "thumbnail": str(thumb_path),
                }
            )
            _log(f"[{clip_id}] completed")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{clip_id}: {exc}")
            _log(f"[{clip_id}] failed: {exc}")

    log_payload = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now_iso(),
        "input_video": args.input_video,
        "rendered_count": len(rendered),
        "rendered": rendered,
        "errors": errors,
    }
    _write_json(Path(args.log_path), log_payload)
    _log(f"Rendered: {len(rendered)}, errors: {len(errors)}")
    return 0 if rendered else 1


if __name__ == "__main__":
    raise SystemExit(main())

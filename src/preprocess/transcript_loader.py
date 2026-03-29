from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from urllib.request import urlopen
from xml.etree import ElementTree

from audio_transcriber import transcribe_media_with_whisper
from silence_detector import detect_silence_segments


def _extract_video_id(video_url: str) -> str | None:
    parsed = urlparse(video_url)
    if parsed.netloc in {"youtu.be", "www.youtu.be"}:
        return parsed.path.lstrip("/") or None
    if "youtube.com" in parsed.netloc and parsed.path == "/watch":
        return parse_qs(parsed.query).get("v", [None])[0]
    return None


def _read_url_text(url: str) -> str:
    with urlopen(url, timeout=20) as response:
        return response.read().decode("utf-8", errors="ignore")


def _fetch_youtube_captions(video_id: str, language: str = "ja") -> list[dict[str, Any]]:
    # まず通常字幕を試し、なければ自動字幕を試す。
    urls = [
        f"https://video.google.com/timedtext?lang={language}&v={video_id}",
        f"https://video.google.com/timedtext?lang={language}&v={video_id}&kind=asr",
    ]
    for caption_url in urls:
        xml_text = _read_url_text(caption_url).strip()
        if not xml_text:
            continue
        try:
            root = ElementTree.fromstring(xml_text)
        except ElementTree.ParseError:
            continue
        segments: list[dict[str, Any]] = []
        for node in root.findall("text"):
            start_raw = node.attrib.get("start", "0")
            dur_raw = node.attrib.get("dur", "0")
            start = float(start_raw)
            dur = float(dur_raw)
            end = start + dur
            text = "".join(node.itertext()).strip().replace("\n", " ")
            segments.append(
                {"start": round(start, 3), "end": round(end, 3), "text": text}
            )
        if segments:
            return segments
    return []


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _build_utterance_segments(transcript_segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # 現時点では字幕/文字起こしセグメントをそのまま発話単位として扱う。
    utterances = []
    for seg in transcript_segments:
        utterances.append(
            {
                "start": float(seg.get("start", 0.0)),
                "end": float(seg.get("end", 0.0)),
                "text": str(seg.get("text", "")),
            }
        )
    return utterances


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Phase2 字幕取得/文字起こし/無音抽出 CLI"
    )
    parser.add_argument("--video-id", default="", help="YouTube動画ID")
    parser.add_argument("--video-url", default="", help="YouTube動画URL")
    parser.add_argument("--media-path", default="", help="ローカル動画/音声ファイルパス")
    parser.add_argument("--language", default="ja", help="字幕/文字起こし言語")
    parser.add_argument("--whisper-model", default="base", help="Whisperモデル名")
    parser.add_argument("--transcript-output", default="outputs/transcript.json")
    parser.add_argument("--silence-output", default="outputs/silence_segments.json")
    parser.add_argument("--utterance-output", default="outputs/utterance_segments.json")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    video_id = args.video_id or (_extract_video_id(args.video_url) if args.video_url else "")

    transcript: list[dict[str, Any]] = []
    errors: list[str] = []

    if video_id:
        try:
            transcript = _fetch_youtube_captions(video_id, language=args.language)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"caption_fetch_error: {exc}")

    if not transcript and args.media_path:
        try:
            transcript = transcribe_media_with_whisper(
                args.media_path, language=args.language, model_name=args.whisper_model
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"transcription_error: {exc}")
    elif not transcript and not args.media_path:
        errors.append(
            "no_caption_and_no_media: YouTube字幕が取得できず、media-pathも未指定です。"
            ' 例: python src/preprocess/transcript_loader.py --media-path "C:/path/to/input.mp4" --language ja'
        )

    transcript_payload = {
        "schema_version": "1.0.0",
        "source": {
            "video_id": video_id,
            "video_url": args.video_url,
            "media_path": args.media_path,
            "language": args.language,
        },
        "count": len(transcript),
        "segments": transcript,
        "errors": errors,
    }
    _write_json(Path(args.transcript_output), transcript_payload)

    utterances = _build_utterance_segments(transcript)
    _write_json(
        Path(args.utterance_output),
        {"schema_version": "1.0.0", "count": len(utterances), "segments": utterances},
    )

    silence_segments: list[dict[str, Any]] = []
    if args.media_path:
        try:
            silence_segments = detect_silence_segments(args.media_path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"silence_detection_error: {exc}")
    else:
        errors.append(
            "silence_skipped: media-path未指定のため無音区間抽出を実施していません。"
        )
    _write_json(
        Path(args.silence_output),
        {"schema_version": "1.0.0", "count": len(silence_segments), "segments": silence_segments},
    )

    if transcript:
        print(f"Transcript generated: {len(transcript)} segments")
        if errors:
            print("Completed with warnings. Check outputs/transcript.json errors.")
        return 0
    print("No transcript generated. Check outputs/transcript.json errors for next steps.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

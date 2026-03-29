from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
UPDATE_STATE_PATH = PROJECT_ROOT / "outputs" / "tooling" / "yt_dlp_update_state.json"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _should_auto_update() -> bool:
    if os.getenv("YT_DLP_AUTO_UPDATE", "1").strip().lower() in {"0", "false", "no"}:
        return False
    if not UPDATE_STATE_PATH.exists():
        return True
    try:
        payload = json.loads(UPDATE_STATE_PATH.read_text(encoding="utf-8"))
        checked_at_raw = str(payload.get("checked_at", "")).strip()
        if not checked_at_raw:
            return True
        checked_at = datetime.fromisoformat(checked_at_raw)
        return _utc_now() - checked_at >= timedelta(hours=24)
    except Exception:  # noqa: BLE001
        return True


def _write_update_state(status: str, message: str = "") -> None:
    UPDATE_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "checked_at": _utc_now().isoformat(),
        "status": status,
        "message": message,
    }
    UPDATE_STATE_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _auto_update_yt_dlp() -> None:
    if not _should_auto_update():
        return
    proc = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"],
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0:
        _write_update_state(status="ok")
        return
    error_message = (proc.stderr or proc.stdout).strip()[-1000:]
    _write_update_state(status="failed", message=error_message)
    print(
        "yt-dlp auto-update failed; continuing with the current version.",
        flush=True,
    )


def _resolve_downloader_command() -> list[str]:
    _auto_update_yt_dlp()
    if shutil.which("yt-dlp") is not None:
        return ["yt-dlp"]
    if importlib.util.find_spec("yt_dlp") is not None:
        return [sys.executable, "-m", "yt_dlp"]
    raise RuntimeError(
        "yt-dlp is required to download source videos. "
        "Install it with: pip install yt-dlp"
    )


def download_video_asset(
    source_url: str,
    output_dir: str | Path,
    filename_base: str = "source_video",
) -> Path:
    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    output_template = target_dir / f"{filename_base}.%(ext)s"

    cmd = _resolve_downloader_command() + [
        "--no-playlist",
        "--restrict-filenames",
        "--merge-output-format",
        "mp4",
        "-f",
        "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
        "-o",
        str(output_template),
        "--print",
        "after_move:filepath",
        source_url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp download failed: {proc.stderr[-1000:]}")

    stdout_lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    for line in reversed(stdout_lines):
        path = Path(line)
        if path.exists():
            return path.resolve()

    matches = sorted(target_dir.glob(f"{filename_base}.*"))
    if matches:
        return matches[0].resolve()

    raise RuntimeError("Download completed but output file could not be located.")


def download_subtitle_asset(
    source_url: str,
    output_dir: str | Path,
    language: str,
    filename_base: str = "source_subtitle",
) -> Path | None:
    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    output_template = target_dir / f"{filename_base}.%(ext)s"

    cmd = _resolve_downloader_command() + [
        "--skip-download",
        "--write-subs",
        "--write-auto-subs",
        "--sub-langs",
        language,
        "--convert-subs",
        "vtt",
        "-o",
        str(output_template),
        "--print",
        "after_move:filepath",
        source_url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        return None

    matches = sorted(target_dir.glob(f"{filename_base}*.vtt"))
    if matches:
        return matches[0].resolve()
    return None

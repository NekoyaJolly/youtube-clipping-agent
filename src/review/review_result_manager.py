from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class ReviewResultManager:
    def __init__(self, job_dir: str | Path) -> None:
        self.job_dir = Path(job_dir)
        self.review_dir = self.job_dir / "review"
        self.review_result_path = self.review_dir / "review_result.json"
        self.selected_title_path = self.review_dir / "selected_title.json"
        self.selected_thumbnail_path = self.review_dir / "selected_thumbnail.json"

    def save(
        self,
        *,
        status: str,
        selected_clip: dict[str, Any],
        selected_title: dict[str, Any],
        selected_thumbnail: dict[str, Any],
        selected_clips: list[dict[str, Any]] | None = None,
        selected_thumbnails_by_clip: list[dict[str, Any]] | None = None,
        comment: str = "",
    ) -> None:
        allowed = {"pending_review", "approved", "rejected", "on_hold"}
        if status not in allowed:
            raise ValueError(f"Invalid review status: {status}")
        if status == "rejected" and not comment.strip():
            raise ValueError("Comment is required when status is rejected.")

        selected_clip_ids = [
            str(item.get("clip_id", ""))
            for item in (selected_clips or [])
            if str(item.get("clip_id", "")).strip()
        ]
        primary_clip_id = str(selected_clip.get("clip_id", "")).strip()
        if primary_clip_id and primary_clip_id not in selected_clip_ids:
            selected_clip_ids.insert(0, primary_clip_id)

        self.review_dir.mkdir(parents=True, exist_ok=True)
        review_payload = {
            "schema_version": "1.0.0",
            "updated_at": _utc_now_iso(),
            "status": status,
            "comment": comment.strip(),
            "selected_clip_id": selected_clip.get("clip_id", ""),
            "selected_clip_ids": selected_clip_ids,
            "selected_title_id": selected_title.get("id", ""),
            "selected_thumbnail_id": selected_thumbnail.get("id", ""),
        }
        self._write_json(self.review_result_path, review_payload)
        self._write_json(
            self.selected_title_path,
            {
                "schema_version": "1.0.0",
                "updated_at": _utc_now_iso(),
                "selected_title": selected_title,
            },
        )
        self._write_json(
            self.selected_thumbnail_path,
            {
                "schema_version": "1.0.0",
                "updated_at": _utc_now_iso(),
                "selected_thumbnail": selected_thumbnail,
                "selected_thumbnails_by_clip": selected_thumbnails_by_clip or [],
            },
        )

    @staticmethod
    def _write_json(path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

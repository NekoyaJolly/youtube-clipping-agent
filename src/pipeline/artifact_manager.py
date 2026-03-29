from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class ArtifactManager:
    def __init__(self, outputs_root: str | Path, job_id: str) -> None:
        self.outputs_root = Path(outputs_root)
        self.job_id = job_id
        self.job_dir = self.outputs_root / "jobs" / job_id

        self.source_dir = self.job_dir / "source"
        self.preprocess_dir = self.job_dir / "preprocess"
        self.clipping_dir = self.job_dir / "clipping"
        self.rendered_dir = self.job_dir / "rendered"
        self.metadata_dir = self.job_dir / "metadata"
        self.review_dir = self.job_dir / "review"
        self.generated_thumbnails_dir = self.metadata_dir / "generated_thumbnails"

        self.candidate_videos_path = self.job_dir / "candidate_videos.json"
        self.selected_video_path = self.job_dir / "selected_video.json"
        self.source_video_path = self.source_dir / "source_video.mp4"
        self.transcript_path = self.preprocess_dir / "transcript.json"
        self.silence_path = self.preprocess_dir / "silence_segments.json"
        self.utterance_path = self.preprocess_dir / "utterance_segments.json"
        self.clip_candidates_path = self.clipping_dir / "clip_candidates.json"
        self.render_log_path = self.rendered_dir / "render_log.json"
        self.ranked_clip_candidates_path = self.metadata_dir / "ranked_clip_candidates.json"
        self.ai_clip_evaluation_path = self.metadata_dir / "ai_clip_evaluation.json"
        self.title_candidates_path = self.metadata_dir / "title_candidates.json"
        self.thumbnail_candidates_path = self.metadata_dir / "thumbnail_candidates.json"
        self.review_result_path = self.review_dir / "review_result.json"
        self.selected_title_path = self.review_dir / "selected_title.json"
        self.selected_thumbnail_path = self.review_dir / "selected_thumbnail.json"
        self.pipeline_state_path = self.job_dir / "pipeline_state.json"
        self.pipeline_log_path = self.job_dir / "pipeline.log"

    def ensure_directories(self) -> None:
        for path in [
            self.job_dir,
            self.source_dir,
            self.preprocess_dir,
            self.clipping_dir,
            self.rendered_dir,
            self.metadata_dir,
            self.review_dir,
            self.generated_thumbnails_dir,
        ]:
            path.mkdir(parents=True, exist_ok=True)

    def write_json(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    def read_json(self, path: Path) -> dict[str, Any]:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)

    def artifacts_map(self) -> dict[str, str]:
        return {
            "job_dir": str(self.job_dir),
            "candidate_videos": str(self.candidate_videos_path),
            "selected_video": str(self.selected_video_path),
            "source_video": str(self.source_video_path),
            "transcript": str(self.transcript_path),
            "silence_segments": str(self.silence_path),
            "utterance_segments": str(self.utterance_path),
            "clip_candidates": str(self.clip_candidates_path),
            "rendered_dir": str(self.rendered_dir),
            "render_log": str(self.render_log_path),
            "metadata_dir": str(self.metadata_dir),
            "ranked_clip_candidates": str(self.ranked_clip_candidates_path),
            "ai_clip_evaluation": str(self.ai_clip_evaluation_path),
            "title_candidates": str(self.title_candidates_path),
            "thumbnail_candidates": str(self.thumbnail_candidates_path),
            "generated_thumbnails_dir": str(self.generated_thumbnails_dir),
            "review_dir": str(self.review_dir),
            "review_result": str(self.review_result_path),
            "selected_title": str(self.selected_title_path),
            "selected_thumbnail": str(self.selected_thumbnail_path),
            "pipeline_state": str(self.pipeline_state_path),
            "pipeline_log": str(self.pipeline_log_path),
        }

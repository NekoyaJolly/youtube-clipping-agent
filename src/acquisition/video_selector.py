from __future__ import annotations

from typing import Any


def select_video_candidate(
    candidates_payload: dict[str, Any],
    strategy: str = "top1",
    index: int = 0,
    video_id: str = "",
) -> tuple[dict[str, Any], str]:
    videos = candidates_payload.get("videos", [])
    if not videos:
        raise ValueError("No candidate videos are available for selection.")

    if video_id:
        for video in videos:
            if str(video.get("video_id", "")).strip() == video_id.strip():
                return video, f"video_id={video_id} matched"
        raise ValueError(f"Requested video_id was not found in candidates: {video_id}")

    if strategy == "index":
        if index < 0 or index >= len(videos):
            raise IndexError(
                f"Selection index out of range: index={index}, candidates={len(videos)}"
            )
        return videos[index], f"index={index} selected"

    if strategy != "top1":
        raise ValueError(f"Unsupported selection strategy: {strategy}")

    return videos[0], "top1 selected"

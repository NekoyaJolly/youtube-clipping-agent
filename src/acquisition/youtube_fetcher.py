from __future__ import annotations

import json
import re
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import urlopen


YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _extract_video_id(video_url: str) -> str | None:
    parsed = urlparse(video_url)
    if parsed.netloc in {"youtu.be", "www.youtu.be"}:
        return parsed.path.lstrip("/") or None
    if "youtube.com" in parsed.netloc:
        if parsed.path == "/watch":
            query = parse_qs(parsed.query)
            return query.get("v", [None])[0]
        if parsed.path.startswith("/shorts/"):
            return parsed.path.split("/shorts/", 1)[1].split("/", 1)[0]
    return None


def _parse_iso8601_duration_to_seconds(duration: str) -> int:
    pattern = re.compile(
        r"^P(?:(?P<days>\d+)D)?T?"
        r"(?:(?P<hours>\d+)H)?"
        r"(?:(?P<minutes>\d+)M)?"
        r"(?:(?P<seconds>\d+)S)?$"
    )
    match = pattern.match(duration)
    if not match:
        return 0
    values = {k: int(v) if v else 0 for k, v in match.groupdict().items()}
    return (
        values["days"] * 86400
        + values["hours"] * 3600
        + values["minutes"] * 60
        + values["seconds"]
    )


@dataclass
class VideoCandidate:
    video_id: str
    title: str
    channel_title: str
    published_at: str
    url: str
    description: str
    duration: int


class YouTubeFetcher:
    def __init__(self, api_key: str, timeout_sec: int = 20) -> None:
        if not api_key:
            raise ValueError("YouTube API key is required.")
        self.api_key = api_key
        self.timeout_sec = timeout_sec

    def _request(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        query = dict(params)
        query["key"] = self.api_key
        url = f"{YOUTUBE_API_BASE}/{endpoint}?{urlencode(query)}"
        with urlopen(url, timeout=self.timeout_sec) as response:
            raw = response.read().decode("utf-8")
        data = json.loads(raw)
        if "error" in data:
            message = data["error"].get("message", "Unknown API error")
            raise RuntimeError(f"YouTube API error: {message}")
        return data

    def _fetch_video_details(self, video_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not video_ids:
            return {}
        response = self._request(
            "videos",
            {
                "part": "snippet,contentDetails",
                "id": ",".join(video_ids),
                "maxResults": len(video_ids),
            },
        )
        result: dict[str, dict[str, Any]] = {}
        for item in response.get("items", []):
            result[item["id"]] = item
        return result

    def _normalize_video_item(self, item: dict[str, Any]) -> VideoCandidate:
        snippet = item.get("snippet", {})
        content = item.get("contentDetails", {})
        duration_iso = content.get("duration", "PT0S")
        return VideoCandidate(
            video_id=item["id"],
            title=snippet.get("title", ""),
            channel_title=snippet.get("channelTitle", ""),
            published_at=snippet.get("publishedAt", ""),
            url=f"https://www.youtube.com/watch?v={item['id']}",
            description=snippet.get("description", ""),
            duration=_parse_iso8601_duration_to_seconds(duration_iso),
        )

    def fetch_by_url(self, video_url: str) -> list[VideoCandidate]:
        video_id = _extract_video_id(video_url)
        if not video_id:
            raise ValueError(f"Could not parse video id from URL: {video_url}")
        details = self._fetch_video_details([video_id])
        if video_id not in details:
            return []
        return [self._normalize_video_item(details[video_id])]

    def fetch_by_keyword(
        self,
        keyword: str,
        max_results: int,
        *,
        video_duration: str = "any",
    ) -> list[VideoCandidate]:
        params: dict[str, Any] = {
            "part": "snippet",
            "q": keyword,
            "type": "video",
            "order": "date",
            "maxResults": max_results,
        }
        if video_duration in {"short", "medium", "long"}:
            params["videoDuration"] = video_duration
        search_result = self._request("search", params)
        video_ids = [
            item.get("id", {}).get("videoId")
            for item in search_result.get("items", [])
            if item.get("id", {}).get("videoId")
        ]
        details = self._fetch_video_details(video_ids)
        return [
            self._normalize_video_item(details[video_id])
            for video_id in video_ids
            if video_id in details
        ]

    def _resolve_channel_id(self, channel_input: str) -> str:
        channel_input = channel_input.strip()
        if channel_input.startswith("UC") and len(channel_input) >= 24:
            return channel_input
        parsed = urlparse(channel_input)
        if "youtube.com" in parsed.netloc and parsed.path.startswith("/channel/"):
            return parsed.path.split("/channel/", 1)[1].split("/", 1)[0]
        # Fallback: search channel by query/handle text
        query_text = channel_input.replace("@", "").split("/")[-1]
        result = self._request(
            "search",
            {
                "part": "snippet",
                "type": "channel",
                "q": query_text,
                "maxResults": 1,
            },
        )
        items = result.get("items", [])
        if not items:
            raise ValueError(f"Channel not found: {channel_input}")
        channel_id = items[0].get("id", {}).get("channelId")
        if not channel_id:
            raise ValueError(f"Could not resolve channel id: {channel_input}")
        return channel_id

    def fetch_by_channel(
        self,
        channel_input: str,
        max_results: int,
        *,
        video_duration: str = "any",
    ) -> list[VideoCandidate]:
        channel_id = self._resolve_channel_id(channel_input)
        params: dict[str, Any] = {
            "part": "snippet",
            "channelId": channel_id,
            "type": "video",
            "order": "date",
            "maxResults": max_results,
        }
        if video_duration in {"short", "medium", "long"}:
            params["videoDuration"] = video_duration
        search_result = self._request("search", params)
        video_ids = [
            item.get("id", {}).get("videoId")
            for item in search_result.get("items", [])
            if item.get("id", {}).get("videoId")
        ]
        details = self._fetch_video_details(video_ids)
        return [
            self._normalize_video_item(details[video_id])
            for video_id in video_ids
            if video_id in details
        ]


def apply_exclusion_rules(
    candidates: list[VideoCandidate], rules: dict[str, Any]
) -> list[VideoCandidate]:
    exclude = rules.get("exclude", {})
    blocked_video_ids = set(exclude.get("video_ids", []))
    blocked_channel_titles = {x.lower() for x in exclude.get("channel_titles", [])}
    blocked_keywords = [x.lower() for x in exclude.get("keywords", [])]
    min_duration = int(rules.get("constraints", {}).get("min_duration_seconds", 0))
    max_duration = int(rules.get("constraints", {}).get("max_duration_seconds", 86400))

    filtered: list[VideoCandidate] = []
    seen_video_ids: set[str] = set()
    for candidate in candidates:
        if candidate.video_id in seen_video_ids:
            continue
        seen_video_ids.add(candidate.video_id)

        if candidate.video_id in blocked_video_ids:
            continue
        if candidate.channel_title.lower() in blocked_channel_titles:
            continue
        if not (min_duration <= candidate.duration <= max_duration):
            continue
        title_l = candidate.title.lower()
        desc_l = candidate.description.lower()
        if any(keyword in title_l or keyword in desc_l for keyword in blocked_keywords):
            continue
        filtered.append(candidate)
    return filtered


def build_output_payload(
    mode: str,
    input_value: str,
    candidates: list[VideoCandidate],
    rules_path: str,
) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "generated_at": _utc_now_iso(),
        "input": {"mode": mode, "value": input_value},
        "rules_path": rules_path,
        "count": len(candidates),
        "videos": [asdict(c) for c in candidates],
    }

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from src.feedback.normalizer import extract_keywords, normalize_comment


class FeedbackRetriever(Protocol):
    def retrieve(
        self,
        *,
        query: str,
        stage: str = "",
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        raise NotImplementedError


@dataclass
class LocalKeywordFeedbackRetriever:
    dataset_path: Path

    def _load_dataset(self) -> list[dict[str, Any]]:
        if not self.dataset_path.exists():
            return []
        import json

        with self.dataset_path.open("r", encoding="utf-8") as f:
            payload = json.load(f)
        records = payload.get("records", [])
        return [item for item in records if isinstance(item, dict)]

    def retrieve(
        self,
        *,
        query: str,
        stage: str = "",
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        query_keywords = extract_keywords(normalize_comment(query), max_keywords=16)
        records = self._load_dataset()
        scored: list[tuple[int, dict[str, Any]]] = []
        for record in records:
            if stage and str(record.get("stage", "")) != stage:
                continue
            text = " ".join(
                [
                    str(record.get("normalized_comment", "")),
                    str(record.get("category", "")),
                    str(record.get("stage", "")),
                    " ".join(str(k) for k in record.get("keywords", [])),
                ]
            ).lower()
            score = sum(1 for keyword in query_keywords if keyword in text)
            if score <= 0:
                continue
            scored.append((score, record))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [record for _, record in scored[: max(1, limit)]]


@dataclass
class VectorDbFeedbackRetriever:
    provider: str
    collection: str
    dataset_path: Path

    def retrieve(
        self,
        *,
        query: str,
        stage: str = "",
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        raise NotImplementedError(
            "Vector DB retriever is not implemented yet. "
            "Use local_keyword provider now and replace this class later."
        )


def create_feedback_retriever(
    *,
    provider: str,
    dataset_path: Path,
    vector_db_config: dict[str, Any] | None = None,
) -> FeedbackRetriever:
    if provider == "local_keyword":
        return LocalKeywordFeedbackRetriever(dataset_path=dataset_path)
    if provider == "vector_db":
        cfg = vector_db_config or {}
        return VectorDbFeedbackRetriever(
            provider=str(cfg.get("provider", "unknown")),
            collection=str(cfg.get("collection", "feedback_records")),
            dataset_path=dataset_path,
        )
    raise ValueError(f"Unknown feedback retriever provider: {provider}")


def build_feedback_context(
    *,
    retriever: FeedbackRetriever,
    query: str,
    stage: str,
    limit: int = 5,
) -> str:
    records = retriever.retrieve(query=query, stage=stage, limit=limit)
    if not records:
        return ""
    lines = ["過去の差し戻し傾向（参考）:"]
    for item in records:
        lines.append(
            "- "
            + f"[{item.get('stage','other')}/{item.get('category','other')}] "
            + str(item.get("normalized_comment", ""))[:140]
        )
    return "\n".join(lines)

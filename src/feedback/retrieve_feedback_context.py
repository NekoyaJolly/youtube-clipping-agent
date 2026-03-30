from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.feedback.retriever import build_feedback_context, create_feedback_retriever


def _load_rules(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase7 フィードバック文脈取得CLI")
    parser.add_argument("--query", required=True)
    parser.add_argument("--stage", default="")
    parser.add_argument("--rules", default="configs/feedback_rules.yaml")
    parser.add_argument("--dataset", default="outputs/feedback/feedback_dataset.json")
    parser.add_argument("--limit", type=int, default=5)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    rules = _load_rules(PROJECT_ROOT / args.rules)
    retrieval_cfg = rules.get("retrieval", {})
    provider = str(retrieval_cfg.get("provider", "local_keyword"))
    retriever = create_feedback_retriever(
        provider=provider,
        dataset_path=PROJECT_ROOT / args.dataset,
        vector_db_config=retrieval_cfg.get("vector_db", {}),
    )
    context = build_feedback_context(
        retriever=retriever,
        query=args.query,
        stage=args.stage.strip(),
        limit=args.limit,
    )
    if not context:
        print("No matching feedback context found.")
        return 0
    print(context)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

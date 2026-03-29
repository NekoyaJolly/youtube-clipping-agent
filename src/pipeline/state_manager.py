from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class PipelineStateManager:
    def __init__(
        self,
        job_id: str,
        state_path: str | Path,
        log_path: str | Path,
        artifacts: dict[str, str],
    ) -> None:
        self.job_id = job_id
        self.state_path = Path(state_path)
        self.log_path = Path(log_path)
        self.artifacts = artifacts
        self.started_at = _utc_now_iso()

    def initialize(self) -> None:
        self._write_state(
            current_step="initialized",
            status="running",
            error_step="",
            error_message="",
        )
        self.log("Pipeline initialized.")

    def update(
        self,
        current_step: str,
        status: str = "running",
        error_step: str = "",
        error_message: str = "",
        extra_fields: dict[str, Any] | None = None,
    ) -> None:
        self._write_state(
            current_step=current_step,
            status=status,
            error_step=error_step,
            error_message=error_message,
            extra_fields=extra_fields or {},
        )

    def complete(self, extra_fields: dict[str, Any] | None = None) -> None:
        self.update(
            current_step="completed",
            status="completed",
            extra_fields=extra_fields or {},
        )
        self.log("Pipeline completed.")

    def fail(self, step: str, message: str) -> None:
        self.update(
            current_step=step,
            status="failed",
            error_step=step,
            error_message=message,
        )
        self.log(f"[ERROR] {step}: {message}")

    def log(self, message: str) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(f"[{_utc_now_iso()}] {message}\n")

    def _write_state(
        self,
        current_step: str,
        status: str,
        error_step: str,
        error_message: str,
        extra_fields: dict[str, Any] | None = None,
    ) -> None:
        payload = {
            "job_id": self.job_id,
            "current_step": current_step,
            "status": status,
            "started_at": self.started_at,
            "updated_at": _utc_now_iso(),
            "error_step": error_step,
            "error_message": error_message,
            "artifacts": self.artifacts,
        }
        payload.update(extra_fields or {})
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        with self.state_path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


class ModelClientError(RuntimeError):
    pass


class TextModelClient(Protocol):
    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_retries: int = 2,
        timeout_sec: int = 45,
    ) -> dict[str, Any]:
        raise NotImplementedError


class VisionModelClient(Protocol):
    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        image_paths: list[str],
        temperature: float = 0.2,
        max_retries: int = 2,
        timeout_sec: int = 60,
    ) -> dict[str, Any]:
        raise NotImplementedError


@dataclass(frozen=True)
class _GeminiConfig:
    api_key: str
    model: str
    fallback_models: list[str]


class _GeminiBaseClient:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        fallback_models: list[str] | None = None,
    ) -> None:
        if not api_key.strip():
            raise ModelClientError("Missing GEMINI_API_KEY.")
        user_fallbacks = [item.strip() for item in (fallback_models or []) if item.strip()]
        self.config = _GeminiConfig(
            api_key=api_key.strip(),
            model=model.strip(),
            fallback_models=user_fallbacks,
        )

    def _call_api(
        self,
        *,
        model: str,
        parts: list[dict[str, Any]],
        temperature: float,
        timeout_sec: int,
    ) -> dict[str, Any]:
        endpoint = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent"
        )
        query = urllib.parse.urlencode({"key": self.config.api_key})
        url = f"{endpoint}?{query}"
        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "temperature": max(0.0, min(temperature, 1.0)),
                "responseMimeType": "application/json",
            },
        }
        req = urllib.request.Request(
            url=url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise ModelClientError(
                f"Gemini HTTPError status={exc.code}, detail={detail[:1000]}"
            ) from exc
        except urllib.error.URLError as exc:
            raise ModelClientError(f"Gemini URLError: {exc}") from exc
        except TimeoutError as exc:
            raise ModelClientError(f"Gemini request timeout: {exc}") from exc

    @staticmethod
    def _extract_text(response_payload: dict[str, Any]) -> str:
        candidates = response_payload.get("candidates", [])
        for candidate in candidates:
            content = candidate.get("content", {})
            for part in content.get("parts", []):
                text = part.get("text")
                if isinstance(text, str) and text.strip():
                    return text.strip()
        prompt_feedback = response_payload.get("promptFeedback", {})
        raise ModelClientError(
            "Gemini response had no text content. "
            f"promptFeedback={json.dumps(prompt_feedback, ensure_ascii=False)}"
        )

    @staticmethod
    def _parse_json_text(text: str) -> dict[str, Any]:
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:].strip()
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise ModelClientError(
                f"Model returned non-JSON response: {cleaned[:400]}"
            ) from exc
        if not isinstance(parsed, dict):
            raise ModelClientError("Model JSON root must be an object.")
        return parsed

    def _generate_with_retry(
        self,
        *,
        parts: list[dict[str, Any]],
        temperature: float,
        max_retries: int,
        timeout_sec: int,
    ) -> dict[str, Any]:
        default_fallbacks = [
            "gemini-3.1-flash-lite-preview",
            "gemini-3-flash-preview",
            "gemini-2.5-flash-lite",
            "gemini-2.5-flash",
        ]
        model_candidates = [self.config.model] + self.config.fallback_models + default_fallbacks
        deduped_models: list[str] = []
        for model_name in model_candidates:
            if model_name and model_name not in deduped_models:
                deduped_models.append(model_name)

        last_error: Exception | None = None
        for model_name in deduped_models:
            attempt = 0
            retries = max(0, max_retries)
            while attempt <= retries:
                try:
                    response = self._call_api(
                        model=model_name,
                        parts=parts,
                        temperature=temperature,
                        timeout_sec=timeout_sec,
                    )
                    text = self._extract_text(response)
                    return self._parse_json_text(text)
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    message = str(exc)
                    model_not_found = "status=404" in message or "NOT_FOUND" in message
                    if model_not_found:
                        break
                    if attempt >= retries:
                        break
                    time.sleep(1.0 * (attempt + 1))
                    attempt += 1
        raise ModelClientError(f"Model call failed after retries/models: {last_error}")


class GeminiTextModelClient(_GeminiBaseClient):
    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_retries: int = 2,
        timeout_sec: int = 45,
    ) -> dict[str, Any]:
        prompt = (
            f"{system_prompt.strip()}\n\n"
            "Return ONLY valid JSON object.\n\n"
            f"{user_prompt.strip()}"
        )
        return self._generate_with_retry(
            parts=[{"text": prompt}],
            temperature=temperature,
            max_retries=max_retries,
            timeout_sec=timeout_sec,
        )


class GeminiVisionModelClient(_GeminiBaseClient):
    @staticmethod
    def _build_image_part(path: str) -> dict[str, Any]:
        file_path = Path(path)
        if not file_path.exists():
            raise ModelClientError(f"Image not found: {path}")
        suffix = file_path.suffix.lower()
        if suffix in {".jpg", ".jpeg"}:
            mime = "image/jpeg"
        elif suffix == ".png":
            mime = "image/png"
        elif suffix == ".webp":
            mime = "image/webp"
        else:
            raise ModelClientError(f"Unsupported image format: {path}")
        encoded = base64.b64encode(file_path.read_bytes()).decode("utf-8")
        return {"inlineData": {"mimeType": mime, "data": encoded}}

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        image_paths: list[str],
        temperature: float = 0.2,
        max_retries: int = 2,
        timeout_sec: int = 60,
    ) -> dict[str, Any]:
        if not image_paths:
            raise ModelClientError("Vision generation requires at least one image.")
        parts: list[dict[str, Any]] = [
            {
                "text": (
                    f"{system_prompt.strip()}\n\n"
                    "Return ONLY valid JSON object.\n\n"
                    f"{user_prompt.strip()}"
                )
            }
        ]
        for image_path in image_paths:
            parts.append({"text": f"Frame: {Path(image_path).name}"})
            parts.append(self._build_image_part(image_path))
        return self._generate_with_retry(
            parts=parts,
            temperature=temperature,
            max_retries=max_retries,
            timeout_sec=timeout_sec,
        )

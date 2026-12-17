"""Reusable Gemini API client."""

from __future__ import annotations

from typing import Optional

from app.config import get_settings
from app.core.logging_config import get_logger

logger = get_logger(__name__)


class GeminiConfigError(RuntimeError):
    """Raised when Gemini is not configured properly."""


class GeminiAPIError(RuntimeError):
    """Raised when the Gemini API call fails."""


class GeminiClient:
    """Thin wrapper around the Google Gen AI SDK."""

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None) -> None:
        settings = get_settings()
        self.api_key = (api_key if api_key is not None else settings.gemini_api_key).strip()
        self.model = (model or settings.gemini_model).strip() or "gemini-2.0-flash"
        self._client = None

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _get_client(self, timeout_seconds: float = 60.0):
        if not self.is_configured:
            raise GeminiConfigError(
                "GEMINI_API_KEY is not configured. Add it to your .env file and restart the app."
            )
        if self._client is None:
            try:
                from google import genai  # type: ignore
                from google.genai import types  # type: ignore
            except Exception as exc:  # pragma: no cover - import error path
                raise GeminiConfigError(
                    "google-genai package is not installed. Run 'uv sync' to install dependencies."
                ) from exc
            # Configure an actual network timeout (SDK expects milliseconds).
            http_options = types.HttpOptions(timeout=int(timeout_seconds * 1000))
            self._client = genai.Client(api_key=self.api_key, http_options=http_options)
        return self._client

    def generate_text(self, prompt: str, *, timeout_seconds: float = 60.0) -> str:
        """Generate text from Gemini for the given prompt.

        Args:
            prompt: The prompt to send.
            timeout_seconds: Request timeout in seconds.

        Returns:
            The model's text response.

        Raises:
            GeminiConfigError: If the API key is missing or SDK unavailable.
            GeminiAPIError: If the API call fails or returns no usable text.
        """
        client = self._get_client(timeout_seconds)
        logger.info("Sending content calendar request to Gemini model '%s'", self.model)

        try:
            response = None
            try:
                from google.genai import types  # type: ignore

                config = types.GenerateContentConfig(
                    temperature=0.7,
                    top_p=0.9,
                    max_output_tokens=4096,
                    response_mime_type="application/json",
                )
                response = client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=config,
                )
            except TypeError:
                # Fallback for SDK variants that don't accept response_mime_type the same way
                response = client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                )
        except Exception as exc:
            message = str(exc)
            lower = message.lower()
            if "api key" in lower or "unauth" in lower or "permission" in lower:
                raise GeminiAPIError(
                    "Gemini API authentication failed. Please verify your GEMINI_API_KEY."
                ) from exc
            if "quota" in lower or "rate" in lower or "429" in lower:
                raise GeminiAPIError(
                    "Gemini API rate limit or quota exceeded. Please wait and try again."
                ) from exc
            if "timeout" in lower or "deadline" in lower or "timed out" in lower:
                raise GeminiAPIError(
                    "Gemini API request timed out. Please try again."
                ) from exc
            logger.exception("Gemini API call failed")
            raise GeminiAPIError(
                "Gemini API request failed. Please check your configuration and try again."
            ) from exc

        text = self._extract_text(response)
        if not text:
            raise GeminiAPIError("Gemini API returned an empty response.")
        logger.info("Received Gemini response (%d characters)", len(text))
        return text

    @staticmethod
    def _extract_text(response: object) -> str:
        """Extract text from a google-genai response object safely."""
        if response is None:
            return ""
        # The SDK typically exposes .text
        text = getattr(response, "text", None)
        if isinstance(text, str) and text.strip():
            return text.strip()

        # Fallback: walk candidates/parts
        try:
            candidates = getattr(response, "candidates", None) or []
            chunks: list[str] = []
            for cand in candidates:
                content = getattr(cand, "content", None)
                parts = getattr(content, "parts", None) or []
                for part in parts:
                    part_text = getattr(part, "text", None)
                    if isinstance(part_text, str):
                        chunks.append(part_text)
            return "\n".join(chunks).strip()
        except Exception:
            return ""


def get_gemini_client() -> GeminiClient:
    """Factory for GeminiClient."""
    return GeminiClient()

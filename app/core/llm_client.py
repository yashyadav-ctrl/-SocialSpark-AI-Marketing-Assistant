"""Reusable Groq Cloud API client."""

from __future__ import annotations

from typing import Any, Optional

from app.config import get_settings
from app.core.logging_config import get_logger

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_TIMEOUT_SECONDS = 60.0

# A system prompt makes the JSON-only requirement explicit even when the API
# cannot enforce a JSON response format for a particular model.
JSON_SYSTEM_PROMPT = (
    "You are a helpful assistant that always returns only valid JSON. "
    "Do not include markdown code fences, comments, or any text outside the JSON object."
)

logger = get_logger(__name__)


class GroqConfigError(RuntimeError):
    """Raised when Groq Cloud is not configured properly."""


class GroqAPIError(RuntimeError):
    """Raised when the Groq Cloud API call fails."""


class GroqClient:
    """Thin wrapper around the OpenAI SDK configured for Groq Cloud."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        *,
        timeout_seconds: Optional[float] = None,
        client: Optional[Any] = None,
    ) -> None:
        settings = get_settings()
        self.api_key = (api_key if api_key is not None else settings.groq_api_key).strip()
        self.model = (model or settings.groq_model).strip() or DEFAULT_GROQ_MODEL
        configured_timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.groq_request_timeout_seconds
        )
        self.timeout_seconds = float(configured_timeout or DEFAULT_TIMEOUT_SECONDS)
        if self.timeout_seconds <= 0:
            raise GroqConfigError("GROQ_REQUEST_TIMEOUT_SECONDS must be greater than zero.")
        self._client = client
        self._client_timeout: Optional[float] = None
        if client is not None:
            # An injected client is used as-is (primarily for tests).
            self._client_timeout = self.timeout_seconds

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _get_client(self):
        if not self.is_configured:
            raise GroqConfigError(
                "GROQ_API_KEY is not configured. Add it to your .env file and restart the app."
            )
        if self._client is None:
            try:
                from openai import OpenAI
            except ImportError as exc:  # pragma: no cover - dependency installation path
                raise GroqConfigError(
                    "openai package is not installed. Run 'uv sync' to install dependencies."
                ) from exc
            self._client = OpenAI(
                api_key=self.api_key,
                base_url=GROQ_BASE_URL,
                timeout=self.timeout_seconds,
            )
            self._client_timeout = self.timeout_seconds
        return self._client

    def generate_text(self, prompt: str, *, timeout_seconds: Optional[float] = None) -> str:
        """Generate text from Groq Cloud for the given prompt.

        Args:
            prompt: The prompt to send.
            timeout_seconds: Optional per-request timeout override, in seconds.

        Returns:
            The model's text response.

        Raises:
            GroqConfigError: If the API key is missing or SDK unavailable.
            GroqAPIError: If the API call fails or returns no usable text.
        """
        request_timeout = self.timeout_seconds
        if timeout_seconds is not None:
            request_timeout = float(timeout_seconds)
            if request_timeout <= 0:
                raise GroqConfigError("Request timeout must be greater than zero.")

        client = self._get_client()
        logger.info("Sending content calendar request to Groq model '%s'", self.model)

        error_types: tuple[type[BaseException], ...] = ()
        from openai import (
            APIConnectionError,
            APIStatusError,
            APITimeoutError,
            AuthenticationError,
            BadRequestError,
            PermissionDeniedError,
            RateLimitError,
        )

        error_types = (
            APITimeoutError,
            AuthenticationError,
            PermissionDeniedError,
            RateLimitError,
            APIConnectionError,
            BadRequestError,
            APIStatusError,
        )

        request_kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": JSON_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.7,
            "max_tokens": 4096,
            # JSON mode keeps the calendar generator's structured output reliable.
            "response_format": {"type": "json_object"},
        }
        if request_timeout != self._client_timeout:
            request_kwargs["timeout"] = request_timeout

        try:
            response = client.chat.completions.create(**request_kwargs)
        except error_types as exc:
            raise self._translate_api_error(exc) from exc
        except Exception as exc:
            message = str(exc)
            raise self._translate_api_error(exc, message=message) from exc

        text = self._extract_text(response)
        if not text:
            raise GroqAPIError("Groq API returned an empty response.")
        logger.info("Received Groq response (%d characters)", len(text))
        return text

    @staticmethod
    def _translate_api_error(exc: BaseException, *, message: str | None = None) -> GroqAPIError:
        """Map Groq-compatible SDK errors to user-friendly application errors."""
        text = message if message is not None else str(exc)
        lower = text.lower()
        status_code = getattr(exc, "status_code", None)
        error_name = type(exc).__name__.lower()

        if "authenticationerror" in error_name or "permissiondeniederror" in error_name:
            return GroqAPIError(
                "Groq API authentication failed. Please verify your GROQ_API_KEY."
            )
        if status_code in (401, 403) or "api key" in lower or "unauth" in lower or "permission" in lower:
            return GroqAPIError(
                "Groq API authentication failed. Please verify your GROQ_API_KEY."
            )
        if (
            "ratelimiterror" in error_name
            or status_code == 429
            or "rate limit" in lower
            or "too many requests" in lower
        ):
            return GroqAPIError(
                "Groq API rate limit exceeded. Please wait and try again."
            )
        if (
            "insufficient" in lower
            or "quota" in lower
            or "credit" in lower
            or "billing" in lower
            or "balance" in lower
        ):
            return GroqAPIError(
                "Groq API credits or quota are insufficient. Please check your Groq account billing."
            )
        if (
            "apitimeouterror" in error_name
            or "timeout" in error_name
            or "connectionerror" in error_name
            or "timeout" in lower
            or "timed out" in lower
            or "connection" in lower
        ):
            return GroqAPIError(
                "Groq API request timed out or the connection failed. Please try again."
            )
        logger.exception("Groq API call failed")
        return GroqAPIError(
            "Groq API request failed. Please check your configuration and try again."
        )

    @staticmethod
    def _extract_text(response: object) -> str:
        """Extract text from an OpenAI-compatible Chat Completions response safely."""
        if response is None:
            return ""
        choices = getattr(response, "choices", None)
        if isinstance(choices, dict):
            choices = choices.values()
        for choice in choices or []:
            message = getattr(choice, "message", None)
            content = getattr(message, "content", None)
            if isinstance(content, str) and content.strip():
                return content.strip()
            # Multi-part content is exposed as a list of typed blocks by some SDK versions.
            if isinstance(content, list):
                chunks: list[str] = []
                for part in content:
                    part_text = getattr(part, "text", None)
                    if isinstance(part_text, str) and part_text:
                        chunks.append(part_text)
                    elif isinstance(part, dict) and isinstance(part.get("text"), str):
                        chunks.append(part["text"])
                joined = "\n".join(chunks).strip()
                if joined:
                    return joined
        return ""


def get_groq_client() -> GroqClient:
    """Factory for GroqClient."""
    return GroqClient()

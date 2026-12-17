"""Business logic for the Content Calendar Generator."""

from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta
from typing import Any, Dict, List

from app.core.llm_client import GeminiAPIError, GeminiClient, GeminiConfigError, get_gemini_client
from app.core.logging_config import get_logger
from app.core.prompts import build_calendar_prompt, build_repair_prompt
from app.database.repository import CalendarRepository
from app.modules.content_calendar.schemas import (
    ALLOWED_FORMATS,
    CalendarDetailResponse,
    CalendarGenerateRequest,
    CalendarListItem,
    CalendarListResponse,
    CalendarResponse,
    GenerateCalendarResult,
)

logger = get_logger(__name__)


class CalendarServiceError(RuntimeError):
    """Base service error."""


class CalendarValidationError(CalendarServiceError):
    """Raised when user input or generated output is invalid."""


class CalendarGenerationError(CalendarServiceError):
    """Raised when generation fails."""


class CalendarNotFoundError(CalendarServiceError):
    """Raised when a calendar does not exist."""


class ContentCalendarService:
    """Orchestrates calendar generation, validation, and persistence."""

    def __init__(self, repository: CalendarRepository, gemini_client: GeminiClient | None = None) -> None:
        self.repository = repository
        self.gemini_client = gemini_client or get_gemini_client()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def generate_calendar(self, request: CalendarGenerateRequest) -> GenerateCalendarResult:
        """Generate a calendar via Gemini, validate it, and persist it."""
        allowed_dates = self._compute_posting_dates(
            request.start_date, request.end_date, request.posting_frequency
        )
        if not allowed_dates:
            raise CalendarValidationError("No posting dates could be computed for the selected range.")

        payload = request.to_prompt_payload()
        prompt = build_calendar_prompt(payload, [d.isoformat() for d in allowed_dates])

        raw_text = self._call_gemini(prompt)
        calendar_response = self._parse_and_validate(
            raw_text=raw_text,
            request=request,
            allowed_dates=allowed_dates,
            original_prompt=prompt,
        )

        # Persist
        profile_data = {
            "business_name": request.business_name,
            "business_description": request.business_description,
            "target_audience": request.target_audience,
            "preferred_platform": request.platform,
            "brand_tone": request.brand_tone,
        }
        calendar_data = {
            "platform": request.platform,
            "marketing_goal": request.marketing_goal,
            "start_date": request.start_date,
            "end_date": request.end_date,
            "posting_frequency": request.posting_frequency,
            "optional_focus": request.special_focus,
            "generated_calendar": calendar_response.model_dump(mode="json"),
        }

        saved = self.repository.save_calendar_with_profile(
            profile_data=profile_data,
            calendar_data=calendar_data,
        )

        detail = self._to_detail(saved)
        return GenerateCalendarResult(
            id=saved.id,
            message="Content calendar generated and saved successfully.",
            calendar=detail,
        )

    def get_calendar(self, calendar_id: int) -> CalendarDetailResponse:
        calendar = self.repository.get_calendar(calendar_id)
        if calendar is None:
            raise CalendarNotFoundError(f"Calendar with ID {calendar_id} was not found.")
        return self._to_detail(calendar)

    def list_calendars(self, *, limit: int = 10, offset: int = 0) -> CalendarListResponse:
        limit = max(1, min(limit, 50))
        offset = max(0, offset)
        items = self.repository.list_calendars(limit=limit, offset=offset)
        total = self.repository.count_calendars()
        return CalendarListResponse(
            items=[
                CalendarListItem(
                    id=c.id,
                    business_name=c.business.business_name if c.business else "",
                    platform=c.platform,
                    marketing_goal=c.marketing_goal,
                    start_date=c.start_date,
                    end_date=c.end_date,
                    posting_frequency=c.posting_frequency,
                    created_at=c.created_at,
                )
                for c in items
            ],
            total=total,
            limit=limit,
            offset=offset,
        )

    # ------------------------------------------------------------------
    # Gemini interaction
    # ------------------------------------------------------------------
    def _call_gemini(self, prompt: str) -> str:
        try:
            return self.gemini_client.generate_text(prompt)
        except GeminiConfigError as exc:
            raise CalendarGenerationError(str(exc)) from exc
        except GeminiAPIError as exc:
            raise CalendarGenerationError(str(exc)) from exc

    # ------------------------------------------------------------------
    # Parsing / validation
    # ------------------------------------------------------------------
    def _parse_and_validate(
        self,
        *,
        raw_text: str,
        request: CalendarGenerateRequest,
        allowed_dates: List[date],
        original_prompt: str,
    ) -> CalendarResponse:
        try:
            return self._parse_calendar_json(raw_text, request, allowed_dates)
        except CalendarValidationError as first_err:
            logger.warning("First Gemini response validation failed: %s", first_err)
            # One retry with a repair prompt
            repair_prompt = build_repair_prompt(original_prompt, raw_text, str(first_err))
            try:
                repaired_text = self._call_gemini(repair_prompt)
            except CalendarGenerationError:
                raise
            try:
                return self._parse_calendar_json(repaired_text, request, allowed_dates)
            except CalendarValidationError as second_err:
                logger.error("Gemini response invalid after retry: %s", second_err)
                raise CalendarGenerationError(
                    "The AI returned an invalid calendar response after a retry. "
                    "Please try again with slightly different inputs."
                ) from second_err

    def _parse_calendar_json(
        self,
        raw_text: str,
        request: CalendarGenerateRequest,
        allowed_dates: List[date],
    ) -> CalendarResponse:
        data = self._extract_json(raw_text)
        if not isinstance(data, dict):
            raise CalendarValidationError("Gemini response must be a JSON object.")

        # Normalize: ensure required top-level keys exist
        data.setdefault("business_name", request.business_name)
        data.setdefault("platform", request.platform)
        data.setdefault("marketing_goal", request.marketing_goal)

        calendar = data.get("calendar")
        if not isinstance(calendar, list):
            raise CalendarValidationError("Gemini response must contain a 'calendar' list.")

        # Basic per-entry normalization before pydantic
        normalized_entries: List[Dict[str, Any]] = []
        for i, entry in enumerate(calendar):
            if not isinstance(entry, dict):
                raise CalendarValidationError(f"Calendar entry {i + 1} is not a valid object.")
            normalized_entries.append(self._normalize_entry(entry, i))
        data["calendar"] = normalized_entries

        try:
            parsed = CalendarResponse.model_validate(data)
        except Exception as exc:
            raise CalendarValidationError(f"Calendar response validation failed: {exc}") from exc

        self._validate_calendar_rules(parsed, request, allowed_dates)
        return parsed

    @staticmethod
    def _normalize_entry(entry: Dict[str, Any], index: int) -> Dict[str, Any]:
        # Accept common key variants from LLMs
        key_map = {
            "date": ["date", "post_date", "day"],
            "topic": ["topic", "content_topic", "title", "post_topic"],
            "format": ["format", "content_format", "post_format", "type"],
            "content_pillar": ["content_pillar", "pillar", "content_category", "category"],
            "objective": ["objective", "goal", "post_objective"],
            "caption_idea": ["caption_idea", "caption", "suggested_caption", "caption_suggestion"],
            "cta": ["cta", "call_to_action", "call to action"],
        }
        out: Dict[str, Any] = {}
        for target, aliases in key_map.items():
            value = None
            for alias in aliases:
                if alias in entry and entry[alias] not in (None, ""):
                    value = entry[alias]
                    break
            if value is None:
                raise CalendarValidationError(
                    f"Calendar entry {index + 1} is missing required field '{target}'."
                )
            out[target] = value
        return out

    @staticmethod
    def _extract_json(raw_text: str) -> Any:
        text = (raw_text or "").strip()
        if not text:
            raise CalendarValidationError("Gemini returned an empty response.")

        # Strip markdown fences if present
        fence_match = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
        if fence_match:
            text = fence_match.group(1).strip()

        # Direct parse attempt
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # Attempt to extract the first JSON object
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            candidate = text[start : end + 1]
            try:
                return json.loads(candidate)
            except json.JSONDecodeError as exc:
                raise CalendarValidationError(f"Gemini response was not valid JSON: {exc.msg}.") from exc

        raise CalendarValidationError("Gemini response was not valid JSON.")

    def _validate_calendar_rules(
        self,
        parsed: CalendarResponse,
        request: CalendarGenerateRequest,
        allowed_dates: List[date],
    ) -> None:
        allowed_set = set(allowed_dates)
        seen_dates: set[date] = set()

        if len(parsed.calendar) != len(allowed_dates):
            raise CalendarValidationError(
                f"Calendar must contain exactly {len(allowed_dates)} entries (one per scheduled posting date), "
                f"but got {len(parsed.calendar)}."
            )

        for entry in parsed.calendar:
            if entry.date < request.start_date or entry.date > request.end_date:
                raise CalendarValidationError(
                    f"Entry date {entry.date.isoformat()} is outside the requested range "
                    f"{request.start_date.isoformat()} to {request.end_date.isoformat()}."
                )
            if entry.date not in allowed_set:
                raise CalendarValidationError(
                    f"Entry date {entry.date.isoformat()} is not one of the scheduled posting dates."
                )
            if entry.date in seen_dates:
                raise CalendarValidationError(f"Duplicate calendar entry for date {entry.date.isoformat()}.")
            seen_dates.add(entry.date)

            if entry.format not in ALLOWED_FORMATS:
                raise CalendarValidationError(f"Invalid content format '{entry.format}'.")

        missing = allowed_set - seen_dates
        if missing:
            missing_str = ", ".join(sorted(d.isoformat() for d in missing))
            raise CalendarValidationError(f"Missing calendar entries for scheduled dates: {missing_str}.")

    # ------------------------------------------------------------------
    # Date scheduling
    # ------------------------------------------------------------------
    @staticmethod
    def _compute_posting_dates(start: date, end: date, posts_per_week: int) -> List[date]:
        """Compute posting dates spread across the range, respecting posts/week."""
        if end < start:
            return []
        total_days = (end - start).days + 1
        total_weeks = total_days / 7.0
        total_posts = max(1, int(math.ceil(total_weeks * posts_per_week)))
        # Cap to total available days
        total_posts = min(total_posts, total_days)

        if total_posts == 1:
            return [start]

        # Evenly distribute posts across the range
        dates: List[date] = []
        for i in range(total_posts):
            offset = round(i * (total_days - 1) / (total_posts - 1))
            d = start + timedelta(days=offset)
            dates.append(d)

        # Ensure uniqueness while preserving order (should already be unique)
        unique: List[date] = []
        seen: set[date] = set()
        for d in dates:
            if d not in seen:
                unique.append(d)
                seen.add(d)

        # If rounding caused collisions (rare), fill forward
        if len(unique) < total_posts:
            all_days = [start + timedelta(days=i) for i in range(total_days)]
            for d in all_days:
                if d not in seen:
                    unique.append(d)
                    seen.add(d)
                    if len(unique) == total_posts:
                        break
            unique.sort()

        return unique

    # ------------------------------------------------------------------
    # Mapping
    # ------------------------------------------------------------------
    @staticmethod
    def _to_detail(calendar) -> CalendarDetailResponse:
        business_name = calendar.business.business_name if calendar.business else ""
        generated = calendar.generated_calendar or {}
        # Ensure business name present in generated payload
        if "business_name" not in generated:
            generated = {**generated, "business_name": business_name}
        return CalendarDetailResponse(
            id=calendar.id,
            business_name=business_name,
            platform=calendar.platform,
            marketing_goal=calendar.marketing_goal,
            start_date=calendar.start_date,
            end_date=calendar.end_date,
            posting_frequency=calendar.posting_frequency,
            optional_focus=calendar.optional_focus,
            generated_calendar=generated,
            created_at=calendar.created_at,
        )

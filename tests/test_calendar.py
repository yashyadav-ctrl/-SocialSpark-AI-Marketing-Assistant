"""Tests for content calendar schemas and service logic."""

from __future__ import annotations

from datetime import date

import pytest

from app.modules.content_calendar.schemas import CalendarGenerateRequest
from app.modules.content_calendar.service import (
    CalendarGenerationError,
    CalendarNotFoundError,
    CalendarValidationError,
    ContentCalendarService,
)


def _valid_payload(**overrides):
    base = {
        "business_name": "Urban Brew Cafe",
        "business_description": "Cafe serving coffee, desserts and breakfast to local customers.",
        "target_audience": "Students and working professionals aged 18-35",
        "platform": "Instagram",
        "marketing_goal": "Increase local awareness and store visits",
        "start_date": "2026-12-18",
        "end_date": "2026-12-31",
        "posting_frequency": 5,
        "brand_tone": "Friendly and youthful",
        "special_focus": "New cold coffee menu",
    }
    base.update(overrides)
    return base


def _valid_gemini_response(request: CalendarGenerateRequest, dates: list[date]) -> str:
    import json

    entries = []
    formats = ["Reel", "Carousel", "Image", "Story", "Text Post", "Video", "Reel"]
    for i, d in enumerate(dates):
        entries.append(
            {
                "date": d.isoformat(),
                "topic": f"Topic {i+1} for {request.business_name}",
                "format": formats[i % len(formats)],
                "content_pillar": "Product Awareness",
                "objective": f"Objective {i+1}",
                "caption_idea": f"Caption idea {i+1} tailored for {request.target_audience}.",
                "cta": "Visit us today",
            }
        )
    return json.dumps(
        {
            "business_name": request.business_name,
            "platform": request.platform,
            "marketing_goal": request.marketing_goal,
            "calendar": entries,
        }
    )


class FakeRepo:
    def __init__(self):
        self.saved = None
        self._calendars = {}
        self._next_id = 1

    def save_calendar_with_profile(self, *, profile_data, calendar_data):
        from types import SimpleNamespace

        cal_id = self._next_id
        self._next_id += 1
        business = SimpleNamespace(**profile_data, id=cal_id)
        record = SimpleNamespace(
            id=cal_id,
            business_id=cal_id,
            platform=calendar_data["platform"],
            marketing_goal=calendar_data["marketing_goal"],
            start_date=calendar_data["start_date"],
            end_date=calendar_data["end_date"],
            posting_frequency=calendar_data["posting_frequency"],
            optional_focus=calendar_data["optional_focus"],
            generated_calendar=calendar_data["generated_calendar"],
            created_at=__import__("datetime").datetime(2026, 12, 17, 10, 0, 0),
            business=business,
        )
        self._calendars[cal_id] = record
        self.saved = (profile_data, calendar_data)
        return record

    def get_calendar(self, calendar_id):
        return self._calendars.get(calendar_id)

    def list_calendars(self, *, limit=10, offset=0):
        items = list(self._calendars.values())
        items.sort(key=lambda x: x.id, reverse=True)
        return items[offset : offset + limit]

    def count_calendars(self):
        return len(self._calendars)

    def count_business_profiles(self):
        return len(self._calendars)


class FakeGemini:
    def __init__(self, text=None, exc=None):
        self.text = text
        self.exc = exc
        self.calls = []

    def generate_text(self, prompt, **kwargs):
        self.calls.append(prompt)
        if self.exc:
            raise self.exc
        return self.text


# -------------------- Schema validation tests --------------------

def test_valid_calendar_request():
    req = CalendarGenerateRequest(**_valid_payload())
    assert req.business_name == "Urban Brew Cafe"
    assert req.platform == "Instagram"
    assert req.posting_frequency == 5


def test_missing_business_name_rejected():
    with pytest.raises(Exception) as exc:
        CalendarGenerateRequest(**_valid_payload(business_name=""))
    assert "business_name" in str(exc.value).lower() or "at least" in str(exc.value).lower()


def test_invalid_date_range_rejected():
    with pytest.raises(Exception) as exc:
        CalendarGenerateRequest(**_valid_payload(start_date="2026-12-31", end_date="2026-12-01"))
    assert "end date" in str(exc.value).lower()


def test_unsupported_platform_rejected():
    with pytest.raises(Exception) as exc:
        CalendarGenerateRequest(**_valid_payload(platform="TikTok"))
    assert "unsupported platform" in str(exc.value).lower()


def test_invalid_posting_frequency_rejected():
    with pytest.raises(Exception) as exc:
        CalendarGenerateRequest(**_valid_payload(posting_frequency=0))
    assert "posting_frequency" in str(exc.value).lower() or "greater than" in str(exc.value).lower()


def test_empty_target_audience_rejected():
    with pytest.raises(Exception) as exc:
        CalendarGenerateRequest(**_valid_payload(target_audience="  "))
    assert "target_audience" in str(exc.value).lower() or "at least" in str(exc.value).lower()


# -------------------- Service tests --------------------

def test_generate_calendar_success():
    req = CalendarGenerateRequest(**_valid_payload())
    service = ContentCalendarService(repository=FakeRepo(), gemini_client=None)
    dates = service._compute_posting_dates(req.start_date, req.end_date, req.posting_frequency)
    gemini = FakeGemini(text=_valid_gemini_response(req, dates))
    service = ContentCalendarService(repository=FakeRepo(), gemini_client=gemini)

    result = service.generate_calendar(req)

    assert result.id == 1
    assert result.calendar.business_name == "Urban Brew Cafe"
    assert result.calendar.platform == "Instagram"
    assert len(result.calendar.generated_calendar["calendar"]) == len(dates)
    assert gemini.calls  # called Gemini


def test_malformed_gemini_response_triggers_retry_and_fails_cleanly():
    req = CalendarGenerateRequest(**_valid_payload())
    # both responses invalid
    gemini = FakeGemini(text="not json at all")
    service = ContentCalendarService(repository=FakeRepo(), gemini_client=gemini)

    with pytest.raises(CalendarGenerationError) as exc:
        service.generate_calendar(req)

    assert "invalid" in str(exc.value).lower() or "retry" in str(exc.value).lower()
    assert len(gemini.calls) == 2  # initial + one retry


def test_calendar_date_outside_range_rejected():
    req = CalendarGenerateRequest(**_valid_payload())
    service = ContentCalendarService(repository=FakeRepo(), gemini_client=None)
    dates = service._compute_posting_dates(req.start_date, req.end_date, req.posting_frequency)
    # Build response but move one date out of range
    bad_dates = list(dates)
    bad_dates[0] = date(2026, 1, 1)
    bad_text = _valid_gemini_response(req, bad_dates)
    gemini = FakeGemini(text=bad_text)
    service = ContentCalendarService(repository=FakeRepo(), gemini_client=gemini)

    with pytest.raises(CalendarGenerationError):
        service.generate_calendar(req)


def test_gemini_api_failure_handling():
    req = CalendarGenerateRequest(**_valid_payload())
    from app.core.llm_client import GeminiAPIError

    gemini = FakeGemini(exc=GeminiAPIError("Gemini API request failed."))
    service = ContentCalendarService(repository=FakeRepo(), gemini_client=gemini)

    with pytest.raises(CalendarGenerationError) as exc:
        service.generate_calendar(req)
    assert "gemini" in str(exc.value).lower() or "failed" in str(exc.value).lower()


def test_missing_api_key_handling():
    req = CalendarGenerateRequest(**_valid_payload())
    from app.core.llm_client import GeminiConfigError

    gemini = FakeGemini(exc=GeminiConfigError("GEMINI_API_KEY is not configured."))
    service = ContentCalendarService(repository=FakeRepo(), gemini_client=gemini)

    with pytest.raises(CalendarGenerationError) as exc:
        service.generate_calendar(req)
    assert "gemini_api_key" in str(exc.value).lower() or "not configured" in str(exc.value).lower()


def test_calendar_retrieval():
    req = CalendarGenerateRequest(**_valid_payload())
    service = ContentCalendarService(repository=FakeRepo(), gemini_client=None)
    dates = service._compute_posting_dates(req.start_date, req.end_date, req.posting_frequency)
    gemini = FakeGemini(text=_valid_gemini_response(req, dates))
    repo = FakeRepo()
    service = ContentCalendarService(repository=repo, gemini_client=gemini)
    created = service.generate_calendar(req)

    fetched = service.get_calendar(created.id)
    assert fetched.id == created.id
    assert fetched.business_name == "Urban Brew Cafe"


def test_calendar_not_found():
    service = ContentCalendarService(repository=FakeRepo(), gemini_client=FakeGemini(text="{}"))
    with pytest.raises(CalendarNotFoundError):
        service.get_calendar(9999)


def test_history_retrieval():
    req = CalendarGenerateRequest(**_valid_payload())
    repo = FakeRepo()
    # create two calendars
    service = ContentCalendarService(repository=repo, gemini_client=None)
    dates = service._compute_posting_dates(req.start_date, req.end_date, req.posting_frequency)
    service = ContentCalendarService(repository=repo, gemini_client=FakeGemini(text=_valid_gemini_response(req, dates)))
    service.generate_calendar(req)
    service = ContentCalendarService(repository=repo, gemini_client=FakeGemini(text=_valid_gemini_response(req, dates)))
    service.generate_calendar(CalendarGenerateRequest(**_valid_payload(business_name="Another Biz")))

    history = service.list_calendars(limit=10, offset=0)
    assert history.total == 2
    assert len(history.items) == 2
    assert history.items[0].id > history.items[1].id


def test_posting_date_computation_respects_range():
    service = ContentCalendarService(repository=FakeRepo(), gemini_client=None)
    dates = service._compute_posting_dates(date(2026, 12, 18), date(2026, 12, 31), 5)
    assert dates[0] == date(2026, 12, 18)
    assert dates[-1] <= date(2026, 12, 31)
    assert len(dates) == 10  # 14 days = 2 weeks * 5 posts/week
    assert len(set(dates)) == len(dates)

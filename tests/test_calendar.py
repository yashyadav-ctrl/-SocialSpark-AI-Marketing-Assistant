"""Tests for content calendar schemas and service logic."""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest
from openai import APITimeoutError, AuthenticationError, RateLimitError

from app.core.llm_client import DEFAULT_GROQ_MODEL, GroqAPIError, GroqClient, GroqConfigError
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


def _valid_groq_response(request: CalendarGenerateRequest, dates: list[date]) -> str:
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


def _mock_openai_response(text: str) -> SimpleNamespace:
    """Build an OpenAI-compatible Chat Completions response."""
    message = SimpleNamespace(content=text)
    choice = SimpleNamespace(message=message)
    return SimpleNamespace(choices=[choice])


def _sdk_error(error_class, message: str):
    """Create a real OpenAI SDK error object without performing a network request."""
    request = httpx.Request(
        "POST", "https://api.groq.com/openai/v1/chat/completions"
    )
    if error_class is APITimeoutError:
        return error_class(request=request)
    if error_class is AuthenticationError:
        response = httpx.Response(401, request=request, json={"error": {"message": message}})
        return error_class(message, response=response, body=None)
    if error_class is RateLimitError:
        response = httpx.Response(429, request=request, json={"error": {"message": message}})
        return error_class(message, response=response, body=None)
    raise AssertionError(f"Unsupported error class: {error_class}")


def _default_groq_settings():
    """Settings that exercise built-in defaults instead of a developer's local .env."""
    return SimpleNamespace(
        groq_api_key="",
        groq_model="",
        groq_request_timeout_seconds=60.0,
    )


def _groq_client_with_mock(mock_client: MagicMock, **kwargs) -> GroqClient:
    with patch("app.core.llm_client.get_settings", return_value=_default_groq_settings()):
        return GroqClient(api_key="test-groq-key", client=mock_client, **kwargs)


def _mock_create(mock_client: MagicMock) -> MagicMock:
    return mock_client.chat.completions.create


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


def test_legacy_x_twitter_platform_is_normalized():
    req = CalendarGenerateRequest(**_valid_payload(platform="X (Twitter)"))
    assert req.platform == "X"


def test_invalid_posting_frequency_rejected():
    with pytest.raises(Exception) as exc:
        CalendarGenerateRequest(**_valid_payload(posting_frequency=0))
    assert "posting_frequency" in str(exc.value).lower() or "greater than" in str(exc.value).lower()


def test_empty_target_audience_rejected():
    with pytest.raises(Exception) as exc:
        CalendarGenerateRequest(**_valid_payload(target_audience="  "))
    assert "target_audience" in str(exc.value).lower() or "at least" in str(exc.value).lower()


# -------------------- Groq/OpenAI client tests --------------------

def test_groq_client_configuration_and_request():
    with patch("openai.OpenAI") as openai_ctor:
        client = GroqClient(
            api_key="test-key", model="openai/gpt-oss-120b", timeout_seconds=12.5
        )
        assert client.is_configured
        sdk_client = client._get_client()

    assert sdk_client is openai_ctor.return_value
    openai_ctor.assert_called_once_with(
        api_key="test-key",
        base_url="https://api.groq.com/openai/v1",
        timeout=12.5,
    )


def test_groq_client_default_model():
    assert DEFAULT_GROQ_MODEL == "openai/gpt-oss-120b"
    mock_client = MagicMock()
    _mock_create(mock_client).return_value = _mock_openai_response("{}")
    client = _groq_client_with_mock(mock_client)
    client.generate_text("prompt")
    assert _mock_create(mock_client).call_args.kwargs["model"] == DEFAULT_GROQ_MODEL


def test_groq_client_missing_api_key():
    with patch("app.core.llm_client.get_settings") as get_settings:
        get_settings.return_value = SimpleNamespace(
            groq_api_key="",
            groq_model="openai/gpt-oss-120b",
            groq_request_timeout_seconds=60.0,
        )
        client = GroqClient()
        with pytest.raises(GroqConfigError, match="GROQ_API_KEY is not configured"):
            client.generate_text("prompt")


def test_groq_client_authentication_failure():
    mock_client = MagicMock()
    _mock_create(mock_client).side_effect = _sdk_error(AuthenticationError, "invalid api key")
    client = _groq_client_with_mock(mock_client)
    with pytest.raises(GroqAPIError, match="authentication failed"):
        client.generate_text("prompt")


def test_groq_client_rate_limit_failure():
    mock_client = MagicMock()
    _mock_create(mock_client).side_effect = _sdk_error(RateLimitError, "rate limit reached")
    client = _groq_client_with_mock(mock_client)
    with pytest.raises(GroqAPIError, match="rate limit"):
        client.generate_text("prompt")


def test_groq_client_timeout_failure():
    mock_client = MagicMock()
    _mock_create(mock_client).side_effect = _sdk_error(APITimeoutError, "request timed out")
    client = _groq_client_with_mock(mock_client)
    with pytest.raises(GroqAPIError, match="timed out|connection"):
        client.generate_text("prompt")


def test_groq_client_empty_response():
    mock_client = MagicMock()
    _mock_create(mock_client).return_value = _mock_openai_response("   ")
    client = _groq_client_with_mock(mock_client)
    with pytest.raises(GroqAPIError, match="empty response"):
        client.generate_text("prompt")


# -------------------- Service tests --------------------

def test_generate_calendar_success_with_mocked_openai_client():
    req = CalendarGenerateRequest(**_valid_payload())
    repo = FakeRepo()
    dates = ContentCalendarService._compute_posting_dates(
        req.start_date, req.end_date, req.posting_frequency
    )
    mock_client = MagicMock()
    _mock_create(mock_client).return_value = _mock_openai_response(
        _valid_groq_response(req, dates)
    )
    groq = _groq_client_with_mock(mock_client)
    service = ContentCalendarService(repository=repo, groq_client=groq)

    result = service.generate_calendar(req)

    assert result.id == 1
    assert result.calendar.business_name == "Urban Brew Cafe"
    assert result.calendar.platform == "Instagram"
    assert len(result.calendar.generated_calendar["calendar"]) == len(dates)
    assert repo.saved is not None
    assert mock_client.chat.completions.create.called

    kwargs = mock_client.chat.completions.create.call_args.kwargs
    assert kwargs["model"] == "openai/gpt-oss-120b"
    assert kwargs["response_format"] == {"type": "json_object"}
    assert kwargs["messages"][0]["role"] == "system"


def test_successful_database_save_uses_mocked_repository():
    req = CalendarGenerateRequest(**_valid_payload())
    repo = FakeRepo()
    dates = ContentCalendarService._compute_posting_dates(
        req.start_date, req.end_date, req.posting_frequency
    )
    mock_client = MagicMock()
    _mock_create(mock_client).return_value = _mock_openai_response(
        _valid_groq_response(req, dates)
    )
    service = ContentCalendarService(
        repository=repo, groq_client=_groq_client_with_mock(mock_client)
    )

    result = service.generate_calendar(req)
    profile_data, calendar_data = repo.saved

    assert repo.count_calendars() == 1
    assert profile_data["business_name"] == req.business_name
    assert calendar_data["platform"] == req.platform
    assert calendar_data["generated_calendar"]["calendar"][0]["date"] == dates[0].isoformat()
    assert result.calendar.id == 1


def test_invalid_json_triggers_retry_and_fails_cleanly():
    req = CalendarGenerateRequest(**_valid_payload())
    repo = FakeRepo()
    mock_client = MagicMock()
    _mock_create(mock_client).return_value = _mock_openai_response("not json at all")
    groq = _groq_client_with_mock(mock_client)
    service = ContentCalendarService(repository=repo, groq_client=groq)

    with pytest.raises(CalendarGenerationError) as exc:
        service.generate_calendar(req)

    assert "invalid" in str(exc.value).lower() or "retry" in str(exc.value).lower()
    assert _mock_create(mock_client).call_count == 2  # initial + one retry
    assert repo.saved is None  # no persistence after failed validation


def test_calendar_date_outside_range_rejected():
    req = CalendarGenerateRequest(**_valid_payload())
    repo = FakeRepo()
    dates = ContentCalendarService._compute_posting_dates(
        req.start_date, req.end_date, req.posting_frequency
    )
    bad_dates = list(dates)
    bad_dates[0] = date(2026, 1, 1)
    mock_client = MagicMock()
    _mock_create(mock_client).return_value = _mock_openai_response(
        _valid_groq_response(req, bad_dates)
    )
    service = ContentCalendarService(
        repository=repo, groq_client=_groq_client_with_mock(mock_client)
    )

    with pytest.raises(CalendarGenerationError):
        service.generate_calendar(req)
    assert repo.saved is None


def test_groq_api_failure_handling_through_service():
    req = CalendarGenerateRequest(**_valid_payload())
    repo = FakeRepo()
    mock_client = MagicMock()
    _mock_create(mock_client).side_effect = _sdk_error(AuthenticationError, "invalid api key")
    service = ContentCalendarService(
        repository=repo, groq_client=_groq_client_with_mock(mock_client)
    )

    with pytest.raises(CalendarGenerationError) as exc:
        service.generate_calendar(req)
    assert "authentication" in str(exc.value).lower()
    assert repo.saved is None


def test_missing_api_key_handling_through_service():
    req = CalendarGenerateRequest(**_valid_payload())
    repo = FakeRepo()
    with patch("app.core.llm_client.get_settings") as get_settings:
        get_settings.return_value = SimpleNamespace(
            groq_api_key="",
            groq_model="openai/gpt-oss-120b",
            groq_request_timeout_seconds=60.0,
        )
        service = ContentCalendarService(repository=repo, groq_client=GroqClient())

        with pytest.raises(CalendarGenerationError) as exc:
            service.generate_calendar(req)
    assert "groq_api_key" in str(exc.value).lower() or "not configured" in str(exc.value).lower()
    assert repo.saved is None


def test_calendar_retrieval():
    req = CalendarGenerateRequest(**_valid_payload())
    repo = FakeRepo()
    dates = ContentCalendarService._compute_posting_dates(
        req.start_date, req.end_date, req.posting_frequency
    )
    mock_client = MagicMock()
    _mock_create(mock_client).return_value = _mock_openai_response(
        _valid_groq_response(req, dates)
    )
    service = ContentCalendarService(
        repository=repo, groq_client=_groq_client_with_mock(mock_client)
    )
    created = service.generate_calendar(req)

    fetched = service.get_calendar(created.id)
    assert fetched.id == created.id
    assert fetched.business_name == "Urban Brew Cafe"


def test_calendar_not_found():
    mock_client = MagicMock()
    _mock_create(mock_client).return_value = _mock_openai_response("{}")
    service = ContentCalendarService(
        repository=FakeRepo(), groq_client=_groq_client_with_mock(mock_client)
    )
    with pytest.raises(CalendarNotFoundError):
        service.get_calendar(9999)


def test_history_retrieval():
    req = CalendarGenerateRequest(**_valid_payload())
    repo = FakeRepo()
    dates = ContentCalendarService._compute_posting_dates(
        req.start_date, req.end_date, req.posting_frequency
    )
    mock_client = MagicMock()
    _mock_create(mock_client).return_value = _mock_openai_response(
        _valid_groq_response(req, dates)
    )
    service = ContentCalendarService(
        repository=repo, groq_client=_groq_client_with_mock(mock_client)
    )
    service.generate_calendar(req)
    service.generate_calendar(
        CalendarGenerateRequest(**_valid_payload(business_name="Another Biz"))
    )

    history = service.list_calendars(limit=10, offset=0)
    assert history.total == 2
    assert len(history.items) == 2
    assert history.items[0].id > history.items[1].id


def test_posting_date_computation_respects_range():
    service = ContentCalendarService(repository=FakeRepo(), groq_client=MagicMock())
    dates = service._compute_posting_dates(date(2026, 12, 18), date(2026, 12, 31), 5)
    assert dates[0] == date(2026, 12, 18)
    assert dates[-1] <= date(2026, 12, 31)
    assert len(dates) == 10  # 14 days = 2 weeks * 5 posts/week
    assert len(set(dates)) == len(dates)

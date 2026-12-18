"""API tests for the FastAPI application (Day 1)."""

from __future__ import annotations

from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
from fastapi.testclient import TestClient
from openai import AuthenticationError

from app.api.routes import dashboard as dashboard_routes
from app.api.routes.calendar import get_calendar_service
from app.core.llm_client import GroqClient
from app.database.connection import get_db
from app.main import app
from app.modules.content_calendar.schemas import SUPPORTED_PLATFORMS
from app.modules.content_calendar.service import ContentCalendarService


class FakeRepo:
    def __init__(self):
        self._items = {}
        self._next = 1

    def save_calendar_with_profile(self, *, profile_data, calendar_data):
        cid = self._next
        self._next += 1
        business = SimpleNamespace(id=cid, **profile_data)
        rec = SimpleNamespace(
            id=cid,
            business_id=cid,
            platform=calendar_data["platform"],
            marketing_goal=calendar_data["marketing_goal"],
            start_date=calendar_data["start_date"],
            end_date=calendar_data["end_date"],
            posting_frequency=calendar_data["posting_frequency"],
            optional_focus=calendar_data["optional_focus"],
            generated_calendar=calendar_data["generated_calendar"],
            created_at=datetime(2026, 12, 17, 10, 0, 0),
            business=business,
        )
        self._items[cid] = rec
        return rec

    def get_calendar(self, calendar_id):
        return self._items.get(calendar_id)

    def list_calendars(self, *, limit=10, offset=0):
        vals = sorted(self._items.values(), key=lambda x: x.id, reverse=True)
        return vals[offset : offset + limit]

    def count_calendars(self):
        return len(self._items)

    def count_business_profiles(self):
        return len(self._items)

    def get_recent_calendars(self, limit=5):
        return self.list_calendars(limit=limit, offset=0)


class _FakeDashboardStatsRepo:
    def count_calendars(self):
        return 0

    def count_business_profiles(self):
        return 0

    def get_recent_calendars(self, limit=5):
        return []


class _PlatformSelectParser(HTMLParser):
    """Extract the rendered platform dropdown and its option values."""

    def __init__(self):
        super().__init__()
        self.in_platform_select = False
        self.select_attrs = {}
        self.options = []

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        if tag == "select" and attrs_dict.get("name") == "platform":
            self.in_platform_select = True
            self.select_attrs = attrs_dict
        elif self.in_platform_select and tag == "option":
            self.options.append(attrs_dict.get("value"))

    def handle_endtag(self, tag):
        if tag == "select" and self.in_platform_select:
            self.in_platform_select = False


def _rendered_dashboard_html() -> str:
    """Render the dashboard without touching MySQL or external APIs."""
    app.dependency_overrides[get_db] = lambda: (yield None)
    with (
        patch.object(dashboard_routes, "check_db_connection", return_value=(True, "ok")),
        patch.object(dashboard_routes, "CalendarRepository", return_value=_FakeDashboardStatsRepo()),
    ):
        response = TestClient(app).get("/")
    app.dependency_overrides.clear()
    assert response.status_code == 200
    return response.text


def _mock_openai_response(text: str) -> SimpleNamespace:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


def _valid_payload():
    return {
        "business_name": "Urban Brew Cafe",
        "business_description": "Cafe serving coffee, desserts and breakfast to local customers.",
        "target_audience": "Students and working professionals aged 18-35",
        "platform": "Instagram",
        "marketing_goal": "Increase local awareness and store visits",
        "start_date": "2026-12-18",
        "end_date": "2026-12-24",
        "posting_frequency": 3,
        "brand_tone": "Friendly and youthful",
        "special_focus": "New cold coffee menu",
    }


def _groq_json_for_payload(payload):
    import json

    dates = ["2026-12-18", "2026-12-21", "2026-12-24"]
    entries = []
    for i, d in enumerate(dates, start=1):
        entries.append(
            {
                "date": d,
                "topic": f"Topic {i}",
                "format": ["Reel", "Image", "Carousel"][i - 1],
                "content_pillar": "Brand Awareness",
                "objective": f"Objective {i}",
                "caption_idea": f"Caption idea {i} for the audience.",
                "cta": "Visit us today",
            }
        )
    return json.dumps(
        {
            "business_name": payload["business_name"],
            "platform": payload["platform"],
            "marketing_goal": payload["marketing_goal"],
            "calendar": entries,
        }
    )


def _groq_client(text: str | None = None, exc: Exception | None = None) -> GroqClient:
    """Create a GroqClient backed by a mocked OpenAI SDK client (no network calls)."""
    mock_sdk_client = MagicMock()
    create = mock_sdk_client.chat.completions.create
    if exc is not None:
        create.side_effect = exc
    else:
        create.return_value = _mock_openai_response(text or "{}")
    return GroqClient(api_key="test-groq-key", client=mock_sdk_client)


def _make_client(repo=None, groq_text=None):
    repo = repo or FakeRepo()
    payload = _valid_payload()
    service = ContentCalendarService(
        repository=repo,
        groq_client=_groq_client(groq_text or _groq_json_for_payload(payload)),
    )

    def override_service():
        return service

    def override_db():
        yield None

    app.dependency_overrides[get_calendar_service] = override_service
    app.dependency_overrides[get_db] = override_db
    return TestClient(app), repo, service


def teardown_function():
    app.dependency_overrides.clear()


def test_health_endpoint():
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert "status" in data
    assert "database" in data
    assert "groq" in data
    assert "configured" in data["groq"]


def test_generate_calendar_api_success():
    client, repo, _ = _make_client()
    resp = client.post("/api/calendar/generate", json=_valid_payload())
    assert resp.status_code == 201
    data = resp.json()
    assert data["id"] == 1
    assert data["calendar"]["business_name"] == "Urban Brew Cafe"
    assert len(data["calendar"]["generated_calendar"]["calendar"]) == 3
    assert repo.count_calendars() == 1


def test_generate_calendar_api_validation_error():
    client, _, _ = _make_client()
    payload = _valid_payload()
    payload["business_name"] = ""
    resp = client.post("/api/calendar/generate", json=payload)
    assert resp.status_code == 422


def test_get_calendar_api_success():
    client, _, _ = _make_client()
    create = client.post("/api/calendar/generate", json=_valid_payload())
    cal_id = create.json()["id"]
    resp = client.get(f"/api/calendar/{cal_id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == cal_id
    assert data["platform"] == "Instagram"


def test_get_calendar_api_not_found():
    client, _, _ = _make_client()
    resp = client.get("/api/calendar/9999")
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"].lower()


def test_history_api():
    client = _make_client()[0]
    p = _valid_payload()
    client.post("/api/calendar/generate", json=p)
    p2 = _valid_payload()
    p2["business_name"] = "Second Biz"
    client.post("/api/calendar/generate", json=p2)

    resp = client.get("/api/history/calendars?limit=10&offset=0")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 2
    assert len(data["items"]) == 2


def test_generate_calendar_api_groq_authentication_failure():
    repo = FakeRepo()
    request = httpx.Request(
        "POST", "https://api.groq.com/openai/v1/chat/completions"
    )
    response = httpx.Response(401, request=request, json={"error": {"message": "invalid api key"}})
    error = AuthenticationError("invalid api key", response=response, body=None)
    service = ContentCalendarService(repository=repo, groq_client=_groq_client(exc=error))
    app.dependency_overrides[get_calendar_service] = lambda: service
    app.dependency_overrides[get_db] = lambda: (yield None)
    client = TestClient(app)

    resp = client.post("/api/calendar/generate", json=_valid_payload())
    assert resp.status_code in (500, 503)
    assert "detail" in resp.json()
    assert repo.count_calendars() == 0


def test_generate_calendar_api_missing_api_key_configuration():
    with patch("app.core.llm_client.get_settings") as get_settings:
        get_settings.return_value = SimpleNamespace(
            groq_api_key="",
            groq_model="openai/gpt-oss-120b",
            groq_request_timeout_seconds=60.0,
        )
        service = ContentCalendarService(repository=FakeRepo(), groq_client=GroqClient())

        app.dependency_overrides[get_calendar_service] = lambda: service
        app.dependency_overrides[get_db] = lambda: (yield None)
        client = TestClient(app)
        resp = client.post("/api/calendar/generate", json=_valid_payload())

    assert resp.status_code == 503
    assert "groq_api_key" in resp.json()["detail"].lower()


def test_dashboard_platform_options_match_schema():
    parser = _PlatformSelectParser()
    parser.feed(_rendered_dashboard_html())

    assert parser.select_attrs.get("name") == "platform"
    assert [option for option in parser.options if option] == SUPPORTED_PLATFORMS


def test_dashboard_js_reads_platform_from_form_field_name():
    template = Path("app/templates/dashboard.html").read_text(encoding="utf-8")

    assert "form.elements.namedItem(name)" in template
    assert "platform: normalizePlatform(getFormValue('platform'))" in template
    assert "body: JSON.stringify(payload)" in template


def test_selecting_instagram_submits_valid_calendar_request():
    parser = _PlatformSelectParser()
    parser.feed(_rendered_dashboard_html())
    instagram_options = [option for option in parser.options if option == "Instagram"]
    assert len(instagram_options) == 1

    selected_platform = instagram_options[0]
    payload = _valid_payload()
    payload["platform"] = selected_platform
    client, repo, _ = _make_client(groq_text=_groq_json_for_payload(payload))

    response = client.post("/api/calendar/generate", json=payload)

    assert response.status_code == 201
    assert response.json()["calendar"]["platform"] == "Instagram"
    assert repo.count_calendars() == 1


def test_dashboard_page_renders():
    class FakeSessionRepo:
        def count_calendars(self):
            return 0

        def count_business_profiles(self):
            return 0

        def get_recent_calendars(self, limit=5):
            return []

    original_repo = dashboard_routes.CalendarRepository
    dashboard_routes.CalendarRepository = lambda db: FakeSessionRepo()
    app.dependency_overrides[get_db] = lambda: (yield None)
    try:
        client = TestClient(app)
        resp = client.get("/")
        assert resp.status_code == 200
        assert "AI Social Media Marketing Assistant" in resp.text
        assert "Generate Content Calendar" in resp.text
    finally:
        dashboard_routes.CalendarRepository = original_repo

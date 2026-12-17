"""API tests for the FastAPI application (Day 1)."""

from __future__ import annotations

from datetime import date, datetime

from fastapi.testclient import TestClient

from app.main import app
from app.database.connection import get_db
from app.api.routes.calendar import get_calendar_service
from app.modules.content_calendar.service import ContentCalendarService


class FakeRepo:
    def __init__(self):
        self._items = {}
        self._next = 1

    def save_calendar_with_profile(self, *, profile_data, calendar_data):
        from types import SimpleNamespace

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


class FakeGemini:
    def __init__(self, text):
        self.text = text

    def generate_text(self, prompt, **kwargs):
        return self.text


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


def _gemini_json_for_payload(payload):
    # 7 days, 3/week => 3 posts (ceil(1*3)=3)
    import json

    dates = ["2026-12-18", "2026-12-21", "2026-12-24"]
    entries = []
    for i, d in enumerate(dates, start=1):
        entries.append({
            "date": d,
            "topic": f"Topic {i}",
            "format": ["Reel", "Image", "Carousel"][i - 1],
            "content_pillar": "Brand Awareness",
            "objective": f"Objective {i}",
            "caption_idea": f"Caption idea {i} for the audience.",
            "cta": "Visit us today",
        })
    return json.dumps({
        "business_name": payload["business_name"],
        "platform": payload["platform"],
        "marketing_goal": payload["marketing_goal"],
        "calendar": entries,
    })


def _make_client(repo=None, gemini_text=None):
    repo = repo or FakeRepo()
    payload = _valid_payload()
    gemini = FakeGemini(gemini_text or _gemini_json_for_payload(payload))
    service = ContentCalendarService(repository=repo, gemini_client=gemini)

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
    assert "gemini" in data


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
    client, _, _ = _make_client()
    p = _valid_payload()
    client.post("/api/calendar/generate", json=p)
    p2 = _valid_payload()
    p2["business_name"] = "Second Biz"
    # Need a service that can generate another response for different name; easiest recreate
    repo = FakeRepo()
    service = ContentCalendarService(repository=repo, gemini_client=FakeGemini(_gemini_json_for_payload(p)))
    app.dependency_overrides[get_calendar_service] = lambda: service
    app.dependency_overrides[get_db] = lambda: (yield None)
    client2 = TestClient(app)
    client2.post("/api/calendar/generate", json=p)
    # second with different name but same response structure is fine for storage
    client2.post("/api/calendar/generate", json=p2)

    resp = client2.get("/api/history/calendars?limit=10&offset=0")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 2
    assert len(data["items"]) == 2


def test_generate_calendar_api_gemini_failure():
    repo = FakeRepo()

    class FailingGemini:
        def generate_text(self, prompt, **kwargs):
            from app.core.llm_client import GeminiAPIError
            raise GeminiAPIError("Gemini API request failed.")

    service = ContentCalendarService(repository=repo, gemini_client=FailingGemini())
    app.dependency_overrides[get_calendar_service] = lambda: service
    app.dependency_overrides[get_db] = lambda: (yield None)
    client = TestClient(app)

    resp = client.post("/api/calendar/generate", json=_valid_payload())
    assert resp.status_code in (500, 503)
    data = resp.json()
    assert "detail" in data


def test_generate_calendar_api_missing_api_key_configuration():
    from app.core.llm_client import GeminiClient

    service = ContentCalendarService(repository=FakeRepo(), gemini_client=GeminiClient(api_key=""))
    app.dependency_overrides[get_calendar_service] = lambda: service
    app.dependency_overrides[get_db] = lambda: (yield None)
    client = TestClient(app)

    resp = client.post("/api/calendar/generate", json=_valid_payload())
    assert resp.status_code == 503
    assert "gemini_api_key" in resp.json()["detail"].lower()


def test_dashboard_page_renders():
    # dashboard uses DB session directly; override get_db and make repo work via dependency? 
    # easier to override get_db with a fake session-like object using a monkeypatch approach.
    # We'll use a simple fake session by overriding the route dependency indirectly.
    from app.api.routes import dashboard as dashboard_routes

    class FakeSessionRepo:
        def count_calendars(self): return 0
        def count_business_profiles(self): return 0
        def get_recent_calendars(self, limit=5): return []

    # monkeypatch CalendarRepository used inside dashboard route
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

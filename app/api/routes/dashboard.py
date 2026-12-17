"""Dashboard and page routes (Jinja2 templates)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.logging_config import get_logger
from app.database.connection import check_db_connection, get_db
from app.database.repository import CalendarRepository
from app.modules.content_calendar.schemas import SUPPORTED_PLATFORMS, CalendarListResponse
from app.modules.content_calendar.service import CalendarNotFoundError, ContentCalendarService

logger = get_logger(__name__)

router = APIRouter(tags=["dashboard"])
templates = Jinja2Templates(directory="app/templates")


def get_service(db: Session = Depends(get_db)) -> ContentCalendarService:
    return ContentCalendarService(repository=CalendarRepository(db))


def _base_context(request: Request, active_page: str) -> dict:
    settings = get_settings()
    db_ok, _ = check_db_connection()
    return {
        "request": request,
        "app_name": settings.app_name,
        "active_page": active_page,
        "db_connected": db_ok,
        "supported_platforms": SUPPORTED_PLATFORMS,
    }


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    """Render the main dashboard."""
    context = _base_context(request, "dashboard")
    repo = CalendarRepository(db)
    try:
        total_calendars = repo.count_calendars()
        total_profiles = repo.count_business_profiles()
        recent = repo.get_recent_calendars(limit=5)
    except Exception:
        logger.exception("Failed to load dashboard stats")
        total_calendars = 0
        total_profiles = 0
        recent = []
        context["db_error"] = "Unable to load dashboard data. Please check the database connection."

    context.update(
        {
            "total_calendars": total_calendars,
            "total_profiles": total_profiles,
            "recent_calendars": recent,
        }
    )
    return templates.TemplateResponse(request, "dashboard.html", context)


@router.get("/calendar/{calendar_id}", response_class=HTMLResponse)
def calendar_detail_page(
    calendar_id: int,
    request: Request,
    service: ContentCalendarService = Depends(get_service),
) -> HTMLResponse:
    """Render a saved calendar detail page."""
    context = _base_context(request, "history")
    try:
        calendar = service.get_calendar(calendar_id)
    except CalendarNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to load calendar %s", calendar_id)
        raise HTTPException(status_code=500, detail="Failed to load calendar details.") from exc

    context["calendar"] = calendar
    return templates.TemplateResponse(request, "calendar.html", context)


@router.get("/history", response_class=HTMLResponse)
def history_page(
    request: Request,
    limit: int = Query(default=10, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    service: ContentCalendarService = Depends(get_service),
) -> HTMLResponse:
    """Render the calendar history page."""
    context = _base_context(request, "history")
    try:
        history = service.list_calendars(limit=limit, offset=offset)
    except Exception:
        logger.exception("Failed to load history page")
        history = CalendarListResponse(items=[], total=0, limit=limit, offset=offset)
        context["db_error"] = "Unable to load calendar history. Please check the database connection."

    context["history"] = history
    context["next_offset"] = offset + limit
    context["prev_offset"] = max(offset - limit, 0)
    return templates.TemplateResponse(request, "history.html", context)


@router.get("/about", response_class=HTMLResponse)
def about_page(request: Request) -> HTMLResponse:
    """Render about page."""
    context = _base_context(request, "about")
    return templates.TemplateResponse(request, "about.html", context)

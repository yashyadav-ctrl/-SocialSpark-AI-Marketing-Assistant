"""FastAPI routes for content calendar generation and retrieval."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.logging_config import get_logger
from app.database.connection import get_db
from app.database.repository import CalendarRepository, RepositoryError
from app.modules.content_calendar.schemas import (
    CalendarDetailResponse,
    CalendarGenerateRequest,
    CalendarListResponse,
    GenerateCalendarResult,
)
from app.modules.content_calendar.service import (
    CalendarGenerationError,
    CalendarNotFoundError,
    CalendarValidationError,
    ContentCalendarService,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/api", tags=["calendar"])


def get_calendar_service(db: Session = Depends(get_db)) -> ContentCalendarService:
    repository = CalendarRepository(db)
    return ContentCalendarService(repository=repository)


@router.post("/calendar/generate", response_model=GenerateCalendarResult, status_code=201)
def generate_calendar(
    payload: CalendarGenerateRequest,
    service: ContentCalendarService = Depends(get_calendar_service),
) -> GenerateCalendarResult:
    """Generate a content calendar, save it, and return the result."""
    try:
        return service.generate_calendar(payload)
    except CalendarValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except CalendarGenerationError as exc:
        # Distinguish config vs upstream failure by message
        msg = str(exc)
        status = 503 if "Gemini" in msg or "API" in msg else 500
        if "not configured" in msg.lower() or "api_key" in msg.lower():
            status = 503
        raise HTTPException(status_code=status, detail=msg) from exc
    except RepositoryError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Unexpected error during calendar generation")
        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while generating the calendar.",
        ) from exc


@router.get("/calendar/{calendar_id}", response_model=CalendarDetailResponse)
def get_calendar(
    calendar_id: int,
    service: ContentCalendarService = Depends(get_calendar_service),
) -> CalendarDetailResponse:
    """Retrieve a saved calendar by ID."""
    if calendar_id < 1:
        raise HTTPException(status_code=400, detail="Calendar ID must be a positive integer.")
    try:
        return service.get_calendar(calendar_id)
    except CalendarNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Unexpected error retrieving calendar %s", calendar_id)
        raise HTTPException(status_code=500, detail="Failed to retrieve the calendar.") from exc


@router.get("/history/calendars", response_model=CalendarListResponse)
def list_calendars(
    limit: int = Query(default=10, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    service: ContentCalendarService = Depends(get_calendar_service),
) -> CalendarListResponse:
    """List previously generated calendars."""
    try:
        return service.list_calendars(limit=limit, offset=offset)
    except Exception as exc:
        logger.exception("Unexpected error listing calendars")
        raise HTTPException(status_code=500, detail="Failed to retrieve calendar history.") from exc

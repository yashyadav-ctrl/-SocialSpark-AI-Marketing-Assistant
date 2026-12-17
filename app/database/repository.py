"""Repository layer for database operations."""

from __future__ import annotations

from datetime import date
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.core.logging_config import get_logger
from app.database.models import BusinessProfile, ContentCalendar

logger = get_logger(__name__)


class RepositoryError(RuntimeError):
    """Raised when a database operation fails."""


class CalendarRepository:
    """Data access for business profiles and content calendars."""

    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Business profiles
    # ------------------------------------------------------------------
    def create_business_profile(self, data: dict[str, Any]) -> BusinessProfile:
        profile = BusinessProfile(**data)
        self.db.add(profile)
        self.db.flush()  # get id
        return profile

    def get_business_profile(self, profile_id: int) -> Optional[BusinessProfile]:
        return self.db.get(BusinessProfile, profile_id)

    def count_business_profiles(self) -> int:
        stmt = select(func.count(BusinessProfile.id))
        return int(self.db.scalar(stmt) or 0)

    # ------------------------------------------------------------------
    # Calendars
    # ------------------------------------------------------------------
    def create_calendar(
        self,
        *,
        business_id: int,
        platform: str,
        marketing_goal: str,
        start_date: date,
        end_date: date,
        posting_frequency: int,
        optional_focus: Optional[str],
        generated_calendar: dict[str, Any],
    ) -> ContentCalendar:
        calendar = ContentCalendar(
            business_id=business_id,
            platform=platform,
            marketing_goal=marketing_goal,
            start_date=start_date,
            end_date=end_date,
            posting_frequency=posting_frequency,
            optional_focus=optional_focus,
            generated_calendar=generated_calendar,
        )
        self.db.add(calendar)
        self.db.flush()
        return calendar

    def save_calendar_with_profile(
        self,
        *,
        profile_data: dict[str, Any],
        calendar_data: dict[str, Any],
    ) -> ContentCalendar:
        """Create a business profile and calendar in a single transaction."""
        try:
            profile = self.create_business_profile(profile_data)
            calendar = self.create_calendar(business_id=profile.id, **calendar_data)
            self.db.commit()
            self.db.refresh(calendar)
            # Ensure relationship is available
            _ = calendar.business
            return calendar
        except SQLAlchemyError as exc:
            self.db.rollback()
            logger.exception("Failed to save calendar to database")
            raise RepositoryError("Failed to save the generated calendar.") from exc

    def get_calendar(self, calendar_id: int) -> Optional[ContentCalendar]:
        stmt = (
            select(ContentCalendar)
            .options(joinedload(ContentCalendar.business))
            .where(ContentCalendar.id == calendar_id)
        )
        return self.db.scalar(stmt)

    def list_calendars(self, *, limit: int = 10, offset: int = 0) -> list[ContentCalendar]:
        stmt = (
            select(ContentCalendar)
            .options(joinedload(ContentCalendar.business))
            .order_by(ContentCalendar.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(self.db.scalars(stmt).all())

    def count_calendars(self) -> int:
        stmt = select(func.count(ContentCalendar.id))
        return int(self.db.scalar(stmt) or 0)

    def get_recent_calendars(self, limit: int = 5) -> list[ContentCalendar]:
        return self.list_calendars(limit=limit, offset=0)

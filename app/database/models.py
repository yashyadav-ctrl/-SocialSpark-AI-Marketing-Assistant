"""SQLAlchemy ORM models for the application."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.mysql import JSON as MySQLJSON
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base


class BusinessProfile(Base):
    """A business profile used for calendar generation."""

    __tablename__ = "business_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    business_name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    business_description: Mapped[str] = mapped_column(Text, nullable=False)
    target_audience: Mapped[str] = mapped_column(String(255), nullable=False)
    preferred_platform: Mapped[str] = mapped_column(String(50), nullable=False)
    brand_tone: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    calendars: Mapped[list["ContentCalendar"]] = relationship(
        "ContentCalendar",
        back_populates="business",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    def __repr__(self) -> str:
        return f"<BusinessProfile id={self.id} name={self.business_name!r}>"


class ContentCalendar(Base):
    """A generated content calendar stored as JSON."""

    __tablename__ = "content_calendars"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    business_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("business_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    platform: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    marketing_goal: Mapped[str] = mapped_column(String(255), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    posting_frequency: Mapped[int] = mapped_column(Integer, nullable=False)
    optional_focus: Mapped[str | None] = mapped_column(String(255), nullable=True)
    generated_calendar: Mapped[dict] = mapped_column(MySQLJSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), index=True
    )

    business: Mapped["BusinessProfile"] = relationship(
        "BusinessProfile", back_populates="calendars"
    )

    @property
    def business_name(self) -> str:
        return self.business.business_name if self.business else ""

    def __repr__(self) -> str:
        return f"<ContentCalendar id={self.id} business_id={self.business_id} platform={self.platform!r}>"

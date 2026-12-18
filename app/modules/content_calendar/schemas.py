"""Pydantic schemas for the content calendar module."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SUPPORTED_PLATFORMS = ["Instagram", "Facebook", "LinkedIn", "X"]
# Keep accepting the legacy label so previously saved inputs and bookmarks do not break.
PLATFORM_ALIASES = {
    "twitter": "X",
    "x (twitter)": "X",
    "x.com": "X",
}
SUPPORTED_TONES = [
    "Professional",
    "Friendly",
    "Witty",
    "Inspirational",
    "Bold",
    "Empathetic",
    "Friendly and youthful",
    "Informative",
    "Playful",
    "Luxury",
]
ALLOWED_FORMATS = {"Reel", "Carousel", "Image", "Story", "Text Post", "Video"}
MIN_POSTS_PER_WEEK = 1
MAX_POSTS_PER_WEEK = 14
MAX_DURATION_DAYS = 60


def _clean_text(value: str) -> str:
    return " ".join(value.split()).strip()


class CalendarGenerateRequest(BaseModel):
    """Validated input for calendar generation."""

    business_name: str = Field(..., min_length=2, max_length=150)
    business_description: str = Field(..., min_length=10, max_length=2000)
    target_audience: str = Field(..., min_length=3, max_length=255)
    platform: str = Field(..., min_length=2, max_length=50)
    marketing_goal: str = Field(..., min_length=3, max_length=255)
    start_date: date
    end_date: date
    posting_frequency: int = Field(..., ge=MIN_POSTS_PER_WEEK, le=MAX_POSTS_PER_WEEK)
    brand_tone: str = Field(..., min_length=2, max_length=100)
    special_focus: Optional[str] = Field(default=None, max_length=255)

    @field_validator(
        "business_name",
        "business_description",
        "target_audience",
        "platform",
        "marketing_goal",
        "brand_tone",
        mode="before",
    )
    @classmethod
    def strip_required_text(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = _clean_text(v)
        return v

    @field_validator("special_focus", mode="before")
    @classmethod
    def clean_optional(cls, v: Any) -> Any:
        if v is None:
            return None
        if isinstance(v, str):
            v = _clean_text(v)
            return v or None
        return v

    @field_validator("business_name")
    @classmethod
    def validate_business_name(cls, v: str) -> str:
        if len(v) < 2:
            raise ValueError("Business name must be at least 2 characters long.")
        return v

    @field_validator("platform")
    @classmethod
    def validate_platform(cls, v: str) -> str:
        """Normalize UI/legacy labels to the one canonical platform value."""
        if not isinstance(v, str):
            raise ValueError("Platform must be a string.")

        normalized = v.strip().casefold()
        alias = PLATFORM_ALIASES.get(normalized)
        if alias:
            return alias

        # Case-insensitive match against supported platforms
        for p in SUPPORTED_PLATFORMS:
            if normalized == p.casefold():
                return p
        raise ValueError(
            f"Unsupported platform '{v}'. Supported platforms: {', '.join(SUPPORTED_PLATFORMS)}."
        )

    @field_validator("posting_frequency", mode="before")
    @classmethod
    def parse_frequency(cls, v: Any) -> Any:
        if isinstance(v, str) and v.strip():
            return int(v.strip())
        return v

    @model_validator(mode="after")
    def validate_dates(self) -> "CalendarGenerateRequest":
        if self.end_date < self.start_date:
            raise ValueError("End date must not be earlier than start date.")
        duration = (self.end_date - self.start_date).days + 1
        if duration > MAX_DURATION_DAYS:
            raise ValueError(
                f"Date range is too long ({duration} days). Please choose a range of up to {MAX_DURATION_DAYS} days."
            )
        return self

    def to_prompt_payload(self) -> dict[str, Any]:
        return {
            "business_name": self.business_name,
            "business_description": self.business_description,
            "target_audience": self.target_audience,
            "platform": self.platform,
            "marketing_goal": self.marketing_goal,
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "posting_frequency": self.posting_frequency,
            "brand_tone": self.brand_tone,
            "special_focus": self.special_focus,
        }


class CalendarEntry(BaseModel):
    """A single calendar post entry."""

    date: date
    topic: str = Field(..., min_length=3, max_length=300)
    format: str = Field(..., min_length=2, max_length=50)
    content_pillar: str = Field(..., min_length=2, max_length=150)
    objective: str = Field(..., min_length=3, max_length=300)
    caption_idea: str = Field(..., min_length=5, max_length=1000)
    cta: str = Field(..., min_length=2, max_length=300)

    @field_validator("format")
    @classmethod
    def validate_format(cls, v: str) -> str:
        v_clean = _clean_text(v)
        # normalize common variants
        lookup = {f.lower(): f for f in ALLOWED_FORMATS}
        if v_clean.lower() in lookup:
            return lookup[v_clean.lower()]
        # allow close values but normalize title case for known ones; otherwise reject
        raise ValueError(
            f"Invalid content format '{v}'. Allowed formats: {', '.join(sorted(ALLOWED_FORMATS))}."
        )

    @field_validator("topic", "content_pillar", "objective", "caption_idea", "cta", mode="before")
    @classmethod
    def strip_text(cls, v: Any) -> Any:
        if isinstance(v, str):
            return _clean_text(v)
        return v


class CalendarResponse(BaseModel):
    """Validated structure of the Groq-generated calendar."""

    business_name: str
    platform: str
    marketing_goal: str
    calendar: List[CalendarEntry]

    @model_validator(mode="after")
    def validate_non_empty(self) -> "CalendarResponse":
        if not self.calendar:
            raise ValueError("Calendar must contain at least one entry.")
        return self


class CalendarDetailResponse(BaseModel):
    """API response for a stored calendar."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    business_name: str
    platform: str
    marketing_goal: str
    start_date: date
    end_date: date
    posting_frequency: int
    optional_focus: Optional[str] = None
    generated_calendar: dict[str, Any]
    created_at: datetime


class CalendarListItem(BaseModel):
    """Summary item for calendar history."""

    id: int
    business_name: str
    platform: str
    marketing_goal: str
    start_date: date
    end_date: date
    posting_frequency: int
    created_at: datetime


class CalendarListResponse(BaseModel):
    items: List[CalendarListItem]
    total: int
    limit: int
    offset: int


class GenerateCalendarResult(BaseModel):
    """Response returned by the generate endpoint."""

    id: int
    message: str
    calendar: CalendarDetailResponse

"""Pydantic request/response schemas.

Naming convention: ``*Create`` for request bodies, ``*Read`` for responses.
``model_config = ConfigDict(from_attributes=True)`` lets FastAPI serialize ORM
objects directly.
"""
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=255)


class CategoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None


class ExpenseCreate(BaseModel):
    description: str = Field(min_length=1, max_length=255)
    amount_minor: int = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    category_id: int | None = None
    submitted_by: str = Field(min_length=1, max_length=120)

    @field_validator("currency")
    @classmethod
    def _currency_must_be_alpha(cls, value: str) -> str:
        if not value.isalpha():
            raise ValueError("currency must be a 3-letter alphabetic code")
        return value.upper()


class ExpenseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    description: str
    amount_minor: int
    currency: str
    amount_base_minor: int
    fx_rate: str
    fx_rate_source: str
    fx_as_of: datetime
    spent_on: date
    status: str
    decision_note: str | None
    decided_at: datetime | None
    created_at: datetime
    category_id: int | None
    submitted_by: str


class DecisionRequest(BaseModel):
    """Request body for approve/reject; the note is optional."""

    note: str | None = Field(default=None, max_length=255)

"""SQLAlchemy ORM models for ExpenseFlow.

Money is stored as integer minor units (paise / cents), never float. Every
expense is normalised to the base currency (INR) on write, so both the
submitted amount and its base-currency equivalent are always present.
"""
from datetime import date, datetime

from sqlalchemy import CheckConstraint, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

# Allowed expense states. `pending` is the only non-terminal state; `approved`
# and `rejected` are terminal (see ARCHITECTURE.md, Edge case 2).
EXPENSE_STATUSES: tuple[str, ...] = ("pending", "approved", "rejected")


class Category(Base):
    """A spending category (e.g. Food, Travel) that groups expenses."""

    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    description: Mapped[str | None] = mapped_column(String(255), default=None)

    expenses: Mapped[list["Expense"]] = relationship(
        back_populates="category", cascade="all, delete-orphan"
    )


class Expense(Base):
    """A single recorded expense, normalised to base currency (INR) on write."""

    __tablename__ = "expenses"
    __table_args__ = (
        # Guard the status state machine at the storage layer, and keep money
        # amounts strictly positive. SQLite enforces CHECK constraints.
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_expenses_status",
        ),
        CheckConstraint("amount_minor > 0", name="ck_expenses_amount_minor_positive"),
        CheckConstraint(
            "amount_base_minor > 0", name="ck_expenses_amount_base_minor_positive"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)

    # Original amount, in the submitted currency's minor units (integer paise/cents).
    amount_minor: Mapped[int] = mapped_column()
    # ISO-4217 code the expense was submitted in (e.g. "USD"); base is INR.
    currency: Mapped[str] = mapped_column(String(3))
    # Normalised amount in INR paise, computed on write. Core invariant: always set.
    amount_base_minor: Mapped[int] = mapped_column()

    # FX provenance: rate kept as an exact decimal string (never float) so the
    # conversion is reproducible; source flags live vs. cached (stale) rates.
    fx_rate: Mapped[str] = mapped_column(String(40))
    fx_rate_source: Mapped[str] = mapped_column(String(10))
    fx_as_of: Mapped[datetime] = mapped_column()

    description: Mapped[str] = mapped_column(String(255))
    spent_on: Mapped[date] = mapped_column(default=date.today)

    # Free-text identifier of who submitted the expense (no auth in this PoC).
    submitted_by: Mapped[str] = mapped_column(String(120))

    # State machine: pending -> approved / rejected. Constrained above.
    status: Mapped[str] = mapped_column(String(10), default="pending")
    decision_note: Mapped[str | None] = mapped_column(String(255), default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id"), default=None
    )
    category: Mapped["Category | None"] = relationship(back_populates="expenses")


class FxRate(Base):
    """Last-known FX rate per quote currency (INR base), for the down-API fallback.

    One upserted row per non-INR currency. Backs the cached-rate tier described
    in ARCHITECTURE.md, Edge case 1.
    """

    __tablename__ = "fx_rates"

    quote_currency: Mapped[str] = mapped_column(String(3), primary_key=True)
    rate: Mapped[str] = mapped_column(String(40))
    as_of: Mapped[datetime] = mapped_column()

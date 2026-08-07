"""API routes for ExpenseFlow: submit, list, retrieve, approve, and reject expenses."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db import get_db
from app.insights import generate_insight
from app.models import Expense
from app.schemas import DecisionRequest, ExpenseCreate, ExpenseRead

router = APIRouter()


@router.post("/expenses", response_model=ExpenseRead, status_code=201)
def create_expense(payload: ExpenseCreate, db: Session = Depends(get_db)) -> Expense:
    """Submit a new expense; stored as ``pending`` pending approval or rejection."""
    # TODO: replace this stub with real FX conversion (app/fx.py): fetch the
    # live rate, fall back to the last cached rate, or fail with 503 if
    # neither is available. amount_base_minor currently just mirrors
    # amount_minor and the rate fields below are placeholders.
    expense = Expense(
        description=payload.description,
        amount_minor=payload.amount_minor,
        currency=payload.currency,
        amount_base_minor=payload.amount_minor,
        fx_rate="1",
        fx_rate_source="stub",
        fx_as_of=datetime.now(),
        category_id=payload.category_id,
        submitted_by=payload.submitted_by,
        status="pending",
    )
    db.add(expense)
    db.commit()
    db.refresh(expense)
    return expense


@router.get("/expenses", response_model=list[ExpenseRead])
def list_expenses(
    status: str | None = None,
    category_id: int | None = None,
    db: Session = Depends(get_db),
) -> list[Expense]:
    """List expenses, optionally filtered by status and/or category."""
    stmt = select(Expense)
    if status is not None:
        stmt = stmt.where(Expense.status == status)
    if category_id is not None:
        stmt = stmt.where(Expense.category_id == category_id)
    return list(db.scalars(stmt))


@router.get("/expenses/{expense_id}", response_model=ExpenseRead)
def get_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Fetch a single expense by id; 404 if it doesn't exist."""
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense not found")
    return expense


def _decide(
    expense_id: int, new_status: str, payload: DecisionRequest, db: Session
) -> Expense:
    """Race-safe pending -> terminal transition; 409 if already decided.

    Uses a conditional UPDATE (``WHERE status = 'pending'``) instead of a
    read-then-write, so a concurrent approve/reject can't both succeed.
    """
    stmt = (
        update(Expense)
        .where(Expense.id == expense_id, Expense.status == "pending")
        .values(status=new_status, decision_note=payload.note, decided_at=datetime.now())
    )
    result = db.execute(stmt)
    if result.rowcount == 0:
        db.rollback()
        expense = db.get(Expense, expense_id)
        if expense is None:
            raise HTTPException(status_code=404, detail="Expense not found")
        raise HTTPException(
            status_code=409, detail=f"Expense is already {expense.status}"
        )
    db.commit()
    db.expire_all()
    return db.get(Expense, expense_id)


@router.post("/expenses/{expense_id}/approve", response_model=ExpenseRead)
def approve_expense(
    expense_id: int,
    payload: DecisionRequest = DecisionRequest(),
    db: Session = Depends(get_db),
) -> Expense:
    """Approve a pending expense; 409 if it's already been decided."""
    return _decide(expense_id, "approved", payload, db)


@router.post("/expenses/{expense_id}/reject", response_model=ExpenseRead)
def reject_expense(
    expense_id: int,
    payload: DecisionRequest = DecisionRequest(),
    db: Session = Depends(get_db),
) -> Expense:
    """Reject a pending expense; 409 if it's already been decided."""
    return _decide(expense_id, "rejected", payload, db)


@router.get("/reports/insights")
def get_insights(db: Session = Depends(get_db)) -> dict[str, dict[str, object]]:
    """Summarize all recorded expenses into three short spending insights."""
    expenses = list(db.scalars(select(Expense)))
    expense_dicts = [
        {
            "amount_base_minor": expense.amount_base_minor,
            "category": expense.category.name if expense.category else "uncategorized",
            "status": expense.status,
        }
        for expense in expenses
    ]
    return {"insight": generate_insight(expense_dicts)}

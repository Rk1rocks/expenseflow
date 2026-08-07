"""Streamlit front-end for ExpenseFlow.

Talks to the ExpenseFlow API over HTTP (via httpx): submits new expenses,
lists existing ones in a table, and requests AI-generated spending insights.
Theme colours (green) live in ``.streamlit/config.toml``.
"""
import os

import httpx
import streamlit as st

API_BASE = os.environ.get("API_BASE", "http://127.0.0.1:8001")
_TIMEOUT = 10.0

_STATUS_LABELS = {
    "pending": "⏳ Pending",
    "approved": "✅ Approved",
    "rejected": "❌ Rejected",
}


def _connection_error_message(action: str, error: Exception) -> str:
    """Build a friendly message for a failed API call instead of a stack trace."""
    return f"Couldn't {action}. Is the API running at {API_BASE}?\n\n{error}"


def _format_rupees(amount_minor: int) -> str:
    """Format integer minor units (paise) as a rupee string with two decimals."""
    return f"₹{amount_minor / 100:.2f}"


def _format_status(status: str) -> str:
    """Return a clearly labeled, human-readable status string."""
    return _STATUS_LABELS.get(status, status.title())


def render_submit_form() -> None:
    """Render a form for a new expense and POST it to the API.

    Submitting uses a two-step flow (set a ``submitting`` flag, then rerun)
    so the submit button can be shown ``disabled`` while the request is in
    flight, instead of only appearing to freeze for the duration of the call.
    """
    with st.container(border=True):
        st.subheader("📝 Submit a new expense")

        result = st.session_state.pop("submit_result", None)
        if result is not None:
            status, message = result
            if status == "success":
                st.success(message)
            else:
                st.error(message)

        submitting = st.session_state.get("submitting", False)

        with st.form("new_expense_form"):
            amount_minor = st.number_input(
                "Amount (minor units, e.g. paise for INR, cents for USD)",
                min_value=1,
                step=1,
                format="%d",
                disabled=submitting,
            )
            currency = st.text_input(
                "Currency (3-letter code, e.g. INR)", max_chars=3, disabled=submitting
            )
            category_id = st.number_input(
                "Category ID (0 for uncategorized)",
                min_value=0,
                step=1,
                format="%d",
                disabled=submitting,
            )
            description = st.text_input("Description", disabled=submitting)
            submitted_by = st.text_input("Submitted by", disabled=submitting)
            submit_clicked = st.form_submit_button(
                "⏳ Submitting..." if submitting else "✅ Submit expense",
                disabled=submitting,
                width="stretch",
            )

        if submit_clicked and not submitting:
            st.session_state["submitting"] = True
            st.session_state["pending_expense"] = {
                "description": description,
                "amount_minor": int(amount_minor),
                "currency": currency,
                "category_id": int(category_id) or None,
                "submitted_by": submitted_by,
            }
            st.rerun()

        if not submitting:
            return

        payload = st.session_state.pop("pending_expense", None)
        try:
            response = httpx.post(
                f"{API_BASE}/expenses", json=payload, timeout=_TIMEOUT
            )
        except httpx.RequestError as error:
            st.session_state["submitting"] = False
            st.session_state["submit_result"] = (
                "error",
                _connection_error_message("submit the expense", error),
            )
            st.rerun()
            return

        st.session_state["submitting"] = False
        if response.status_code == 201:
            st.session_state["submit_result"] = ("success", "Expense submitted.")
        else:
            st.session_state["submit_result"] = (
                "error",
                f"API rejected the expense ({response.status_code}): {response.text}",
            )
        st.rerun()


def render_expense_table() -> None:
    """List existing expenses in a table by calling the API.

    Amounts are formatted into rupees with two decimals, and statuses are
    given clear human-readable labels; both are display-only transforms of
    a copy of the API response.
    """
    with st.container(border=True):
        st.subheader("📊 Existing expenses")
        try:
            response = httpx.get(f"{API_BASE}/expenses", timeout=_TIMEOUT)
            response.raise_for_status()
        except httpx.RequestError as error:
            st.error(_connection_error_message("load expenses", error))
            return
        except httpx.HTTPStatusError as error:
            st.error(f"API returned an error while loading expenses: {error}")
            return

        expenses = response.json()
        if not expenses:
            st.info("No expenses recorded yet.")
            return

        display_rows = []
        for expense in expenses:
            row = dict(expense)
            row["amount_minor"] = f"{row['currency']} {row['amount_minor'] / 100:.2f}"
            row["amount_base_minor"] = _format_rupees(row["amount_base_minor"])
            row["status"] = _format_status(row["status"])
            display_rows.append(row)

        st.dataframe(display_rows, width="stretch")


def render_insights_section() -> None:
    """Render a button that requests and displays spending insights."""
    with st.container(border=True):
        st.subheader("💡 Spending insights")
        if not st.button("✨ Generate insights", width="stretch"):
            return

        try:
            response = httpx.get(f"{API_BASE}/reports/insights", timeout=_TIMEOUT)
            response.raise_for_status()
        except httpx.RequestError as error:
            st.error(_connection_error_message("generate insights", error))
            return
        except httpx.HTTPStatusError as error:
            st.error(f"API returned an error while generating insights: {error}")
            return

        insight = response.json().get("insight", {})
        summary = insight.get("summary")
        bullets = insight.get("bullets", [])
        if summary:
            st.write(summary)
        for bullet in bullets:
            st.markdown(f"- {bullet}")


def main() -> None:
    """Render the ExpenseFlow Streamlit app."""
    st.set_page_config(page_title="ExpenseFlow", page_icon="💰", layout="wide")
    st.title("💰 ExpenseFlow")
    st.caption("Submit expenses, review records, and generate AI-powered spending insights.")
    st.divider()
    render_submit_form()
    render_expense_table()
    render_insights_section()


main()

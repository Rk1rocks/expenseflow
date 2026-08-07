"""Generate structured spending insights via the Anthropic API."""
import json
import logging
import os

import anthropic
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

_MODEL = "claude-sonnet-4-6"
_MAX_TOKENS = 300
_SYSTEM_PROMPT = (
    "Respond with JSON only. No prose, no explanation, no markdown code fences. "
    'Output a single JSON object with exactly two keys: "summary" (a string) '
    'and "bullets" (an array of exactly three short strings).'
)
_FALLBACK_INSIGHT: dict[str, object] = {
    "summary": "Insights are temporarily unavailable. Please try again later.",
    "bullets": [
        "Insights are temporarily unavailable.",
        "Please try again later.",
        "No spending analysis could be generated at this time.",
    ],
}


def _summarize_expenses(expenses: list[dict]) -> str:
    """Build a compact one-line-per-expense text summary for the prompt."""
    lines = [
        f"- {expense.get('amount_base_minor')} paise, "
        f"category={expense.get('category', 'uncategorized')}, "
        f"status={expense.get('status')}"
        for expense in expenses
    ]
    return "\n".join(lines)


def _is_valid_shape(data: object) -> bool:
    """Check that ``data`` is ``{"summary": str, "bullets": [str, str, str]}``."""
    if not isinstance(data, dict):
        return False
    summary = data.get("summary")
    bullets = data.get("bullets")
    if not isinstance(summary, str):
        return False
    if not isinstance(bullets, list) or len(bullets) != 3:
        return False
    return all(isinstance(item, str) for item in bullets)


def _request_insight(
    client: anthropic.Anthropic, prompt: str
) -> dict[str, object] | None:
    """Make one API call and return the parsed/validated JSON object, or None."""
    response = client.messages.create(
        model=_MODEL,
        max_tokens=_MAX_TOKENS,
        system=_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
    )
    text = next(block.text for block in response.content if block.type == "text")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("Model response was not valid JSON: %r", text)
        return None
    if not _is_valid_shape(data):
        logger.warning("Model response had unexpected shape: %r", data)
        return None
    return data


def generate_insight(expenses: list[dict]) -> dict[str, object]:
    """Ask Claude for a structured spending insight.

    Each dict in ``expenses`` is expected to carry ``amount_base_minor``,
    ``category``, and ``status``. Returns a dict with ``summary`` (a string)
    and ``bullets`` (a list of exactly three strings). The model is
    instructed to respond with JSON only; the response is parsed with
    ``json.loads`` and validated against that shape, retried once on
    failure, and replaced with a safe default object if both attempts fail
    or any API/network error occurs.
    """
    summary = _summarize_expenses(expenses)
    prompt = (
        "Here are expense records (amount in INR paise, category, status):\n"
        f"{summary}\n\n"
        "Summarize this spending in one short sentence and give exactly "
        "three short bullet-point insights."
    )

    try:
        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"].strip())
        for _ in range(2):  # initial attempt + one retry
            result = _request_insight(client, prompt)
            if result is not None:
                return result
        logger.error("Model response failed validation after retry")
        return _FALLBACK_INSIGHT
    except Exception:
        logger.exception("Failed to generate expense insight")
        return _FALLBACK_INSIGHT

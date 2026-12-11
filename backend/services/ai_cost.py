"""What the AI costs, estimated from the tokens every call logs
(ai_usage_log) at Anthropic's published prices - for the panel and for the
pilot's automatic AI pause. The bill itself is in Anthropic's console."""
import os
import time
from typing import Any, Dict, Tuple

from services.business_calendar import day_start_utc, today_local

# Anthropic's published prices, USD per million tokens: input, output,
# cache write, cache read. Sonnet and Haiku keep Opus's proportions for the
# two cache prices. A model that is not listed is priced as the dearest,
# so the estimate errs towards more, never less.
RATES_USD_PER_MTOK: Dict[str, Tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.0, 20.0, 5.0, 0.20),
    "claude-sonnet-5-5": (2.0, 10.0, 2.5, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}
DEAREST = RATES_USD_PER_MTOK["claude-opus-5-5"]

# The bill comes in dollars; the panel speaks euros. Both can be set in
# Render without a change in the code.
EUR_PER_USD = float(os.environ.get("OPERATOR_EUR_PER_USD") or 0.86)
AI_BUDGET_EUR = float(os.environ.get("OPERATOR_AI_BUDGET_EUR") or 80)

ALL = 1_000_000
# The month's cost is read at most this often for the pause's check, which
# runs before every AI action.
CACHE_SECONDS = 120
_cache: Dict[str, Any] = {"at": 0.0, "month": None, "value": 0.0}


def call_cost_usd(entry: Dict[str, Any]) -> float:
    """One AI call's price, from the tokens Anthropic reported for it."""
    model = str(entry.get("model") or "")
    rates = next((r for name, r in RATES_USD_PER_MTOK.items() if model.startswith(name)), DEAREST)
    tokens = (
        entry.get("input_tokens") or 0,
        entry.get("output_tokens") or 0,
        entry.get("cache_creation_input_tokens") or 0,
        entry.get("cache_read_input_tokens") or 0,
    )
    return sum(count * rate for count, rate in zip(tokens, rates)) / 1_000_000


async def month_cost_eur(db, fresh: bool = False) -> float:
    """What every company's AI has cost this business month, in euros."""
    month_start = day_start_utc(today_local().replace(day=1))
    now = time.monotonic()
    if not fresh and _cache["month"] == month_start and now - _cache["at"] < CACHE_SECONDS:
        return float(_cache["value"])
    entries = await db.ai_usage_log.find(
        {"created_at": {"$gte": month_start}},
        {"_id": 0, "model": 1, "input_tokens": 1, "output_tokens": 1,
         "cache_creation_input_tokens": 1, "cache_read_input_tokens": 1},
    ).to_list(ALL)
    value = sum(call_cost_usd(entry) for entry in entries) * EUR_PER_USD
    _cache.update(at=now, month=month_start, value=value)
    return value


def forget() -> None:
    """The next read counts again (tests; a fresh look)."""
    _cache["at"] = 0.0

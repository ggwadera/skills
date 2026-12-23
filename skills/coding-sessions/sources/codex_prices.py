"""Model price table for Codex session cost estimates.

Codex never persists a dollar cost. Rollouts record token usage per model
response (``token_usage_record`` payloads carrying ``TokenUsage`` from
codex-rs/protocol/src/protocol.rs), and this module prices those tokens at
API list rates to produce the estimated-cost column.

The table lives in ``references/model-prices.json``. Point the
``CODEX_PRICE_TABLE`` environment variable at another JSON file with the
same schema to override it. Entries map a model slug to USD per 1M tokens:

    {"input": 1.25, "cached_input": 0.125, "output": 10.0,
     "cache_write": 1.25}

``input`` and ``output`` are required (an explicit 0 prices a model as
free); ``cached_input`` defaults to ``input`` and ``cache_write`` defaults
to ``input``. A null entry means the slug is recognized but deliberately
unpriced, and it blocks fallback matching for that slug. Slugs absent
from the table are matched by stripping a trailing ``-YYYY-MM-DD``
snapshot date and then by the longest table key they start with. Usage
that cannot be priced is reported back to the caller so it is never
silently free.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

DEFAULT_PRICE_TABLE = (
    Path(__file__).resolve().parents[1] / "references" / "model-prices.json")

_DATE_SUFFIX = re.compile(r"-\d{4}-\d{2}-\d{2}$")

_TABLE_CACHE: dict[str, dict[str, dict | None]] = {}


def num(value, default: float = 0.0) -> float:
    """Coerce to a non-negative float; ``default`` when missing or invalid."""
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if result >= 0 else default


def _table_path() -> str:
    override = os.environ.get("CODEX_PRICE_TABLE", "")
    return override if override else str(DEFAULT_PRICE_TABLE)


def load_price_table() -> dict[str, dict | None]:
    """Load the price table, cached per resolved path."""
    path = _table_path()
    if path in _TABLE_CACHE:
        return _TABLE_CACHE[path]
    table: dict[str, dict | None] = {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, json.JSONDecodeError, ValueError):
        raw = None
    if isinstance(raw, dict):
        prices = raw.get("usd_per_mtok")
        if isinstance(prices, dict):
            for slug, entry in prices.items():
                if isinstance(slug, str) and slug:
                    table[slug] = entry if isinstance(entry, dict) else None
    _TABLE_CACHE[path] = table
    return table


def lookup_price(model: str, table: dict | None = None) -> dict | None:
    """Resolve the price entry for a model slug, or None when unpriced."""
    if not model:
        return None
    if table is None:
        table = load_price_table()
    for slug in (model, _DATE_SUFFIX.sub("", model)):
        if slug in table:
            return table[slug]
    best = ""
    for key in table:
        if key and model.startswith(key) and len(key) > len(best):
            best = key
    return table[best] if best else None


def price_usage(usage: dict, model: str, table: dict | None = None,
                unpriced: set[str] | None = None) -> float:
    """Price one token-usage dict in USD.

    ``usage`` follows the Codex ``TokenUsage`` shape: ``input_tokens``
    (already containing ``cached_input_tokens``), ``cache_write_input_tokens``,
    and ``output_tokens`` (already containing reasoning tokens, so they are
    priced once). Cached tokens are billed at ``cached_input`` and the
    remainder at ``input``. Usage on a model without a usable price entry
    contributes 0 and is recorded in ``unpriced``.
    """
    entry = lookup_price(model, table)
    if entry is None or "input" not in entry or "output" not in entry:
        if unpriced is not None and model:
            unpriced.add(model)
        return 0.0
    price_input = num(entry.get("input"))
    price_cached = num(entry.get("cached_input"), price_input)
    price_write = num(entry.get("cache_write"), price_input)
    price_output = num(entry.get("output"))
    input_tokens = num(usage.get("input_tokens"))
    cached = min(num(usage.get("cached_input_tokens")), input_tokens)
    cache_write = num(usage.get("cache_write_input_tokens"))
    output = num(usage.get("output_tokens"))
    return ((input_tokens - cached) * price_input
            + cached * price_cached
            + cache_write * price_write
            + output * price_output) / 1_000_000
"""Diagnostics: counts and the last error only (no receipts, card numbers, NIF or addresses)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import ContinenteConfigEntry
from .const import CONF_IMAP_ENTRY

TO_REDACT = {CONF_IMAP_ENTRY, "username", "password", "email", "nif", "card", "invoice", "store"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ContinenteConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    data = coordinator.data or {}
    return async_redact_data({
        "entry": dict(entry.data),
        "options": dict(entry.options),
        "stats": coordinator.stats,
        "summary": {
            "has_balance": data.get("balance") is not None,
            "month": data.get("month"),
            "month_purchases": data.get("month_purchases"),
            "last_receipt_items": len(data.get("last_receipt", {}).get("items", [])),
        },
    }, TO_REDACT)

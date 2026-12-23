"""Cartão Continente balance and purchases, read from the e-invoice emails."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_PORT, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_IMAP_ENTRY, DOMAIN
from .invoices import LISBON, MailError, fetch_new_messages, parse_message, summarize

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]
LOOKBACK = timedelta(days=62)  # this month plus last month

type ContinenteConfigEntry = ConfigEntry[DataUpdateCoordinator[dict]]


def imap_login(hass: HomeAssistant, imap_entry_id: str) -> tuple[str, int, str, str]:
    """Server and login of the IMAP integration's entry, so the password isn't stored twice."""
    imap_entry = hass.config_entries.async_get_entry(imap_entry_id)
    if imap_entry is None:
        raise MailError("the IMAP integration entry this uses was removed")
    data = imap_entry.data
    return data["server"], data[CONF_PORT], data[CONF_USERNAME], data[CONF_PASSWORD]


async def async_setup_entry(hass: HomeAssistant, entry: ContinenteConfigEntry) -> bool:
    parsed: dict[bytes, dict[str, Any] | None] = {}  # IMAP UID -> receipt (None: not one)

    async def update() -> dict:
        now = datetime.now(LISBON)
        try:
            server, port, username, password = imap_login(hass, entry.data[CONF_IMAP_ENTRY])
            new = await hass.async_add_executor_job(
                fetch_new_messages, server, port, username, password,
                (now - LOOKBACK).date(), set(parsed),
            )
        except MailError as err:
            raise UpdateFailed(str(err)) from err
        for uid, raw in new.items():
            try:
                parsed[uid] = await hass.async_add_executor_job(parse_message, raw)
            except Exception:  # noqa: BLE001 - one odd PDF must not stop the rest
                _LOGGER.warning("Could not read Continente invoice (IMAP UID %s)", uid, exc_info=True)
                parsed[uid] = None
            if parsed[uid] is None:
                _LOGGER.debug("Continente email UID %s has no receipt total", uid)
        return summarize([p for p in parsed.values() if p], now)

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        config_entry=entry,
        name=DOMAIN,
        update_method=update,
        update_interval=timedelta(minutes=30),
    )
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ContinenteConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

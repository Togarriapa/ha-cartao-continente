"""Cartão Continente balance and purchases, read from the e-invoice emails."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import logging
from typing import Any

from homeassistant.components.recorder.models import (
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_PORT, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_IMAP_ENTRY,
    CONF_LOOKBACK_DAYS,
    CONF_POLL_MINUTES,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_POLL_MINUTES,
    DOMAIN,
    NO_RECEIPT_DAYS,
)
from .invoices import (
    LISBON,
    MAX_PARSE_RETRIES,
    MailAuthError,
    MailError,
    decode_store,
    encode_store,
    fetch_new_messages,
    no_receipts_for,
    parse_message,
    prune,
    record_failure,
    reset_for_uidvalidity,
    scrub,
    summarize,
)
from .stats import build_points, merge_daily, statistic_id

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.EVENT, Platform.SENSOR]

type ContinenteConfigEntry = ConfigEntry[DataUpdateCoordinator[dict]]


def imap_login(hass: HomeAssistant, imap_entry_id: str) -> tuple[str, int, str, str]:
    """Server and login of the IMAP integration's entry, so the password isn't stored twice."""
    imap_entry = hass.config_entries.async_get_entry(imap_entry_id)
    if imap_entry is None:
        raise MailAuthError("imap_missing", "the IMAP integration entry this uses was removed")
    data = imap_entry.data
    return data["server"], data[CONF_PORT], data[CONF_USERNAME], data[CONF_PASSWORD]


def _issue(hass: HomeAssistant, issue_id: str, active: bool, **placeholders: str) -> None:
    """Create or clear a translated, non-fixable Repairs issue (translation_key = id without entry id)."""
    if active:
        ir.async_create_issue(
            hass, DOMAIN, issue_id, is_fixable=False, severity=ir.IssueSeverity.WARNING,
            translation_key=issue_id.split(":")[0], translation_placeholders=placeholders,
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)


async def async_setup_entry(hass: HomeAssistant, entry: ContinenteConfigEntry) -> bool:
    store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
    # Same store file as 0.2 (a bare {uid: receipt} dict is still read); see decode_store.
    state = decode_store(await store.async_load() or {})
    receipts, failures = state["receipts"], state["failures"]
    # An empty store means a new install: its first refresh is the backlog, not news.
    announce = bool(receipts)
    lookback = timedelta(days=entry.options.get(CONF_LOOKBACK_DAYS, DEFAULT_LOOKBACK_DAYS))
    interval = timedelta(minutes=entry.options.get(CONF_POLL_MINUTES, DEFAULT_POLL_MINUTES))
    sid = statistic_id(DOMAIN, entry.entry_id)
    pushed: dict[str, float] | None = None
    # For diagnostics: no card numbers, NIF or addresses in here.
    stats: dict[str, Any] = {
        "last_error": None, "last_success": None, "last_uid_count": 0,
        "uidvalidity_resets": 0, "parse_failures_total": 0,
    }

    async def update() -> dict:
        nonlocal announce, pushed
        now = datetime.now(LISBON)
        imap_id = entry.data[CONF_IMAP_ENTRY]
        imap_entry = hass.config_entries.async_get_entry(imap_id)
        mailbox = imap_entry.title if imap_entry else "IMAP"
        _issue(hass, f"imap_not_loaded:{entry.entry_id}",
               imap_entry is not None and imap_entry.state is not ConfigEntryState.LOADED,
               mailbox=mailbox)
        try:
            server, port, username, password = imap_login(hass, imap_id)
            fetched = await hass.async_add_executor_job(
                fetch_new_messages, server, port, username, password,
                (now - lookback).date(), set(receipts), state["uidvalidity"],
            )
        except MailAuthError as err:
            stats["last_error"] = scrub(str(err))
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key=err.key,
                translation_placeholders={"mailbox": mailbox},
            ) from err
        except MailError as err:
            stats["last_error"] = scrub(str(err))
            raise UpdateFailed(str(err)) from err

        before = state["uidvalidity"]
        reset, known_invoices = reset_for_uidvalidity(state, fetched.uidvalidity)
        if reset:
            stats["uidvalidity_resets"] += 1
            _LOGGER.info("IMAP UIDVALIDITY changed: reading the last %s days again", lookback.days)
        fresh: list[dict[str, Any]] = []
        for uid, raw in fetched.messages.items():
            try:
                receipt = await hass.async_add_executor_job(parse_message, raw)
            except Exception:  # noqa: BLE001 - one odd PDF must not stop the rest
                stats["parse_failures_total"] += 1
                gave_up = record_failure(receipts, failures, uid)
                _LOGGER.warning(
                    "Could not read Continente invoice (IMAP UID %s), %s", uid,
                    "giving up" if gave_up else f"will retry (attempt {failures[uid]} of {MAX_PARSE_RETRIES})",
                    exc_info=True,
                )
                continue
            failures.pop(uid, None)
            receipts[uid] = receipt
            if receipt is None:
                _LOGGER.debug("Continente email UID %s has no receipt total", uid)
            elif receipt.get("invoice") not in known_invoices:
                fresh.append(receipt)
        changed = prune(receipts, fetched.in_window) | prune(failures, fetched.in_window)
        changed |= bool(fetched.messages) or state["uidvalidity"] != before

        parsed = [r for r in receipts.values() if r]
        if merge_daily(state["daily"], parsed, (now - lookback).date()):
            changed = True
        if state["installed"] is None:
            state["installed"] = now.date().isoformat()
            changed = True
        if changed:
            await store.async_save(encode_store(state))

        if state["daily"] and state["daily"] != pushed:
            try:
                async_add_external_statistics(
                    hass,
                    StatisticMetaData(
                        has_sum=True, mean_type=StatisticMeanType.NONE, name="Cartão Continente spend",
                        source=DOMAIN, statistic_id=sid, unit_class=None, unit_of_measurement="EUR",
                    ),
                    build_points(state["daily"]),
                )
                pushed = dict(state["daily"])
            except Exception:  # noqa: BLE001 - statistics must never break the sensors
                _LOGGER.warning("Could not import the spend statistic", exc_info=True)

        last_day = max(map(date.fromisoformat, state["daily"]), default=None)
        _issue(hass, f"no_receipts:{entry.entry_id}",
               no_receipts_for(last_day, date.fromisoformat(state["installed"]), now.date(), NO_RECEIPT_DAYS),
               days=str(NO_RECEIPT_DAYS))

        stats.update(
            last_error=None, last_success=now.isoformat(), last_uid_count=len(fetched.in_window),
            receipts=len(parsed), not_receipts=len(receipts) - len(parsed), pending_retry=len(failures),
        )
        data = summarize(parsed, now)
        data["new_receipts"] = fresh if announce else []
        announce = True
        return data

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        config_entry=entry,
        name=DOMAIN,
        update_method=update,
        update_interval=interval,
    )
    coordinator.stats = stats  # read by diagnostics
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ContinenteConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ContinenteConfigEntry) -> None:
    for name in ("imap_not_loaded", "no_receipts"):
        ir.async_delete_issue(hass, DOMAIN, f"{name}:{entry.entry_id}")

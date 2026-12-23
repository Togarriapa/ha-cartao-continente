"""Set up Cartão Continente by picking the IMAP mailbox that receives the e-invoices."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
)

from . import imap_login
from .const import (
    CONF_IMAP_ENTRY,
    CONF_LOOKBACK_DAYS,
    CONF_POLL_MINUTES,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_POLL_MINUTES,
    DOMAIN,
)
from .invoices import MailAuthError, MailError, fetch_new_messages


class ContinenteConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ContinenteOptionsFlow:
        return ContinenteOptionsFlow()

    async def _pick(
        self, step_id: str, user_input: dict[str, Any] | None, entry: ConfigEntry | None
    ) -> ConfigFlowResult:
        """Mailbox form shared by setup, reauth and reconfigure."""
        mailboxes = {e.entry_id: e.title for e in self.hass.config_entries.async_entries("imap")}
        if not mailboxes:
            return self.async_abort(reason="no_imap")
        errors: dict[str, str] = {}
        if user_input is not None:
            entry_id = user_input[CONF_IMAP_ENTRY]
            if entry is None:
                await self.async_set_unique_id(entry_id)
                self._abort_if_unique_id_configured()
            try:
                # Log in and search today only: proves the mailbox works without fetching much.
                await self.hass.async_add_executor_job(
                    fetch_new_messages, *imap_login(self.hass, entry_id), date.today(), set()
                )
            except MailAuthError:
                errors["base"] = "invalid_auth"
            except MailError:
                errors["base"] = "cannot_connect"
            else:
                if entry is None:
                    return self.async_create_entry(title="Cartão Continente", data=user_input)
                # unique_id stays: the entity unique_ids are built from it.
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input,
                    reason="reauth_successful" if step_id == "reauth_confirm" else "reconfigure_successful",
                )
        current = entry.data[CONF_IMAP_ENTRY] if entry else None
        key = vol.Required(CONF_IMAP_ENTRY, default=current) if current in mailboxes else vol.Required(CONF_IMAP_ENTRY)
        schema = vol.Schema({
            key: SelectSelector(SelectSelectorConfig(
                options=[{"value": k, "label": v} for k, v in mailboxes.items()]
            )),
        })
        return self.async_show_form(
            step_id=step_id, data_schema=schema, errors=errors,
            description_placeholders={"mailbox": mailboxes.get(current, "?")},
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._pick("user", user_input, None)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        # The login lives in the IMAP integration: fix it there, then confirm (or pick another mailbox).
        return await self._pick("reauth_confirm", user_input, self._get_reauth_entry())

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._pick("reconfigure", user_input, self._get_reconfigure_entry())


class ContinenteOptionsFlow(OptionsFlowWithReload):
    """Lookback window and poll interval; the entry reloads when they change."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={k: int(v) for k, v in user_input.items()})
        options = self.config_entry.options
        schema = vol.Schema({
            vol.Required(CONF_LOOKBACK_DAYS, default=options.get(CONF_LOOKBACK_DAYS, DEFAULT_LOOKBACK_DAYS)):
                NumberSelector(NumberSelectorConfig(
                    min=7, max=365, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="d")),
            vol.Required(CONF_POLL_MINUTES, default=options.get(CONF_POLL_MINUTES, DEFAULT_POLL_MINUTES)):
                NumberSelector(NumberSelectorConfig(
                    min=5, max=1440, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="min")),
        })
        return self.async_show_form(step_id="init", data_schema=schema)

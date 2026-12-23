"""Set up Cartão Continente by picking the IMAP mailbox that receives the e-invoices."""

from __future__ import annotations

from datetime import date
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig

from . import imap_login
from .const import CONF_IMAP_ENTRY, DOMAIN
from .invoices import MailError, fetch_new_messages


class ContinenteConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        mailboxes = {e.entry_id: e.title for e in self.hass.config_entries.async_entries("imap")}
        if not mailboxes:
            return self.async_abort(reason="no_imap")
        errors: dict[str, str] = {}
        if user_input is not None:
            entry_id = user_input[CONF_IMAP_ENTRY]
            await self.async_set_unique_id(entry_id)
            self._abort_if_unique_id_configured()
            try:
                # Log in and search today only: proves the mailbox works without fetching much.
                await self.hass.async_add_executor_job(
                    fetch_new_messages, *imap_login(self.hass, entry_id), date.today(), set()
                )
            except MailError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(title="Cartão Continente", data=user_input)
        schema = vol.Schema({
            vol.Required(CONF_IMAP_ENTRY): SelectSelector(SelectSelectorConfig(
                options=[{"value": k, "label": v} for k, v in mailboxes.items()]
            )),
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

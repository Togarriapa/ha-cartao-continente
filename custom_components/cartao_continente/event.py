"""Cartão Continente event: fires once for each receipt read for the first time."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ContinenteConfigEntry
from .const import DOMAIN
from .invoices import cap_items


async def async_setup_entry(
    hass: HomeAssistant, entry: ContinenteConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([ContinenteReceiptEvent(entry)])


class ContinenteReceiptEvent(CoordinatorEntity, EventEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "receipt"
    _attr_event_types = ["new_receipt"]
    _unrecorded_attributes = frozenset({"items", "payments"})  # keep the recorder small

    def __init__(self, entry: ContinenteConfigEntry) -> None:
        super().__init__(entry.runtime_data)
        self._attr_unique_id = f"{entry.unique_id}_receipt"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id)},
            name="Cartão Continente",
            manufacturer="Continente",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._announce()  # receipts that arrived while HA was down, read by the first refresh

    @callback
    def _handle_coordinator_update(self) -> None:
        self._announce()

    def _announce(self) -> None:
        # Listeners also run after a failed refresh with the old data: announce each batch once.
        if self.coordinator.data is getattr(self, "_last_data", None):
            return
        self._last_data = self.coordinator.data
        for r in self.coordinator.data["new_receipts"]:
            attrs = {
                "store": r.get("store"),
                "total": r.get("total"),
                "earned": r.get("earned"),
                "balance": r.get("balance"),
                "date": r["time"].isoformat() if r.get("time") else None,
                "items": cap_items(r.get("items")) or None,
                "payments": r.get("payments") or None,
            }
            self._trigger_event("new_receipt", {k: v for k, v in attrs.items() if v is not None})
        self.async_write_ha_state()

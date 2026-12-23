"""Cartão Continente sensors: balance, earnings, last purchase and this month's spend."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ContinenteConfigEntry
from .const import DOMAIN
from .invoices import cap_items


@dataclass(frozen=True, kw_only=True)
class ContinenteSensorDescription(SensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    last_reset_fn: Callable[[dict[str, Any]], datetime] | None = None


def _last_receipt_attrs(d: dict[str, Any]) -> dict[str, Any]:
    r = d["last_receipt"]
    items = r.get("items") or []
    return {
        "store": r.get("store"),
        "time": r["time"].isoformat() if r.get("time") else None,
        "total": r.get("total"),
        "items": cap_items(items),
        "items_total": len(items),  # may exceed the items listed (capped)
        "payments": r.get("payments") or [],
    } if r else {}


SENSORS = (
    ContinenteSensorDescription(
        key="balance",
        translation_key="balance",
        # monetary can't be a measurement; a plain EUR measurement keeps min/max/mean history
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="EUR",
        value_fn=lambda d: d["balance"],
        attrs_fn=lambda d: {"as_of": d["balance_as_of"]},
    ),
    ContinenteSensorDescription(
        key="total_earned",
        translation_key="total_earned",
        # all-time and cumulative; monetary only allows state_class total, so no device class
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement="EUR",
        value_fn=lambda d: d["total_earned"],
    ),
    ContinenteSensorDescription(
        key="last_purchase",
        translation_key="last_purchase",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="EUR",
        value_fn=lambda d: d["last_total"],
        attrs_fn=lambda d: {k: v for k, v in d["last"].items() if k != "time"},
    ),
    ContinenteSensorDescription(
        key="last_purchase_time",
        translation_key="last_purchase_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: d["last"].get("time"),
    ),
    ContinenteSensorDescription(
        key="month_spent",
        translation_key="month_spent",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="EUR",
        last_reset_fn=lambda d: d["month_start"],
        value_fn=lambda d: d["month_spent"],
        attrs_fn=lambda d: {"month": d["month"], "purchases": d["month_purchases"]},
    ),
    ContinenteSensorDescription(
        key="last_receipt",
        translation_key="last_receipt",
        value_fn=lambda d: len(d["last_receipt"]["items"]) if "items" in d["last_receipt"] else None,
        attrs_fn=_last_receipt_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ContinenteConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities(ContinenteSensor(entry, desc) for desc in SENSORS)


class ContinenteSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    entity_description: ContinenteSensorDescription
    _unrecorded_attributes = frozenset({"items", "payments"})  # keep the recorder small

    def __init__(self, entry: ContinenteConfigEntry, description: ContinenteSensorDescription) -> None:
        super().__init__(entry.runtime_data)
        self.entity_description = description
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id)},
            name="Cartão Continente",
            manufacturer="Continente",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def last_reset(self) -> datetime | None:
        fn = self.entity_description.last_reset_fn
        return fn(self.coordinator.data) if fn else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        fn = self.entity_description.attrs_fn
        return fn(self.coordinator.data) if fn else None

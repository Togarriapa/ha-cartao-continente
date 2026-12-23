"""Cartão Continente sensors: balance, earnings, last purchase and this month's spend."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ContinenteConfigEntry
from .const import DOMAIN


@dataclass(frozen=True, kw_only=True)
class ContinenteSensorDescription(SensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None


SENSORS = (
    ContinenteSensorDescription(
        key="balance",
        translation_key="balance",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="EUR",
        value_fn=lambda d: d["balance"],
        attrs_fn=lambda d: {"as_of": d["balance_as_of"]},
    ),
    ContinenteSensorDescription(
        key="total_earned",
        translation_key="total_earned",
        device_class=SensorDeviceClass.MONETARY,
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
        native_unit_of_measurement="EUR",
        value_fn=lambda d: d["month_spent"],
        attrs_fn=lambda d: {"month": d["month"], "purchases": d["month_purchases"]},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ContinenteConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities(ContinenteSensor(entry, desc) for desc in SENSORS)


class ContinenteSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    entity_description: ContinenteSensorDescription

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
    def extra_state_attributes(self) -> dict[str, Any] | None:
        fn = self.entity_description.attrs_fn
        return fn(self.coordinator.data) if fn else None

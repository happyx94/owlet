"""Support for Owlet binary sensors."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import OwletCoordinator
from .entity import OwletBaseEntity
from .recovery import away_blocker, recovery_mode
from .snooze import alert_snoozed


@dataclass(kw_only=True)
class OwletBinarySensorEntityDescription(BinarySensorEntityDescription):
    """Represent the owlet binary sensor entity description."""

    available_during_charging: bool


SENSORS: tuple[OwletBinarySensorEntityDescription, ...] = (
    OwletBinarySensorEntityDescription(
        key="charging",
        translation_key="charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
        available_during_charging=True,
    ),
    OwletBinarySensorEntityDescription(
        key="high_heart_rate_alert",
        translation_key="high_hr_alrt",
        device_class=BinarySensorDeviceClass.SOUND,
        available_during_charging=True,
    ),
    OwletBinarySensorEntityDescription(
        key="low_heart_rate_alert",
        translation_key="low_hr_alrt",
        device_class=BinarySensorDeviceClass.SOUND,
        available_during_charging=True,
    ),
    OwletBinarySensorEntityDescription(
        key="high_oxygen_alert",
        translation_key="high_ox_alrt",
        device_class=BinarySensorDeviceClass.SOUND,
        available_during_charging=True,
    ),
    OwletBinarySensorEntityDescription(
        key="low_oxygen_alert",
        translation_key="low_ox_alrt",
        device_class=BinarySensorDeviceClass.SOUND,
        available_during_charging=True,
    ),
    OwletBinarySensorEntityDescription(
        key="critical_oxygen_alert",
        translation_key="crit_ox_alrt",
        device_class=BinarySensorDeviceClass.SOUND,
        available_during_charging=True,
    ),
    OwletBinarySensorEntityDescription(
        key="low_battery_alert",
        translation_key="low_batt_alrt",
        device_class=BinarySensorDeviceClass.SOUND,
        available_during_charging=True,
    ),
    OwletBinarySensorEntityDescription(
        key="critical_battery_alert",
        translation_key="crit_batt_alrt",
        device_class=BinarySensorDeviceClass.SOUND,
        available_during_charging=True,
    ),
    OwletBinarySensorEntityDescription(
        key="lost_power_alert",
        translation_key="lost_pwr_alrt",
        device_class=BinarySensorDeviceClass.SOUND,
        available_during_charging=True,
    ),
    OwletBinarySensorEntityDescription(
        key="sock_disconnected",
        translation_key="sock_discon_alrt",
        device_class=BinarySensorDeviceClass.SOUND,
        available_during_charging=True,
    ),
    OwletBinarySensorEntityDescription(
        key="sock_off",
        translation_key="sock_off",
        device_class=BinarySensorDeviceClass.POWER,
        available_during_charging=True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the owlet sensors from config entry."""

    coordinators: OwletCoordinator = hass.data[DOMAIN][config_entry.entry_id].values()

    sensors = []
    for coordinator in coordinators:
        sensors.extend([
            OwletBinarySensor(coordinator, sensor)
            for sensor in SENSORS
            if sensor.key in coordinator.sock.properties
        ])

        if OwletAwakeSensor.entity_description.key in coordinator.sock.properties:
            sensors.append(OwletAwakeSensor(coordinator))
        if coordinator.sock.version == 3:
            sensors.append(OwletRecoverySensor(coordinator))
            sensors.append(OwletSnoozeSensor(coordinator))

    async_add_entities(sensors)


class OwletBinarySensor(OwletBaseEntity, BinarySensorEntity):
    """Representation of an Owlet binary sensor."""

    def __init__(
        self,
        coordinator: OwletCoordinator,
        description: OwletBinarySensorEntityDescription,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{self.sock.serial}-{description.key}"

    @property
    def is_on(self) -> bool:
        """Return true if the binary sensor is on."""

        return self.sock.properties.get(self.entity_description.key)


class OwletRecoverySensor(OwletBinarySensor):
    """Expose observed state only, never the state requested by a command."""

    entity_description = OwletBinarySensorEntityDescription(
        key="recovery_mode",
        translation_key="recovery_mode",
        icon="mdi:restart",
        available_during_charging=False,
    )

    def __init__(self, coordinator: OwletCoordinator) -> None:
        super().__init__(coordinator, self.entity_description)

    @property
    def available(self) -> bool:
        return self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        return recovery_mode(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        blocker = away_blocker(self.coordinator)
        return {"away_blocked_by": blocker} if blocker else {}


class OwletSnoozeSensor(OwletBinarySensor):
    """Show the base's reported pause, not a local timer."""

    entity_description = OwletBinarySensorEntityDescription(
        key="alert_snoozed",
        translation_key="alert_snoozed",
        icon="mdi:bell-sleep",
        available_during_charging=False,
    )

    def __init__(self, coordinator: OwletCoordinator) -> None:
        super().__init__(coordinator, self.entity_description)

    @property
    def available(self) -> bool:
        return self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        return alert_snoozed(self.coordinator)


class OwletAwakeSensor(OwletBinarySensor):
    """Representation of an Owlet sleep sensor."""

    entity_description = OwletBinarySensorEntityDescription(
        key="sleep_state",
        translation_key="awake",
        icon="mdi:sleep",
        available_during_charging=False,
    )

    def __init__(
        self,
        coordinator: OwletCoordinator,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, self.entity_description)

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        state = self.sock.properties.get(self.entity_description.key)
        return state == 1 if state in (1, 8, 15) else None

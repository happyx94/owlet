"""Support for Owlet switches."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pyowletapi.sock import Sock

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import OwletCoordinator
from .entity import OwletBaseEntity
from .recovery import AwayRequest

SCAN_INTERVAL = timedelta(seconds=5)
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class OwletSwitchEntityDescription(SwitchEntityDescription):
    """Describes Owlet switch entity."""

    turn_on_fn: Callable[[Sock], Callable[[bool], Coroutine[Any, Any, None]]]
    turn_off_fn: Callable[[Sock], Callable[[bool], Coroutine[Any, Any, None]]]
    available_during_charging: bool


SWITCHES: tuple[OwletSwitchEntityDescription, ...] = (
    OwletSwitchEntityDescription(
        key="base_station_on",
        translation_key="base_on",
        turn_on_fn=lambda sock: (lambda state: sock.control_base_station(state)),
        turn_off_fn=lambda sock: (lambda state: sock.control_base_station(state)),
        available_during_charging=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Owlet switch based on a config entry."""
    coordinators: OwletCoordinator = hass.data[DOMAIN][config_entry.entry_id].values()

    switches = []
    for coordinator in coordinators:
        switches.extend([OwletBaseSwitch(coordinator, switch) for switch in SWITCHES])
    async_add_entities(switches)


class OwletBaseSwitch(OwletBaseEntity, SwitchEntity):
    """Defines a Owlet switch."""

    entity_description: OwletSwitchEntityDescription

    def __init__(
        self,
        coordinator: OwletCoordinator,
        description: OwletSwitchEntityDescription,
    ) -> None:
        """Initialize owlet switch platform."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{self.sock.serial}-{description.key}"
        self._attr_is_on = False
        self._away: AwayRequest | None = None
        self._away_status: str | None = None

    @property
    def is_on(self) -> bool:
        """Return if switch is on or off."""
        return self.sock.properties.get(self.entity_description.key)

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {"away_request": self._away_status} if self._away_status else {}

    @callback
    def _handle_coordinator_update(self) -> None:
        if not self._away and (self.is_on or self.sock.properties.get("charging")):
            self._away_status = None
        super()._handle_coordinator_update()

    async def async_start_away(self) -> None:
        """An explicit action; ordinary switch changes never start Away."""
        if self._away:
            raise ServiceValidationError("An Away request is already in progress.")
        self._away = AwayRequest(self.coordinator)
        self._away_status = "pending"
        try:
            self.async_write_ha_state()
            await self._away.run()
            self._away_status = "confirmed"
        finally:
            self._away = None
            if self._away_status == "pending":
                self._away_status = "unconfirmed"
            if self.hass is not None:
                self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        if self._away:
            self._away.cancel()
        await super().async_will_remove_from_hass()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on the switch."""
        if self._away:
            self._away.cancel()
        await self.entity_description.turn_on_fn(self.sock)(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the switch."""
        if self._away:
            self._away.cancel()
        await self.entity_description.turn_off_fn(self.sock)(False)

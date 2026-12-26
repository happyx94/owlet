"""Config flow for Owlet Smart Sock integration."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
from typing import Any

from aiohttp import ClientError
from pyowletapi.api import OwletAPI
from pyowletapi.exceptions import (
    OwletAuthenticationError,
    OwletConnectionError,
    OwletCredentialsError,
    OwletDevicesError,
    OwletEmailError,
    OwletPasswordError,
)
import voluptuous as vol

from homeassistant import config_entries, exceptions
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.const import (
    CONF_PASSWORD,
    CONF_REGION,
    CONF_SCAN_INTERVAL,
    CONF_USERNAME,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import EntitySelector, EntitySelectorConfig

from .const import (
    CONF_CRY_ENTITY,
    CONF_CRY_WINDOW,
    CRY_WINDOW_SECONDS,
    DOMAIN,
    MAX_CRY_WINDOW_SECONDS,
    POLLING_INTERVAL,
    SUPPORTED_VERSIONS,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_REGION): vol.In(["europe", "world"]),
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
    }
)


class OwletConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Owlet Smart Sock."""

    VERSION = 2
    reauth_entry: ConfigEntry | None = None

    def __init__(self) -> None:
        """Initialise config flow."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            owlet_api = OwletAPI(
                region=user_input[CONF_REGION],
                user=user_input[CONF_USERNAME],
                password=user_input[CONF_PASSWORD],
                session=async_get_clientsession(self.hass),
            )

            await self.async_set_unique_id(
                f"{user_input[CONF_REGION]}_{user_input[CONF_USERNAME].lower()}"
            )
            self._abort_if_unique_id_configured()

            try:
                async with asyncio.timeout(30):
                    await owlet_api.authenticate()
                    await owlet_api.get_devices(SUPPORTED_VERSIONS)

            except OwletDevicesError:
                errors["base"] = "no_devices"
            except OwletEmailError:
                errors[CONF_USERNAME] = "invalid_email"
            except OwletPasswordError:
                errors[CONF_PASSWORD] = "invalid_password"
            except (OwletCredentialsError, OwletAuthenticationError):
                errors["base"] = "invalid_credentials"
            except (OwletConnectionError, ClientError, TimeoutError):
                errors["base"] = "cannot_connect"
            except Exception as err:  # pylint: disable=broad-except
                _LOGGER.error("Unexpected Owlet login error (%s)", type(err).__name__)
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(
                    title=user_input[CONF_USERNAME],
                    data={
                        CONF_REGION: user_input[CONF_REGION],
                        CONF_USERNAME: user_input[CONF_USERNAME],
                        **owlet_api.tokens,
                    },
                    options={CONF_SCAN_INTERVAL: POLLING_INTERVAL},
                )

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_DATA_SCHEMA, errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowHandler:
        """Get the options flow for this handler."""
        return OptionsFlowHandler()

    async def async_step_reauth(
        self, user_input: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle reauth."""
        self.reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Dialog that informs the user that reauth is required."""
        assert self.reauth_entry is not None
        errors: dict[str, str] = {}

        if user_input is not None:
            entry_data = self.reauth_entry.data
            owlet_api = OwletAPI(
                entry_data[CONF_REGION],
                entry_data[CONF_USERNAME],
                user_input[CONF_PASSWORD],
                session=async_get_clientsession(self.hass),
            )
            try:
                async with asyncio.timeout(30):
                    await owlet_api.authenticate()
                    await owlet_api.get_devices(SUPPORTED_VERSIONS)
                self.hass.config_entries.async_update_entry(
                    self.reauth_entry, data={**entry_data, **owlet_api.tokens}
                )

                await self.hass.config_entries.async_reload(
                    self.reauth_entry.entry_id
                )

                return self.async_abort(reason="reauth_successful")

            except OwletPasswordError:
                errors[CONF_PASSWORD] = "invalid_password"
            except (OwletCredentialsError, OwletAuthenticationError, OwletEmailError):
                errors["base"] = "invalid_credentials"
            except OwletDevicesError:
                errors["base"] = "no_devices"
            except (OwletConnectionError, ClientError, TimeoutError):
                errors["base"] = "cannot_connect"
            except Exception as err:  # pylint: disable=broad-except
                _LOGGER.error("Unexpected Owlet reauthentication error (%s)", type(err).__name__)
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            errors=errors,
        )


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Handle a options flow for owlet."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle options flow."""
        if user_input is not None:
            data = dict(user_input)
            cry_entity = data.get(CONF_CRY_ENTITY)
            if isinstance(cry_entity, str) and cry_entity.strip():
                data[CONF_CRY_ENTITY] = cry_entity.strip()
            else:
                data.pop(CONF_CRY_ENTITY, None)
            return self.async_create_entry(title="", data=data)

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=self.config_entry.options.get(
                        CONF_SCAN_INTERVAL, POLLING_INTERVAL
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=5)),
                vol.Optional(CONF_CRY_ENTITY): EntitySelector(
                    EntitySelectorConfig(
                        domain=[
                            "binary_sensor",
                            "input_boolean",
                            "input_datetime",
                            "sensor",
                            "event",
                        ]
                    )
                ),
                vol.Optional(CONF_CRY_WINDOW): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=MAX_CRY_WINDOW_SECONDS)
                ),
            }
        )
        suggested: dict[str, Any] = {
            CONF_CRY_WINDOW: self.config_entry.options.get(
                CONF_CRY_WINDOW, CRY_WINDOW_SECONDS
            )
        }
        if current_cry := self.config_entry.options.get(CONF_CRY_ENTITY):
            suggested[CONF_CRY_ENTITY] = current_cry

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
        )


class InvalidAuth(exceptions.HomeAssistantError):
    """Error to indicate there is invalid auth."""

"""Config flow for the Oracle State Exporter integration."""

from __future__ import annotations

import hashlib
import logging
from typing import Any

import oracledb
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector

from .const import (
    ATTRIBUTE_POLICY_ALL,
    ATTRIBUTE_POLICY_NONE,
    ATTRIBUTE_POLICY_SAFE,
    CONF_ATTRIBUTE_POLICY,
    CONF_CONNECTION_MODE,
    CONF_DSN,
    CONF_EXCLUDE,
    CONF_INCLUDE,
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_WALLET_LOCATION,
    CONF_WALLET_PASSWORD,
    DOMAIN,
    MODE_MTLS,
    MODE_TLS,
)
from .db import test_connection

_LOGGER = logging.getLogger(__name__)


def _oracle_error_code(error: Exception) -> int | None:
    """Return a numeric driver code without exposing its message."""
    try:
        code = getattr(error.args[0], "code", None)
    except (IndexError, TypeError):
        return None
    return code if isinstance(code, int) else None


class OracleStateExporterConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle setup of the Oracle State Exporter integration."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Collect connection and export settings, then check connectivity."""
        errors: dict[str, str] = {}

        if user_input is not None:
            if (
                user_input[CONF_CONNECTION_MODE] == MODE_MTLS
                and not user_input.get(CONF_WALLET_LOCATION)
            ):
                errors[CONF_WALLET_LOCATION] = "required"
            else:
                dsn_key = hashlib.sha256(
                    user_input[CONF_DSN].strip().lower().encode("utf-8")
                ).hexdigest()
                await self.async_set_unique_id(dsn_key)
                self._abort_if_unique_id_configured()

                try:
                    await self.hass.async_add_executor_job(test_connection, user_input)
                except oracledb.Error as error:
                    code = _oracle_error_code(error)
                    if code == 1017:
                        errors["base"] = "invalid_auth"
                    elif code == 942:
                        errors["base"] = "schema_not_ready"
                    else:
                        errors["base"] = "cannot_connect"
                    _LOGGER.warning(
                        "Oracle connection check failed (%s)%s",
                        type(error).__name__,
                        f", ORA-{code:05d}" if code is not None else "",
                    )
                except (OSError, ValueError) as error:
                    errors["base"] = "cannot_connect"
                    _LOGGER.warning(
                        "Oracle connection check failed (%s)", type(error).__name__
                    )
                else:
                    return self.async_create_entry(
                        title="Oracle State Exporter", data=user_input
                    )

        schema = vol.Schema(
            {
                vol.Required(CONF_DSN): selector.TextSelector(),
                vol.Required(CONF_USERNAME): selector.TextSelector(),
                vol.Required(CONF_PASSWORD): selector.TextSelector(
                    selector.TextSelectorConfig(
                        type=selector.TextSelectorType.PASSWORD
                    )
                ),
                vol.Required(CONF_CONNECTION_MODE, default=MODE_TLS): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value=MODE_TLS, label="TLS (no wallet)"),
                            selector.SelectOptionDict(value=MODE_MTLS, label="mTLS (wallet)"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_WALLET_LOCATION, default=""): selector.TextSelector(),
                vol.Optional(CONF_WALLET_PASSWORD, default=""): selector.TextSelector(
                    selector.TextSelectorConfig(
                        type=selector.TextSelectorType.PASSWORD
                    )
                ),
                vol.Optional(CONF_INCLUDE, default=""): selector.TextSelector(),
                vol.Optional(CONF_EXCLUDE, default=""): selector.TextSelector(),
                vol.Required(
                    CONF_ATTRIBUTE_POLICY, default=ATTRIBUTE_POLICY_SAFE
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value=ATTRIBUTE_POLICY_SAFE, label="Safe analytics fields"
                            ),
                            selector.SelectOptionDict(
                                value=ATTRIBUTE_POLICY_NONE, label="No attributes"
                            ),
                            selector.SelectOptionDict(
                                value=ATTRIBUTE_POLICY_ALL, label="All attributes (opt in)"
                            ),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="user", data_schema=schema, errors=errors
        )

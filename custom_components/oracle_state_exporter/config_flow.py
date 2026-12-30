"""Config flow and options flow for the Oracle State Exporter integration."""

from __future__ import annotations

import hashlib
import logging
from typing import Any

import oracledb
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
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
    return code if isinstance(code, int) and code > 0 else None


def _oracle_error_label(error: Exception) -> str:
    """Return a safe error code label (ORA-XXXXX or DPY-XXXX), never the message."""
    code = _oracle_error_code(error)
    if code is not None:
        return f", ORA-{code:05d}"
    try:
        full_code = getattr(error.args[0], "full_code", None)
    except (IndexError, TypeError):
        return ""
    if isinstance(full_code, str) and full_code:
        return f", {full_code}"
    return ""


def _attribute_policy_selector() -> selector.SelectSelector:
    """Return the attribute policy dropdown selector."""
    return selector.SelectSelector(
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
    )


class OracleStateExporterConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle setup of the Oracle State Exporter integration."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return the options flow for updating filters and attribute policy."""
        return OracleStateExporterOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Collect connection and export settings, then check connectivity."""
        errors: dict[str, str] = {}

        if user_input is not None:
            cleaned = dict(user_input)
            cleaned[CONF_DSN] = cleaned[CONF_DSN].strip()
            cleaned[CONF_USERNAME] = cleaned[CONF_USERNAME].strip()
            if isinstance(cleaned.get(CONF_WALLET_LOCATION), str):
                cleaned[CONF_WALLET_LOCATION] = cleaned[CONF_WALLET_LOCATION].strip()

            if (
                cleaned[CONF_CONNECTION_MODE] == MODE_MTLS
                and not cleaned.get(CONF_WALLET_LOCATION)
            ):
                errors[CONF_WALLET_LOCATION] = "required"
            else:
                dsn_key = hashlib.sha256(
                    cleaned[CONF_DSN].lower().encode("utf-8")
                ).hexdigest()
                await self.async_set_unique_id(dsn_key)
                self._abort_if_unique_id_configured()

                try:
                    await self.hass.async_add_executor_job(test_connection, cleaned)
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
                        _oracle_error_label(error),
                    )
                except (OSError, ValueError) as error:
                    errors["base"] = "cannot_connect"
                    _LOGGER.warning(
                        "Oracle connection check failed (%s)", type(error).__name__
                    )
                else:
                    return self.async_create_entry(
                        title="Oracle State Exporter", data=cleaned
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
                vol.Optional(
                    CONF_WALLET_LOCATION, default="/config/oracle_wallet"
                ): selector.TextSelector(),
                vol.Optional(CONF_WALLET_PASSWORD, default=""): selector.TextSelector(
                    selector.TextSelectorConfig(
                        type=selector.TextSelectorType.PASSWORD
                    )
                ),
                vol.Optional(CONF_INCLUDE, default=""): selector.TextSelector(),
                vol.Optional(CONF_EXCLUDE, default=""): selector.TextSelector(),
                vol.Required(
                    CONF_ATTRIBUTE_POLICY, default=ATTRIBUTE_POLICY_SAFE
                ): _attribute_policy_selector(),
            }
        )
        return self.async_show_form(
            step_id="user", data_schema=schema, errors=errors
        )


class OracleStateExporterOptionsFlow(config_entries.OptionsFlow):
    """Handle editing export filters and attribute policy from the UI."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Show and save editable export options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = {**self.config_entry.data, **self.config_entry.options}
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_INCLUDE, default=current.get(CONF_INCLUDE, "")
                ): selector.TextSelector(),
                vol.Optional(
                    CONF_EXCLUDE, default=current.get(CONF_EXCLUDE, "")
                ): selector.TextSelector(),
                vol.Required(
                    CONF_ATTRIBUTE_POLICY,
                    default=current.get(CONF_ATTRIBUTE_POLICY, ATTRIBUTE_POLICY_SAFE),
                ): _attribute_policy_selector(),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)

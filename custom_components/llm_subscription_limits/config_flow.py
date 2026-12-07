"""Setup and reauthentication for subscription providers."""

import hashlib
import uuid

import probatio
from homeassistant import config_entries
from homeassistant.const import CONF_API_KEY, CONF_NAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .const import CONF_INSTANCE, CONF_KIND, CONF_PROVIDER, DOMAIN, KIND_SETTINGS, PROVIDER_GO

# probatio is the current schema library; fall back to a required field if this
# build has no Optional helper, so the module still imports on older versions.
try:  # pragma: no cover - depends on the running Home Assistant
    NAME_FIELD = probatio.Optional(CONF_NAME, default="OpenCode Go")
except AttributeError:  # pragma: no cover
    NAME_FIELD = probatio.Required(CONF_NAME)
from .providers.opencode_go import AuthenticationError, EntitlementError, OpenCodeGoClient, ProviderError


class SubscriptionFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure one OpenCode Go account. Several logins may coexist."""

    VERSION = 1

    async def _validate(self, user_input):
        try:
            await OpenCodeGoClient(async_get_clientsession(self.hass), user_input[CONF_API_KEY]).fetch()
        except AuthenticationError:
            return "invalid_auth"
        except EntitlementError:
            return "no_subscription"
        except ProviderError:
            return "cannot_connect"
        return None

    async def async_step_import(self, import_data=None):
        """Create the integration-wide settings entry automatically."""
        await self.async_set_unique_id(f"{DOMAIN}_settings")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title="LLM Subscription Limits",
            data={CONF_KIND: KIND_SETTINGS},
        )

    async def async_step_user(self, user_input=None):
        """Set up another Go login, named so the accounts stay distinguishable."""
        error = None
        if user_input is not None:
            key = user_input[CONF_API_KEY]
            # The same key twice would just duplicate one account's sensors.
            await self.async_set_unique_id(hashlib.sha256(key.encode()).hexdigest()[:16])
            self._abort_if_unique_id_configured()
            error = await self._validate(user_input)
            if not error:
                return self.async_create_entry(
                    title=user_input.get(CONF_NAME) or "OpenCode Go",
                    data={
                        CONF_PROVIDER: PROVIDER_GO,
                        CONF_API_KEY: key,
                        CONF_INSTANCE: uuid.uuid4().hex[:8],
                    },
                )
        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema({
                NAME_FIELD: TextSelector(),
                probatio.Required(CONF_API_KEY): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            }),
            errors={"base": error} if error else {},
        )

    async def async_step_reauth(self, entry_data):
        """Ask for a replacement key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Validate and replace the credential without changing entity identity."""
        error = None
        if user_input is not None:
            error = await self._validate(user_input)
            if not error:
                return self.async_update_reload_and_abort(
                    self._get_reauth_entry(), data_updates={CONF_API_KEY: user_input[CONF_API_KEY]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=probatio.Schema({
                probatio.Required(CONF_API_KEY): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
            }),
            errors={"base": error} if error else {},
        )

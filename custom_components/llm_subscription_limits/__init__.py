"""LLM subscription limits integration."""

from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_KIND,
    DATA_COORDINATORS,
    DATA_REFRESH_LISTENERS,
    DATA_SETTINGS,
    DOMAIN,
    KIND_SETTINGS,
)
from .coordinator import GoCoordinator
from .providers.opencode_go import OpenCodeGoClient
from .settings import Settings

PROVIDER_PLATFORMS = [Platform.SENSOR]
SETTINGS_PLATFORMS = [Platform.BUTTON, Platform.NUMBER, Platform.SENSOR]


async def async_setup(hass, config):
    """Make sure the single settings entry exists, before provider entries load."""
    entries = hass.config_entries.async_entries(DOMAIN)
    if not any(entry.data.get(CONF_KIND) == KIND_SETTINGS for entry in entries):
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_IMPORT}, data={}
            )
        )
    return True


def _is_settings(entry) -> bool:
    return entry.data.get(CONF_KIND) == KIND_SETTINGS


async def async_setup_entry(hass, entry):
    """Set up either the shared settings entry or one provider login."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    domain_data.setdefault(DATA_COORDINATORS, set())
    domain_data.setdefault(DATA_REFRESH_LISTENERS, [])

    settings = domain_data.get(DATA_SETTINGS)
    if settings is None:
        settings = Settings(hass)
        await settings.async_load()
        domain_data[DATA_SETTINGS] = settings

    if _is_settings(entry):
        # Owns only the integration-wide device: poll interval, refresh, timer.
        await hass.config_entries.async_forward_entry_setups(entry, SETTINGS_PLATFORMS)
        return True

    client = OpenCodeGoClient(async_get_clientsession(hass), entry.data[CONF_API_KEY])
    coordinator = GoCoordinator(hass, entry, client, settings.interval)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    domain_data[DATA_COORDINATORS].add(coordinator)

    def _interval_changed() -> None:
        # Assigning update_interval reschedules the next refresh.
        coordinator.update_interval = settings.interval

    def _notify_hub() -> None:
        # Hub entities exist once but must follow every provider entry.
        for callback in list(domain_data[DATA_REFRESH_LISTENERS]):
            callback()

    entry.async_on_unload(settings.async_add_listener(_interval_changed))
    entry.async_on_unload(coordinator.async_add_listener(_notify_hub))
    entry.async_on_unload(lambda: domain_data[DATA_COORDINATORS].discard(coordinator))

    await hass.config_entries.async_forward_entry_setups(entry, PROVIDER_PLATFORMS)
    return True


async def async_remove_config_entry_device(hass, config_entry, device_entry) -> bool:
    """Allow deleting a hub device only when nothing is attached to it.

    A settings device used to be created by a provider entry. When that stopped,
    the old device stayed behind with no entities; this lets it be removed while
    refusing to drop a device that is actually in use.
    """
    if device_entry.identifiers != {(DOMAIN, "hub")}:
        return False
    registry = er.async_get(hass)
    return not er.async_entries_for_device(registry, device_entry.id, include_disabled_entities=True)


async def async_unload_entry(hass, entry):
    """Unload one entry's platforms."""
    platforms = SETTINGS_PLATFORMS if _is_settings(entry) else PROVIDER_PLATFORMS
    return await hass.config_entries.async_unload_platforms(entry, platforms)

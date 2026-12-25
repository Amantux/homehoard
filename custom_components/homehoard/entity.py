from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo

from .const import CONF_ADDON_SLUG, DEFAULT_PORT, DOMAIN
from .helpers import build_base_url


def device_info(entry: ConfigEntry) -> DeviceInfo:
    """One device card grouping all HomeHoard entities from a config entry."""
    # Home Assistant rejects the whole entity when this URL has no scheme, and
    # discovery hands us a bare container name ("local-homehoard"). That name
    # does not resolve in the user's browser, so an add-on entry gets no link.
    url = None if entry.data.get(CONF_ADDON_SLUG) else build_base_url(
        entry.data.get("host", ""), entry.data.get("port", DEFAULT_PORT))
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="HomeHoard",
        manufacturer="HomeHoard",
        model="Home inventory",
        configuration_url=url,
    )

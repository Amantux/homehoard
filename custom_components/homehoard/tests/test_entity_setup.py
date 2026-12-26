"""Entities must actually register, however the entry's host was written.

Discovery stores the add-on's bare container name ("local-homehoard"). Home
Assistant refuses an entity whose device link has no scheme, so every sensor,
the calendar and the to-do list silently went missing for discovered installs
while tests that used "http://127.0.0.1" stayed green.
"""
import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homehoard.const import (
    CONF_ADDON_SLUG,
    CONF_HOST,
    CONF_PORT,
    CONF_TOKEN,
    DOMAIN,
)

SUMMARY = "http://local-homehoard:7745/api/v1/ha/summary"


@pytest.mark.parametrize("extra,link", [
    ({CONF_ADDON_SLUG: "local_homehoard"}, None),          # add-on: name is internal only
    ({}, "http://local-homehoard:7745"),                   # typed by hand, no scheme
])
async def test_a_bare_host_still_gets_its_entities(hass, aioclient_mock, extra, link):
    aioclient_mock.get(SUMMARY, json={"health": True, "restock": {"count": 0, "items": []}})
    entry = MockConfigEntry(domain=DOMAIN, data={
        CONF_HOST: "local-homehoard", CONF_PORT: 7745, CONF_TOKEN: "", **extra})
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    domains = {e.domain for e in er.async_entries_for_config_entry(
        er.async_get(hass), entry.entry_id)}
    assert {"sensor", "binary_sensor", "calendar", "todo"} <= domains
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, entry.entry_id)})
    assert device is not None and device.configuration_url == link

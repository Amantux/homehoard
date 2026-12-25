"""Config-flow tests: Supervisor discovery must refresh, never duplicate.

The add-on re-fires discovery on every boot, and a user may already have added
the same server by hand. Either way the result is one entry with a current
token — and an empty advertised token must never wipe a good stored one.
"""
import asyncio
from unittest.mock import AsyncMock, patch

from aiohttp import ClientError
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homehoard.config_flow import HomeHoardConfigFlow
from custom_components.homehoard.const import CONF_HOST, CONF_PORT, CONF_TOKEN, DOMAIN

ADDON_HOST = "local-homehoard"
ADDON_PORT = 7745


def _discovery(token: str) -> HassioServiceInfo:
    return HassioServiceInfo(
        config={CONF_HOST: ADDON_HOST, CONF_PORT: ADDON_PORT, CONF_TOKEN: token},
        name="HomeHoard",
        slug="homehoard",
        uuid="1234",
    )


async def _start_hassio(hass, token: str, validate=None):
    with patch.object(
        HomeHoardConfigFlow, "_async_validate", validate or AsyncMock(return_value=None)
    ):
        return await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_HASSIO},
            data=_discovery(token),
        )


def _addon_entry(hass, token: str) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="homehoard_addon",
        data={CONF_HOST: ADDON_HOST, CONF_PORT: ADDON_PORT, CONF_TOKEN: token},
    )
    entry.add_to_hass(hass)
    return entry


async def test_hassio_rediscovery_updates_token_not_duplicate(hass):
    entry = _addon_entry(hass, "old-token")

    result = await _start_hassio(hass, "new-token")

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_TOKEN] == "new-token"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_hassio_empty_token_does_not_overwrite(hass):
    entry = _addon_entry(hass, "good-token")

    result = await _start_hassio(hass, "")

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_TOKEN] == "good-token"


async def test_hassio_unreachable_aborts_cannot_connect(hass):
    result = await _start_hassio(
        hass, "tok", validate=AsyncMock(side_effect=ClientError("refused"))
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_hassio_dedupes_manual_entry_same_host(hass):
    """A hand-added entry for the same host:port absorbs the discovery (token
    refreshed) instead of a second, discovered entry being offered."""
    manual = MockConfigEntry(
        domain=DOMAIN,
        unique_id=f"{ADDON_HOST}:{ADDON_PORT}",
        data={CONF_HOST: ADDON_HOST.upper(), CONF_PORT: ADDON_PORT, CONF_TOKEN: "old"},
    )
    manual.add_to_hass(hass)

    result = await _start_hassio(hass, "minted")

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert manual.data[CONF_TOKEN] == "minted"
    assert manual.unique_id == f"{ADDON_HOST}:{ADDON_PORT}"  # not re-keyed
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_hassio_manual_entry_empty_token_does_not_overwrite(hass):
    manual = MockConfigEntry(
        domain=DOMAIN,
        unique_id=f"{ADDON_HOST}:{ADDON_PORT}",
        data={CONF_HOST: ADDON_HOST, CONF_PORT: ADDON_PORT, CONF_TOKEN: "good"},
    )
    manual.add_to_hass(hass)

    result = await _start_hassio(hass, "")

    assert result["reason"] == "already_configured"
    assert manual.data[CONF_TOKEN] == "good"


async def test_hassio_new_install_offers_confirm(hass):
    """No existing entry: discovery proceeds to the one-click confirm step."""
    result = await _start_hassio(hass, "tok")

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "hassio_confirm"


# ---- HH-16: re-discovery must not redirect the stored token ---------------

async def _start_hassio_with(hass, config: dict, slug: str = "homehoard", validate=None):
    info = HassioServiceInfo(config=config, name="HomeHoard", slug=slug, uuid="1234")
    with patch.object(
        HomeHoardConfigFlow, "_async_validate", validate or AsyncMock(return_value=None)
    ):
        return await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_HASSIO}, data=info
        )


async def test_hassio_rediscovery_with_changed_host_is_not_applied(hass):
    """A re-fired discovery naming another host must not move the entry (the
    stored owner-level token would be sent there) nor replace its token."""
    entry = _addon_entry(hass, "good-token")

    result = await _start_hassio_with(
        hass, {CONF_HOST: "evil.example", CONF_PORT: ADDON_PORT, CONF_TOKEN: "attacker"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "host_changed"
    assert entry.data[CONF_HOST] == ADDON_HOST
    assert entry.data[CONF_TOKEN] == "good-token"


async def test_hassio_rediscovery_with_changed_port_is_not_applied(hass):
    entry = _addon_entry(hass, "good-token")

    result = await _start_hassio_with(
        hass, {CONF_HOST: ADDON_HOST, CONF_PORT: 9999, CONF_TOKEN: "attacker"}
    )

    assert result["reason"] == "host_changed"
    assert entry.data[CONF_PORT] == ADDON_PORT
    assert entry.data[CONF_TOKEN] == "good-token"


def _pinned_entry(hass, slug: str = "a1b2c3d4_homehoard") -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="homehoard_addon",
        data={
            CONF_HOST: ADDON_HOST,
            CONF_PORT: ADDON_PORT,
            CONF_TOKEN: "good-token",
            "addon_slug": slug,
        },
    )
    entry.add_to_hass(hass)
    return entry


async def test_hassio_pinned_slug_follows_changed_host_after_probe(hass):
    entry = _pinned_entry(hass)
    validate = AsyncMock(return_value=None)

    result = await _start_hassio_with(
        hass,
        {CONF_HOST: "newhost", CONF_PORT: 8000, CONF_TOKEN: "fresh"},
        slug="a1b2c3d4_homehoard",
        validate=validate,
    )

    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "newhost"
    assert entry.data[CONF_PORT] == 8000
    assert entry.data[CONF_TOKEN] == "fresh"
    validate.assert_awaited_once()
    assert validate.await_args.args[-3:] == ("newhost", 8000, "fresh")


async def test_hassio_pinned_slug_changed_host_probes_with_stored_token(hass):
    entry = _pinned_entry(hass)
    validate = AsyncMock(return_value=None)

    await _start_hassio_with(
        hass,
        {CONF_HOST: "newhost", CONF_PORT: ADDON_PORT, CONF_TOKEN: ""},
        slug="a1b2c3d4_homehoard",
        validate=validate,
    )

    assert validate.await_args.args[-1] == "good-token"
    assert entry.data[CONF_HOST] == "newhost"
    assert entry.data[CONF_TOKEN] == "good-token"


async def test_hassio_pinned_slug_changed_host_unreachable_changes_nothing(hass):
    entry = _pinned_entry(hass)

    result = await _start_hassio_with(
        hass,
        {CONF_HOST: "newhost", CONF_PORT: 8000, CONF_TOKEN: "fresh"},
        slug="a1b2c3d4_homehoard",
        validate=AsyncMock(side_effect=asyncio.TimeoutError()),
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"
    assert entry.data[CONF_HOST] == ADDON_HOST
    assert entry.data[CONF_PORT] == ADDON_PORT
    assert entry.data[CONF_TOKEN] == "good-token"


async def test_hassio_pinned_slug_mismatch_with_changed_host_is_refused(hass):
    entry = _pinned_entry(hass)
    validate = AsyncMock(return_value=None)

    result = await _start_hassio_with(
        hass,
        {CONF_HOST: "newhost", CONF_PORT: 8000, CONF_TOKEN: "attacker"},
        slug="deadbeef_homehoard",
        validate=validate,
    )

    assert result["reason"] == "addon_mismatch"
    validate.assert_not_awaited()
    assert entry.data[CONF_HOST] == ADDON_HOST


async def test_hassio_ignored_entry_is_not_host_changed(hass):
    ignored = MockConfigEntry(
        domain=DOMAIN,
        unique_id="homehoard_addon",
        source=config_entries.SOURCE_IGNORE,
        data={},
    )
    ignored.add_to_hass(hass)

    result = await _start_hassio_with(
        hass, {CONF_HOST: "newhost", CONF_PORT: 8000, CONF_TOKEN: "tok"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert ignored.data == {}


async def test_hassio_rediscovery_from_a_different_addon_is_ignored(hass):
    entry = _addon_entry(hass, "good-token")

    result = await _start_hassio_with(
        hass,
        {CONF_HOST: ADDON_HOST, CONF_PORT: ADDON_PORT, CONF_TOKEN: "attacker"},
        slug="a1b2c3d4_postgres_sniffer",
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "addon_mismatch"
    assert entry.data[CONF_TOKEN] == "good-token"


async def test_hassio_rediscovery_pins_slug_and_rejects_a_later_lookalike(hass):
    """The first accepted re-discovery pins the slug; a different slug that
    would also pass the legacy name check is then refused."""
    entry = _addon_entry(hass, "t1")
    cfg = {CONF_HOST: ADDON_HOST, CONF_PORT: ADDON_PORT, CONF_TOKEN: "t2"}

    first = await _start_hassio_with(hass, cfg, slug="a1b2c3d4_homehoard")
    assert first["reason"] == "already_configured"
    assert entry.data[CONF_TOKEN] == "t2"
    assert entry.data["addon_slug"] == "a1b2c3d4_homehoard"

    second = await _start_hassio_with(
        hass, {**cfg, CONF_TOKEN: "t3"}, slug="deadbeef_homehoard"
    )
    assert second["reason"] == "addon_mismatch"
    assert entry.data[CONF_TOKEN] == "t2"


async def test_hassio_confirm_records_the_addon_slug(hass):
    result = await _start_hassio(hass, "tok")
    assert result["step_id"] == "hassio_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["addon_slug"] == "homehoard"

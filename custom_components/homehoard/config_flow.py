from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import voluptuous as vol
from aiohttp import ClientError, ClientResponseError, ClientTimeout
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from .const import (
    CONF_ADDON_SLUG,
    CONF_HOST,
    CONF_PORT,
    CONF_TOKEN,
    CONF_UPDATE_INTERVAL,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DEFAULT_SUMMARY_PATH,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
)
from .helpers import build_url

_LOGGER = logging.getLogger(__name__)
_TIMEOUT = ClientTimeout(total=10)
# Slug of a legacy entry (set up before the slug was pinned): the add-on is
# `<repo hash>_homehoard` from the store, `local_homehoard` when installed
# locally, or plain `homehoard`.
_ADDON_SLUG_RE = re.compile(r"^(?:(?:[0-9a-f]{8}|local)_)?homehoard$")


class HomeHoardOptionsFlow(config_entries.OptionsFlow):
    """Tune the poll interval after setup."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        current = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_UPDATE_INTERVAL,
                        default=int(
                            current.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL)
                        ),
                    ): vol.All(int, vol.Range(min=30, max=3600)),
                }
            ),
        )


class HomeHoardConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Config flow for HomeHoard (manual + Supervisor discovery)."""

    VERSION = 1

    def __init__(self) -> None:
        self._hassio_discovery: HassioServiceInfo | None = None

    @staticmethod
    def async_get_options_flow(config_entry) -> HomeHoardOptionsFlow:
        return HomeHoardOptionsFlow()

    # ------------------------------------------------------------------
    # Supervisor discovery (add-on installed) — near-zero typing.
    # ------------------------------------------------------------------
    async def async_step_hassio(self, discovery_info: HassioServiceInfo) -> FlowResult:
        self._hassio_discovery = discovery_info
        await self.async_set_unique_id("homehoard_addon")

        host = discovery_info.config.get(CONF_HOST, DEFAULT_HOST)
        port = int(discovery_info.config.get(CONF_PORT, DEFAULT_PORT))
        # The add-on advertises a long-lived API key so the integration is
        # authenticated on the direct (non-ingress) REST path — works whether
        # or not disable_auth is set on the add-on.
        token = str(discovery_info.config.get(CONF_TOKEN, "") or "")
        # Re-discovery of an existing entry updates ONLY the token, and only
        # when the announcement comes from the add-on this entry was set up
        # with and still points at the stored host and port. Applying a changed
        # host/port would hand the stored (owner-level) token to whatever
        # answers there, so that case aborts without touching the entry.
        # The token is refreshed ONLY when the add-on actually advertised one:
        # the mint is best-effort, so a re-fired discovery can carry token=""
        # and overwriting a good stored CONF_TOKEN with "" would 401 the next
        # poll. An empty token still heals an entry that never had one, because
        # a missing key reads back as "" anyway.
        updates: dict[str, Any] = {CONF_ADDON_SLUG: discovery_info.slug}
        if token:
            updates[CONF_TOKEN] = token
        existing_entry = self.hass.config_entries.async_entry_for_domain_unique_id(
            self.handler, self.unique_id
        )
        # A user-ignored entry (source ignore, empty data) takes the normal
        # already-configured/ignored handling below.
        if (
            existing_entry is not None
            and existing_entry.source != config_entries.SOURCE_IGNORE
        ):
            pinned = existing_entry.data.get(CONF_ADDON_SLUG)
            slug_ok = (
                discovery_info.slug == pinned
                if pinned
                else bool(_ADDON_SLUG_RE.match(discovery_info.slug or ""))
            )
            if not slug_ok:
                _LOGGER.warning(
                    "Ignoring HomeHoard discovery from add-on %r: it does not match "
                    "the configured add-on", discovery_info.slug,
                )
                return self.async_abort(reason="addon_mismatch")
            stored = (
                str(existing_entry.data.get(CONF_HOST, "")).lower(),
                existing_entry.data.get(CONF_PORT),
            )
            if stored != (host.lower(), port):
                if not pinned or discovery_info.slug != pinned:
                    _LOGGER.warning(
                        "Ignoring HomeHoard discovery that moves the entry to %s:%s; "
                        "remove and re-add the integration to change its host",
                        host, port,
                    )
                    return self.async_abort(reason="host_changed")
                # Same Supervisor-attested add-on, new address (e.g. a rebuilt
                # container id): follow it, but only once it answers with the
                # advertised (or stored) token.
                try:
                    await self._async_validate(
                        host, port, token or str(existing_entry.data.get(CONF_TOKEN, "") or "")
                    )
                except (ClientError, asyncio.TimeoutError):
                    return self.async_abort(reason="cannot_connect")
                updates[CONF_HOST] = host
                updates[CONF_PORT] = port
        if existing_entry is not None and existing_entry.source == config_entries.SOURCE_IGNORE:
            updates = {}  # never write token/slug into a user-ignored entry
        self._abort_if_unique_id_configured(updates=updates)

        # A manual entry for the same server (unique_id "host:port", set in
        # async_step_user) would otherwise be duplicated by this discovered
        # one. Fold the discovery into it instead: refresh its token (same
        # empty-token rule as above) and abort. Its unique_id is left alone —
        # re-keying existing entries would need a migration. A manual entry
        # made by IP still won't match the advertised hostname; the confirm
        # step's text tells the user to remove it first.
        discovered = f"{host}:{port}".lower()
        for entry in self._async_current_entries(include_ignore=False):
            if entry.unique_id == self.unique_id:
                continue
            existing = f"{entry.data.get(CONF_HOST, '')}:{entry.data.get(CONF_PORT, '')}"
            if existing.lower() != discovered:
                continue
            # Reload only a running entry, as _abort_if_unique_id_configured does.
            if (
                token
                and self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_TOKEN: token}
                )
                and entry.state
                in (
                    config_entries.ConfigEntryState.LOADED,
                    config_entries.ConfigEntryState.SETUP_RETRY,
                )
            ):
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
            return self.async_abort(reason="already_configured")

        try:
            await self._async_validate(host, port, token)
        except (ClientError, asyncio.TimeoutError):
            return self.async_abort(reason="cannot_connect")
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        assert self._hassio_discovery is not None
        if user_input is not None:
            return self.async_create_entry(
                title="HomeHoard (add-on)",
                data={
                    CONF_HOST: self._hassio_discovery.config.get(CONF_HOST, DEFAULT_HOST),
                    CONF_PORT: int(
                        self._hassio_discovery.config.get(CONF_PORT, DEFAULT_PORT)
                    ),
                    CONF_TOKEN: str(self._hassio_discovery.config.get(CONF_TOKEN, "") or ""),
                    CONF_ADDON_SLUG: self._hassio_discovery.slug,
                },
            )
        self._set_confirm_only()
        return self.async_show_form(
            step_id="hassio_confirm",
            description_placeholders={"addon": "HomeHoard"},
        )

    # ------------------------------------------------------------------
    # Manual setup
    # ------------------------------------------------------------------
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input[CONF_HOST]).strip().rstrip("/")
            port = int(user_input[CONF_PORT])
            token = str(user_input.get(CONF_TOKEN, "")).strip()
            # Idempotent: adding the same host twice (or on top of the
            # auto-discovered add-on) just points at the existing entry.
            await self.async_set_unique_id(f"{host}:{port}".lower())
            self._abort_if_unique_id_configured()
            try:
                await self._async_validate(host, port, token)
            except ClientResponseError as exc:
                if exc.status in (401, 403):
                    # Auth is on and the token is missing/invalid.
                    errors["base"] = "invalid_auth"
                else:
                    _LOGGER.warning("HomeHoard returned %s", exc.status)
                    errors["base"] = "cannot_connect"
            except (ClientError, asyncio.TimeoutError) as exc:
                _LOGGER.warning("Cannot reach HomeHoard: %s", exc)
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title="HomeHoard",
                    data={CONF_HOST: host, CONF_PORT: port, CONF_TOKEN: token},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST, default=DEFAULT_HOST): str,
                    vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
                    vol.Optional(CONF_TOKEN, default=""): str,
                }
            ),
            errors=errors,
        )

    async def _async_validate(self, host: str, port: int, token: str = "") -> None:
        """Probe an authenticated endpoint so an auth-on server without a valid
        token fails here (401) instead of silently going unavailable later."""
        session = aiohttp_client.async_get_clientsession(self.hass)
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        url = build_url(host, port, DEFAULT_SUMMARY_PATH)
        async with session.get(url, headers=headers, timeout=_TIMEOUT) as response:
            response.raise_for_status()

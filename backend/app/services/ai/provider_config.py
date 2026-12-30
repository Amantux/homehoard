"""AI-provider config: instance-global DB overrides on top of the env/add-on defaults.

Unlike the companion myMeal app (per-group), HomeHoard's AI provider is instance
infrastructure — it drives outbound calls (URL/key) shared by everyone — so it is
stored in the **global** ``AppSetting`` store and edited only by the founding-owner
"instance admin" (see ``api/misc._instance_admin_or_403``).

Storage is per-provider namespaced (``<provider>_<field>``) so one vendor's secret
is never sent to another vendor's endpoint when you switch providers. The Ollama
keys keep their original names (``ollama_url``/``ollama_model``/``ollama_search_key``)
for back-compat with the first-shipped card.

A key goes only to the server (scheme, host, port) it was entered for, kept beside it
as ``<...>_api_key_server``. At another address it stays saved and is not sent. The
env / add-on key belongs to the env / add-on address in the same way.

Precedence (per field): non-empty DB override  >  env / add-on default.
"""
from __future__ import annotations

import logging
import os
from types import SimpleNamespace

import httpx

from ...settings import FIELDS_BY_NAME
from ..settings_store import get_overrides, set_values
from .openai_models import default_model, shutdown_notice

_LOGGER = logging.getLogger(__name__)

VALID_PROVIDERS = ("", "ollama", "ollama_cloud", "openai", "claude")
SECRET_KEYS = frozenset({"ollama_api_key", "openai_api_key", "claude_api_key",
                         "ollama_search_key", "ollama_cloud_api_key"})
# Ollama's hosted cloud runs at a fixed host; the user supplies only a key + model.
OLLAMA_CLOUD_HOST = "https://ollama.com"
UNKNOWN_SERVER = "another server"     # kept for a key whose server cannot be told


def _default(name: str):
    """A field's declared default — the settings registry is the one source."""
    return FIELDS_BY_NAME[name].default


def _base(config) -> dict:
    """Env/add-on defaults for every AI attribute, from the app config."""
    g = config.get
    return {
        "AI_PROVIDER": (g("AI_PROVIDER") or ""),
        "OLLAMA_HOST": (g("OLLAMA_URL") or "http://localhost:11434"),
        "OLLAMA_MODEL": (g("OLLAMA_MODEL") or _default("OLLAMA_MODEL")),
        "OLLAMA_API_KEY": (g("OLLAMA_API_KEY") or ""),
        "OPENAI_BASE_URL": (g("OPENAI_BASE_URL") or ""),
        "OPENAI_MODEL": (g("OPENAI_MODEL") or ""),
        "OPENAI_API_KEY": (g("OPENAI_API_KEY") or ""),
        "CLAUDE_MODEL": (g("CLAUDE_MODEL") or _default("CLAUDE_MODEL")),
        "ANTHROPIC_API_KEY": (g("ANTHROPIC_API_KEY") or ""),
        "AI_TIMEOUT_SECONDS": (g("AI_TIMEOUT_SECONDS") or 60),
        "OLLAMA_SEARCH_KEY": (g("OLLAMA_SEARCH_KEY") or ""),
        # Ollama Cloud — its own model + key, never the local Ollama's.
        "OLLAMA_CLOUD_MODEL": (g("OLLAMA_CLOUD_MODEL") or ""),
        "OLLAMA_CLOUD_API_KEY": (g("OLLAMA_CLOUD_API_KEY") or ""),
    }


def origin(url: str) -> str:
    """``scheme://host[:port]``, read the way the libraries that make the requests do. ""
    when it cannot be read. Never any userinfo."""
    try:
        u = httpx.URL((url or "").strip())
        host = u.raw_host.decode()
    except (httpx.InvalidURL, UnicodeError):
        return ""
    if u.scheme not in ("http", "https") or not host:
        return ""
    port = "" if u.port in (None, {"http": 80, "https": 443}[u.scheme]) else f":{u.port}"
    return f"{u.scheme}://{f'[{host}]' if ':' in host else host}{port}"


# provider -> (the attribute holding its server URL, the one holding its key,
# the stored key's name). Claude has no URL setting of ours.
_ENDPOINT = {"ollama": ("OLLAMA_HOST", "OLLAMA_API_KEY", "ollama_api_key"),
             "ollama_cloud": ("OLLAMA_CLOUD_HOST", "OLLAMA_CLOUD_API_KEY", "ollama_cloud_api_key"),
             "openai": ("OPENAI_BASE_URL", "OPENAI_API_KEY", "openai_api_key"),
             "claude": (None, "ANTHROPIC_API_KEY", "claude_api_key")}


def openai_url(eff) -> str:
    """With no URL in the settings the SDK reads OPENAI_BASE_URL, then asks OpenAI."""
    return (eff.OPENAI_BASE_URL or os.environ.get("OPENAI_BASE_URL")
            or "https://api.openai.com/v1")


def server_of(eff, provider=None) -> str:
    """The server that requests to ``provider`` (default: the active one) go to."""
    p = provider or eff.AI_PROVIDER
    if p == "openai":
        return origin(openai_url(eff))
    if p == "claude":       # the SDK reads this one
        return origin(os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com")
    return origin(getattr(eff, _ENDPOINT[p][0])) if p in _ENDPOINT else ""


def key_withheld(eff) -> bool:
    """There is a key for the active provider, but not for the server in use."""
    at = eff.KEY_SERVERS.get(eff.AI_PROVIDER)
    return bool(at) and server_of(eff) not in at


def _mark(key: str) -> str:
    """Enough to tell that a key was replaced. It is kept in the same table as the key."""
    return key[-6:]


def _key_server(over: dict, name: str) -> str:
    """The server a saved key is for, or "" when that is not known: also for a key that an
    earlier version (after a downgrade) put in the place of the one we noted it for."""
    server, _, mark = (over.get(f"{name}_server") or "").partition("\n")
    return server if mark == _mark(over.get(name) or "") else ""


def effective_settings(config, overrides, provider=None, base_url=None) -> SimpleNamespace:
    """Env-derived settings with non-empty global DB overrides layered on top.

    ``provider`` replaces the active one, and ``base_url`` its saved address ("" = the
    default). A provider's key is filled in only when it is for the resulting server;
    ``KEY_SERVERS`` says, per provider, which servers there are keys for.

    ``config`` is a Flask ``current_app.config`` (or any ``.get`` mapping);
    ``overrides`` is ``settings_store.get_overrides()`` (non-blank stored values).
    """
    base = _base(config)

    def pick(okey, default):
        v = (overrides.get(okey) or "").strip()
        return v if v else default

    ns = SimpleNamespace(**base)
    # "off" is an explicit disable that overrides an env-set provider; a truly
    # absent override falls back to the env default.
    raw_provider = overrides.get("ai_provider")
    if raw_provider == "off":
        ns.AI_PROVIDER = ""
    else:
        ns.AI_PROVIDER = (raw_provider or base["AI_PROVIDER"] or "").strip().lower()
    ns.OLLAMA_HOST = pick("ollama_url", base["OLLAMA_HOST"])
    ns.OLLAMA_MODEL = pick("ollama_model", base["OLLAMA_MODEL"])
    ns.OPENAI_BASE_URL = pick("openai_base_url", base["OPENAI_BASE_URL"])
    ns.OPENAI_MODEL = pick("openai_model", base["OPENAI_MODEL"])
    ns.CLAUDE_MODEL = pick("claude_model", base["CLAUDE_MODEL"])
    ns.OLLAMA_SEARCH_KEY = pick("ollama_search_key", base["OLLAMA_SEARCH_KEY"])
    # Ollama Cloud (ollama.com): fixed host, its own model + key (kept separate from
    # a local Ollama so switching between them never mixes credentials).
    ns.OLLAMA_CLOUD_HOST = OLLAMA_CLOUD_HOST
    ns.OLLAMA_CLOUD_MODEL = pick("ollama_cloud_model", base["OLLAMA_CLOUD_MODEL"])
    if provider:
        ns.AI_PROVIDER = provider.strip().lower()
    env = SimpleNamespace(**base, OLLAMA_CLOUD_HOST=OLLAMA_CLOUD_HOST)
    if base_url is not None and _ENDPOINT.get(ns.AI_PROVIDER, (None,))[0]:
        attr = _ENDPOINT[ns.AI_PROVIDER][0]
        setattr(ns, attr, base_url.strip() or getattr(env, attr))
    ns.KEY_SERVERS = {}
    for p, (_, attr, saved) in _ENDPOINT.items():
        keys = [((overrides.get(saved) or "").strip(), _key_server(overrides, saved)),
                (base[attr], server_of(env, p))]
        keys = [(key, at or UNKNOWN_SERVER) for key, at in keys if key]
        ns.KEY_SERVERS[p] = [at for _, at in keys]
        setattr(ns, attr, next((key for key, at in keys if at == server_of(ns, p)), ""))
    return ns


def effective(config=None) -> SimpleNamespace:
    """The current effective config in an app/request context."""
    from flask import current_app
    cfg = config if config is not None else current_app.config
    return effective_settings(cfg, get_overrides())


def effective_for(provider=None, model=None, config=None,
                  base_url=None, api_key=None, own_key=None) -> SimpleNamespace:
    """The effective config with a one-off override for a single run (e.g. a
    background job). ``model`` overrides only the chosen provider's model.

    ``base_url``/``api_key`` point that run at a DIFFERENT server — a local box
    doing the slow async work while chat stays on something faster. A saved key comes
    along only when it is for that server, and so does ``own_key``, a task's saved key
    given as (key, its server)."""
    from flask import current_app
    eff = effective_settings(config if config is not None else current_app.config,
                             get_overrides(), provider=provider, base_url=base_url or None)
    p = eff.AI_PROVIDER
    if model:
        attr = {"ollama": "OLLAMA_MODEL", "openai": "OPENAI_MODEL",
                "claude": "CLAUDE_MODEL", "ollama_cloud": "OLLAMA_CLOUD_MODEL"}.get(p)
        if attr:
            setattr(eff, attr, model.strip())
    if own_key and not api_key and p in _ENDPOINT:
        key, at = own_key
        eff.KEY_SERVERS[p].insert(0, at)
        if at == server_of(eff):
            api_key = key
    if api_key:
        _use_key(eff, api_key)
    return eff


def _use_key(eff, api_key) -> None:
    """A key for the server in use. Writes the attribute the SELECTED provider actually
    reads, so it can never land on the wrong provider's field."""
    if eff.AI_PROVIDER in _ENDPOINT:
        setattr(eff, _ENDPOINT[eff.AI_PROVIDER][1], api_key)
        eff.KEY_SERVERS[eff.AI_PROVIDER] = [server_of(eff)]


# --- async-job AI preference ---------------------------------------------
JOB_AREAS = ("enrich", "organize")


def job_override(kind: str) -> dict:
    """Stored async override for a background job: provider/model/base_url/api_key, and
    the server that key is for.

    ``enrich`` has its own preference; the organize jobs (``categorize`` /
    ``cluster``) share the ``organize`` one. Blank fields mean "same as chat".
    Without a provider that is chat's server and key too: Tools hides an address and a
    key left from before, and they are not used.
    """
    prefix = "enrich" if kind == "enrich" else "organize"
    over = get_overrides()
    return {
        "provider": over.get(f"{prefix}_provider") or None,
        "model": over.get(f"{prefix}_model") or None,
        "base_url": _job_url(over, prefix),
        "api_key": (over.get(f"{prefix}_api_key") or None) if over.get(f"{prefix}_provider") else None,
        "api_key_server": _key_server(over, f"{prefix}_api_key") or None,
    }


def _job_url(over: dict, area: str) -> str | None:
    """"Same as chat" is chat's server too: Tools hides an address left from before."""
    return (over.get(f"{area}_base_url") or None) if over.get(f"{area}_provider") else None


def job_key_servers(over: dict, area: str) -> list[str]:
    name = f"{area}_api_key"
    return [_key_server(over, name) or UNKNOWN_SERVER] if over.get(name) else []


# --- writes ---------------------------------------------------------------
def _key_pairs(name: str, key: str, eff) -> dict:
    """What to store for a key entered for the server of these settings."""
    server = f"{server_of(eff) or UNKNOWN_SERVER}\n{_mark(key)}" if key else ""
    return {name: key, f"{name}_server": server}


def job_key_pairs(config, over: dict, area: str, key: str) -> dict:
    """The same for a task's own key. ``over``: the overrides as they will be saved."""
    return _key_pairs(f"{area}_api_key", key, effective_settings(
        config, over, provider=over.get(f"{area}_provider") or None,
        base_url=_job_url(over, area)))


def bind_saved_keys(config) -> None:
    """At startup: a key saved before servers were kept belongs to the address in use."""
    over = get_overrides()
    pairs: dict[str, str] = {}
    for p, (_, _, name) in _ENDPOINT.items():
        if over.get(name) and not _key_server(over, name):
            pairs.update(_key_pairs(name, over[name],
                                    effective_settings(config, over, provider=p)))
    for area in JOB_AREAS:
        name = f"{area}_api_key"
        if over.get(name) and not _key_server(over, name):
            if over.get(f"{area}_provider"):
                pairs.update(job_key_pairs(config, over, area, over[name]))
            else:       # left from another choice, so not for chat's server
                left = origin(over.get(f"{area}_base_url", "")) or UNKNOWN_SERVER
                pairs[f"{name}_server"] = f"{left}\n{_mark(over[name])}"
    if pairs:
        set_values(pairs)


def _pkey(provider: str, field: str) -> str:
    # Ollama keeps its original (un-prefixed style) names for back-compat.
    if provider == "ollama":
        return {"base_url": "ollama_url", "model": "ollama_model",
                "api_key": "ollama_api_key"}[field]
    return f"{provider}_{field}"


def set_overrides(provider=None, base_url=None, model=None, api_key=None,
                  search_key=None, clear_api_key=False) -> None:
    """Upsert overrides for the ACTIVE provider (or ``provider`` if given).

    A field left None is untouched; base_url/model '' clears it (falls back to
    env); api_key is written only when non-empty (re-saving a form that never gets
    the key back won't wipe it) unless ``clear_api_key``. Selecting Disabled
    (provider '') stores the ``off`` sentinel so it overrides an env-set provider.
    ``search_key`` is the Ollama-cloud web-search key (enrichment), independent of
    the generation provider. A key is kept for the address that is saved with it.
    """
    from flask import current_app
    pairs: dict[str, str] = {}
    disabling = provider is not None and not provider.strip()
    if provider is not None:
        pairs["ai_provider"] = provider.strip() or "off"
    # Field writes belong to the provider being set (or the current active one).
    # When disabling we touch no per-provider fields — they stay put, unused.
    if disabling:
        target = ""
    else:
        stored = get_overrides().get("ai_provider") or ""
        target = (provider.strip() if provider is not None else "") or \
            ("" if stored == "off" else stored)
    if target in ("ollama", "ollama_cloud", "openai", "claude"):
        # claude and ollama_cloud have no editable base URL (hosted / pinned host).
        if base_url is not None and target not in ("claude", "ollama_cloud"):
            pairs[_pkey(target, "base_url")] = base_url.strip()
        if model is not None:
            pairs[_pkey(target, "model")] = model.strip()
        if clear_api_key or api_key:
            pairs.update(_key_pairs(
                _pkey(target, "api_key"), "" if clear_api_key else api_key,
                effective_settings(current_app.config, {**get_overrides(), **pairs},
                                   provider=target)))
    if search_key:
        pairs["ollama_search_key"] = search_key
    if pairs:
        set_values(pairs)


# --- reads for the UI -----------------------------------------------------
def openai_model(eff) -> str:
    """The chosen model, or the default of the server the settings point at."""
    return eff.OPENAI_MODEL or default_model(eff.OPENAI_BASE_URL)


def _active_view(eff) -> dict:
    p = eff.AI_PROVIDER
    if p == "ollama":
        return {"baseUrl": eff.OLLAMA_HOST, "model": eff.OLLAMA_MODEL,
                "apiKeySet": bool(eff.KEY_SERVERS[p])}
    if p == "ollama_cloud":
        return {"baseUrl": "", "model": eff.OLLAMA_CLOUD_MODEL,
                "apiKeySet": bool(eff.KEY_SERVERS[p])}
    if p == "openai":
        return {"baseUrl": eff.OPENAI_BASE_URL, "model": openai_model(eff),
                "apiKeySet": bool(eff.KEY_SERVERS[p])}
    if p == "claude":
        return {"baseUrl": "", "model": eff.CLAUDE_MODEL,
                "apiKeySet": bool(eff.KEY_SERVERS[p])}
    return {"baseUrl": "", "model": "", "apiKeySet": False}


def settings_view(config=None) -> dict:
    """Redacted, UI-facing view of the effective AI config. No secret values.

    The form compares ``connections`` with the address in it, to say when a key is not
    sent: per provider its saved address and model, the server in use, the one a cleared
    address leads to, and the servers there are keys for."""
    from flask import current_app
    cfg = config if config is not None else current_app.config
    over = get_overrides()
    eff = effective_settings(cfg, over)
    view = _active_view(eff)
    return {"provider": eff.AI_PROVIDER, **view,
            "modelNotice": (shutdown_notice(view["model"], view["baseUrl"])
                            if eff.AI_PROVIDER == "openai" else None),
            "connections": {p: {
                **{f: _active_view(SimpleNamespace(**{**vars(eff), "AI_PROVIDER": p}))[f]
                   for f in ("baseUrl", "model")},
                "server": server_of(eff, p),
                "defaultServer": server_of(effective_settings(cfg, over, provider=p, base_url="")),
                "keyServers": eff.KEY_SERVERS[p]} for p in _ENDPOINT},
            "validProviders": [p for p in VALID_PROVIDERS if p],
            "hasSearchKey": bool(eff.OLLAMA_SEARCH_KEY)}


def probe_config(config=None, provider=None, base_url=None, api_key=None) -> SimpleNamespace:
    """A throwaway effective config from the values in the form (not yet saved),
    for a model-list probe. Falls back to the saved/env effective config. An emptied
    address means the default server, as it does on Save."""
    from flask import current_app
    cfg = config if config is not None else current_app.config
    over = get_overrides()
    p = (provider or effective_settings(cfg, over).AI_PROVIDER or "").strip()
    # The host of ollama_cloud is pinned.
    eff = effective_settings(cfg, over, provider=p,
                             base_url=None if p == "ollama_cloud" else base_url)
    if api_key:             # typed now, for the address in the form
        _use_key(eff, api_key)
    return eff


def list_models(eff, timeout: float = 12.0) -> list[str]:
    """Query the active provider for its model list, for the UI picker.
    Best-effort; returns [] on any error (never raises into a request)."""
    import httpx

    from .url_guard import llm_url_ok

    p = eff.AI_PROVIDER
    # Resolve the base URL and validate it BEFORE constructing any HTTP client,
    # so an unsafe URL provably never reaches the network layer (and a test can
    # assert the request was never attempted). Validating at the point of USE
    # matters because a base URL from env / the add-on option never passes
    # through the /settings/ai guard. Loopback + private LAN stay allowed so a
    # self-hosted Ollama works; link-local (cloud metadata) does not.
    if p == "ollama":
        base_url = (eff.OLLAMA_HOST or "").rstrip("/")
    elif p == "ollama_cloud":
        base_url = (eff.OLLAMA_CLOUD_HOST or "").rstrip("/")
    elif p == "openai":
        base_url = openai_url(eff).rstrip("/")
    else:
        # claude has no list endpoint; the UI falls back to a free-text field.
        return []
    ok, err = llm_url_ok(base_url)
    if not ok:
        _LOGGER.warning("refusing to list models: %s", err)
        return []

    try:
        with httpx.Client(timeout=timeout) as c:
            if p == "ollama":
                h = {"Authorization": f"Bearer {eff.OLLAMA_API_KEY}"} if eff.OLLAMA_API_KEY else {}
                r = c.get(f"{base_url}/api/tags", headers=h)
                r.raise_for_status()
                return sorted(m.get("name", "") for m in r.json().get("models", []) if m.get("name"))
            if p == "ollama_cloud":
                h = {"Authorization": f"Bearer {eff.OLLAMA_CLOUD_API_KEY}"} if eff.OLLAMA_CLOUD_API_KEY else {}
                r = c.get(f"{base_url}/api/tags", headers=h)
                r.raise_for_status()
                return sorted(m.get("name", "") for m in r.json().get("models", []) if m.get("name"))
            h = {"Authorization": f"Bearer {eff.OPENAI_API_KEY}"} if eff.OPENAI_API_KEY else {}
            r = c.get(f"{base_url}/models", headers=h)
            r.raise_for_status()
            return sorted(m.get("id", "") for m in r.json().get("data", []) if m.get("id"))
    except Exception:  # noqa: BLE001 - a model-picker failure must not 500
        return []

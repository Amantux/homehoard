"""Miscellaneous endpoints: status, currency, qrcode, actions, reporting, import/export."""
import io
import os
import socket
import tempfile
import time

from flask import Blueprint, Response, current_app, g, jsonify, request, send_file
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from ..auth import DEFAULT_EMAIL, current_group, login_required, no_api_key, owner_required
from ..extensions import db, limiter
from ..models import Group, Item, User
from ..logsafe import scrub
from ..services import thumbnails, trash, vault
from ..services.csv_io import (CsvImportError, export_items, import_items, preview_items,
                               sample_csv)
from ._validation import json_body

bp = Blueprint("misc", __name__)

CURRENCIES = [
    {"code": "usd", "name": "United States Dollar", "symbol": "$", "local": "en-US"},
    {"code": "eur", "name": "Euro", "symbol": "€", "local": "de-DE"},
    {"code": "gbp", "name": "British Pound", "symbol": "£", "local": "en-GB"},
    {"code": "jpy", "name": "Japanese Yen", "symbol": "¥", "local": "ja-JP"},
    {"code": "cad", "name": "Canadian Dollar", "symbol": "$", "local": "en-CA"},
    {"code": "aud", "name": "Australian Dollar", "symbol": "$", "local": "en-AU"},
    {"code": "chf", "name": "Swiss Franc", "symbol": "Fr", "local": "de-CH"},
    {"code": "inr", "name": "Indian Rupee", "symbol": "₹", "local": "en-IN"},
    {"code": "sek", "name": "Swedish Krona", "symbol": "kr", "local": "sv-SE"},
]


@bp.get("/changes")
@login_required
def change_cursor():
    """A cheap change CURSOR, not the data — the SPA polls this every ~12s.

    Background writers (MCP tools, HA service calls, the chat assistant) mutate
    the database without the browser knowing; polling the actual lists to find
    that out would be N requests per view. Instead: one aggregate over the hot
    tables' updated_at. Same cursor -> nothing changed; new cursor -> the client
    bumps dataVersion and every open useLoader view quiet-refreshes.

    Deliberately reveals nothing but "something changed" — no names, no counts —
    so it is safe alongside the vault (a hidden item's edit moves the cursor,
    but a timestamp is not contents).
    """
    from ..models import (Bin, Item, ItemHolding, Label, Location, MaintenanceEntry, Stocktake,
                          TrashEntry)
    gid = current_group().id
    parts = []
    for model in (Item, Bin, Location, Label, ItemHolding, Stocktake):
        parts.append(db.session.query(db.func.max(model.updated_at))
                     .filter(model.group_id == gid).scalar())
    # A delete leaves no row of its own to move the cursor.
    parts.append(db.session.query(db.func.max(TrashEntry.deleted_at))
                 .filter(TrashEntry.group_id == gid).scalar())
    # maintenance has no group_id — join through the item
    parts.append(db.session.query(db.func.max(MaintenanceEntry.updated_at))
                 .join(Item, Item.id == MaintenanceEntry.item_id)
                 .filter(Item.group_id == gid).scalar())
    latest = max((p for p in parts if p is not None), default=None)
    return jsonify({"cursor": latest.isoformat() if latest else ""})


@bp.get("/status")
def status():
    """Liveness: the process is up and serving. Cheap, no dependency access."""
    uri = current_app.config["SQLALCHEMY_DATABASE_URI"]
    return jsonify(
        {
            "health": True,
            "versions": ["v1"],
            "title": "HomeHoard",
            "message": "HomeHoard — homebox port running on Flask",
            # Storage backend in use — drives the "Migrate to PostgreSQL" action.
            "dbBackend": "sqlite" if uri.startswith("sqlite") else "postgresql",
        }
    )


@bp.get("/db/target")
@owner_required
def db_target():
    """Instance-admin only: the DB coordinates this instance runs on, so the operator
    can point the sibling add-ons (Edibl, myMeal) at the SAME PostgreSQL when they are
    deployed together. Username and password are STRIPPED — this never returns the
    full URL or any credential, only host/port/database (or just the backend for
    the built-in SQLite, which cannot be shared across apps)."""
    denied = _instance_admin_or_403()
    if denied:
        return denied
    from sqlalchemy.engine import make_url

    uri = current_app.config["SQLALCHEMY_DATABASE_URI"]
    try:
        u = make_url(uri)
    except Exception:  # noqa: BLE001 - never 500 on a malformed URI
        return jsonify({"backend": "unknown"})
    if (u.drivername or "").startswith("sqlite"):
        return jsonify({"backend": "sqlite"})
    return jsonify(
        {
            "backend": "postgresql",
            "host": u.host or "",
            "port": u.port or 5432,
            "database": u.database or "",
        }
    )


@bp.get("/ready")
def ready():
    """Readiness: dependencies are actually usable (DB reachable, data dir
    writable). Distinct from /status (liveness) so an orchestrator/healthcheck
    can tell 'process running' from 'able to serve requests'. Returns 503 when a
    dependency is down; body reports each check as ok/error (no internals)."""
    checks = {}
    ok = True

    started = time.monotonic()
    try:
        db.session.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:  # noqa: BLE001 - readiness must never leak a stack trace
        checks["database"] = "error"
        ok = False
    checks["dbLatencyMs"] = round((time.monotonic() - started) * 1000, 1)

    try:
        d = current_app.config["attachments_dir"]()
        # Unique probe file so concurrent readiness checks (2 workers) can't
        # race to remove a shared name. Still exercises write + free-space.
        fd, probe = tempfile.mkstemp(prefix=".readycheck-", dir=d)
        try:
            os.write(fd, b"ok")
        finally:
            os.close(fd)
            os.remove(probe)
        checks["storage"] = "ok"
    except Exception:  # noqa: BLE001
        checks["storage"] = "error"
        ok = False

    # Reported, but deliberately NOT part of `ok`: the REST API still serves
    # with the MCP sidecar down, and a failing healthcheck would restart the
    # whole container for it (the entrypoint already restarts MCP itself).
    settings = current_app.config["SETTINGS"]
    if not settings.MCP_ENABLED:
        checks["mcp"] = "disabled"
    else:
        try:
            with socket.create_connection(("127.0.0.1", settings.MCP_PORT), timeout=0.5):
                checks["mcp"] = "ok"
        except OSError:
            checks["mcp"] = "down"

    return jsonify({"ready": ok, "checks": checks}), (200 if ok else 503)


@bp.get("/diagnostics")
@login_required
def diagnostics():
    """Coarse, non-sensitive runtime facts for a user-initiated bug report.

    Login-gated so it doesn't reveal AI-configured state to anonymous callers, and
    deliberately returns only publishable facts — never secrets (API keys, provider
    base URLs, the DB URL) or any inventory content — because the report they seed
    becomes a PUBLIC GitHub issue."""
    uri = current_app.config["SQLALCHEMY_DATABASE_URI"]
    try:
        from ..services.ai import provider_config
        provider = provider_config.effective().AI_PROVIDER or "none"
    except Exception:  # noqa: BLE001 - diagnostics must never 500
        provider = "unknown"
    return jsonify(
        {
            "app": "HomeHoard",
            "dbBackend": "sqlite" if uri.startswith("sqlite") else "postgresql",
            "aiProvider": provider,
            "mcpEnabled": bool(current_app.config["MCP_ENABLED"]),
            "authDisabled": bool(current_app.config.get("DISABLE_AUTH")),
        }
    )


@bp.get("/mcp/status")
@owner_required
def mcp_status():
    """Whether the MCP sidecar is serving and, when it is not, WHY: the code the
    sidecar recorded when it refused to start, mapped to curated wording here
    (nothing from the sidecar's own text or any exception is returned)."""
    from .. import mcp_state
    settings = current_app.config["SETTINGS"]
    addon = bool(current_app.config["UNDER_SUPERVISOR"])
    out = {"enabled": bool(settings.MCP_ENABLED), "running": False, "addon": addon,
           # What the sidecar's guard enforces: a key on every request when
           # exposed externally or required, and a token whenever one is set.
           "keyRequired": bool(settings.mcp_key_required
                               or settings.MCP_EXPOSE_EXTERNAL
                               or settings.MCP_SERVER_TOKEN),
           "exposeExternal": bool(settings.MCP_EXPOSE_EXTERNAL), "refusal": None}
    if not out["enabled"]:
        return jsonify(out)
    try:
        with socket.create_connection(("127.0.0.1", settings.MCP_PORT), timeout=0.5):
            out["running"] = True
    except OSError:
        code = mcp_state.read_refusal(current_app.config["DATA_DIR"])
        if code is not None:
            out["refusal"] = mcp_state.describe(code, settings.MCP_PORT, addon=addon)
    return jsonify(out)


@bp.get("/settings/chat")
@login_required
def get_chat_settings():
    """The default for streaming chat responses. Any member can read it (the client
    also honours a per-browser override); only the instance admin sets it, as it is
    one value for every household."""
    from ..services.settings_store import get_overrides
    val = (get_overrides().get("chat_streaming") or "").strip().lower()
    return jsonify({"stream": val == "true"})


@bp.put("/settings/chat")
@owner_required
def put_chat_settings():
    denied = _instance_admin_or_403()
    if denied:
        return denied
    from ..services.settings_store import set_values
    data = json_body()
    stream = bool(data.get("stream"))
    set_values({"chat_streaming": "true" if stream else "false"})
    return jsonify({"stream": stream})


def _job_ai_view(o) -> dict:
    """UI view of the async-job AI settings. Never includes the API key value —
    only whether one is stored."""
    from ..services.ai.openai_models import shutdown_notice
    from ..services.ai.provider_config import effective_for, openai_model

    def notice(area):
        """About the model the job ends up with, also when the area leaves it blank. An
        area that is the same as chat has chat's own warning."""
        own = {f: o.get(f"{area}_{f}") for f in ("provider", "model", "base_url")}
        eff = effective_for(**own)
        if eff.AI_PROVIDER != "openai" or not any(own.values()):
            return None
        return shutdown_notice(openai_model(eff), eff.OPENAI_BASE_URL)

    return {area: {"provider": o.get(f"{area}_provider", ""),
                   "model": o.get(f"{area}_model", ""),
                   "modelNotice": notice(area),
                   "baseUrl": o.get(f"{area}_base_url", ""),
                   "apiKeySet": bool(o.get(f"{area}_api_key", ""))}
            for area in ("enrich", "organize")}


@bp.get("/settings/ai/jobs")
@owner_required
def get_ai_job_settings():
    """The async-job AI preference: a provider+model default for background work,
    separate from chat. `enrich` = enrichment jobs; `organize` = categorize +
    cluster. Blank provider = same as the chat provider. Instance-admin only."""
    denied = _instance_admin_or_403()
    if denied:
        return denied
    from ..services.settings_store import get_overrides
    return jsonify(_job_ai_view(get_overrides()))


@bp.put("/settings/ai/jobs")
@owner_required
def put_ai_job_settings():
    """Set the async-job AI preference. Body: {enrich:{provider,model},
    organize:{provider,model}}. A blank provider means 'same as chat'.
    Instance-admin only."""
    denied = _instance_admin_or_403()
    if denied:
        return denied
    from ..services.ai import provider_config
    from ..services.ai.url_guard import llm_url_ok
    from ..services.settings_store import get_overrides, set_values

    data = json_body()
    pairs: dict[str, str] = {}
    for area in ("enrich", "organize"):
        blk = data.get(area)
        if not isinstance(blk, dict):
            continue
        if "provider" in blk:
            prov = str(blk.get("provider") or "")
            if prov and prov not in provider_config.VALID_PROVIDERS:
                return jsonify({"error": f"unknown provider '{prov}'"}), 422
            pairs[f"{area}_provider"] = prov
        if "model" in blk:
            pairs[f"{area}_model"] = str(blk.get("model") or "")[:100]
        if "baseUrl" in blk:
            url = str(blk.get("baseUrl") or "").strip()[:300]
            # Refused here as well as at the point of use: rejecting on save is
            # what makes the mistake visible while the user is looking at the
            # field, rather than days later in a failed job.
            if url:
                ok, err = llm_url_ok(url)
                if not ok:
                    return jsonify({"error": f"{area}: {err}"}), 422
            # The stored key was set for the stored server, and is never sent to
            # another (HH-10): a new address brings its own key, or clears it.
            stored = get_overrides()
            if (url.rstrip("/") != (stored.get(f"{area}_base_url") or "").strip().rstrip("/")
                    and stored.get(f"{area}_api_key")
                    and not blk.get("apiKey") and not blk.get("clearApiKey")):
                return jsonify({"error": f"{area}: you changed the server address. "
                                         "Enter the API key for the new server, or clear "
                                         "the saved key."}), 422
            pairs[f"{area}_base_url"] = url
        # Blank means "leave the stored key alone" — the form never receives it
        # back, so treating blank as a clear would wipe it on every save.
        if blk.get("clearApiKey"):
            pairs[f"{area}_api_key"] = ""
        elif blk.get("apiKey"):
            pairs[f"{area}_api_key"] = str(blk["apiKey"])
    if pairs:
        set_values(pairs)
    return jsonify(_job_ai_view(get_overrides()))


@bp.get("/currency")
def currency():
    return jsonify(CURRENCIES)


def _instance_admin_or_403():
    """The AI-provider config is instance-wide infrastructure — it overrides the HA
    add-on options and drives outbound calls (Ollama URL, hosted-search key) shared by
    every household. `owner_required` only proves ownership of the caller's OWN group,
    so it would let any self-registered household's owner repoint that shared backend
    (SSRF / cross-tenant leakage). Restrict to the founding household's owner, which
    in the normal single-household add-on is simply the owner.
    Returns a 403 response tuple when the caller isn't that admin, else None."""
    # Group ids are random UUIDs, so "founding" is the earliest-created group
    # (id as a stable tiebreaker), not the lexicographically-smallest id. Only a group
    # with an owner someone can be counts: with auth on nobody can sign in as the shared
    # local user, and the entrypoint's integration token creates that user's group at
    # first boot, before anyone can register. Counting it, a default Docker install has
    # no admin at all.
    owned = (
        db.session.query(Group.id)
        .join(User, User.group_id == Group.id)
        .filter(User.is_owner.is_(True))
    )
    if not current_app.config["DISABLE_AUTH"]:
        owned = owned.filter(User.email != DEFAULT_EMAIL)
    founding = owned.order_by(Group.created_at.asc(), Group.id.asc()).first()
    if founding is None or g.current_user.group_id != founding[0]:
        return jsonify({"error": "instance admin privileges required"}), 403
    return None


@bp.get("/settings/ai")
@owner_required
def get_ai_settings():
    """Redacted view of the effective AI-provider config: active provider, its
    base URL / model, whether a key + the web-search key are set, and the provider
    list. No secret values. Instance-admin only."""
    denied = _instance_admin_or_403()
    if denied:
        return denied
    from ..services.ai import provider_config
    from ..services.ai.registry import list_providers

    return jsonify({**provider_config.settings_view(), "providers": list_providers()})


@bp.put("/settings/ai")
@owner_required
def put_ai_settings():
    """Set the AI-provider overrides (provider / base URL / model / API key) plus the
    Ollama web-search key. A blank API key is left unchanged (doesn't clobber a saved
    one). The base URL is SSRF-guarded. Instance-admin only."""
    denied = _instance_admin_or_403()
    if denied:
        return denied
    from ..services.ai import provider_config
    from ..services.ai.url_guard import llm_url_ok

    data = json_body()
    provider = data.get("provider")
    if provider is not None and str(provider) not in provider_config.VALID_PROVIDERS:
        return jsonify({"error": f"unknown provider '{provider}'"}), 422
    base_url = data.get("baseUrl")
    if base_url:
        ok, err = llm_url_ok(str(base_url))
        if not ok:
            return jsonify({"error": err}), 422
        # A key set for one server is never sent to another (HH-10): moving the URL
        # needs the new server's key in the same save.
        if not data.get("apiKey") and provider_config.new_endpoint_needs_key(
                str(provider) if provider is not None else None, str(base_url),
                clear_api_key=bool(data.get("clearApiKey"))):
            return jsonify({"error": "You changed the server address. HomeHoard sends the "
                                     "saved key only to the old server. Enter the key for "
                                     "the new server. If it needs no key, clear the saved "
                                     "key."}), 422
    provider_config.set_overrides(
        provider=str(provider) if provider is not None else None,
        base_url=str(base_url) if base_url is not None else None,
        model=str(data["model"]) if "model" in data else None,
        api_key=str(data["apiKey"]) if data.get("apiKey") else None,
        search_key=str(data["ollamaSearchKey"]) if data.get("ollamaSearchKey") else None,
        clear_api_key=bool(data.get("clearApiKey")),
    )
    from ..services.ai.registry import list_providers
    return jsonify({**provider_config.settings_view(), "providers": list_providers()})


@bp.get("/settings/ai/providers")
@owner_required
def get_ai_providers():
    """The provider list with availability + which is active. Instance-admin only."""
    denied = _instance_admin_or_403()
    if denied:
        return denied
    from ..services.ai.registry import list_providers
    return jsonify({"providers": list_providers()})


@bp.post("/settings/ai/models")
@owner_required
def probe_ai_models():
    """Live model list for the picker, using the values currently in the form
    (provider/base URL/key) — falls back to the saved/env config. Instance-admin only."""
    denied = _instance_admin_or_403()
    if denied:
        return denied
    from ..services.ai import provider_config
    from ..services.ai.url_guard import llm_url_ok

    data = request.get_json(silent=True) or {}
    base_url = data.get("baseUrl")
    if base_url:
        ok, err = llm_url_ok(str(base_url))
        if not ok:
            return jsonify({"error": err}), 422
    eff = provider_config.probe_config(
        provider=data.get("provider"), base_url=base_url, api_key=data.get("apiKey"))
    return jsonify({"models": provider_config.list_models(eff)})


@bp.get("/qrcode")
@login_required
def qrcode_gen():
    import qrcode

    data = request.args.get("data", "")
    if len(data) > 1024:  # bound CPU/image size (QR practical limit is ~3KB)
        return jsonify({"error": "The data is too long. Use 1024 characters or fewer."}), 422
    img = qrcode.make(data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png")


# --- Import / Export -----------------------------------------------------
@bp.get("/items/export")
@login_required
def export():
    csv_text = export_items(current_group().id)
    return Response(
        csv_text,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=homehoard.csv"},
    )


@bp.get("/items/import/sample")
@login_required
def import_sample():
    """A small file that shows the columns and imports as it is."""
    return Response(
        sample_csv(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=homehoard-sample.csv"},
    )


def _with_uploaded_csv(handle, status=200):
    """Run ``handle(group_id, text)`` on the uploaded CSV; every refusal is a 422."""
    file = request.files.get("csv") or request.files.get("file")
    if file:
        try:
            text = file.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            return jsonify({"error": "The file is not UTF-8 text. Save it as UTF-8 CSV, then try again."}), 422
    else:
        body = request.get_json(silent=True)
        text = body.get("data", "") if isinstance(body, dict) else ""
        if not isinstance(text, str):
            return jsonify({"error": "data must be a string"}), 422
    if not text:
        return jsonify({"error": "There is no CSV data to import."}), 422
    try:
        return jsonify(handle(current_group().id, text)), status
    except CsvImportError as exc:
        # CsvImportError messages are curated validation strings (see csv_io.py), safe
        # to return. They can quote the file's headers, hence scrub() for the log.
        current_app.logger.warning("CSV import validation failed: %s", scrub(exc))
        return jsonify({"error": str(exc), **exc.report}), 422


@bp.post("/items/import/preview")
@login_required
@limiter.limit("20 per minute")
def preview_import():
    """What POST /items/import would do with this file. Changes nothing."""
    return _with_uploaded_csv(preview_items)


@bp.post("/items/import")
@login_required
@limiter.limit("6 per minute")
def do_import():
    return _with_uploaded_csv(import_items, 201)


_UNDO_BATCH = 100


@bp.post("/items/import/undo")
@login_required
@limiter.limit("60 per minute")
def undo_import():
    """Move items of an import to the Trash: ``{"itemIds": [...]}``, as the import returned
    them, some at a time, so that a big one does not hold the database for long. One that
    is gone, or that this session may not see, is left out of ``moved`` without a word, as a
    DELETE of it would be a 404."""
    ids = json_body().get("itemIds")
    if (not isinstance(ids, list) or not 0 < len(ids) <= _UNDO_BATCH
            or not all(isinstance(i, str) for i in ids)):
        return jsonify({"error": f"Send itemIds with 1 to {_UNDO_BATCH} item IDs."}), 422
    moved, paths = 0, []
    for item_id in dict.fromkeys(ids):
        item = db.session.get(Item, item_id)
        if item is None or item.group_id != current_group().id or not vault.readable(item):
            continue
        done = trash.trash_item(item, g.current_user, make_room=False)
        if done:
            moved += 1
            paths += done[1]
    db.session.commit()
    thumbnails.unlink_files(paths)
    return jsonify({"moved": moved})


# --- Reporting -----------------------------------------------------------
@bp.get("/reporting/bill-of-materials")
@login_required
def bill_of_materials():
    csv_text = export_items(current_group().id)
    return Response(
        csv_text,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=bom.csv"},
    )


# --- Actions (maintenance/cleanup helpers) -------------------------------
@bp.post("/actions/ensure-asset-ids")
@login_required
def ensure_asset_ids():
    gid = current_group().id
    items = (
        vault.visible(db.session.query(Item))
        .filter_by(group_id=gid)
        .order_by(Item.created_at.asc())
        .all()
    )
    next_id = 1
    completed = 0
    # From every row: an id a hidden item holds can't be given out again.
    used = {a for (a,) in db.session.query(Item.asset_id).filter_by(group_id=gid) if a}
    for i in items:
        if not i.asset_id:
            while next_id in used:
                next_id += 1
            i.asset_id = next_id
            used.add(next_id)
            completed += 1
    try:
        db.session.commit()
    except IntegrityError:
        # A concurrent create grabbed one of these ids first (the partial unique
        # index caught it). Roll back and report a retryable conflict rather than 500.
        db.session.rollback()
        return jsonify({"error": "The asset IDs changed at the same time. Try again."}), 409
    return jsonify({"completed": completed})


@bp.post("/actions/ensure-import-refs")
@login_required
def ensure_import_refs():
    import uuid

    items = vault.visible(db.session.query(Item)).filter_by(group_id=current_group().id).all()
    completed = 0
    for i in items:
        if not i.import_ref:
            i.import_ref = uuid.uuid4().hex[:8]
            completed += 1
    db.session.commit()
    return jsonify({"completed": completed})


@bp.post("/actions/zero-item-time-fields")
@login_required
def zero_time_fields():
    items = vault.visible(db.session.query(Item)).filter_by(group_id=current_group().id).all()
    completed = 0
    for i in items:
        for attr in ("purchase_date", "sold_date", "warranty_expires",
                     "expires_on"):
            val = getattr(i, attr)
            if val and (val.hour or val.minute or val.second):
                setattr(i, attr, val.replace(hour=0, minute=0, second=0, microsecond=0))
                completed += 1
    db.session.commit()
    return jsonify({"completed": completed})


@bp.post("/actions/set-primary-photos")
@login_required
def set_primary_photos():
    items = vault.visible(db.session.query(Item)).filter_by(group_id=current_group().id).all()
    completed = 0
    for i in items:
        photos = [a for a in i.attachments if a.type == "photo"]
        if photos and not any(a.primary for a in photos):
            photos[0].primary = True
            completed += 1
    db.session.commit()
    return jsonify({"completed": completed})


@bp.post("/actions/generate-thumbnails")
@login_required
def generate_thumbnails():
    """Backfill photo thumbnails for photos uploaded before the pipeline existed.

    Idempotent: photos that already have a thumbnail are skipped, so re-running
    (or running concurrently with fresh uploads) is always safe.
    """
    from ..services import thumbnails

    return jsonify(thumbnails.backfill(current_group().id))


@bp.post("/actions/sweep-orphan-files")
@owner_required
@no_api_key
def sweep_orphan_files():
    """Remove uploaded files no Document row points at (left behind by item/bin
    deletes before those removed their files). Instance admin only: the attachments
    folder is shared by every household. Idempotent; a file that has a row is never
    touched."""
    denied = _instance_admin_or_403()
    if denied:
        return denied
    from ..services import thumbnails

    return jsonify(thumbnails.sweep_orphans(current_app.config["attachments_dir"]()))


# --- Assets --------------------------------------------------------------
@bp.get("/assets/<asset_id>")
@login_required
def get_by_asset(asset_id):
    from ..schemas.serializers import item_summary

    # Accept "000-001" or raw integer
    try:
        if "-" in asset_id:
            hi, lo = asset_id.split("-")
            num = int(hi) * 1000 + int(lo)
        else:
            num = int(asset_id)
    except ValueError:
        return jsonify({"error": "This asset ID is not valid."}), 422
    # Through the vault: asset ids are sequential, so an unfiltered lookup
    # would enumerate hidden items one id at a time while locked.
    items = (
        vault.visible(db.session.query(Item))
        .filter_by(group_id=current_group().id, asset_id=num)
        .all()
    )
    return jsonify(
        {"items": [item_summary(i) for i in items], "total": len(items)}
    )


def _whole_database_denied():
    """For the routes that hand over the whole database: every household's rows are in
    it, so `owner_required` isn't enough, and so are hidden rows, and a locked vault
    returns nothing. Returns a 403 response tuple unless the caller is the instance
    admin and this session is unlocked. A vault with a passphrase refuses while it is
    locked with or without something in it, as the difference would tell. Only
    their own vault counts: if another household's could stop this, anyone could turn
    off the operator's backup by registering."""
    denied = _instance_admin_or_403()
    if denied:
        return denied
    group = current_group()
    if vault.is_unlocked(group):
        return None
    if vault.configured(group):
        why = ("The vault is locked, and this copy would include any hidden items. Unlock the vault "
               "on the Items page, then try again. If you forgot the passphrase, Items > Reset vault "
               "deletes every hidden item and the passphrase.")
    elif vault.hidden_count(group.id):  # hidden before a passphrase was necessary
        why = ("This copy includes hidden items, so the vault must be unlocked. Set a vault "
               "passphrase on the Items page, unlock the vault, then try again.")
    else:
        return None
    return jsonify({"error": f"{why} A Home Assistant or scripts/backup.py backup still includes "
                             "everything."}), 403


@bp.post("/migrate/postgres")
@owner_required
@no_api_key
def migrate_postgres():
    """Copy the whole SQLite database into an EMPTY PostgreSQL target, then the
    operator sets HBOX_DATABASE_URL + restarts to run on it. Instance-admin only, and
    refused while the vault is locked (see GET /backup); never touches the SQLite source."""
    denied = _whole_database_denied()
    if denied:
        return denied
    from ..services.db_copy import (
        DbCopyError,
        TargetNotEmpty,
        migrate_sqlite_to_postgres,
    )

    source = current_app.config["SQLALCHEMY_DATABASE_URI"]
    if not source.startswith("sqlite"):
        return jsonify({"error": "HomeHoard already uses an external database."}), 400
    target = ((request.get_json(silent=True) or {}).get("targetUrl") or "").strip()
    if not target:
        return jsonify({"error": "Enter the URL of the target database."}), 400
    try:
        report = migrate_sqlite_to_postgres(source, target)
    except TargetNotEmpty as e:
        return jsonify({"error": str(e)}), 409
    except DbCopyError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:  # noqa: BLE001 — never hand driver text to the client
        # A connection error names the host and port it tried (an internal port probe
        # for anyone who can call this) and echoes the DSN. Log it redacted, answer fixed.
        from ..logging_setup import request_id_var
        from ..services.ai.base import safe_upstream_detail
        current_app.logger.warning("migrate/postgres failed: %s", safe_upstream_detail(e))
        return jsonify({"error": "The migration failed. HomeHoard could not connect to the "
                                 "target database or write to it. Check the URL and the "
                                 "credentials. Details are in the HomeHoard log.",
                        "requestId": request_id_var.get()}), 400
    report["next"] = ("The data was copied, without what is in the Trash. To use the new database, set "
                      "HBOX_DATABASE_URL to this Postgres URL and restart HomeHoard.")
    return jsonify(report)

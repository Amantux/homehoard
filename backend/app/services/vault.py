"""Vault mode: hidden items are invisible until this session is unlocked.

Two rules hold the feature together, and both exist because the failure is
SILENT — a hidden item that quietly shows up looks exactly like a working app.

1. **One chokepoint.** There are ~22 `query(Item)` sites across a dozen files.
   Every user-facing read goes through `visible()`; nothing filters `hidden` by
   hand. A read path that forgets is the whole feature failing, so the leak test
   enumerates surfaces rather than trusting review.

2. **Unlock is per CREDENTIAL, not per user or per household.** The presented
   Authorization value is fingerprinted (sha256, via the same `hash_token` used
   for API tokens), so unlocking in chat does not unlock another device, another
   member, or a machine token.

What this is NOT: encryption. Hidden rows sit in the database in plaintext, so
anyone with the DB file or a filesystem backup reads them regardless of lock
state, as does a household owner's signed-in session through GET /backup. This
gates the *application's* surfaces — browsing, searching, the agent — not the box.
"""
import json
import logging
from datetime import timedelta

from flask import g, has_request_context, request
from passlib.hash import bcrypt

from ..backup_guard import paused as _backup_paused, refuse_during_backup
from ..extensions import db
from ..models import Group, Item, VaultUnlock, hash_token, utcnow

_LOGGER = logging.getLogger("homehoard.vault")


def _now():
    """Naive UTC. `models.utcnow()` is timezone-AWARE, but the DateTime columns
    are naive, so a value read back from SQLite cannot be compared against it
    ("can't compare offset-naive and offset-aware datetimes"). The rest of the
    app compares in naive UTC for the same reason."""
    return utcnow().replace(tzinfo=None)

# An unlock you forget about is how this ends up permanently open. Long enough
# to be invisible in normal use, short enough that an abandoned session closes.
UNLOCK_TTL = timedelta(hours=12)

# bcrypt silently truncates past 72 bytes; bound the work like users.py does.
_MAX_PHRASE = 1024


def _credential():
    """The raw Authorization credential for this request, or None.

    Read from the header rather than any parsed identity: two logins by the same
    user are two sessions, which is exactly the granularity we promised."""
    if not has_request_context():
        return None
    raw = request.headers.get("Authorization") or ""
    raw = raw[7:] if raw.lower().startswith("bearer ") else raw
    return raw.strip() or None


def _fingerprint():
    # The EFFECTIVE credential: when REST honoured an MCP caller's relayed
    # acting key, auth.py stashes that key's hash here, so each MCP caller has
    # its own unlock instead of sharing the integration token's.
    if has_request_context() and getattr(g, "vault_credential", None):
        return g.vault_credential
    raw = _credential()
    return hash_token(raw) if raw else None


def configured(group) -> bool:
    """True when this household has a vault passphrase set."""
    return bool((group.vault_passphrase_hash or "").strip())


def set_passphrase(group, phrase: str) -> None:
    """Store the phrase as a bcrypt hash. The phrase itself is never persisted."""
    group.vault_passphrase_hash = bcrypt.hash(phrase[:_MAX_PHRASE])


def check_passphrase(group, phrase: str) -> bool:
    stored = (group.vault_passphrase_hash or "").strip()
    if not stored:
        return False
    try:
        return bcrypt.verify((phrase or "")[:_MAX_PHRASE], stored)
    except ValueError:
        return False


def unlock(group, user, phrase: str) -> bool:
    """Verify and open THIS session. Returns False without changing anything on
    a wrong phrase; the attempted value is never logged. The caller commits: a
    tool runs inside the chat turn's savepoint, and a commit there ends the turn."""
    if not check_passphrase(group, phrase):
        _LOGGER.info("vault unlock refused for group %s", group.id)
        return False
    fp = _fingerprint()
    if not fp:
        return False
    lock(group)  # replace any existing row for this credential
    db.session.add(VaultUnlock(
        group_id=group.id, user_id=getattr(user, "id", None),
        credential_fingerprint=fp, expires_at=_now() + UNLOCK_TTL))
    db.session.flush()
    g.__dict__.pop("_vault_unlocked", None)
    return True


def lock(group) -> int:
    """Close this session's unlock. Returns how many rows were cleared. The caller
    commits, as for `unlock`."""
    fp = _fingerprint()
    if not fp:
        return 0
    # Bulk Query.delete bypasses the before_flush backstop; check explicitly.
    refuse_during_backup()
    n = (db.session.query(VaultUnlock)
         .filter_by(group_id=group.id, credential_fingerprint=fp)
         .delete(synchronize_session=False))
    g.__dict__.pop("_vault_unlocked", None)
    return n


def clear(group) -> None:
    """Forget the passphrase and close every open unlock for this household.

    Used by the reset. Closing the unlocks matters: a session that was open
    BEFORE the reset would otherwise keep reporting an unlocked vault that no
    longer exists."""
    refuse_during_backup()  # the bulk delete below bypasses before_flush
    group.vault_passphrase_hash = ""
    db.session.query(VaultUnlock).filter_by(group_id=group.id).delete(
        synchronize_session=False)
    if has_request_context():
        g.__dict__.pop("_vault_unlocked", None)


def lock_all_for_user(user_id) -> int:
    """Close every unlock held by a user — called on logout, so a shared machine
    doesn't leave the vault open for the next person."""
    refuse_during_backup()  # the bulk delete below bypasses before_flush
    n = (db.session.query(VaultUnlock).filter_by(user_id=user_id)
         .delete(synchronize_session=False))
    db.session.commit()
    return n


def is_unlocked(group=None) -> bool:
    """Is THIS request's credential currently unlocked? Cached per request: it is
    consulted by nearly every query and must not cost a round-trip each time."""
    if has_request_context() and "_vault_unlocked" in g.__dict__:
        return g.__dict__["_vault_unlocked"]
    result = False
    fp = _fingerprint()
    # Always household-scoped: an unlock made in one group never opens another,
    # even for the same credential. The request's group wins; the explicit arg
    # is the fallback outside a login_required request.
    if has_request_context():
        group = getattr(g, "current_group", None) or group
    if fp and group is not None:
        q = db.session.query(VaultUnlock).filter_by(
            credential_fingerprint=fp, group_id=group.id)
        row = q.first()
        if row is not None:
            if row.expires_at and row.expires_at < _now():
                # Expired: clear it so `status` reports the truth — unless an HA
                # backup has writes paused: then it just reads as locked and a
                # later request deletes it (a read must never 503).
                if not _backup_paused():
                    db.session.delete(row)
                    db.session.commit()
            else:
                result = True
    if has_request_context():
        g.__dict__["_vault_unlocked"] = result
    return result


def visible(query, *, include_hidden=None):
    """EVERY user-facing read of items goes through here.

    Excludes hidden rows unless this session is unlocked. There is no bypass:
    listing or unhiding hidden items means unlocking first. `include_hidden`
    is accepted only so existing callers keep working; `True` no longer skips
    the vault (it means the same as None), `False` filters even when unlocked.

    Deliberately NOT applied to the `misc.py` maintenance routines
    (ensure_asset_ids, zero_time_fields, set_primary_photos): they repair data
    across every row and surface nothing to a user.
    """
    if include_hidden is not False and is_unlocked():
        return query
    return query.filter(Item.hidden.is_(False))


def readable(item) -> bool:
    """May this item be surfaced to the caller right now?

    For the by-ID fetches. A list endpoint filters with `visible()`, but
    `db.session.get(Item, id)` walks straight past it — and knowing an id is not
    authorisation: ids travel in old exports, QR tags and shared links. Callers
    abort 404, never 403: "this exists but is hidden" is itself the leak."""
    return item is not None and (not item.hidden or is_unlocked())


def never_hidden(query):
    """Unconditional exclusion — even while unlocked.

    For surfaces that OUTLIVE the session and leave the machine: push
    notifications, emails, webhooks. An unlock is a temporary state of one
    browser tab; a notification sitting on a phone or in a Slack channel is
    permanent and visible to whoever picks it up. So the digest never names a
    hidden item, whatever the sender's lock state."""
    return query.filter(Item.hidden.is_(False))


def readable_items(items):
    """Filter an already-loaded collection. The query-level `visible()` never
    sees a RELATIONSHIP traversal (bin.items, label.items, location.holdings),
    which is how a hidden item surfaced on the bin, label and location pages."""
    if is_unlocked():
        return list(items)
    return [i for i in items if i is not None and not i.hidden]


def readable_holdings(holdings):
    """Same, for holdings — filtered by the hidden state of the parent ITEM, so
    counts and price totals computed from them exclude it too."""
    if is_unlocked():
        return list(holdings)
    return [h for h in holdings if h.item is not None and not h.item.hidden]


def readable_tag(tag) -> bool:
    """May this QR tag be surfaced right now?

    A tag is a window onto its target. An ITEM tag carries that item's summary
    (name, description, asset id, price) and the label printed from it carries
    its name, so it follows the item's visibility. Bin and location tags are
    always readable: their serializers already drop the hidden items inside.
    Callers 404 or skip, never 403, exactly as for `readable`."""
    if tag.kind != "item" or tag.item is None:
        return True
    return readable(tag.item)


def readable_attachment(att) -> bool:
    """May this attachment's file or link be surfaced right now? It follows the item it
    hangs off, directly or through a maintenance entry. A bin's is always readable, as
    bins are never hidden."""
    item = att.item or (att.maintenance_entry.item if att.maintenance_entry else None)
    return item is None or readable(item)


def hidden_ids(gid) -> set:
    """The item ids this session may not see: every hidden one while locked, none once
    unlocked. For rows that name items by id without a relationship to filter."""
    if is_unlocked():
        return set()
    return {i for (i,) in db.session.query(Item.id)
            .filter(Item.group_id == gid, Item.hidden.is_(True))}


def about_hidden(suggestion, hidden) -> bool:
    """Does this AI suggestion name one of these item ids? A cluster holds its members
    in JSON, and its label and rationale were written about all of them."""
    ids = (json.loads(suggestion.payload) if suggestion.payload else {}).get("itemIds", [])
    return suggestion.item_id in hidden or not hidden.isdisjoint(ids)


def hidden_count(gid) -> int:
    """How many items are hidden — safe to report while locked (a count, not
    the contents), so the UI can show that a vault exists at all."""
    return (db.session.query(Item)
            .filter(Item.group_id == gid, Item.hidden.is_(True)).count())


def status(group) -> dict:
    return {
        "configured": configured(group),
        "locked": not is_unlocked(group),
        "hiddenCount": hidden_count(group.id),
    }


def group_for(gid):
    return db.session.get(Group, gid)

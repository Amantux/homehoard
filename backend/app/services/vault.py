"""Vault mode: hidden items are invisible until this session is unlocked.

Two rules hold the feature together, and both exist because the failure is
SILENT — a hidden item that quietly shows up looks exactly like a working app.

1. **One chokepoint.** There are ~22 `query(Item)` sites across a dozen files.
   Every user-facing read goes through `visible()`; nothing filters `hidden` by
   hand. A read path that forgets is the whole feature failing, so the leak test
   enumerates surfaces rather than trusting review.

2. **Unlock is per CREDENTIAL, not per household.** The presented Authorization
   value is fingerprinted (sha256, via the same `hash_token` used for API tokens),
   so unlocking in chat does not unlock another device, another member, or a
   machine token.

   A browser behind HA ingress or in open mode presents no credential, so there
   the fingerprint is of the user auth resolved. Behind ingress that is per HA user:
   their phone and laptop share an unlock, and a second HA user stays locked. (HA's
   `ingress_session` cookie does reach us, but the panel replaces it each time it
   opens, so an unlock tied to it would close whenever you came back.) In open mode
   with no ingress identity it is the one shared local user, so an unlock opens the
   vault for everyone reaching that port. With no resolved user there is no unlock.

What this is NOT: encryption. Hidden rows sit in the database in plaintext, so
anyone with the DB file or a filesystem backup reads them regardless of lock
state. This gates the *application's* surfaces — browsing, searching, the agent,
the in-app backup — not the box.
"""
import json
import logging
import os
from datetime import datetime, timedelta
from itertools import groupby
from types import SimpleNamespace

from flask import g, has_request_context, request
from passlib.hash import bcrypt

from ..auth import bcrypt_secret
from ..backup_guard import refuse_during_backup
from ..extensions import db
from ..models import (
    AiSuggestion, ChatSession, Document, Group, Item, QrTag, TrashEntry, VaultUnlock, hash_token,
    utcnow,
)
from . import thumbnails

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

# bcrypt reads only the first 72 bytes (bcrypt_secret cuts there); bound the work too.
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
    if raw:
        return hash_token(raw)
    # No header: use who auth resolved, never the X-Remote-User-* headers again, as
    # _ingress_user is what checks the peer. The colon can't appear in a JWT or an API
    # key, so this is no real token's hash, and presenting it as a Bearer is a 401.
    user = getattr(g, "_auth_user", None) if has_request_context() else None
    return hash_token(f"no-credential:{user.id}") if user else None


def configured(group) -> bool:
    """True when this household has a vault passphrase set."""
    return bool((group.vault_passphrase_hash or "").strip())


# What every surface that hides an item answers when there is no passphrase.
NO_PASSPHRASE = ("There is no vault passphrase, so HomeHoard did not hide the item. A "
                 "household owner must first set one: on the Items page, select "
                 "Set vault passphrase.")


def can_hide(group) -> bool:
    """May an item go into the vault? Only with a passphrase: without one nothing can
    unlock the vault, so the item would vanish from every list with no way back."""
    return group is not None and configured(group)


def set_passphrase(group, phrase: str) -> None:
    """Store the phrase as a bcrypt hash. The phrase itself is never persisted. Every open
    unlock closes, the caller's too: changing it is how an owner shuts out someone who has
    the old one, and there is no other way short of the reset."""
    refuse_during_backup()  # the bulk delete below bypasses before_flush
    group.vault_passphrase_hash = bcrypt.hash(bcrypt_secret(phrase[:_MAX_PHRASE]))
    db.session.query(VaultUnlock).filter_by(group_id=group.id).delete(
        synchronize_session=False)
    if has_request_context():
        g.__dict__.pop("_vault_unlocked", None)


def check_passphrase(group, phrase: str) -> bool:
    stored = (group.vault_passphrase_hash or "").strip()
    if not stored:
        return False
    try:
        return bcrypt.verify(bcrypt_secret((phrase or "")[:_MAX_PHRASE]), stored)
    except ValueError:
        return False


def unlock(group, user, phrase: str) -> bool:
    """Verify and open THIS session. Returns False without changing anything on
    a wrong phrase; the attempted value is never logged. The caller commits: a
    tool runs inside the chat turn's savepoint, and a commit there ends the turn."""
    from . import vault_attempts  # local: it imports models, like this module
    if not check_passphrase(group, phrase):
        _LOGGER.info("vault unlock refused for group %s", group.id)
        vault_attempts.record_failure(group.id, getattr(user, "id", None))
        return False
    fp = _fingerprint()
    if not fp:
        return False
    vault_attempts.record_success(group.id, getattr(user, "id", None))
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


def _open_unlock(group):
    """This credential's live VaultUnlock, or None."""
    fp = _fingerprint()
    # Always household-scoped: an unlock made in one group never opens another,
    # even for the same credential. The request's group wins; the explicit arg
    # is the fallback outside a login_required request.
    if has_request_context():
        group = getattr(g, "current_group", None) or group
    if not fp or group is None:
        return None
    row = db.session.query(VaultUnlock).filter_by(
        credential_fingerprint=fp, group_id=group.id).first()
    # An expired row reads as locked, and the next unlock or lock removes it. Removing
    # it here would commit whatever the request had staged, halfway through.
    return None if row is None or (row.expires_at and row.expires_at < _now()) else row


def is_unlocked(group=None) -> bool:
    """Is THIS request's credential currently unlocked? Cached per request: it is
    consulted by nearly every query and must not cost a round-trip each time."""
    if has_request_context() and "_vault_unlocked" in g.__dict__:
        return g.__dict__["_vault_unlocked"]
    result = _open_unlock(group) is not None
    if has_request_context():
        g.__dict__["_vault_unlocked"] = result
    return result


def visible(query, *, include_hidden=None):
    """EVERY user-facing read of items goes through here.

    Excludes hidden rows unless this session is unlocked. There is no bypass:
    listing or unhiding hidden items means unlocking first. `include_hidden`
    is accepted only so existing callers keep working; `True` no longer skips
    the vault (it means the same as None), `False` filters even when unlocked.
    """
    if include_hidden is not False and is_unlocked():
        return query
    return query.filter(Item.hidden.is_(False))


def visible_trash(query):
    """`visible` for the Trash. An entry of a hidden item is as absent as the item was:
    from the list, the count, and a restore or delete by its id."""
    return query if is_unlocked() else query.filter(TrashEntry.hidden.is_(False))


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
    notifications, emails, webhooks. An unlock is temporary; a notification sitting
    on a phone or in a Slack channel is permanent and visible to whoever picks it
    up. So the digest never names a hidden item, whatever the sender's lock state."""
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


def readable_tags(gid, code) -> list:
    """The household's tags answering to a scanned code that may be surfaced right now,
    oldest first. Every question about who holds a code goes through here: the first tag
    found might be a hidden item's, and the code must then read as if it weren't there."""
    tags = (db.session.query(QrTag)
            .filter(QrTag.group_id == gid, db.or_(QrTag.token == code, QrTag.code == code))
            .order_by(QrTag.created_at, QrTag.id))
    return [t for t in tags if readable_tag(t)]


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


# ---- chat history ------------------------------------------------------------
# A transcript is the one place hidden names sit outside the items table: the assistant
# said them while the vault was open, or before the item was hidden, and any member can
# open any of the household's chats. It is also what the model reads back next turn, so
# a locked session that saw it could be told it by the assistant.
#
# Each turn is saved with a stamp, and a stamped turn is judged only by which items a
# tool returned to it, by id. Never by its words: "is there an Engagement Ring?" coming
# back as the placeholder would confirm the guess, whether the ring was hidden by then or
# is added next week, so what a locked session wrote comes back as written.
#
# A turn with no stamp is from before them. It can't say what it ran with, so while the
# vault is locked it is withheld whole, with something in the vault or not: the difference
# would tell. (With no passphrase there is no vault to lock, and only hidden items do it.)

# What a locked session reads in place of a line about a hidden item.
WITHHELD = "[Hidden while the vault is locked]"
# What a reset leaves in its place. Nothing can bring this one back.
SEALED = "[Removed when the vault was reset]"
# The stamp of a turn run with the vault open: even a reply naming nothing ("it's behind
# the panel") came from it.
OPEN_VAULT_TURN = {"tool": "vault_open"}
# The stamp of a turn run locked. Under "hidden" are the items the chat had already named
# that were hidden from it, which it can't be taken to have heard about.
_LOCKED_TURN = "vault_locked"
_STAMPS = (OPEN_VAULT_TURN["tool"], _LOCKED_TURN)
# What a reset leaves on a turn: none of what it was withheld for is left.
_AFTER_RESET = {"tool": _LOCKED_TURN, "hidden": []}
# A turn that tried a passphrase: the model hands it to this tool and the trace keeps it.
_PHRASE_TOOL = "unhide_items"
# What a stored tool result calls an item, and the tools whose results aren't items.
_ITEM_FIELDS = {"id", "name", "hidden", "item", "checkedOut", "checkedIn",
                "kept", "merged", "willDelete"}
_NOT_ITEM_TOOLS = {"list_locations", "list_labels"}


def turn_stamp(gid, messages=()) -> dict:
    """The stamp for a turn, taken as it starts, from the chat's messages so far: an item
    it hides itself was not kept from it, and its id is in the trace."""
    if is_unlocked():
        return OPEN_VAULT_TURN
    _, named = _vault_turns(messages, hidden_terms(gid), _any_item, _WITHHELD_MARKS)
    return {"tool": _LOCKED_TURN, "hidden": sorted(named)}


def served_trace(trace) -> list:
    """A stored trace as the API returns it. The stamps are bookkeeping, and one of them
    lists what is hidden."""
    return [t for t in trace if t.get("tool") not in _STAMPS]


def hidden_terms(gid) -> dict:
    """Every hidden item, as {id: (its name case-folded, when it was made)}. A blank name
    is allowed, and matches nothing. Those in the Trash too: what a chat said about one
    must not become readable when it goes there, as it can come back."""
    rows = (db.session.query(Item.id, Item.name, Item.created_at)
            .filter(Item.group_id == gid, Item.hidden.is_(True)).all())
    rows += [(i.id, i.name, i.created_at) for i in _trashed_hidden(_hidden_trash(gid))]
    return {i: (name.strip().casefold(), made) for i, name, made in rows}


def _hidden_trash(gid) -> list:
    return db.session.query(TrashEntry).filter_by(group_id=gid, hidden=True).all()


def _trashed_hidden(entries) -> list:
    """The hidden items in the Trash, as far as the chat history needs to know them."""
    return [SimpleNamespace(id=e.target_id, name=e.name, created_at=datetime.fromisoformat(
                json.loads(e.payload)["item"]["created_at"])) for e in entries]


def locked_terms(gid):
    """`hidden_terms` for a locked session; None, nothing to withhold, for an unlocked one."""
    return None if is_unlocked() else hidden_terms(gid)


def _fields(value, keys):
    """The strings under these keys anywhere inside a stored tool result."""
    if isinstance(value, dict):
        for k, v in value.items():
            if k in keys and isinstance(v, str):
                yield v
            else:
                yield from _fields(v, keys)
    elif isinstance(value, list):
        for v in value:
            yield from _fields(v, keys)


def _any_item(items, lines, trace):
    """For reading a turn with no stamp: it may have run with the vault open and said
    anything. A false alarm costs a placeholder until someone unlocks, and with no word of
    it weighed, nothing it says is confirmed."""
    return set(items)


def _looked_up(items, lines, trace) -> set:
    """For overwriting, which nothing undoes: the items a tool returned to a turn with no
    stamp, by id or by exact name in a field that holds one, as these could return a name
    alone. "It will rain" mentions a hidden Will, "the Telescope Mount" a hidden Telescope,
    a location called Safe or a manufacturer called Apple is neither item, and nor is one
    made since."""
    returned = {s.strip().casefold() for t in trace if t.get("tool") not in _NOT_ITEM_TOOLS
                for s in _fields(t.get("result"), _ITEM_FIELDS)} - {""}
    return {i for i, (name, made) in items.items()
            if (i in returned or name in returned) and made <= lines[-1].created_at}


def _vault_turns(messages, items, unstamped, marks):
    """The turns about the vault, as lists of lines (a question and its answer share
    `position // 2`), and the items they named. `unstamped` says which items a turn with
    no stamp is about, and `marks` are tools that put a turn here whatever it names.

    Once a turn names an item the later ones go too, or "what's its serial?" and its
    answer would stay readable, and be read back to the model. Never an item kept from
    the turn, though: see the stamp above."""
    named, turns = set(), []
    for _, group in groupby(messages, key=lambda m: m.position // 2):
        lines = list(group)
        trace = [t for m in lines if m.tool_trace for t in json.loads(m.tool_trace)]
        stamps = [t for t in trace if t.get("tool") in _STAMPS]
        if stamps:
            found = {i for t in trace for i in _fields(t.get("result"), {"id"}) if i in items}
        else:
            found = unstamped(items, lines, trace)
        kept_from_it = {i for t in stamps for i in t.get("hidden", ())}
        about = (named | found) - kept_from_it
        named |= about
        if about or marks & {t.get("tool") for t in trace}:
            turns.append(lines)
    return turns, named


# While locked, withhold a turn run with the vault open too, even with nothing to name.
_WITHHELD_MARKS = {OPEN_VAULT_TURN["tool"], _PHRASE_TOOL}


def withheld_lines(session, items) -> set:
    """Ids of the session's messages a locked session may not read, by whole turns:
    "where's my telescope?" doesn't contain the full name the answer's trace does."""
    if items is None:
        return set()
    turns, _ = _vault_turns(session.messages, items, _any_item, _WITHHELD_MARKS)
    return {m.id for lines in turns for m in lines} | _unstamped(session, session.messages)


def _unstamped(session, messages) -> set:
    """Ids of the lines of turns with no stamp, when the household has a passphrase."""
    if not configured(group_for(session.group_id)):
        return set()
    out = set()
    for _, group in groupby(messages, key=lambda m: m.position // 2):
        lines = list(group)
        if not any(t.get("tool") in _STAMPS for m in lines if m.tool_trace
                   for t in json.loads(m.tool_trace)):
            out |= {m.id for m in lines}
    return out


def _first_turn(session) -> list:
    return [m for m in session.messages if m.position < 2]


def _titled_after(first_turn, title) -> bool:
    """A chat is titled after the start of its first question, so only that line can
    vouch for a title. A turn that failed once kept its title with no line behind it,
    and whoever posts into that chat next must not bring it back."""
    return bool(first_turn) and first_turn[0].content.startswith(title)


def chat_title(session, items) -> str:
    """What a session reads as a chat's title: it goes when the first turn does."""
    if items is None:
        return session.title
    first = _first_turn(session)
    if (_titled_after(first, session.title) and not _unstamped(session, first)
            and not _vault_turns(first, items, _any_item, _WITHHELD_MARKS)[0]):
        return session.title
    return WITHHELD


def seal_chat(gid, hidden) -> None:
    """Overwrite, for good, the turns that looked up a hidden item or tried a passphrase,
    and the ones that followed them. The reset calls this before deleting the hidden
    items: withholding is keyed on those rows, so these would otherwise come back readable
    to the person the reset just refused. The other turns stay, with nothing left to
    withhold them for. One with no stamp stays that way, as it could still be about what
    is hidden next.

    `hidden` are the rows the reset has locked and will delete, not whatever reads as
    hidden by now: on Postgres a hide can still land, and that item stays, so its chats
    aren't the reset's to overwrite."""
    going = {i.id for i in hidden}
    # A name an item that stays shares can't say which of them a tool returned, so its id
    # must.
    shared = {n.strip().casefold() for (n,) in db.session.query(Item.name)
              .filter(Item.group_id == gid, Item.id.notin_(going))}
    items = {i.id: ("" if (name := i.name.strip().casefold()) in shared else name, i.created_at)
             for i in hidden}
    for session in db.session.query(ChatSession).filter_by(group_id=gid):
        session.awaiting_vault_phrase = False
        first = _first_turn(session)
        titled = _titled_after(first, session.title)
        turns, _ = _vault_turns(session.messages, items, _looked_up, {_PHRASE_TOOL})
        sealed = {m.id for lines in turns for m in lines}
        for m in session.messages:
            trace = json.loads(m.tool_trace) if m.tool_trace else []
            if m.id in sealed:
                m.content, m.tool_trace = SEALED, json.dumps([_AFTER_RESET])
            elif len(served_trace(trace)) != len(trace):
                m.tool_trace = json.dumps([*served_trace(trace), _AFTER_RESET])
        if not titled or first[0].id in sealed:
            session.title = SEALED


def sealed_if_reset(gid, phrase_hash, opened, *turn) -> tuple:
    """A chat turn's lines and trace as they may be stored: overwritten, as the reset
    overwrites, if it ran with the vault `opened` and the vault was reset while it ran.
    Otherwise it lands after the reset with what the destroyed items said, for whoever
    sets a new passphrase and unlocks. `phrase_hash` is the household's as the turn
    began; it is read again past the session, which still holds the one it loaded. A
    re-key changes it too, and that turn goes as well, as rare as the reset's."""
    if not opened or (db.session.query(Group.vault_passphrase_hash)
                      .filter(Group.id == gid).scalar() or "") == (phrase_hash or ""):
        return turn
    return (*[SEALED] * (len(turn) - 1), json.dumps([_AFTER_RESET]))


def destroy_hidden(group, expected=None):
    """The reset: every hidden item gone for good, with what would otherwise outlive it
    and hand it back to the person the reset refused. Commits, and removes the files only
    once that has held. Returns how many items went and how many files wouldn't, or None,
    changing nothing, when there aren't as many as the owner was `expected` to agree to."""
    clear(group)                         # drop the phrase AND every open unlock
    # That write took the lock first, and FOR UPDATE takes these rows' on Postgres: an
    # unhide landing after this read would otherwise lose an item nobody meant to delete.
    db.session.flush()
    hidden = (db.session.query(Item).with_for_update()
              .filter(Item.group_id == group.id, Item.hidden.is_(True)).all())
    if expected is not None and len(hidden) != expected:
        db.session.rollback()
        return None
    # Read after the rows above are locked: one that moved to the Trash just before is here.
    in_trash = _hidden_trash(group.id)
    # Before the rows that key it are gone.
    seal_chat(group.id, [*hidden, *_trashed_hidden(in_trash)])
    # A file outlives its attachment row, and a maintenance video hangs off its entry.
    docs = [a.document for i in hidden
            for a in (*i.attachments, *(a for e in i.maintenance_entries for a in e.attachments))
            if a.document]
    # And a Document outlives its attachment: it can't be told whose it was, and nothing
    # can read it any more.
    docs += (db.session.query(Document)
             .filter(Document.group_id == group.id, ~Document.attachment.has()).all())
    from . import trash  # local: it imports this module
    # The Trash's are not in the count: a locked owner can't be told of them.
    paths = [d.path for d in docs] + trash.destroy(in_trash)[1]
    ids = {i.id for i in hidden}
    # A categorize suggestion goes with its item (the FK cascades); a cluster holds its
    # members in JSON.
    clusters = [s for s in db.session.query(AiSuggestion).filter_by(group_id=group.id,
                                                                    kind="cluster")
                if about_hidden(s, ids)]
    # Any member can set a parent, and a cycle among these rows can't be sorted for deletion.
    for item in hidden:
        item.parent_id = None
    db.session.flush()
    # In one flush: a file's attachment goes with the file and with the item, and two
    # flushes would delete that row twice.
    with db.session.no_autoflush:
        for row in (*clusters, *docs, *hidden):
            db.session.delete(row)       # an item cascades to its holdings/attachments/fields
    db.session.commit()
    left = 0
    for path in [*paths, *map(thumbnails.thumb_path, paths)]:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as exc:           # the row has gone, so nothing can retry this
            left += 1
            # By its uuid alone: the rest of the name is the upload's.
            _LOGGER.warning("vault reset could not remove file %s: %s",
                            os.path.basename(path)[:36], type(exc).__name__)
    return len(hidden), left


def hidden_count(gid) -> int:
    """How many items are hidden. NOT for an answer to a locked session: see `shown_count`."""
    return (db.session.query(Item)
            .filter(Item.group_id == gid, Item.hidden.is_(True)).count())


def shown_count(group):
    """The number of hidden items as this session may know it. While a vault with a
    passphrase is locked that is None, with something hidden or not: a number, a 0 too,
    says whether there is anything to find. With no passphrase (items hidden before one
    was necessary) the count is the only sign that there is something to get back."""
    if configured(group) and not is_unlocked(group):
        return None
    return hidden_count(group.id)


def status(group) -> dict:
    from ..timeutil import iso_utc
    row = _open_unlock(group)
    return {
        "configured": configured(group),
        "locked": row is None,
        "hiddenCount": shown_count(group),
        # When this session's unlock ends by itself; None while locked.
        "unlockedUntil": iso_utc(row.expires_at) if row and row.expires_at else None,
    }


def group_for(gid):
    return db.session.get(Group, gid)

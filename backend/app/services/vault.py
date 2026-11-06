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
import re
from datetime import timedelta
from itertools import groupby

from flask import g, has_request_context, request
from passlib.hash import bcrypt

from ..backup_guard import paused as _backup_paused, refuse_during_backup
from ..extensions import db
from ..models import (
    AiSuggestion, ChatSession, Group, Item, QrTag, VaultUnlock, hash_token, utcnow,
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
# Each turn is saved with a stamp of what the vault kept from it, because withholding
# what a LOCKED session wrote would confirm its guesses: "is there an Engagement Ring?"
# coming back as the placeholder says there is. A turn can't hold what was kept from it,
# so it is never judged against those items, and comes back as written.

# What a locked session reads in place of a line about a hidden item.
WITHHELD = "[Hidden while the vault is locked]"
# The stamp of a turn run with the vault open: even a reply naming nothing ("it's behind
# the panel") came from it.
OPEN_VAULT_TURN = {"tool": "vault_open"}
# The stamp of a turn run locked, with the ids hidden from it under "hidden".
_LOCKED_TURN = "vault_locked"
# A turn that tried a passphrase: the model hands it to this tool and the trace keeps it.
_PHRASE_TOOL = "unhide_items"


def turn_stamp(gid) -> dict:
    """The stamp for a turn, taken as it starts: an item it hides itself was not kept
    from it, and its name is in the trace."""
    if is_unlocked():
        return OPEN_VAULT_TURN
    return {"tool": _LOCKED_TURN, "hidden": sorted(hidden_ids(gid))}


def served_trace(trace) -> list:
    """A stored trace as the API returns it. The stamps are bookkeeping, and one of them
    lists what is hidden."""
    return [t for t in trace if t.get("tool") not in (OPEN_VAULT_TURN["tool"], _LOCKED_TURN)]


def hidden_terms(gid) -> dict:
    """Every hidden item, as {id: (its name case-folded, a pattern for its id or name as
    whole words of case-folded text)}. A blank name is allowed, and matches nothing."""
    rows = (db.session.query(Item.id, Item.name)
            .filter(Item.group_id == gid, Item.hidden.is_(True)).all())
    terms = {}
    for item_id, name in rows:
        name = name.strip().casefold()
        either = "|".join(re.escape(t) for t in (item_id, name) if t)
        terms[item_id] = (name, re.compile(rf"(?<!\w)(?:{either})(?!\w)"))
    return terms


def locked_terms(gid):
    """`hidden_terms` for a locked session; None, nothing to withhold, for an unlocked one."""
    return None if is_unlocked() else hidden_terms(gid)


def _strings(value):
    """Every string inside a value from a stored trace."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, dict)):
        for v in (value.values() if isinstance(value, dict) else value):
            yield from _strings(v)


def _mentioned(items, lines, trace) -> set:
    """The items a turn mentions, in what was said or in a tool's arguments or result.
    For reading: a false alarm costs a placeholder until someone unlocks."""
    said = [[m.content for m in lines], [[t.get("args"), t.get("result")] for t in trace]]
    text = "\n".join(_strings(said)).casefold()
    return {i for i, (_, pattern) in items.items() if pattern.search(text)}


def _looked_up(items, lines, trace) -> set:
    """The items a tool returned to a turn, by id or exact name. For overwriting, which
    nothing undoes: "it will rain" mentions a hidden Will, and "the Telescope Mount" a
    hidden Telescope, without being about either."""
    returned = {s.casefold() for t in trace for s in _strings(t.get("result")) if s}
    return {i for i, (name, _) in items.items() if i in returned or name in returned}


def _vault_turns(messages, items, evidence, marks) -> list:
    """The turns about the vault, as lists of lines (a question and its answer share
    `position // 2`). `evidence` says which items a turn names, and `marks` are tools
    that put it here whatever it names.

    Once a turn names an item the later ones go too, or "what's its serial?" and its
    answer would stay readable, and be read back to the model. Never an item kept from
    the turn, though: see the stamp above."""
    named, turns = set(), []
    for _, group in groupby(messages, key=lambda m: m.position // 2):
        lines = list(group)
        trace = [t for m in lines if m.tool_trace for t in json.loads(m.tool_trace)]
        kept_from_it = {i for t in trace if t.get("tool") == _LOCKED_TURN
                        for i in t.get("hidden", ())}
        about = (named | evidence(items, lines, trace)) - kept_from_it
        named |= about
        if about or marks & {t.get("tool") for t in trace}:
            turns.append(lines)
    return turns


# While locked, withhold a turn run with the vault open too, even with nothing to name.
_WITHHELD_MARKS = {OPEN_VAULT_TURN["tool"], _PHRASE_TOOL}


def withheld_lines(session, items) -> set:
    """Ids of the session's messages a locked session may not read, by whole turns:
    "where's my telescope?" doesn't contain the full name the answer's trace does."""
    if items is None:
        return set()
    turns = _vault_turns(session.messages, items, _mentioned, _WITHHELD_MARKS)
    return {m.id for lines in turns for m in lines}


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
    if (_titled_after(first, session.title)
            and not _vault_turns(first, items, _mentioned, _WITHHELD_MARKS)):
        return session.title
    return WITHHELD


def seal_chat(gid) -> None:
    """Overwrite, for good, the turns that looked up a hidden item or tried a passphrase,
    and the ones that followed them. The reset calls this before deleting the hidden
    items: withholding is keyed on those rows, so these would otherwise come back readable
    to the person the reset just refused. The other turns stay, stamps removed: with the
    vault gone there is nothing left to withhold them for."""
    # A name a visible item shares can't say which of them a tool returned, so its id must.
    shared = {n.strip().casefold() for (n,) in db.session.query(Item.name)
              .filter(Item.group_id == gid, Item.hidden.is_(False))}
    items = {i: ("" if name in shared else name, pattern)
             for i, (name, pattern) in hidden_terms(gid).items()}
    for session in db.session.query(ChatSession).filter_by(group_id=gid):
        first = _first_turn(session)
        titled = _titled_after(first, session.title)
        turns = _vault_turns(session.messages, items, _looked_up, {_PHRASE_TOOL})
        sealed = {m.id for lines in turns for m in lines}
        for m in session.messages:
            if m.id in sealed:
                m.content, m.tool_trace = WITHHELD, ""
            elif m.tool_trace:
                m.tool_trace = json.dumps(served_trace(json.loads(m.tool_trace)))
        if not titled or first[0].id in sealed:
            session.title = WITHHELD


def destroy_hidden(group) -> int:
    """The reset: every hidden item gone for good, with what would otherwise outlive it
    and hand it back to the person the reset refused. Commits, and removes the files only
    once that has held. Returns how many items went."""
    hidden = (db.session.query(Item)
              .filter(Item.group_id == group.id, Item.hidden.is_(True)).all())
    seal_chat(group.id)                  # before the rows that key it are gone
    # A file outlives its attachment row, and a maintenance video hangs off its entry.
    docs = [a.document for i in hidden
            for a in (*i.attachments, *(a for e in i.maintenance_entries for a in e.attachments))
            if a.document]
    paths = [d.path for d in docs]
    ids = {i.id for i in hidden}
    # A categorize suggestion goes with its item (the FK cascades); a cluster holds its
    # members in JSON.
    clusters = [s for s in db.session.query(AiSuggestion).filter_by(group_id=group.id,
                                                                    kind="cluster")
                if about_hidden(s, ids)]
    # In one flush: a file's attachment goes with the file and with the item, and two
    # flushes would delete that row twice.
    with db.session.no_autoflush:
        for row in (*clusters, *docs, *hidden):
            db.session.delete(row)       # an item cascades to its holdings/attachments/fields
    clear(group)                         # drop the phrase AND every open unlock
    db.session.commit()
    for path in paths:
        try:
            os.remove(path)
        except OSError:
            pass                         # best-effort: the row is the source of truth
        thumbnails.remove(path)
    return len(hidden)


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

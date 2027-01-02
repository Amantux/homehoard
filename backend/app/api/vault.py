"""Vault endpoints: set a passphrase, unlock this session, lock it again.

The REST API is the only implementation — the MCP tools and the chat handlers
are thin wrappers over these, so the three surfaces cannot drift on what
"unlocked" means.
"""
from flask import Blueprint, abort, g, jsonify, request
from limits import parse_many

from ..auth import current_group, current_user, login_required, no_api_key, owner_required
import logging

from ..extensions import db, limiter
from ..services import vault, vault_attempts
from ._validation import json_body

bp = Blueprint("vault", __name__)

_LOGGER = logging.getLogger("homehoard.vault")

# bcrypt already bounds the work, but an unbounded body is still pointless work.
_MAX_PHRASE = 1024
# bcrypt reads only the first 72 bytes, so a NEW phrase past that is refused rather
# than silently cut short; and a new phrase needs at least 8 characters. An
# existing shorter phrase still unlocks.
_MAX_PHRASE_BYTES = 72
_MIN_PHRASE = 8

# Passphrase guesses are a guessable-secret oracle, so every surface that takes
# one (POST /vault/unlock, the current phrase on POST /vault/passphrase and the
# assistant's passphrase turn) draws from this ONE shared bucket — a second door
# with its own (or no) limit defeats it.
_UNLOCK_RATE = "10/minute;60/hour"
_UNLOCK_LIMIT = limiter.shared_limit(_UNLOCK_RATE, scope="vault-unlock")
# ...and from a second budget keyed on the AUTHENTICATED user. The credential
# bucket alone is per-session, and every login mints a fresh JWT — i.e. a fresh
# bucket — so it bounds one session, not one guesser.
_USER_UNLOCK_ITEMS = parse_many(_UNLOCK_RATE)
_USER_UNLOCK_SCOPE = "vault-unlock-user"
# ...and from a third, the HOUSEHOLD's, as every new member is a fresh user, and an owner
# key can mint invitations. It holds twice one user's, and only an attempt the user's own
# allowed reaches it: one person can't use it up and lock the others out.
_HOUSEHOLD_UNLOCK_ITEMS = parse_many("20/minute;120/hour")
_HOUSEHOLD_UNLOCK_SCOPE = "vault-unlock-household"


def _hit(items, key: str, scope: str) -> bool:
    """Consume one hit per item, with the storage key shaped exactly as the
    Flask-Limiter decorator shapes it (prefix, key, scope). False = exhausted."""
    args = [key, scope]
    if limiter._key_prefix:
        args = [limiter._key_prefix, *args]
    for item in items:
        if not limiter.limiter.hit(item, *args):
            return False
    return True


def user_unlock_attempt_allowed() -> bool:
    """Consume one attempt from the per-user unlock bucket and, only if that allows it,
    from the household's. Not the credential bucket. Call after authentication. Then,
    limiter or not, False while the user or household is in a lockout from failed
    guesses recorded in the database (services/vault_attempts.py)."""
    if limiter.enabled and not (
            _hit(_USER_UNLOCK_ITEMS, f"user:{current_user().id}", _USER_UNLOCK_SCOPE)
            and _hit(_HOUSEHOLD_UNLOCK_ITEMS, f"group:{current_group().id}",
                     _HOUSEHOLD_UNLOCK_SCOPE)):
        return False
    group, user = g.get("current_group"), g.get("current_user")
    if group is None:  # not an authenticated request (a test driving a tool directly)
        return True
    return not vault_attempts.locked_out(group.id, getattr(user, "id", None))


def unlock_attempt_allowed() -> bool:
    """Consume one attempt from EVERY unlock bucket — the shared credential
    bucket (same storage, key and scope the @_UNLOCK_LIMIT decorator uses), the
    per-user one and the household's. For surfaces with no decorator (the chat phrase turn);
    POST /vault/unlock gets the credential hit from its decorator and calls
    user_unlock_attempt_allowed() only, so each bucket is hit once per attempt.
    False = exhausted: do not try the passphrase."""
    if limiter.enabled:
        for lim in _UNLOCK_LIMIT:
            if not _hit([lim.limit], lim.key_func(),
                        lim.scope_for(request.endpoint or "", request.method)):
                return False
    return user_unlock_attempt_allowed()


def _phrase(data, key="phrase") -> str:
    """A passphrase field of a request body. Anything but a string counts as none."""
    value = data.get(key)
    return value if isinstance(value, str) else ""


@bp.get("/vault/status")
@login_required
def status():
    """Whether a vault exists and whether THIS session is open.

    Never the contents, and while a vault with a passphrase is locked not even the
    number of items in it (``hiddenCount`` is null, with items in it or not).
    ``unlockedUntil`` is when this session's unlock ends by itself."""
    return jsonify(vault.status(current_group()))


@bp.post("/vault/passphrase")
@owner_required
@limiter.limit("10/hour")  # after the check: see the reset's
def set_passphrase():
    """Set or change the household passphrase. Owner-only: it gates every
    member's view, so it is household config, not a personal preference.

    Changing an existing phrase requires the current one — otherwise anyone
    with an open session could silently re-key the vault and lock the owner out.
    """
    data = json_body()
    phrase = _phrase(data).strip()
    if not phrase:
        return jsonify({"error": "Enter a passphrase."}), 422
    if len(phrase.encode("utf-8")) > _MAX_PHRASE_BYTES:
        return jsonify({"error": f"The passphrase can have at most {_MAX_PHRASE_BYTES} bytes. "
                                 "Accented letters and emoji count as more than one byte."}), 422
    if len(phrase) < _MIN_PHRASE:
        return jsonify({"error": f"The passphrase must have at least {_MIN_PHRASE} "
                                 "characters."}), 422
    if "\x00" in phrase:  # bcrypt raises on one
        return jsonify({"error": "The passphrase contains a character that is not allowed."}), 422

    group = current_group()
    if vault.configured(group):
        if not unlock_attempt_allowed():
            abort(429)
        current = _phrase(data, "currentPhrase").strip()
        if not vault.check_passphrase(group, current):
            vault_attempts.record_failure(group.id, current_user().id)
            db.session.commit()
            # 403, not 401: a wrong vault phrase is a refused action, not a
            # dead session. The SPA treats every 401 as "signed out".
            return jsonify({"error": "The current passphrase is not correct."}), 403

    vault.set_passphrase(group, phrase)
    db.session.commit()
    return jsonify(vault.status(group))


@bp.post("/vault/unlock")
# Rate-limited because this is a guessable secret: without it the endpoint is an
# offline-speed oracle over HTTP.
@_UNLOCK_LIMIT
@login_required
def unlock():
    # Credential bucket: the decorator above. User bucket: here, after auth.
    if not user_unlock_attempt_allowed():
        abort(429)
    phrase = _phrase(json_body()).strip()[:_MAX_PHRASE]
    group = current_group()
    if not vault.configured(group):
        return jsonify({"error": "There is no vault passphrase. Set one first."}), 409
    if not vault.unlock(group, current_user(), phrase):
        db.session.commit()  # the failed guess it recorded
        # Deliberately the same message whatever went wrong, and the attempted
        # value is never echoed or logged.
        return jsonify({"error": "The passphrase is not correct."}), 403
    db.session.commit()
    return jsonify(vault.status(group))


@bp.post("/vault/lock")
@login_required
def lock():
    group = current_group()
    vault.lock(group)
    db.session.commit()
    return jsonify(vault.status(group))


# What a reset does, in the order that matters: the Items page shows these as a list, and
# the chat history behind "Details". `warning` is all of it as one text.
_RESET_POINTS = (
    "This permanently deletes every item that is hidden when you confirm, with its files, QR codes "
    "and AI suggestions. It also deletes hidden items that are in the Trash.",
    "You cannot undo this. To keep hidden items, first make a Home Assistant or "
    "scripts/backup.py backup.",
    "This deletes the passphrase and closes every open unlock.",
    "Visible items stay, also those stored inside a hidden item.",
)
_RESET_NO_COUNT = ("The vault is locked, so HomeHoard does not tell you if there are hidden "
                   "items, or how many.")
_RESET_DETAILS = (
    "In chat history, the reset overwrites each "
    "turn where the assistant looked up a hidden item or was asked to unlock. It also overwrites "
    "the later turns of that chat, except turns from a locked vault after the item was hidden. "
    "Older chats do not record this, so the reset overwrites all their later turns."
)


def _reset_preview(group) -> dict:
    count = vault.shown_count(group)
    points = [*_RESET_POINTS, *([_RESET_NO_COUNT] if count is None else [])]
    return {"willDestroy": count, "confirmed": False, "points": points,
            "details": _RESET_DETAILS, "warning": " ".join([*points, _RESET_DETAILS])}


def _previewing() -> bool:
    """Is this reset request a preview? The Items page asks for one each
    time its dialog opens."""
    data = request.get_json(silent=True) if request.is_json else None
    return not (isinstance(data, dict) and data.get("confirm") is True)


@bp.post("/vault/reset")
@owner_required
@no_api_key  # a key can't read the vault, so it mustn't be able to erase it
# Destructive and owner-gated, but still rate-limited. After the checks: a member refused
# here must not use up the owner's way out. Only a confirm counts: limiting previews too
# refused the owner's confirm once the dialog had been opened and closed five times.
@limiter.limit("5/hour", exempt_when=_previewing)
def reset():
    """Forgot the passphrase: reset the vault, at the price of its contents.

    Two-step, like every destructive operation here — a call without
    ``{"confirm": true}`` previews and changes nothing. The confirm repeats the
    preview's ``willDestroy``.

    The house rule is that a destructive preview must name exactly what is lost, and
    this is the one place that rule inverts: naming them would hand the vault's contents
    to someone who has just demonstrated they cannot open it. So a locked session's
    preview has no count either (``willDestroy`` is null), its answer after the confirm
    has none (``destroyed`` is null), and no confirm is refused over a count: that would
    make this a way to ask for it. The reset then takes whatever is hidden at that moment.
    An unlocked session gets the count, and a vault that no longer holds that many is a
    409: any member can hide something while the owner is reading.

    Wiping is deliberate, not a shortcut. If a reset merely re-keyed the vault,
    any owner could re-key their way into reading it, and the passphrase would
    protect nothing from the people most likely to be looking. So the reset
    returns the vault, never its contents.
    """
    group = current_group()

    # Strict: "false" is truthy, and this deletes for good. And only as real JSON, which a
    # web page can't send with no preflight: with auth off it needs no credential either.
    if not request.is_json or json_body().get("confirm") is not True:
        return jsonify(_reset_preview(group))
    expected = json_body().get("willDestroy")
    locked = vault.configured(group) and not vault.is_unlocked(group)
    if locked and "willDestroy" in json_body():
        if expected is not None:
            # Whatever the number is: the vault was open for the preview, and has locked.
            return jsonify({"error": "Nothing was deleted, because the vault is locked now. "
                                     "Read the warning again, then confirm.",
                            **_reset_preview(group)}), 409
    elif type(expected) is not int:           # True is an int too
        return jsonify({"error": "Send willDestroy with the value from the preview."}), 422

    if not vault.configured(group):
        # No passphrase to forget: setting one opens whatever a member has hidden, so a
        # reset would only destroy what the owner could simply look at.
        if vault.hidden_count(group.id):
            return jsonify({"error": "There is no vault passphrase, so a reset is not "
                                     "necessary. To see the hidden items, set one and "
                                     "unlock the vault."}), 409
        return jsonify({"destroyed": 0, "filesLeft": 0, "confirmed": True,
                        **vault.status(group)})     # no vault: nothing to overwrite for one

    done = vault.destroy_hidden(group, expected)
    if done is None:
        return jsonify({"error": "Nothing was deleted, because the hidden items changed "
                                 "after the preview. Check the new count, then try again.", **_reset_preview(group)}), 409
    count, files_left = done
    _LOGGER.info("vault reset for group %s by user %s: %s item(s) destroyed",
                 group.id, current_user().id, count)
    return jsonify({"destroyed": None if locked else count, "filesLeft": files_left, "confirmed": True,
                    **vault.status(group)})

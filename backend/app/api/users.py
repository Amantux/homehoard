import logging
from datetime import datetime, timezone

from flask import Blueprint, current_app, g, jsonify, request

from ..timeutil import as_utc, utcnow
from ..auth import (
    DEFAULT_EMAIL,
    _raw_peer,
    create_token,
    current_user,
    hash_password,
    is_builtin_account,
    is_known_backdoor_login,
    login_required,
    max_session_age,
    no_api_key,
    verify_password,
)
from flask_limiter.util import get_remote_address

from .. import setup_code
from ..extensions import db, limiter
from ..logsafe import mask_email, scrub
from ..models import Group, GroupInvitation, User, hash_token
from ..schemas.serializers import user_out
from ..services import login_attempts
from ._validation import clean_email, clean_name, json_body

bp = Blueprint("users", __name__)


@bp.get("/me")
@login_required
def me():
    """Current user + role, so the UI can gate owner-only surfaces. Behind HA
    ingress this reflects the signed-in HA user; the server enforces roles."""
    u = current_user()
    return jsonify({"id": u.id, "name": u.name, "isOwner": bool(u.is_owner),
                    "ha": bool(u.ha_user_id)})
_LOGGER = logging.getLogger("homehoard.auth")

# Precomputed hash so a login for a non-existent user still spends the same
# bcrypt time as a real one — removes the user-enumeration timing oracle.
_DUMMY_HASH = hash_password("this-is-not-a-real-password")


def _valid_invitation(token: str):
    """Return the invitation if it exists, is unexpired, and has uses left. Only
    the token's hash is stored (api/groups.py), so look it up by that."""
    if not isinstance(token, str):
        return None
    inv = db.session.query(GroupInvitation).filter_by(token=hash_token(token)).first()
    if not inv:
        return None
    if inv.uses <= 0:
        return None
    if inv.expires_at:
        try:
            exp = datetime.fromisoformat(str(inv.expires_at).replace("Z", "+00:00"))
        except ValueError:
            return None  # unparseable expiry → fail closed, not open
        # A naive `exp` is UTC (how expiries are written); as_utc makes both
        # sides aware so the comparison is offset-correct either way.
        if utcnow() > as_utc(exp):
            return None
    return inv


def _password_ok(password: str):
    """(valid, error_response) for a candidate password."""
    password = password if isinstance(password, str) else ""
    if len(password or "") < current_app.config["MIN_PASSWORD_LENGTH"]:
        n = current_app.config["MIN_PASSWORD_LENGTH"]
        return False, (jsonify({"error": f"The password must have at least {n} characters."}), 422)
    # bcrypt reads only the first 72 bytes: refuse more rather than silently
    # ignore the tail (which would let a different tail sign in).
    if len(password.encode("utf-8")) > 72:
        return False, (jsonify({"error": "The password can have at most 72 bytes. Accented "
                                         "letters and emoji count as more than one byte."}),
                       422)
    return True, None


# Where an operator's own choice comes from (settings registry provenance), as
# opposed to the declared default or the add-on's built-in default.
_EXPLICIT_SOURCES = frozenset({"env", "file", "ha_option", "override"})


def _registration_open(with_invitation: bool) -> bool:
    """Self-registration is open when ALLOW_REGISTRATION is on and either the
    operator set it explicitly, or no real account exists yet (the first one
    sets the install up). An invitation is the owner's say-so, so it works even
    once registration has closed itself — not when the operator turned it off."""
    if not current_app.config["ALLOW_REGISTRATION"]:
        return False
    settings = current_app.config.get("SETTINGS")
    source = settings.sources.get("ALLOW_REGISTRATION") if settings else None
    if source in _EXPLICIT_SOURCES or with_invitation:
        return True
    return not setup_code.real_account_exists()


# The same answer whether or not the email was already registered, so register
# can't be used to find out who has an account here.
_REGISTERED = {"message": "You are registered. Sign in to continue."}


@bp.get("/users/register/status")
def register_status():
    """Public, for the sign-in page: whether registering now needs the setup code
    (a standalone install with no account yet: see app/setup_code.py), and the
    password rule that register() applies. Nothing else, and never the code."""
    return jsonify({"setupCodeRequired": bool(setup_code.required()),
                    "minPasswordLength": current_app.config["MIN_PASSWORD_LENGTH"]})


_SETUP_CODE_WRONG = {
    "error": "The setup code is missing or not correct. Find it in the container log "
             "or in the .setup_code file in the data directory.",
    "fields": {"setupCode": "Enter the setup code from the container log"},
}


@bp.post("/users/register")
@limiter.limit("5 per minute")
def register():
    data = json_body()
    token = data.get("token")
    if not _registration_open(bool(token)):
        return jsonify({"error": "Registration is closed on this server."}), 403
    # The first account on a standalone install is the owner, so it takes the
    # setup code only the operator can read. An invitation is an owner's say-so.
    needs_code = not token and setup_code.required()
    if needs_code:
        if login_attempts.locked(login_attempts.SETUP_CODE):
            return _too_many_failures()
        setup_code.prepare()  # e.g. a dev server that never ran the entrypoint
        if not setup_code.matches(data.get("setupCode")):
            login_attempts.failed(login_attempts.SETUP_CODE)
            return jsonify(_SETUP_CODE_WRONG), 403

    email = clean_email(data.get("email"))
    name = clean_name(data.get("name"))
    password = data.get("password") or ""
    ok, err = _password_ok(password)
    if not ok:
        return err

    invitation = None
    if token:
        invitation = _valid_invitation(token)
        if invitation is None:
            return jsonify({"error": "This invitation is not valid or has expired. Ask an owner for a new one."}), 422
    if db.session.query(User).filter_by(email=email).first():
        hash_password(password)  # spend what a real registration spends
        return jsonify(_REGISTERED), 201

    if invitation is not None:
        # Consume a use atomically: only one concurrent registration can win the
        # last use (UPDATE ... WHERE uses > 0 → 0 rows means we lost the race).
        consumed = (
            db.session.query(GroupInvitation)
            .filter(GroupInvitation.id == invitation.id, GroupInvitation.uses > 0)
            .update({GroupInvitation.uses: GroupInvitation.uses - 1})
        )
        if not consumed:
            db.session.rollback()
            return jsonify({"error": "This invitation is not valid or has expired. Ask an owner for a new one."}), 422
        group = invitation.group
        is_owner = False
    else:
        group = Group(name=data.get("groupName") or f"{name}'s Group")
        db.session.add(group)
        db.session.flush()
        is_owner = True

    user = User(
        name=name,
        email=email,
        password_hash=hash_password(password),
        is_owner=is_owner,
        group_id=group.id,
        activated_on=datetime.now(timezone.utc).isoformat(),
    )
    db.session.add(user)
    claimed = None
    if needs_code:
        # Of two concurrent first registrations with the code, one gets it.
        claimed = setup_code.claim()
        if claimed is None:
            db.session.rollback()
            return jsonify({"error": "Another person used the setup code to create the "
                                     "first account. Sign in instead."}), 409
    try:
        db.session.commit()
    except BaseException:
        if claimed:
            setup_code.release(claimed)
        raise
    if claimed:
        setup_code.consume(claimed)
    return jsonify(_REGISTERED), 201


def _too_many_failures():
    return jsonify({"error": "Too many failed attempts. Wait a few minutes, then try again."}), 429


def _raw_peer_key() -> str:
    return "raw-peer:" + (_raw_peer() or "unknown")


@bp.post("/users/login")
# Two buckets: per account (the limiter's default key is IP+email here, so one
# household member can't lock the others out behind ingress) AND per address,
# so rotating emails from one source — password spraying — is still capped.
@limiter.limit("10 per minute")
@limiter.limit("40 per minute", key_func=get_remote_address)
# With PROXY_HOPS>0 both of those key on the X-Forwarded-For address, which a client
# reaching the port directly (not through the proxy) writes itself: a fresh value per
# attempt was a fresh budget. So also cap the TCP peer. Through a real proxy that is
# the proxy, shared by everyone, hence the higher figure.
@limiter.limit("60 per minute", key_func=_raw_peer_key,
               exempt_when=lambda: not current_app.config["PROXY_HOPS"])
def login():
    # homebox accepts form or json; support both. A form post is read as a form,
    # since json_body() refuses an uncredentialed non-JSON body.
    data = {} if request.form else json_body()
    email = (data.get("username") or data.get("email") or
             request.form.get("username") or "").strip().lower()
    password = data.get("password") or request.form.get("password") or ""
    # The shared, persistent count of failures (services/login_attempts.py): the
    # decorators above are per worker and forget on restart. Keyed on the email
    # tried, whether or not it has an account, so this says nothing about which do.
    if login_attempts.locked(email):
        return _too_many_failures()
    user = db.session.query(User).filter_by(email=email).first()
    # Always run a bcrypt verify (against a dummy hash when the user is missing)
    # so response time doesn't reveal whether the account exists.
    valid = verify_password(password, user.password_hash if user else _DUMMY_HASH)
    if not user or not valid or is_known_backdoor_login(user, password):
        _LOGGER.warning("login failed for %s from %s", mask_email(email),
                        scrub(request.remote_addr))
        login_attempts.failed(email)
        return jsonify({"error": "The email or password is not correct."}), 401
    _LOGGER.info("login ok for %s from %s", mask_email(email),
                 scrub(request.remote_addr))
    login_attempts.succeeded(email)
    token = create_token(user)
    return jsonify(
        {
            "token": f"Bearer {token}",
            "expiresAt": None,
        }
    )


@bp.get("/users/refresh")
@login_required
@no_api_key  # or a read-only key trades itself for a session that can do anything
def refresh():
    # A refreshed token keeps the original sign-in time, so renewing can't keep a
    # (possibly stolen) session alive forever. No JWT (ingress / open mode) means
    # this request is a fresh sign-in.
    payload = g.get("jwt_payload") or {}
    original = payload.get("oiat", payload.get("iat"))
    if isinstance(original, (int, float)):
        original = int(original)
        started = datetime.fromtimestamp(original, timezone.utc)
        if utcnow() >= started + max_session_age():
            return jsonify({"error": "Your sign-in is too old to renew. Sign in again."}), 401
    else:
        original = None
    token = create_token(current_user(), original_issue=original)
    return jsonify({"token": f"Bearer {token}", "expiresAt": None})


@bp.post("/users/logout")
@login_required
def logout():
    # Stateless JWT: client discards the token. The vault is NOT stateless
    # though — close every unlock this user holds, so walking away from a shared
    # machine doesn't leave hidden items on display for the next person.
    from ..backup_guard import BackupInProgress
    from ..services import vault
    try:
        # Signing out ends every session of this user, a stolen copy of this
        # token included: any JWT issued before now is refused (see auth.py).
        current_user().sessions_valid_after = utcnow()
        vault.lock_all_for_user(current_user().id)  # commits both
    except BackupInProgress:
        db.session.rollback()
        # Logout is exempt from the backup write-pause so a user can always
        # sign out, but it can't close an unlock then. A browser discarding its token
        # ends that session anyway; an HA or open-mode identity reads on through it
        # until it expires, so say so.
        return jsonify({"message": "signed out", "vaultStillOpen": True})
    return jsonify({"message": "signed out"})


@bp.get("/users/self")
@login_required
def get_self():
    return jsonify({"item": user_out(current_user())})


@bp.put("/users/self")
@login_required
@no_api_key  # a key could change the email the owner signs in with
# The current password is a guess here like on /users/login, so the budget is the person's.
@limiter.limit("10 per minute;60 per hour", key_func=lambda: f"user:{current_user().id}")
def update_self():
    data = json_body()
    user = current_user()
    reauthed = False
    raw_email = data.get("email")
    # Echoing back the current email is a no-op, even for the synthetic
    # (``ha:<id>`` / local) users whose address clean_email would refuse.
    if "email" in data and not (isinstance(raw_email, str)
                                and raw_email.strip().lower() == user.email):
        # The email is the sign-in name, so changing it takes the password: a
        # borrowed session must not be able to take the account over. Accounts
        # with no usable password (HA ingress users, the shared local user) sign
        # in some other way and have no login email to change.
        if user.ha_user_id or user.email == DEFAULT_EMAIL:
            db.session.rollback()
            return jsonify({"error": "This account uses Home Assistant to sign in, so "
                                     "it has no email to change."}), 403
        new_email = clean_email(raw_email)
        current = data.get("currentPassword")
        if login_attempts.reauth_locked(user.id):
            db.session.rollback()
            return _too_many_failures()
        if not isinstance(current, str) or not verify_password(current, user.password_hash):
            db.session.rollback()
            login_attempts.reauth_failed(user.id)
            return jsonify({"error": "To change your email, enter your current password.",
                            "fields": {"currentPassword": "The current password is not correct"}}), 400
        reauthed = True
        if new_email != user.email:
            taken = (
                db.session.query(User)
                .filter(User.email == new_email, User.id != user.id)
                .first()
            )
            if taken:
                return jsonify({"error": "This email address is already in use."}), 409
            user.email = new_email
    # After the email check: its lock check can roll the session back (fail open),
    # which would silently drop a name set before it.
    if "name" in data:
        user.name = clean_name(data["name"])
    db.session.commit()
    if reauthed:
        login_attempts.reauth_succeeded(user.id)
    return jsonify({"item": user_out(user)})


@bp.delete("/users/self")
@login_required
@no_api_key  # deleting the account is for the person, not a key acting as them
def delete_self():
    me = current_user()
    # Never leave the group ownerless: the sole owner deleting themselves
    # strands the remaining members with a 403 on every owner-gated surface
    # and there is no runtime recovery (the owner-backfill only runs for a
    # pre-Alembic DB at boot). Refuse if this is the last owner.
    if me.is_owner:
        other_owners = db.session.query(User).filter(
            User.group_id == me.group_id,
            User.is_owner.is_(True),
            User.id != me.id,
        ).count()
        if other_owners == 0:
            return jsonify({"error": "You are the last owner of this household. Before "
                            "you leave, make another member an owner on the "
                            "Household page."}), 409
    # An unlock row keeps the user it names, and nothing else clears one.
    from ..services import vault
    vault.lock_all_for_user(me.id)
    db.session.delete(me)
    db.session.commit()
    return "", 204


@bp.put("/users/change-password")
@login_required
@no_api_key  # it answers with a session, which could do what keys are refused
# A guess at the password like /users/login, and any session can mint another, so the
# budget is the person's.
@limiter.limit("10 per minute;60 per hour", key_func=lambda: f"user:{current_user().id}")
def change_password():
    data = json_body()
    user = current_user()
    if is_builtin_account(user):
        return jsonify({"error": "This account has no password to change."}), 403
    # Shared across workers and restarts, unlike the decorator (login_attempts.py).
    if login_attempts.reauth_locked(user.id):
        return _too_many_failures()
    if not verify_password(data.get("current", ""), user.password_hash):
        login_attempts.reauth_failed(user.id)
        return jsonify({"error": "The current password is not correct."}), 400
    ok, err = _password_ok(data.get("new", ""))
    if not ok:
        return err
    if user.must_change_password and data["new"] == data["current"]:
        return jsonify({"error": "Enter a password that is not the temporary one."}), 422
    user.password_hash = hash_password(data.get("new", ""))
    user.must_change_password = False
    # Every JWT issued before this instant is now refused (see auth.py), which
    # includes the one on this request — hand back a fresh one so the caller
    # keeps its session while every other session is signed out.
    user.password_changed_at = utcnow()
    db.session.commit()
    login_attempts.reauth_succeeded(user.id)
    return jsonify({"token": f"Bearer {create_token(user)}"}), 200

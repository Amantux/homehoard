"""Failed sign-ins and password re-checks, counted in the database.

The @limiter.limit decorators on /users/login are the first line, but their
counters live in memory per gunicorn worker and reset on restart: two workers
double an attacker's budget and a restart hands out a fresh one. These counters
use the vault's table (vault_attempts.py), so every worker shares them and they
survive a restart. They count FAILURES only, so a household signing in normally
never touches them.

Scopes, each mirroring an in-memory bucket in api/users.py:

* ``login:acct:`` the client address + the email tried. 10 failures, then a
  1-minute pause, never a growing lockout. Keyed with the address, like the
  in-memory bucket, so a stranger can't lock the owner out of their own account
  from somewhere else. But the server can see one address for everyone (a
  reverse proxy with PROXY_HOPS unset, a shared NAT): a lockout that grew, or
  that one guess after its expiry renewed, would let anyone there keep the owner
  out with a request every few minutes, past restarts. A pause takes 10 fresh
  failures a minute, the old in-memory cost. A correct sign-in clears it.
* ``login:addr:`` the client address alone: 40 failures, then a 1-minute pause.
  Caps spraying one password across many emails.
* ``login:peer:`` the TCP peer, only with PROXY_HOPS>0 (where the client address
  comes from X-Forwarded-For, which a direct caller writes itself): 60, then a
  1-minute pause. Through a real proxy that peer is everyone, hence a pause and
  never a growing lockout, or one attacker could keep the whole house out.
* ``login:reauth:`` one user: wrong current passwords on change-password and on
  an email change. 10 failures, then a lockout of 1 minute doubling to an hour.
  A session can mint another session, so the budget is the person's; only their
  own sessions can trip it, so it may grow.

None of the address scopes is cleared by a correct sign-in, or an attacker with
one real account could reset them at will.

Fail open, always: a database problem here is logged and the request goes on as
if no limit applied (the in-memory limiter still stands). It must never lock
everyone out or turn a sign-in into a 500. Off with the rate limiter
(RATELIMIT_ENABLED=false), like the rest of the limiting.

Bounded: rows are minted from client input, so stale ones are pruned (at most
every few minutes per process, when a new row is added) and the login rows are
capped at _MAX_ROWS, oldest unlocked first.
"""
import hashlib
import logging
import time
from datetime import timedelta

from flask import current_app
from flask_limiter.util import get_remote_address
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from ..backup_guard import BackupInProgress, refuse_during_backup
from ..extensions import db, limiter
from ..models import VaultAttempt
from .vault_attempts import Policy, _now, bump, clear, is_locked

_LOGGER = logging.getLogger("homehoard.auth")

_PAUSE = timedelta(minutes=1)
ACCOUNT = Policy(10, max_lock=_PAUSE, first_lock=_PAUSE, forget_after=_PAUSE)
REAUTH = Policy(10, max_lock=timedelta(hours=1), forget_after=timedelta(days=1))
ADDRESS = Policy(40, max_lock=_PAUSE, first_lock=_PAUSE, forget_after=_PAUSE)
PEER = Policy(60, max_lock=_PAUSE, first_lock=_PAUSE, forget_after=_PAUSE)

_PREFIX = "login:"
# Longest forget_after of any login scope: older rows count for nothing.
_STALE_AFTER = timedelta(days=1)
_PRUNE_EVERY = 300.0  # seconds, per process
_MAX_ROWS = 20000
_last_prune = 0.0

# The pseudo-account a wrong setup code counts against (api/users.py). Not an
# email address, so no real account can share its bucket.
SETUP_CODE = "\x00setup-code"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:32]


def _scopes(ident: str):
    from ..auth import _raw_peer  # local: auth imports the models this does

    client = get_remote_address() or "unknown"
    scopes = [(f"{_PREFIX}acct:{_digest(client + chr(10) + ident)}", ACCOUNT),
              (f"{_PREFIX}addr:{_digest(client)}", ADDRESS)]
    if current_app.config["PROXY_HOPS"]:
        scopes.append((f"{_PREFIX}peer:{_digest(_raw_peer() or 'unknown')}", PEER))
    return scopes


def _reauth_key(user_id) -> str:
    return f"{_PREFIX}reauth:{user_id}"


def _locked(keys) -> bool:
    if not limiter.enabled:
        return False
    try:
        return is_locked(keys)
    except SQLAlchemyError as exc:
        db.session.rollback()
        _LOGGER.warning("sign-in limit check failed open: %s", type(exc).__name__)
        return False


def _write(fn) -> None:
    """Run a counter write and commit it, failing open."""
    if not limiter.enabled:
        return
    try:
        refuse_during_backup()  # Core statements bypass the before_flush backstop
        fn()
        db.session.commit()
    except (SQLAlchemyError, BackupInProgress) as exc:
        db.session.rollback()
        _LOGGER.warning("sign-in limit not recorded: %s", type(exc).__name__)


def locked(ident: str) -> bool:
    """True while a sign-in for ``ident`` from this client must not be tried."""
    return _locked([k for k, _ in _scopes(ident)])


def failed(ident: str) -> None:
    def write():
        now = _now()
        new = False
        for key, policy in _scopes(ident):
            new = bump(key, policy, now) or new
        if new:
            _maybe_prune(now)
    _write(write)


def succeeded(ident: str) -> None:
    """A correct sign-in forgets this client's failures for the account only."""
    key = _scopes(ident)[0][0]
    _write(lambda: clear([key]))


def reauth_locked(user_id) -> bool:
    return _locked([_reauth_key(user_id)])


def reauth_failed(user_id) -> None:
    _write(lambda: bump(_reauth_key(user_id), REAUTH, _now()))


def reauth_succeeded(user_id) -> None:
    _write(lambda: clear([_reauth_key(user_id)]))


def _maybe_prune(now) -> None:
    global _last_prune
    tick = time.monotonic()
    if tick - _last_prune < _PRUNE_EVERY:
        return
    _last_prune = tick
    prune(now)


def prune(now=None) -> None:
    """Delete login rows nothing counts any more, then cap the rest. A row in a
    lockout is never deleted, so pruning can't lift one."""
    now = now or _now()
    t = VaultAttempt.__table__
    mine = t.c.scope_key.like(_PREFIX + "%")
    unlocked = or_(t.c.locked_until.is_(None), t.c.locked_until <= now)
    db.session.execute(delete(t).where(and_(
        mine, unlocked, or_(t.c.last_failed_at.is_(None),
                            t.c.last_failed_at < now - _STALE_AFTER))))
    count = db.session.execute(select(func.count()).select_from(t).where(mine)).scalar_one()
    if count > _MAX_ROWS:
        oldest = (select(t.c.id).where(mine, unlocked)
                  .order_by(t.c.last_failed_at.asc()).limit(count - _MAX_ROWS))
        db.session.execute(delete(t).where(t.c.id.in_(oldest)))

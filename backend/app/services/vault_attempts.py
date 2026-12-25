"""Failed vault-passphrase guesses, counted in the database.

The rate limiter in api/vault.py is the first line, but its counters live in
memory per gunicorn worker and reset on restart, so a household member guessing
a short PIN gets several times its budget and a fresh one after every reboot.
These counters are shared by every worker and survive restarts. Each failure
counts against the guesser AND the household; from the threshold on, each further
failure doubles a lockout (1 minute, 2, 4 …) during which no guess is tried at
all, the right one included. A guesser's own lockout is capped at a day; the
household's at 15 minutes, because it locks every member out, and one member
must not be able to do that for hours. A week with no failure forgets the
count, and a correct passphrase clears it.

Writes go through the request's session, so the caller commits (a wrong guess is
answered without one otherwise). Safe across workers: the increment is a single
UPDATE … SET failures = failures + 1.
"""
from datetime import timedelta

from sqlalchemy import case, or_, select
from sqlalchemy.exc import IntegrityError

from ..backup_guard import refuse_during_backup
from ..extensions import db
from ..models import VaultAttempt, gen_uuid, utcnow

# The in-memory per-minute budgets (10 a user, twice that a household), so a burst
# meets the same wall either way; past it the database's lockout keeps doubling.
USER_THRESHOLD = 10
HOUSEHOLD_THRESHOLD = 20
_FIRST_LOCK = timedelta(minutes=1)
_MAX_LOCK = timedelta(days=1)           # one guesser
HOUSEHOLD_MAX_LOCK = timedelta(minutes=15)  # every member: one can't lock out the rest
# Longer than the longest lockout, or one guess a day would never build a count.
_FORGET_AFTER = timedelta(days=7)


def _now():
    return utcnow().replace(tzinfo=None)  # naive UTC, like the DateTime columns


def _scopes(group_id, user_id):
    scopes = [(f"group:{group_id}", HOUSEHOLD_THRESHOLD, HOUSEHOLD_MAX_LOCK)]
    if user_id:
        scopes.append((f"user:{user_id}", USER_THRESHOLD, _MAX_LOCK))
    return scopes


def locked_out(group_id, user_id) -> bool:
    """True while this user or their household is in a lockout."""
    keys = [k for k, *_ in _scopes(group_id, user_id)]
    t = VaultAttempt.__table__
    now = _now()
    rows = db.session.execute(
        select(t.c.locked_until).where(t.c.scope_key.in_(keys))).scalars()
    return any(until is not None and until > now for until in rows)


def _bump(key: str, threshold: int, max_lock: timedelta, now) -> None:
    t = VaultAttempt.__table__
    stale = now - _FORGET_AFTER
    bump = (t.update().where(t.c.scope_key == key).values(
        failures=case((or_(t.c.last_failed_at.is_(None), t.c.last_failed_at < stale), 1),
                      else_=t.c.failures + 1),
        last_failed_at=now))
    if db.session.execute(bump).rowcount == 0:
        try:
            with db.session.begin_nested():
                db.session.execute(t.insert().values(
                    id=gen_uuid(), scope_key=key, failures=1, last_failed_at=now))
        except IntegrityError:  # another worker inserted it first
            db.session.execute(bump)
    failures = db.session.execute(
        select(t.c.failures).where(t.c.scope_key == key)).scalar_one()
    if failures >= threshold:
        lock = min(_FIRST_LOCK * (2 ** min(failures - threshold, 20)), max_lock)
        db.session.execute(
            t.update().where(t.c.scope_key == key).values(locked_until=now + lock))


def record_failure(group_id, user_id) -> None:
    refuse_during_backup()  # Core statements bypass the before_flush backstop
    now = _now()
    for key, threshold, max_lock in _scopes(group_id, user_id):
        _bump(key, threshold, max_lock, now)


def record_success(group_id, user_id) -> None:
    refuse_during_backup()
    keys = [k for k, *_ in _scopes(group_id, user_id)]
    t = VaultAttempt.__table__
    db.session.execute(t.delete().where(t.c.scope_key.in_(keys)))

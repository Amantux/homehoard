"""A temporary password for someone who forgot theirs. HomeHoard sends no email, so a
person has to hand it over: an owner on the Household page (api/groups.py), or whoever
runs the server with ``python3 -m app.reset_password`` (for an owner).

It is good for one thing: signing in to choose a new one (auth.enforce_password_change)."""
from __future__ import annotations

import secrets

from ..auth import hash_password
from ..timeutil import utcnow
from . import login_attempts, vault

# No 0/O, 1/I/L: read out and typed by hand. 16 of 31 symbols is about 79 bits.
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def _temporary_password() -> str:
    code = "".join(secrets.choice(_ALPHABET) for _ in range(16))
    return "-".join(code[i:i + 4] for i in range(0, 16, 4))


def give_temporary_password(user) -> str:
    """Replace the password and end every session of the user. Commits. Returns the
    temporary password: only its hash is kept, so this is the one time it can be shown."""
    temporary = _temporary_password()
    user.password_hash = hash_password(temporary)
    user.must_change_password = True
    # Both: a session is refused for either (auth._user_from_jwt), and only the second
    # has the precision to end one that began in this same second.
    user.password_changed_at = user.sessions_valid_after = utcnow()
    vault.lock_all_for_user(user.id)            # commits all of it
    # Wrong guesses at the old password must not keep them from replacing this one.
    login_attempts.reauth_succeeded(user.id)
    return temporary

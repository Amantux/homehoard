"""One-time setup code for the first account of a standalone install.

With sign-in on, whoever registers first becomes the owner. On a fresh
standalone install anyone who can reach the port first could be that person.
So until a real account exists, POST /users/register asks for a code that only
the operator can read: it is generated once, kept in ``<DATA_DIR>/.setup_code``
(0600), and printed to the container's output at startup. Using it deletes it.

Not used as a Home Assistant add-on (HA already decides who gets in, and the
first HA user is the owner) or in open mode (DISABLE_AUTH: there is no sign-in
to protect). An invitation never needs it: an owner issued that.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import sys

from flask import current_app

_LOGGER = logging.getLogger("homehoard.auth")

FILENAME = ".setup_code"
# No 0/O, 1/I/L: read off a log and typed by hand. 16 of 31 symbols ≈ 79 bits.
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_LENGTH = 16


def path() -> str:
    return os.path.join(current_app.config["DATA_DIR"], FILENAME)


def _normalise(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


def _formatted(code: str) -> str:
    return "-".join(code[i:i + 4] for i in range(0, len(code), 4))


def applies() -> bool:
    """Standalone with sign-in on: the only mode where a first registration
    could be anyone's."""
    cfg = current_app.config
    return not cfg.get("UNDER_SUPERVISOR") and not cfg["DISABLE_AUTH"]


def real_account_exists() -> bool:
    """Has anyone registered? Synthetic accounts (the shared local user the
    integration token is bound to, HA ingress users) exist from the first boot
    and don't count."""
    from .auth import DEFAULT_EMAIL
    from .extensions import db
    from .models import User

    return (db.session.query(User.id)
            .filter(User.ha_user_id.is_(None), User.email != DEFAULT_EMAIL)
            .first()) is not None


def required() -> bool:
    """Does the next registration (without an invitation) need the code?"""
    return applies() and not real_account_exists()


def _read() -> str:
    try:
        with open(path(), encoding="utf-8") as fh:
            return _normalise(fh.read())
    except OSError:
        return ""


def ensure() -> str:
    """The current code, generating and persisting it the first time. Race-safe
    across processes: written to a private temp file, then hard-linked into
    place, which fails if another process got there first (whose code wins).
    A data dir without hard links (some SMB or exFAT mounts) creates the file
    exclusively instead: still one winner, though for an instant it is empty."""
    existing = _read()
    if existing:
        return existing
    code = "".join(secrets.choice(_ALPHABET) for _ in range(_LENGTH))
    target = path()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = f"{target}.{secrets.token_hex(6)}.tmp"
    # os.open with the mode, so the file is never briefly world-readable.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(_formatted(code) + "\n")
        try:
            os.link(tmp, target)
        except FileExistsError:
            return _read()
        except OSError:
            return _create(target, code)
    finally:
        os.unlink(tmp)
    return code


def _create(target: str, code: str) -> str:
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return _read()
    with os.fdopen(fd, "w") as fh:
        fh.write(_formatted(code) + "\n")
    return code


def matches(supplied) -> bool:
    """Constant-time comparison (of digests, so the length isn't timed either).
    Spaces, dashes and case don't matter."""
    expected = _read()
    if not expected or not isinstance(supplied, str):
        return False
    given = _normalise(supplied)
    return hmac.compare_digest(hashlib.sha256(given.encode()).digest(),
                               hashlib.sha256(expected.encode()).digest())


def claim() -> str | None:
    """Take the code for one registration: an atomic rename, so of two concurrent
    first registrations only one gets it. None if it has just been taken. Pass the
    result to consume() once the account is committed, or release() if not."""
    taken = f"{path()}.{secrets.token_hex(6)}.claimed"
    try:
        os.rename(path(), taken)
    except FileNotFoundError:
        return None
    return taken


def consume(taken: str) -> None:
    try:
        os.unlink(taken)
    except OSError:
        pass


def release(taken: str) -> None:
    try:
        os.rename(taken, path())
    except OSError:
        pass


def prepare() -> None:
    """Generate and announce the code if there is none yet (a dev server that
    never ran the entrypoint, or the file was deleted)."""
    if not _read():
        announce()


def announce() -> None:
    """At startup: print the code while it is needed; delete a leftover one
    once it no longer is. Never raises: it must not stop the app booting."""
    try:
        if not applies():
            return
        if real_account_exists():
            if os.path.exists(path()):
                os.unlink(path())
            return
        if not current_app.config["ALLOW_REGISTRATION"]:
            return  # nobody can register anyway
        code = ensure()
        # Printed, never logged. The log also goes to a file other local users
        # and debug keys can read, its redaction can mistake a code for an API
        # key, and LOG_LEVEL=ERROR would hide it.
        print("No account exists yet. To create the first (owner) account, open "
              "HomeHoard, select Register and enter this setup code: "
              f"{_formatted(code)} (also in {path()}; HomeHoard deletes it after "
              "use).", file=sys.stderr, flush=True)
    except Exception as exc:  # noqa: BLE001 - best-effort, boot must go on
        _LOGGER.warning("could not prepare the setup code: %s", type(exc).__name__)

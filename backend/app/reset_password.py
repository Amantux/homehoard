"""Give an account a temporary password: ``python3 -m app.reset_password EMAIL``.

For an owner who forgot theirs, as nobody in the app can reset it. Whoever can run this
can already read the database, so it asks for nothing more. In the container:

    docker compose exec -w /app/backend homehoard python3 -m app.reset_password EMAIL

Prints the temporary password. Every session of that account ends, and the next sign-in
asks for a new password before anything else.

Exit codes: 0 done, 1 nothing was changed.
"""
from __future__ import annotations

import argparse
import os
import sys

from .settings import ConfigError, load_settings


def _become_data_owner(data_dir: str) -> None:
    """``docker exec`` runs as root, the server does not. A file root creates in the data
    directory (a log, the database's WAL) would stop the server from writing, so run as
    whoever owns the directory."""
    if os.geteuid() != 0:
        return
    owner = os.stat(data_dir)
    if owner.st_uid == 0:
        return
    os.setgroups([])
    os.setgid(owner.st_gid)
    os.setuid(owner.st_uid)


def reset(app, email: str) -> tuple[int, str]:
    """(exit code, what to print)."""
    from .auth import is_builtin_account
    from .backup_guard import BackupInProgress
    from .extensions import db
    from .models import User
    from .services.password_reset import give_temporary_password

    with app.app_context():
        user = db.session.query(User).filter_by(email=email.strip().lower()).first()
        if user is None:
            return 1, "No account has this email. Nothing changed."
        if is_builtin_account(user):
            return 1, ("This account signs in through Home Assistant and has no password. "
                       "Nothing changed.")
        user_id = user.id
        try:
            temporary = give_temporary_password(user)
        except BackupInProgress as exc:
            db.session.rollback()
            return 1, f"{exc} Nothing changed."
        app.logger.warning("password reset for user %s by the reset command", user_id)
    return 0, (f"Temporary password: {temporary}\n"
               "Sign in with it. HomeHoard then asks for a new password.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m app.reset_password",
        description="Give an account a temporary password.")
    parser.add_argument("email", metavar="EMAIL", help="the email of the account")
    args = parser.parse_args(argv)
    try:
        _become_data_owner(load_settings().data_dir)
    except ConfigError as exc:
        print("The HomeHoard configuration is not valid:", *exc.errors, sep="\n  - ", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"HomeHoard cannot use its data directory ({type(exc).__name__}). Make sure that "
              "HomeHoard has started one time.", file=sys.stderr)
        return 1
    os.environ["HBOX_WORKER_ENABLED"] = "false"  # the server has one
    from . import create_app
    code, message = reset(create_app(), args.email)
    # On purpose: showing the temporary password to the operator is what this
    # command is for. It goes to their terminal, never to the log.
    print(message, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())

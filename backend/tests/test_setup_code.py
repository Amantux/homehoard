"""The one-time setup code for a standalone install's first account (app/setup_code.py).

Standalone with sign-in on, the first registration takes the code; as a Home
Assistant add-on or in open mode nothing changes.
"""
import logging
import os
import stat

import pytest

from app import create_app, setup_code
from app.config import Config
from app.extensions import db, limiter
from app.models import Group, GroupInvitation, User, hash_token

pytestmark = pytest.mark.usefixtures("setup_code_on")

_REG = "/api/v1/users/register"
_STATUS = "/api/v1/users/register/status"


def _cfg(tmp_path, **over):
    class C(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/test.db"
        DISABLE_AUTH = False
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False
        PROXY_HOPS = 0
        WORKER_ENABLED = False
    for k, v in over.items():
        setattr(C, k, v)
    return C


@pytest.fixture()
def make_app(tmp_path):
    made = []

    def make(**over):
        app = create_app(_cfg(tmp_path, **over))
        made.append(app)
        return app

    yield make
    if limiter.enabled:
        limiter.reset()
    for app in made:
        with app.app_context():
            db.session.remove()
            db.drop_all()


def _code_file(app):
    return os.path.join(app.config["DATA_DIR"], setup_code.FILENAME)


def _announce(app):
    with app.app_context():
        setup_code.announce()


def _code(app):
    with open(_code_file(app)) as fh:
        return fh.read().strip()


def _body(email="o@o.com", **extra):
    return {"email": email, "password": "password", "name": "O", **extra}


class _Lines(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def test_the_first_account_needs_the_code_and_uses_it_up(make_app, capsys):
    app = make_app()
    c = app.test_client()
    # create_app reconfigures the root logger, so listen on the logger itself.
    seen = _Lines()
    logging.getLogger("homehoard.auth").addHandler(seen)
    try:
        _announce(app)
    finally:
        logging.getLogger("homehoard.auth").removeHandler(seen)
    code = _code(app)
    printed = capsys.readouterr().err.splitlines()
    # One line: the README tells people to grep for "setup code".
    assert any("setup code" in line and code in line and _code_file(app) in line
               for line in printed)
    # The log reaches a file that debug keys and other local users can read.
    assert not any(code in line for line in seen.lines)
    assert stat.S_IMODE(os.stat(_code_file(app)).st_mode) == 0o600

    assert c.get(_STATUS).get_json() == {"setupCodeRequired": True, "minPasswordLength": 8}
    assert c.post(_REG, json=_body()).status_code == 403
    r = c.post(_REG, json=_body(setupCode="AAAA-AAAA-AAAA-AAAA"))
    assert r.status_code == 403 and "setupCode" in r.get_json()["fields"]
    with app.app_context():
        assert db.session.query(User).filter_by(email="o@o.com").first() is None

    # Case, spaces and dashes don't matter.
    typed = code.replace("-", " ").lower()
    assert c.post(_REG, json=_body(setupCode=typed)).status_code == 201
    assert not [f for f in os.listdir(app.config["DATA_DIR"])
                if f.startswith(setup_code.FILENAME)], "no copy of the code is left behind"
    assert c.get(_STATUS).get_json() == {"setupCodeRequired": False, "minPasswordLength": 8}
    assert c.post("/api/v1/users/login",
                  json={"username": "o@o.com", "password": "password"}).status_code == 200


def test_only_the_first_account_needs_it(make_app):
    app = make_app(ALLOW_REGISTRATION=True)  # explicit: stays open after the first
    c = app.test_client()
    _announce(app)
    assert c.post(_REG, json=_body(setupCode=_code(app))).status_code == 201
    assert c.post(_REG, json=_body("second@o.com")).status_code == 201


def test_the_code_is_stable_until_used_and_cleared_once_an_account_exists(make_app):
    app = make_app(ALLOW_REGISTRATION=True)
    _announce(app)
    first = _code(app)
    _announce(app)  # a restart
    assert _code(app) == first
    app.test_client().post(_REG, json=_body(setupCode=first))
    with open(_code_file(app), "w") as fh:  # a leftover, e.g. restored from a backup
        fh.write(first)
    _announce(app)
    assert not os.path.exists(_code_file(app))


def test_a_dev_server_without_the_entrypoint_still_gets_a_code(make_app):
    app = make_app()
    c = app.test_client()
    assert c.post(_REG, json=_body()).status_code == 403
    assert os.path.exists(_code_file(app))
    assert c.post(_REG, json=_body(setupCode=_code(app))).status_code == 201


def test_an_invitation_never_needs_it(make_app):
    app = make_app()
    with app.app_context():
        group = Group(name="Home")
        db.session.add(group)
        db.session.flush()
        db.session.add(GroupInvitation(token=hash_token("invite-token-xyz"), uses=1,
                                       expires_at="", group_id=group.id))
        db.session.commit()
    r = app.test_client().post(_REG, json=_body(token="invite-token-xyz"))
    assert r.status_code == 201


@pytest.mark.parametrize("token", ["garbage", True, 1, {"a": 1}, ["x"], " "])
def test_a_bogus_invitation_token_does_not_skip_the_code(make_app, token):
    """Any token skips the code check, so the invitation check must refuse it."""
    app = make_app(ALLOW_REGISTRATION=True)
    _announce(app)
    code = _code(app)
    r = app.test_client().post(_REG, json=_body(token=token))
    assert r.status_code == 422
    with app.app_context():
        assert db.session.query(User).filter_by(email="o@o.com").first() is None
    assert _code(app) == code


def test_a_data_dir_without_hard_links_still_gets_a_code(make_app, monkeypatch):
    """Some SMB/exFAT mounts refuse link(): the code must still be written, or the
    first registration answers 403 for ever."""
    def no_links(*_a, **_k):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(setup_code.os, "link", no_links)
    app = make_app(ALLOW_REGISTRATION=True)
    _announce(app)
    code = _code(app)
    assert stat.S_IMODE(os.stat(_code_file(app)).st_mode) == 0o600
    assert not [f for f in os.listdir(app.config["DATA_DIR"]) if f.endswith(".tmp")]
    with app.app_context():
        assert setup_code.ensure().replace("-", "") == code.replace("-", "")
    assert app.test_client().post(_REG, json=_body(setupCode=code)).status_code == 201


def test_two_racing_first_registrations_cannot_both_use_it(make_app):
    app = make_app()
    with app.app_context():
        setup_code.ensure()
        taken = setup_code.claim()
        assert taken and setup_code.claim() is None
        setup_code.release(taken)  # e.g. the commit failed: the code is back
        assert setup_code.matches(_code(app))


def test_a_failed_commit_gives_the_code_back(make_app, monkeypatch):
    app = make_app()
    _announce(app)
    code = _code(app)

    def fail():
        raise RuntimeError("disk full")

    c = app.test_client()
    monkeypatch.setattr(db.session, "commit", fail)
    try:
        status = c.post(_REG, json=_body(setupCode=code)).status_code
    except RuntimeError:
        status = 500
    monkeypatch.undo()
    assert status == 500
    assert _code(app) == code


def test_guessing_the_code_is_limited_across_restarts(make_app):
    from app.services import login_attempts

    app = make_app(RATELIMIT_ENABLED=True, RATELIMIT_STORAGE_URI="memory://")
    _announce(app)
    c = app.test_client()
    for i in range(login_attempts.ACCOUNT.threshold):
        limiter.reset()  # past the in-memory 5/minute: the database still counts
        assert c.post(_REG, json=_body(setupCode=f"WRONG{i}")).status_code == 403
    limiter.reset()
    assert c.post(_REG, json=_body(setupCode=_code(app))).status_code == 429


# --- Home Assistant and open mode: no code, no new step ----------------------

def test_as_a_home_assistant_add_on_nothing_changes(make_app, monkeypatch):
    monkeypatch.setenv("SUPERVISOR_TOKEN", "supervisor-token")
    app = make_app(ALLOW_REGISTRATION=True)
    assert app.config["UNDER_SUPERVISOR"]
    _announce(app)
    assert not os.path.exists(_code_file(app))
    c = app.test_client()
    assert c.get(_STATUS).get_json() == {"setupCodeRequired": False, "minPasswordLength": 8}
    assert c.post(_REG, json=_body()).status_code == 201
    assert not os.path.exists(_code_file(app))


def test_in_open_mode_nothing_changes(make_app):
    app = make_app(DISABLE_AUTH=True)
    _announce(app)
    assert not os.path.exists(_code_file(app))
    c = app.test_client()
    assert c.get(_STATUS).get_json() == {"setupCodeRequired": False, "minPasswordLength": 8}
    assert c.get("/api/v1/users/self").status_code == 200

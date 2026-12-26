import socket

import pytest

from app import create_app, setup_code
from app.config import Config
from app.extensions import db

_REAL_SETUP_CODE_APPLIES = setup_code.applies


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """No test reaches a server, whichever HTTP library it uses: a name does not
    resolve, as on a machine that is offline, and a connection fails the test."""
    lookup = socket.getaddrinfo

    def getaddrinfo(host, *args, **kw):
        kw["flags"] = kw.get("flags", 0) | (0 if host == "localhost" else socket.AI_NUMERICHOST)
        return lookup(host, *args, **kw)

    def local_only(real):
        def connect(sock, address):
            if sock.family != socket.AF_UNIX and address[0] not in ("127.0.0.1", "::1"):
                pytest.fail(f"a test tried to reach {address[0]}")
            return real(sock, address)
        return connect

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, local_only(getattr(socket.socket, name)))


@pytest.fixture(autouse=True)
def _no_setup_code(monkeypatch):
    """Nearly every test registers a first account on a standalone app with sign-in
    on, which outside tests takes the one-time setup code (app/setup_code.py).
    Tests of that code ask for `setup_code_on`."""
    monkeypatch.setattr(setup_code, "applies", lambda: False)


@pytest.fixture()
def setup_code_on(monkeypatch):
    monkeypatch.setattr(setup_code, "applies", _REAL_SETUP_CODE_APPLIES)


@pytest.fixture()
def app(tmp_path):
    class TestConfig(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/test.db"
        DISABLE_AUTH = False
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False
        PROXY_HOPS = 0
        WORKER_ENABLED = False  # tests drive job functions directly, no poller thread
        # Set explicitly, so registration stays open past the first account (left
        # at the default it closes itself: see test_registration_lifecycle.py).
        ALLOW_REGISTRATION = True

    app = create_app(TestConfig)
    # Model the add-on: honour HA ingress identity from 172.30.32.2 (outside the
    # Supervisor it is ignored — see test_auth_hardening_minor.py).
    app.config["INGRESS_TRUSTED"] = True
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def auth_client(client):
    client.post(
        "/api/v1/users/register",
        json={"email": "t@t.com", "password": "password", "name": "T"},
    )
    token = client.post(
        "/api/v1/users/login", json={"username": "t@t.com", "password": "password"}
    ).get_json()["token"]
    client.environ_base["HTTP_AUTHORIZATION"] = token
    return client


@pytest.fixture()
def noauth_app(tmp_path):
    class NoAuthConfig(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/test.db"
        DISABLE_AUTH = True
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False
        PROXY_HOPS = 0
        WORKER_ENABLED = False  # a live poller would outlive the drop_all below

    app = create_app(NoAuthConfig)
    app.config["INGRESS_TRUSTED"] = True  # as for `app` above
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def gid(app, auth_client):
    """The group the authenticated test client is acting as.

    Resolved through the USER, deliberately: the hand-rolled copies came in two
    flavours — `User(email=...).group_id` and `Group.first().id` — which agree
    only while a test has exactly one household. Once a test registers a second,
    `Group.first()` returns whichever row the DB hands back first, so a
    cross-tenant assertion can quietly check the wrong household."""
    from app.models import User
    with app.app_context():
        return db.session.query(User).filter_by(
            email="t@t.com").first().group_id

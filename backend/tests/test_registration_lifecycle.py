"""HH-13: registration closes by itself once the first account exists, unless
the operator set ALLOW_REGISTRATION explicitly; invitations keep working.
HH-24: register answers the same whether or not the email is taken."""
import pytest

from app import create_app
from app.auth import _default_user
from app.config import Config
from app.extensions import db
from app.models import User

H = "/api/v1"


def _make(tmp_path, **extra):
    attrs = dict(DATA_DIR=str(tmp_path), DATABASE_URL=f"sqlite:///{tmp_path}/r.db",
                 DISABLE_AUTH=False, SECRET_KEY="test-secret-key-that-is-long-enough-32b",
                 RATELIMIT_ENABLED=False, WORKER_ENABLED=False, **extra)
    return create_app(type("C", (Config,), attrs))


@pytest.fixture()
def default_app(tmp_path):
    """ALLOW_REGISTRATION left at its default (true, not explicitly set)."""
    app = _make(tmp_path)
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


def _reg(c, email, **extra):
    return c.post(f"{H}/users/register",
                  json={"email": email, "password": "password", "name": "N", **extra})


def _login(c, email):
    return c.post(f"{H}/users/login",
                  json={"username": email, "password": "password"}).get_json()["token"]


def test_default_registration_closes_after_the_first_account(default_app):
    assert default_app.config["SETTINGS"].sources["ALLOW_REGISTRATION"] == "default"
    c = default_app.test_client()
    assert _reg(c, "first@x.com").status_code == 201
    r = _reg(c, "second@x.com")
    assert r.status_code == 403
    with default_app.app_context():
        assert db.session.query(User).filter_by(email="second@x.com").first() is None


def test_synthetic_accounts_do_not_close_it(default_app):
    """The integration token's local user exists from first boot (auth on too)."""
    with default_app.test_request_context():
        _default_user()
    c = default_app.test_client()
    assert _reg(c, "first@x.com").status_code == 201


def test_an_invitation_still_works_once_closed(default_app):
    c = default_app.test_client()
    _reg(c, "owner@x.com")
    tok = _login(c, "owner@x.com")
    inv = c.post(f"{H}/groups/invitations", json={"uses": 1},
                 headers={"Authorization": tok}).get_json()["token"]
    assert _reg(c, "member@x.com", token=inv).status_code == 201
    with default_app.app_context():
        m = db.session.query(User).filter_by(email="member@x.com").one()
        o = db.session.query(User).filter_by(email="owner@x.com").one()
        assert m.group_id == o.group_id and not m.is_owner


def test_explicitly_enabled_stays_open(tmp_path):
    app = _make(tmp_path, ALLOW_REGISTRATION=True)
    c = app.test_client()
    assert _reg(c, "a@x.com").status_code == 201
    assert _reg(c, "b@x.com").status_code == 201


def test_explicit_env_true_counts_as_explicit():
    from app.settings import load_settings
    s = load_settings(env={"HBOX_ALLOW_REGISTRATION": "true"}, ha_options={})
    assert s.sources["ALLOW_REGISTRATION"] == "env"


def test_explicitly_disabled_refuses_even_an_invitation(tmp_path):
    app = _make(tmp_path, ALLOW_REGISTRATION=False)
    c = app.test_client()
    assert _reg(c, "a@x.com").status_code == 403
    assert _reg(c, "b@x.com", token="whatever").status_code == 403


# --- account enumeration (HH-24) ------------------------------------------

def test_register_answers_the_same_for_a_taken_email(client):
    first = _reg(client, "taken@x.com")
    again = _reg(client, "taken@x.com")
    assert first.status_code == again.status_code == 201
    assert first.get_json() == again.get_json()


def test_a_taken_email_changes_nothing(app, client):
    _reg(client, "taken@x.com")
    client.post(f"{H}/users/register",
                json={"email": "taken@x.com", "password": "other-password", "name": "Mallory"})
    with app.app_context():
        assert db.session.query(User).filter_by(email="taken@x.com").count() == 1
        assert db.session.query(User).filter_by(email="taken@x.com").one().name == "N"
    # the original password still signs in, the new one doesn't
    assert client.post(f"{H}/users/login", json={"username": "taken@x.com",
                                                 "password": "other-password"}).status_code == 401


def test_a_taken_email_does_not_use_up_an_invitation(app, client):
    _reg(client, "owner@x.com")
    tok = _login(client, "owner@x.com")
    inv = client.post(f"{H}/groups/invitations", json={"uses": 1},
                      headers={"Authorization": tok}).get_json()["token"]
    assert _reg(client, "owner@x.com", token=inv).status_code == 201
    assert _reg(client, "new@x.com", token=inv).status_code == 201
    with app.app_context():
        assert db.session.query(User).filter_by(email="new@x.com").count() == 1

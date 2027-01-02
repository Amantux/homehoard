"""HH-07: browser-origin defences.

With auth off there is no credential, so the browser's same-origin rules are the
only barrier. Three guards close the gaps a hostile page could use:

* json_body() refuses an uncredentialed body that isn't declared JSON (text/plain
  needs no CORS preflight);
* a mutating /api/v1 request labelled ``Sec-Fetch-Site: cross-site`` is refused;
* in open mode an uncredentialed /api request must name a known Host (DNS rebinding).
"""
import pytest

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import ApiToken, Location

H = "/api/v1"


def _count(app, model):
    with app.app_context():
        return db.session.query(model).count()


# --- content type --------------------------------------------------------

def test_open_mode_text_plain_post_is_refused_and_writes_nothing(noauth_app):
    c = noauth_app.test_client()
    r = c.post(f"{H}/tokens", data='{"name": "attacker"}', content_type="text/plain")
    assert r.status_code == 415
    assert "JSON" in r.get_json()["error"]
    assert _count(noauth_app, ApiToken) == 0


def test_open_mode_form_post_is_refused(noauth_app):
    c = noauth_app.test_client()
    r = c.post(f"{H}/locations", data={"name": "x"})
    assert r.status_code == 415
    assert _count(noauth_app, Location) == 0


def test_open_mode_json_post_still_works(noauth_app):
    c = noauth_app.test_client()
    r = c.post(f"{H}/locations", json={"name": "Shed"})
    assert r.status_code == 201


def test_token_bearing_client_may_omit_the_content_type(auth_client, app):
    """Machine clients authenticate by header, which a cross-site page can't send
    without a preflight, so their sloppy content type is still tolerated."""
    r = auth_client.post(f"{H}/locations", data='{"name": "Shed"}', content_type="text/plain")
    assert r.status_code == 201


def test_login_still_accepts_a_form(client):
    client.post(f"{H}/users/register",
                json={"email": "f@f.com", "password": "password", "name": "F"})
    r = client.post(f"{H}/users/login", data={"username": "f@f.com", "password": "password"})
    assert r.status_code == 200 and r.get_json()["token"].startswith("Bearer ")


# --- Sec-Fetch-Site ------------------------------------------------------

def test_cross_site_write_is_refused(noauth_app):
    c = noauth_app.test_client()
    r = c.post(f"{H}/locations", json={"name": "x"}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert _count(noauth_app, Location) == 0


def test_cross_site_write_is_refused_with_auth_on_too(auth_client, app):
    r = auth_client.post(f"{H}/locations", json={"name": "x"},
                         headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert _count(app, Location) == 0


@pytest.mark.parametrize("site", ["same-origin", "same-site", "none", None])
def test_same_origin_and_headerless_writes_pass(noauth_app, site):
    c = noauth_app.test_client()
    headers = {"Sec-Fetch-Site": site} if site else {}
    assert c.post(f"{H}/locations", json={"name": "x"}, headers=headers).status_code == 201


def test_cross_site_read_is_not_refused(noauth_app):
    c = noauth_app.test_client()
    r = c.get(f"{H}/locations", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 200


def test_cross_site_write_from_an_allowlisted_cors_origin_passes(tmp_path):
    class C(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/c.db"
        DISABLE_AUTH = False
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False
        WORKER_ENABLED = False
        ALLOW_REGISTRATION = True
        CORS_ORIGINS = ("https://dash.example",)

    app = create_app(C)
    c = app.test_client()
    try:
        c.post(f"{H}/users/register", json={"email": "o@o.com", "password": "password",
                                            "name": "O"})
        tok = c.post(f"{H}/users/login",
                     json={"username": "o@o.com", "password": "password"}).get_json()["token"]
        r = c.post(f"{H}/locations", json={"name": "x"},
                   headers={"Authorization": tok, "Sec-Fetch-Site": "cross-site",
                            "Origin": "https://dash.example"})
        assert r.status_code == 201
        r = c.post(f"{H}/locations", json={"name": "y"},
                   headers={"Authorization": tok, "Sec-Fetch-Site": "cross-site",
                            "Origin": "https://evil.example"})
        assert r.status_code == 403
    finally:
        with app.app_context():
            db.session.remove()
            db.drop_all()


# --- Host (DNS rebinding) ------------------------------------------------

@pytest.mark.parametrize("host", ["evil.example", "evil.example:7745", "rebind.attacker.io"])
def test_open_mode_unknown_host_is_refused(noauth_app, host):
    c = noauth_app.test_client()
    r = c.get(f"{H}/users/self", headers={"Host": host})
    assert r.status_code == 421
    assert "public_url" in r.get_json()["error"]


@pytest.mark.parametrize("host", ["localhost", "localhost:7745", "127.0.0.1:7745",
                                  "192.168.1.20:7745", "[::1]:7745", "app.localhost"])
def test_open_mode_loopback_and_ip_hosts_pass(noauth_app, host):
    c = noauth_app.test_client()
    assert c.get(f"{H}/users/self", headers={"Host": host}).status_code == 200


def test_open_mode_public_url_host_passes(tmp_path):
    class C(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/p.db"
        DISABLE_AUTH = True
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False
        WORKER_ENABLED = False
        PUBLIC_URL = "https://Inventory.Example.org/hh"

    app = create_app(C)
    c = app.test_client()
    try:
        assert c.get(f"{H}/users/self",
                     headers={"Host": "inventory.example.org"}).status_code == 200
        assert c.get(f"{H}/users/self", headers={"Host": "other.example.org"}).status_code == 421
    finally:
        with app.app_context():
            db.session.remove()
            db.drop_all()


def test_open_mode_host_check_exempts_ingress_and_credentials(noauth_app):
    c = noauth_app.test_client()
    # HA ingress: Host is Home Assistant's own name.
    r = c.get(f"{H}/users/self", headers={"Host": "homeassistant.local:8123"},
              environ_overrides={"REMOTE_ADDR": "172.30.32.2"})
    assert r.status_code == 200
    # A credential is checked on its own merits (here: invalid → 401, not 421).
    r = c.get(f"{H}/users/self", headers={"Host": "local-homehoard:7745",
                                          "Authorization": "Bearer hh_nope"})
    assert r.status_code == 401


def test_host_check_is_open_mode_only(auth_client):
    r = auth_client.get(f"{H}/users/self", headers={"Host": "evil.example"})
    assert r.status_code == 200


def test_spa_shell_is_not_host_checked(noauth_app):
    c = noauth_app.test_client()
    assert c.get("/", headers={"Host": "evil.example"}).status_code != 421

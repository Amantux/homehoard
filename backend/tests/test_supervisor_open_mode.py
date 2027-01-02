"""HH-02 (REST half): as an add-on, open mode trusts the ingress peer and loopback,
not every container on the hassio network.

Standalone open mode keeps its documented behaviour (any peer is the shared
owner, with a warning); only a Supervisor-managed install narrows it.
"""
import pytest

H = "/api/v1"
INGRESS = "172.30.32.2"


@pytest.fixture()
def sup_app(noauth_app):
    noauth_app.config["UNDER_SUPERVISOR"] = True
    return noauth_app


def _get(app, peer, **kw):
    return app.test_client().get(f"{H}/users/self", environ_base={"REMOTE_ADDR": peer}, **kw)


@pytest.mark.parametrize("peer", ["172.30.33.7", "172.30.32.1", "192.168.1.40", "10.0.0.5"])
def test_other_peers_get_401_under_the_supervisor(sup_app, peer):
    assert _get(sup_app, peer).status_code == 401


@pytest.mark.parametrize("peer", [INGRESS, "127.0.0.1", "::1"])
def test_ingress_and_loopback_keep_the_shared_owner(sup_app, peer):
    r = _get(sup_app, peer)
    assert r.status_code == 200
    assert r.get_json()["item"]["isOwner"] is True


def test_a_token_still_works_from_any_peer(sup_app):
    """The HA integration calls by container hostname with the discovery token."""
    c = sup_app.test_client()
    raw = c.post(f"{H}/tokens", json={"name": "ha"},
                 environ_base={"REMOTE_ADDR": "127.0.0.1"}).get_json()["token"]
    r = c.get(f"{H}/users/self", headers={"Authorization": f"Bearer {raw}"},
              environ_base={"REMOTE_ADDR": "172.30.33.7"})
    assert r.status_code == 200


def test_unauthenticated_routes_stay_reachable(sup_app):
    c = sup_app.test_client()
    assert c.get(f"{H}/ready", environ_base={"REMOTE_ADDR": "172.30.33.7"}).status_code == 200


def test_standalone_open_mode_is_unchanged(noauth_app):
    assert not noauth_app.config["UNDER_SUPERVISOR"]
    assert _get(noauth_app, "10.0.0.5").status_code == 200


def test_flag_follows_the_supervisor_token(tmp_path, monkeypatch):
    from app import create_app
    from app.config import Config
    from app.extensions import db

    class C(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/s.db"
        DISABLE_AUTH = True
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False
        WORKER_ENABLED = False

    monkeypatch.setenv("SUPERVISOR_TOKEN", "x")
    app = create_app(C)
    try:
        assert app.config["UNDER_SUPERVISOR"] is True
        assert _get(app, "172.30.33.7").status_code == 401
    finally:
        with app.app_context():
            db.session.remove()
            db.drop_all()

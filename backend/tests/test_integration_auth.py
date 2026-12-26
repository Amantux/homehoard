"""Auth-resolution + integration-token behaviour for the companion HA integration.

The integration polls the REST API directly (not via ingress), so a Bearer API
key must authenticate it in EVERY mode, and the minted token must be stable and
bound to the household the ingress users share.
"""
import pytest

from app import create_app
from app.config import Config
from app.extensions import db
from app.integration_token import TOKEN_NAME, ensure_integration_token

SUMMARY = "/api/v1/ha/summary"          # auth-gated poll endpoint (login_required)
SUP = {"REMOTE_ADDR": "172.30.32.2"}    # the Supervisor ingress peer
LAN = {"REMOTE_ADDR": "192.168.1.50"}   # an untrusted direct-port client


@pytest.fixture()
def noauth_app(tmp_path):
    """DISABLE_AUTH (ingress/open) mode."""
    class C(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/na.db"
        DISABLE_AUTH = True
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False
        PROXY_HOPS = 0

    app = create_app(C)
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


# --- Bearer is authoritative even when auth is "disabled" -------------------

def test_invalid_api_key_under_disable_auth_returns_401(noauth_app):
    # Regression guard: a present-but-invalid Bearer must NOT silently downgrade
    # to the shared user just because DISABLE_AUTH is set.
    client = noauth_app.test_client()

    prefixed = client.get(SUMMARY, headers={"Authorization": "Bearer hbox_not_a_real_key"})
    junk = client.get(SUMMARY, headers={"Authorization": "Bearer totally-bogus"})

    assert prefixed.status_code == 401
    assert junk.status_code == 401


def test_valid_api_key_under_disable_auth_returns_200(noauth_app):
    raw = ensure_integration_token(noauth_app)
    client = noauth_app.test_client()

    resp = client.get(SUMMARY, headers={"Authorization": f"Bearer {raw}"})

    assert resp.status_code == 200


# --- Ingress identity works independently of the DISABLE_AUTH toggle --------

def test_ingress_identity_honored_when_auth_enabled(client):
    # DISABLE_AUTH is False here (the default `app`/`client` fixture); a
    # trusted-peer ingress request must resolve an identity — this was the bug:
    # the DISABLE_AUTH branch short-circuited BEFORE the ingress check, so a
    # hardened install 401'd every browser request behind ingress.
    resp = client.get(
        SUMMARY,
        headers={"X-Remote-User-Id": "ha-abc", "X-Remote-User-Display-Name": "Alex"},
        environ_overrides=SUP,
    )

    assert resp.status_code == 200


def test_forged_ingress_headers_from_untrusted_peer_rejected(client):
    # The same identity headers from a non-Supervisor address must not authenticate.
    resp = client.get(
        SUMMARY,
        headers={"X-Remote-User-Id": "ha-abc", "X-Remote-User-Display-Name": "Alex"},
        environ_overrides=LAN,
    )

    assert resp.status_code == 401


def test_forged_xforwarded_for_supervisor_rejected(tmp_path):
    # The trust boundary reads the UNPROXIED TCP peer (_raw_peer), so even with a
    # proxy configured (PROXY_HOPS=1, as the add-on sets), a client-supplied
    # X-Forwarded-For claiming the Supervisor address cannot spoof ingress trust.
    class ProxyConfig(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/proxy.db"
        DISABLE_AUTH = False
        PROXY_HOPS = 1
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False

    proxy_app = create_app(ProxyConfig)
    try:
        resp = proxy_app.test_client().get(
            SUMMARY,
            headers={"X-Remote-User-Id": "ha-1", "X-Remote-User-Display-Name": "Alex",
                     "X-Forwarded-For": "172.30.32.2"},
            environ_overrides=LAN,     # true TCP peer is the untrusted LAN client
        )
        assert resp.status_code == 401
    finally:
        with proxy_app.app_context():
            db.session.remove()
            db.drop_all()


# --- Minted integration token ----------------------------------------------

def test_ensure_integration_token_is_stable(app):
    first = ensure_integration_token(app)
    second = ensure_integration_token(app)

    assert first and first.startswith("hh_")
    assert first == second  # reused, not rotated on the second call


def test_ensure_integration_token_authenticates(app):
    raw = ensure_integration_token(app)
    client = app.test_client()

    resp = client.get(SUMMARY, headers={"Authorization": f"Bearer {raw}"})

    assert resp.status_code == 200


def test_integration_token_is_named_and_revocable(app):
    ensure_integration_token(app)
    from app.models import ApiToken

    with app.app_context():
        rows = db.session.query(ApiToken).filter_by(name=TOKEN_NAME).all()

    assert len(rows) == 1  # exactly one, and it shows up in Settings → API keys


def test_integration_token_binds_to_ingress_household(client, app):
    # Regression for the group-divergence bug: an HA user provisioned via ingress
    # FIRST creates the household group; the integration token minted afterwards
    # must land in that SAME group, or the integration reads an empty household.
    client.get(  # provision the ingress user (and its group) first
        SUMMARY,
        headers={"X-Remote-User-Id": "ha-1", "X-Remote-User-Display-Name": "Alex"},
        environ_overrides=SUP,
    )
    raw = ensure_integration_token(app)

    from app.models import ApiToken, Group, User, hash_token

    with app.app_context():
        ingress_user = db.session.query(User).filter_by(ha_user_id="ha-1").first()
        token = db.session.query(ApiToken).filter_by(token_hash=hash_token(raw)).first()

        assert db.session.query(Group).count() == 1  # no second household minted
        assert token.group_id == ingress_user.group_id


def test_integration_token_binds_household_when_minted_first(app):
    # The REAL startup order: the entrypoint mints the token BEFORE any HA user
    # exists, so _default_user creates the household group; a later ingress user
    # must JOIN it (and become owner), not fork a second household.
    raw = ensure_integration_token(app)
    ic = app.test_client()
    ic.get(  # first ingress user arrives after the token was minted
        SUMMARY,
        headers={"X-Remote-User-Id": "ha-late", "X-Remote-User-Display-Name": "Alex"},
        environ_overrides=SUP,
    )

    from app.models import ApiToken, Group, User, hash_token

    with app.app_context():
        ha_user = db.session.query(User).filter_by(ha_user_id="ha-late").first()
        token = db.session.query(ApiToken).filter_by(token_hash=hash_token(raw)).first()

        assert db.session.query(Group).count() == 1          # one shared household
        assert token.group_id == ha_user.group_id            # token + HA user converge
        assert ha_user.is_owner is True                      # first real HA user owns it


def test_default_user_password_is_not_a_known_login_backdoor(app):
    # Regression: the account _default_user()/_ingress_user() synthesize must
    # NOT be reachable via a plain password login — it's minted at startup on
    # every Supervisor-run install (open OR hardened) so the integration token
    # has a household to bind to, and a fixed literal password would be a
    # public, guessable owner login on every install.
    ensure_integration_token(app)
    client = app.test_client()

    resp = client.post(
        "/api/v1/users/login",
        json={"username": "local@easyinventory", "password": "unused"},
    )

    assert resp.status_code == 401


def test_preexisting_backdoor_password_is_rotated_on_upgrade(app):
    # Installs that ran BEFORE this fix already have a local@easyinventory row
    # with the literal "unused" password persisted in their database —
    # rotating the password only in the create branch would leave every such
    # upgrade exposed forever, since _default_user()/_ingress_user() just
    # return the existing row. Simulate that pre-existing state and confirm
    # it heals.
    from app.auth import DEFAULT_EMAIL, hash_password
    from app.models import Group, User

    with app.app_context():
        group = Group(name="Home", currency="usd")
        db.session.add(group)
        db.session.flush()
        db.session.add(User(name="Local User", email=DEFAULT_EMAIL,
                             password_hash=hash_password("unused"),
                             is_owner=True, group_id=group.id))
        db.session.commit()

    client = app.test_client()
    refused = client.post(
        "/api/v1/users/login",
        json={"username": DEFAULT_EMAIL, "password": "unused"},
    )
    # Refused by login itself, before anything has rotated the stored password.
    assert refused.status_code == 401

    from app.auth import _default_user, verify_password
    with app.app_context():
        user = db.session.query(User).filter_by(email=DEFAULT_EMAIL).one()
        assert verify_password("unused", user.password_hash)  # sanity: not rotated yet
        user = _default_user()  # e.g. the startup integration-token mint resolving it
        assert not verify_password("unused", user.password_hash)

    healed = client.post(
        "/api/v1/users/login",
        json={"username": DEFAULT_EMAIL, "password": "unused"},
    )
    assert healed.status_code == 401


def test_old_default_password_is_refused_only_for_built_in_accounts(app):
    from app.auth import hash_password
    from app.models import Group, User

    with app.app_context():
        group = Group(name="Home", currency="usd")
        db.session.add(group)
        db.session.flush()
        for email, ha_id in (("ha:abc", "abc"), ("person@example.com", None)):
            db.session.add(User(name="U", email=email, ha_user_id=ha_id,
                                password_hash=hash_password("unused"),
                                is_owner=False, group_id=group.id))
        db.session.commit()

    client = app.test_client()
    codes = [client.post("/api/v1/users/login",
                         json={"username": e, "password": "unused"}).status_code
             for e in ("ha:abc", "person@example.com")]
    assert codes == [401, 200]


def test_valid_jwt_authenticates_through_reordered_branch(client):
    client.post(
        "/api/v1/users/register",
        json={"email": "j@j.com", "password": "password", "name": "J"},
    )
    token = client.post(
        "/api/v1/users/login", json={"username": "j@j.com", "password": "password"}
    ).get_json()["token"]

    resp = client.get(SUMMARY, headers={"Authorization": token})

    assert resp.status_code == 200


# --- Group-bootstrap hardening (concurrency race + ambiguous-household IDOR) --

def test_concurrent_group_bootstrap_creates_only_one_household(app):
    # Two DIFFERENT HA users hitting different gunicorn workers for the first
    # time could each observe zero households and both insert one — Group has
    # no unique constraint to catch that, and unlike two callers racing to
    # create the SAME shared local user, distinct ha_user_ids don't share a
    # unique constraint that would incidentally roll one back. The fcntl lock
    # in _group_bootstrap_lock() must serialize them.
    #
    # The probe fires AFTER the existing-households read, while (in
    # production) still holding the lock. The first caller through pauses
    # briefly so a second, concurrent caller gets a real chance to run its own
    # read before either inserts — reproducing the actual race window. With
    # the lock held, the second caller can't even reach the probe until the
    # first releases it, so it naturally sees the first caller's new household
    # and joins it instead. The pause has a timeout, so a correctly-serialized
    # run never blocks on the second caller showing up.
    import threading

    from app import auth
    from app.models import Group

    calls = []
    calls_lock = threading.Lock()
    proceed = threading.Event()

    def synced_probe():
        with calls_lock:
            is_first = not calls
            calls.append(1)
        if is_first:
            proceed.wait(timeout=0.3)
        else:
            proceed.set()

    orig_probe = auth._group_race_probe
    auth._group_race_probe = synced_probe

    errors = []

    def worker(ha_id):
        try:
            with app.test_request_context(
                headers={"X-Remote-User-Id": ha_id, "X-Remote-User-Display-Name": "A"},
                environ_overrides=SUP,
            ):
                auth._ingress_user()
                db.session.remove()
        except Exception as exc:  # noqa: BLE001 - surfaced via `errors` below
            errors.append(exc)

    try:
        t1 = threading.Thread(target=worker, args=("ha-1",))
        t2 = threading.Thread(target=worker, args=("ha-2",))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
    finally:
        auth._group_race_probe = orig_probe

    assert not errors
    with app.app_context():
        assert db.session.query(Group).count() == 1


def test_synthetic_account_does_not_join_an_ambiguous_household(app):
    # If self-registration already produced more than one household before any
    # synthetic/service account exists, joining "the oldest" would make a
    # machine-bound account (the HA integration token) or an open-mode user an
    # owner inside a household that isn't the operator's. Isolate it instead.
    from app.auth import _default_user
    from app.models import Group

    with app.app_context():
        g1 = Group(name="Home", currency="usd")
        g2 = Group(name="Home", currency="usd")
        db.session.add_all([g1, g2])
        db.session.commit()
        g1_id, g2_id = g1.id, g2.id

    with app.app_context():
        user = _default_user()

        assert user.group_id not in (g1_id, g2_id)
        assert db.session.query(Group).count() == 3


def test_startup_replaces_the_old_default_password(app):
    from app import _init_schema
    from app.auth import DEFAULT_EMAIL, hash_password, verify_password
    from app.models import Group, User

    rows = ((DEFAULT_EMAIL, None), ("ha:abc", "abc"), ("person@example.com", None))
    with app.app_context():
        group = Group(name="Home", currency="usd")
        db.session.add(group)
        db.session.flush()
        for email, ha_id in rows:
            db.session.add(User(name="U", email=email, ha_user_id=ha_id,
                                password_hash=hash_password("unused"),
                                is_owner=False, group_id=group.id))
        db.session.commit()

    _init_schema(app)

    with app.app_context():
        left = [email for email, _ in rows if verify_password(
            "unused", db.session.query(User).filter_by(email=email).one().password_hash)]
    assert left == ["person@example.com"]


def test_a_built_in_account_cannot_set_a_password(app):
    from app.auth import DEFAULT_EMAIL, create_token, hash_password, verify_password
    from app.models import Group, User

    with app.app_context():
        group = Group(name="Home", currency="usd")
        db.session.add(group)
        db.session.flush()
        user = User(name="U", email=DEFAULT_EMAIL, password_hash=hash_password("unused"),
                    is_owner=True, group_id=group.id)
        db.session.add(user)
        db.session.commit()
        token = create_token(user)

    resp = app.test_client().put(
        "/api/v1/users/change-password", headers={"Authorization": f"Bearer {token}"},
        json={"current": "unused", "new": "a-new-password-1"})
    assert resp.status_code == 403
    with app.app_context():
        user = db.session.query(User).filter_by(email=DEFAULT_EMAIL).one()
        assert not verify_password("a-new-password-1", user.password_hash)

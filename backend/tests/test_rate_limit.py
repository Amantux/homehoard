"""The login/register rate limits actually fire.

Every other test runs with RATELIMIT_ENABLED=False, so without this file the
@limiter.limit decorators on the auth endpoints are untested: deleting one
would leave the whole suite green.
"""
import time
from types import SimpleNamespace

import pytest

from app import create_app
from app.config import Config
from app.extensions import db, limiter


@pytest.fixture()
def limited_client(tmp_path, monkeypatch):
    # The limiter's memory storage reads the wall clock, so on a loaded machine a
    # "40 per minute" window can expire part-way through the 40 requests these
    # tests make and the cap then never trips — a slow box, not a broken limiter
    # (this made the spray test flake at ~2.7s per request). Pin the clock the
    # storage reads: from here a window only moves when a test moves it.
    import limits.storage.memory as storage_memory
    now = time.time()
    monkeypatch.setattr(storage_memory, "time", SimpleNamespace(time=lambda: now))

    class RateLimitedConfig(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/test.db"
        DISABLE_AUTH = False
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = True
        RATELIMIT_STORAGE_URI = "memory://"
        PROXY_HOPS = 0
        WORKER_ENABLED = False

    app = create_app(RateLimitedConfig)
    yield app.test_client()
    # `limiter` is a module-level singleton: clear its counters so no hits
    # carry into a later test that also enables it.
    limiter.reset()
    with app.app_context():
        db.session.remove()
        db.drop_all()


def test_login_rate_limit_returns_429_after_ten_attempts(limited_client):
    # login is "10 per minute": ten bad attempts are answered normally...
    for i in range(10):
        r = limited_client.post(
            "/api/v1/users/login",
            json={"username": "nobody@example.com", "password": f"wrong-{i}"},
        )
        assert r.status_code != 429, f"attempt {i + 1} was rate limited early"
    # ...and the eleventh is refused by the limiter.
    r = limited_client.post(
        "/api/v1/users/login",
        json={"username": "nobody@example.com", "password": "wrong-final"},
    )
    assert r.status_code == 429


def test_register_rate_limit_returns_429_after_five_attempts(limited_client):
    # register is "5 per minute".
    for i in range(5):
        r = limited_client.post(
            "/api/v1/users/register",
            json={"email": f"u{i}@example.com", "password": "password", "name": "U"},
        )
        assert r.status_code != 429, f"attempt {i + 1} was rate limited early"
    r = limited_client.post(
        "/api/v1/users/register",
        json={"email": "u-final@example.com", "password": "password", "name": "U"},
    )
    assert r.status_code == 429


# --- identity keying (_limiter_key) ----------------------------------------

def _login(client, email, headers=None, n=1):
    last = None
    for i in range(n):
        last = client.post(
            "/api/v1/users/login",
            json={"username": email, "password": f"wrong-{i}"},
            headers=headers or {},
        )
    return last


def test_login_buckets_are_per_email_not_per_address(limited_client):
    # Exhaust one account's bucket from this address...
    assert _login(limited_client, "a@example.com", n=10).status_code != 429
    assert _login(limited_client, "a@example.com").status_code == 429
    # ...another account behind the same address is unaffected.
    assert _login(limited_client, "b@example.com").status_code != 429


def test_login_email_is_normalised_into_one_bucket(limited_client):
    assert _login(limited_client, "a@example.com", n=10).status_code != 429
    assert _login(limited_client, "  A@Example.COM ").status_code == 429


def test_login_ignores_forged_authorization_header(limited_client):
    # Authorization is unauthenticated input on login: rotating it must not
    # mint a fresh bucket.
    for i in range(10):
        _login(limited_client, "a@example.com", headers={"Authorization": f"Bearer x{i}"})
    r = _login(limited_client, "a@example.com", headers={"Authorization": "Bearer fresh"})
    assert r.status_code == 429


def test_register_bucket_is_per_address_not_per_email(limited_client):
    for i in range(5):
        r = limited_client.post(
            "/api/v1/users/register",
            json={"email": f"v{i}@example.com", "password": "password", "name": "U"},
            headers={"Authorization": f"Bearer x{i}"},
        )
        assert r.status_code != 429
    r = limited_client.post(
        "/api/v1/users/register",
        json={"email": "v-final@example.com", "password": "password", "name": "U"},
    )
    assert r.status_code == 429


def test_limiter_key_uses_credential_when_present(limited_client):
    from app.extensions import _limiter_key

    app = limited_client.application
    def key(headers):
        with app.test_request_context("/api/v1/items", headers=headers,
                                      environ_base={"REMOTE_ADDR": "10.0.0.1"}):
            return _limiter_key()

    assert key({"Authorization": "Bearer one"}) == key({"Authorization": "Bearer one"})
    assert key({"Authorization": "Bearer one"}) != key({"Authorization": "Bearer two"})
    assert key({}) == "10.0.0.1"
    assert "Bearer one" not in key({"Authorization": "Bearer one"})


def test_two_tokens_from_one_address_do_not_share_a_bucket(limited_client):
    # Real limiter on a real endpoint: /users/refresh is not limited, so use
    # the registered limit scope directly through a throwaway route.
    from flask import jsonify
    from app.extensions import limiter

    app = limited_client.application

    @app.route("/_t/limited")
    @limiter.limit("3 per minute")
    def _limited():
        return jsonify(ok=True)

    def hit(tok):
        return limited_client.get("/_t/limited", headers={"Authorization": f"Bearer {tok}"})

    for _ in range(3):
        assert hit("A").status_code == 200
    assert hit("A").status_code == 429          # same token: shared bucket
    assert hit("B").status_code == 200          # other token, same IP: own bucket


def test_limiter_key_never_raises_on_bad_body(limited_client):
    from app.extensions import _limiter_key

    app = limited_client.application
    with app.test_request_context("/api/v1/users/login", method="POST",
                                  data=b"\xff\xfe not json",
                                  content_type="application/json"):
        assert _limiter_key()   # falls back to the IP, no exception


def test_proxy_hops_option_round_trips_through_the_settings_adapter():
    from app.settings import load_settings

    s = load_settings(env={}, ha_options={"proxy_hops": 2, "disable_auth": False},
                      validate=False)
    assert s.PROXY_HOPS == 2
    # env still works, and a HA option outranks it (documented precedence).
    s = load_settings(env={"HBOX_PROXY_HOPS": "1"}, ha_options={"proxy_hops": 3},
                      validate=False)
    assert s.PROXY_HOPS == 3


def test_login_spraying_across_emails_is_capped_per_address(limited_client):
    # Per-email buckets alone would let one address try 10 passwords against
    # every account; the second, address-keyed limit stops that at 40/min.
    for i in range(40):
        assert _login(limited_client, f"u{i}@example.com").status_code != 429
    assert _login(limited_client, "u99@example.com").status_code == 429


def _register_and_login(c, email="v@v.com"):
    c.post("/api/v1/users/register",
           json={"email": email, "password": "password", "name": "V"})
    tok = c.post("/api/v1/users/login",
                 json={"username": email, "password": "password"}).get_json()["token"]
    return tok.split(" ", 1)[-1]  # login returns "Bearer <jwt>"; keep the bare jwt


# P109/B1: one credential, many spellings. auth._bearer_token accepts any scheme
# case and inner whitespace, so the bucket key must too.
_SPELLINGS = ["Bearer {}", "bearer {}", "BEARER {}", "Bearer  {}", " Bearer {} ",
              "bEaReR   {}", "{}", "Bearer {}\t", "bearer  {} ",
              "Bearer   {}  ", "BeArEr {}"]


def test_limiter_key_ignores_authorization_spelling(limited_client):
    from app.extensions import _limiter_key

    app = limited_client.application
    keys = set()
    for spelling in _SPELLINGS:
        with app.test_request_context("/api/v1/vault/unlock",
                                      headers={"Authorization": spelling.format("tok")},
                                      environ_base={"REMOTE_ADDR": "10.0.0.1"}):
            keys.add(_limiter_key())
    assert len(keys) == 1, keys


def test_header_spelling_rotation_does_not_mint_buckets(limited_client):
    # /vault/passphrase: 10/hour on the credential key, and the guess budget, which is
    # also per user, has one left at the last call, so it can't mask a regression in the
    # key itself. A bare token isn't a Bearer: a 401, refused before the limit counts it.
    tok = _register_and_login(limited_client)
    spellings = [s for s in _SPELLINGS if s != "{}"]
    codes = [
        limited_client.post("/api/v1/vault/passphrase", json={"phrase": "x"},
                            headers={"Authorization": s.format(tok)}).status_code
        for s in [*spellings, spellings[0]]
    ]
    assert 429 not in codes[:10], codes
    assert codes[10] == 429, codes


# P109/SF1: every login is a fresh JWT = a fresh credential bucket, so unlock
# also draws from a bucket keyed on the authenticated user.
def test_unlock_user_bucket_is_shared_across_logins(limited_client):
    import time

    tok_a = _register_and_login(limited_client)
    time.sleep(1.1)  # a second login in the same second can mint the same JWT
    tok_b = limited_client.post("/api/v1/users/login", json={
        "username": "v@v.com", "password": "password"}).get_json()["token"]
    tok_b = tok_b.split(" ", 1)[-1]
    assert tok_a != tok_b
    assert limited_client.post("/api/v1/vault/passphrase", json={"phrase": "right"},
                               headers={"Authorization": f"Bearer {tok_a}"}).status_code == 200

    def unlock(tok, phrase="wrong"):
        return limited_client.post("/api/v1/vault/unlock", json={"phrase": phrase},
                                   headers={"Authorization": f"Bearer {tok}"}).status_code

    assert [unlock(tok_a) for _ in range(5)] == [403] * 5
    assert [unlock(tok_b) for _ in range(5)] == [403] * 5
    # B's credential bucket has 5 left; only the user bucket can refuse this.
    assert unlock(tok_b, "right") == 429


def test_unlock_guesses_behind_ingress_are_limited(limited_client):
    """No credential to key a bucket on here, and the right phrase now works, so this is
    an oracle like any other. Each HA user has their own limit: all of them arrive from
    the Supervisor's one address, and keyed on that, one person's wrong guesses refused
    everyone else's right one."""
    def unlock(who, phrase):
        return limited_client.post("/api/v1/vault/unlock", json={"phrase": phrase},
                                   environ_overrides={"REMOTE_ADDR": "172.30.32.2"},
                                   headers={"X-Remote-User-Id": who})

    assert limited_client.post("/api/v1/vault/passphrase", json={"phrase": "right"},
                               environ_overrides={"REMOTE_ADDR": "172.30.32.2"},
                               headers={"X-Remote-User-Id": "alice"}).status_code == 200
    for _ in range(10):
        assert unlock("alice", "wrong").status_code == 403

    assert unlock("alice", "right").status_code == 429
    assert unlock("bob", "right").status_code == 200


def test_one_ha_users_chatting_does_not_use_up_anothers(limited_client, monkeypatch):
    """The chat's 30 a minute belonged to the Supervisor's address, so one member chatting
    away refused the whole household's assistant."""
    from app.services.ai.base import ChatResult

    class Model:
        name = "fake"

        def available(self):
            return True

        def chat(self, messages, system="", tools=None, max_tokens=2048):
            return ChatResult(content="hi")

    monkeypatch.setattr("app.api.chat.get_provider", Model)

    def chat(who):
        return limited_client.post("/api/v1/chat", json={"message": "hello"},
                                   environ_overrides={"REMOTE_ADDR": "172.30.32.2"},
                                   headers={"X-Remote-User-Id": who}).status_code

    assert [chat("member") for _ in range(31)] == [200] * 30 + [429]
    assert chat("owner") == 200


def test_a_forged_ha_user_gets_no_bucket_of_its_own(tmp_path, monkeypatch):
    """Only the Supervisor's address vouches for X-Remote-User-Id. From anywhere else a new
    value per request would be a fresh bucket per request."""
    from app.services.ai.base import ChatResult

    class OpenMode(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/test.db"
        DISABLE_AUTH = True
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = True
        RATELIMIT_STORAGE_URI = "memory://"
        PROXY_HOPS = 0
        WORKER_ENABLED = False

    class Model:
        name = "fake"

        def available(self):
            return True

        def chat(self, messages, system="", tools=None, max_tokens=2048):
            return ChatResult(content="hi")

    monkeypatch.setattr("app.api.chat.get_provider", Model)
    app = create_app(OpenMode)
    try:
        c = app.test_client()
        codes = [c.post("/api/v1/chat", json={"message": "hello"},
                        environ_overrides={"REMOTE_ADDR": "192.168.1.50"},
                        headers={"X-Remote-User-Id": f"forged-{n}"}).status_code
                 for n in range(31)]
        assert codes == [200] * 30 + [429]
    finally:
        limiter.reset()
        with app.app_context():
            db.session.remove()
            db.drop_all()


# ---- the household's budget ---------------------------------------------------
# Every new member is a fresh user with a fresh budget, and an owner's key can mint the
# invitations, so the household's vault has a budget of its own.

def _owner_with_a_vault(c):
    token = _register_and_login(c, "o@o.com")
    headers = {"Authorization": f"Bearer {token}"}
    assert c.post("/api/v1/vault/passphrase", json={"phrase": "right"},
                  headers=headers).status_code == 200
    return headers


def _new_member(c, owner, n):
    """A member through an invitation, from an address of its own: registering is 5 a
    minute per address, which someone minting members spreads out."""
    invite = c.post("/api/v1/groups/invitations", json={"uses": 1}, headers=owner).get_json()
    at = {"REMOTE_ADDR": f"10.0.0.{n + 1}"}
    assert c.post("/api/v1/users/register", environ_overrides=at, json={
        "email": f"m{n}@m.com", "password": "password", "name": "M",
        "token": invite["token"]}).status_code == 201
    token = c.post("/api/v1/users/login", environ_overrides=at, json={
        "username": f"m{n}@m.com", "password": "password"}).get_json()["token"]
    return {"Authorization": token}


def _unlock(c, headers, phrase):
    return c.post("/api/v1/vault/unlock", json={"phrase": phrase}, headers=headers).status_code


def test_new_members_bring_no_fresh_guesses(limited_client):
    owner = _owner_with_a_vault(limited_client)

    members = [_new_member(limited_client, owner, n) for n in range(4)]

    answers = [_unlock(limited_client, m, f"guess {i}") for m in members for i in range(10)]

    assert answers.count(403) == 20, answers
    assert answers[20:] == [429] * 20


def test_one_person_cannot_use_up_the_households_guesses(limited_client):
    """However many keys they hold: only a guess their own budget allows reaches the
    household's, and that holds twice one person's."""
    owner = _owner_with_a_vault(limited_client)
    member = _new_member(limited_client, owner, 0)
    keys = [{"Authorization": "Bearer " + limited_client.post(
        "/api/v1/tokens", json={"name": f"k{i}"}, headers=owner).get_json()["token"]}
        for i in range(3)]

    answers = [_unlock(limited_client, key, "wrong") for key in keys for _ in range(10)]

    assert answers == [403] * 10 + [429] * 20
    assert _unlock(limited_client, member, "right") == 200


# ---- changing the passphrase is a guess at it too ----------------------------

def _key(c, token):
    """A fresh API key, the cheapest fresh credential there is."""
    r = c.post("/api/v1/tokens", json={"name": "k"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 201, r.get_data(as_text=True)
    return r.get_json()["token"]


def test_changing_the_passphrase_draws_on_the_guess_budget(limited_client):
    """It says whether the current phrase is right, so it is a door into the vault like
    /vault/unlock: right answers it, and re-keys to a phrase of the caller's. Its own limit
    is per credential, which a fresh key gets round five guesses at a time."""
    token = _register_and_login(limited_client)
    assert limited_client.post("/api/v1/vault/passphrase", json={"phrase": "right"},
                               headers={"Authorization": f"Bearer {token}"}).status_code == 200

    def change(key, current):
        return limited_client.post(
            "/api/v1/vault/passphrase", json={"phrase": "mine now", "currentPhrase": current},
            headers={"Authorization": f"Bearer {key}"}).status_code

    answers = [change(k, f"guess-{i}") for k in [_key(limited_client, token) for _ in range(4)]
               for i in range(5)]

    assert answers[:10] == [403] * 10
    assert set(answers[10:]) == {429}, answers
    # The right phrase gets no further, and it is one budget with the vault screen's.
    assert change(_key(limited_client, token), "right") == 429
    assert limited_client.post("/api/v1/vault/unlock", json={"phrase": "right"}, headers={
        "Authorization": f"Bearer {_key(limited_client, token)}"}).status_code == 429


def test_setting_the_first_passphrase_guesses_nothing(limited_client):
    """With none set there is nothing to guess, so there is nothing to draw on."""
    token = _register_and_login(limited_client)
    headers = {"Authorization": f"Bearer {token}"}
    for _ in range(10):
        assert limited_client.post("/api/v1/vault/unlock", json={"phrase": "x"},
                                   headers=headers).status_code == 409
    assert limited_client.post("/api/v1/vault/passphrase", json={"phrase": "first"},
                               headers=headers).status_code == 200


# ---- the account password has no other door but /users/login ------------------

def test_guessing_the_password_through_change_password_is_limited(limited_client):
    """It says whether the current password is right, like /users/login does. Every session
    can mint a fresh one, so the limit is on the person, not the credential."""
    import time

    token = _register_and_login(limited_client)

    def guess(tok, current="wrong-one"):
        return limited_client.put(
            "/api/v1/users/change-password", json={"current": current, "new": "new-password-1"},
            headers={"Authorization": f"Bearer {tok}"}).status_code

    assert [guess(token) for _ in range(10)] == [400] * 10
    assert guess(token) == 429
    time.sleep(1.1)  # a login in the same second can mint the same JWT
    fresh = limited_client.post("/api/v1/users/login", json={
        "username": "v@v.com", "password": "password"}).get_json()["token"].split(" ", 1)[-1]
    assert fresh != token
    assert guess(fresh, "password") == 429, "a fresh session got a fresh budget"

def _ingress(c, who, path, body):
    return c.post(f"/api/v1/vault/{path}", json=body, environ_overrides={"REMOTE_ADDR": "172.30.32.2"},
                  headers={"X-Remote-User-Id": who}).status_code


@pytest.mark.parametrize("path, body, limit", [
    ("reset", {"confirm": True, "willDestroy": 0}, 5), ("passphrase", {"phrase": "x"}, 10)])
def test_someone_refused_a_vault_route_does_not_use_up_its_limit(limited_client, path, body,
                                                                   limit):
    """Behind ingress everyone shared one address, and the limit ran before the check, so a
    member could keep the owner's only way out of a forgotten phrase shut."""
    assert _ingress(limited_client, "owner", "lock", {}) == 200
    assert limited_client.get("/api/v1/me", environ_overrides={"REMOTE_ADDR": "172.30.32.2"},
                              headers={"X-Remote-User-Id": "member"}).status_code == 200

    assert [_ingress(limited_client, "member", path, body) for _ in range(limit + 1)] == \
        [403] * (limit + 1)

    assert _ingress(limited_client, "owner", path, body) == 200


def test_opening_the_reset_dialog_does_not_use_up_the_reset(limited_client):
    """The Items page previews each time the dialog opens, and the preview drew on the
    confirm's 5 an hour: open and cancel it five times and the reset itself was refused."""
    token = _register_and_login(limited_client)
    headers = {"Authorization": f"Bearer {token}"}
    assert limited_client.post("/api/v1/vault/passphrase", json={"phrase": "forgotten"},
                               headers=headers).status_code == 200

    for _ in range(6):
        assert limited_client.post("/api/v1/vault/reset", json={},
                                   headers=headers).status_code == 200

    confirm = {"confirm": True, "willDestroy": 0}
    assert [limited_client.post("/api/v1/vault/reset", json=confirm, headers=headers).status_code
            for _ in range(6)] == [200] * 5 + [429]


def test_each_relayed_mcp_caller_has_its_own_unlock_attempts(limited_client):
    """Every relayed call carries the sidecar's one token, so they all drew from one bucket:
    a stranger's guesses at their own vault could keep the operator's unlock refused."""
    from app.integration_token import ensure_integration_token

    app = limited_client.application
    sidecar = ensure_integration_token(app)

    def household(email):
        tok = _register_and_login(limited_client, email)
        headers = {"Authorization": f"Bearer {tok}"}
        assert limited_client.post("/api/v1/vault/passphrase", json={"phrase": "right"},
                                   headers=headers).status_code == 200
        return limited_client.post("/api/v1/tokens", json={"name": "mcp", "scope": "mcp"},
                                   headers=headers).get_json()["token"]

    operator, stranger = household("o@o.com"), household("s@s.com")

    def unlock(key, phrase):
        return limited_client.post(
            "/api/v1/vault/unlock", json={"phrase": phrase},
            headers={"Authorization": f"Bearer {sidecar}", "X-HBOX-Acting-Key": key}).status_code

    assert [unlock(stranger, "wrong") for _ in range(10)] == [403] * 10
    assert unlock(stranger, "wrong") == 429

    assert unlock(operator, "right") == 200


def test_a_forged_acting_key_gets_no_guess_for_its_fresh_bucket(limited_client):
    """It keys the bucket, so one that can't be vouched for must not reach the phrase."""
    token = _register_and_login(limited_client)
    headers = {"Authorization": f"Bearer {token}"}
    assert limited_client.post("/api/v1/vault/passphrase", json={"phrase": "right"},
                               headers=headers).status_code == 200

    codes = [limited_client.post("/api/v1/vault/unlock", json={"phrase": "right"},
                                 headers={**headers, "X-HBOX-Acting-Key": f"hh_forged{i}"}).status_code
             for i in range(12)]

    assert set(codes) == {401}, codes

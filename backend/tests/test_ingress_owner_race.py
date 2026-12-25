"""HH-18 (ingress half): two HA users' first-ever requests at the same moment
must not both become owner. The owner count and the insert happen under
_group_bootstrap_lock(); the probe pauses the first caller between them, which
without the lock is exactly when the second one counts zero owners too."""
import threading

from app import auth
from app.extensions import db
from app.models import User

SUP = {"REMOTE_ADDR": "172.30.32.2"}


def test_concurrent_first_ha_users_make_exactly_one_owner(app):
    app.config["UNDER_SUPERVISOR"] = True
    calls, calls_lock, proceed = [], threading.Lock(), threading.Event()

    def synced_probe():
        with calls_lock:
            is_first = not calls
            calls.append(1)
        if is_first:
            proceed.wait(timeout=0.5)
        else:
            proceed.set()

    errors = []

    def worker(ha_id):
        try:
            with app.test_request_context(headers={"X-Remote-User-Id": ha_id},
                                          environ_overrides=SUP):
                auth._ingress_user()
                db.session.remove()
        except Exception as exc:  # noqa: BLE001 - surfaced below
            errors.append(exc)

    orig = auth._owner_race_probe
    auth._owner_race_probe = synced_probe
    try:
        threads = [threading.Thread(target=worker, args=(f"ha-{i}",)) for i in (1, 2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
    finally:
        auth._owner_race_probe = orig

    assert not errors
    with app.app_context():
        owners = db.session.query(User).filter(User.ha_user_id.isnot(None),
                                               User.is_owner.is_(True)).count()
        assert db.session.query(User).filter(User.ha_user_id.isnot(None)).count() == 2
        assert owners == 1

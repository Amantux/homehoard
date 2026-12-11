"""The notifier digest is actionable: it names what to do AND links where to do it.

Rules pinned here:
* the restock section obeys never-hidden semantics like the rest of the digest —
  a notification outlives the session, so a hidden consumable stays out EVEN
  WHEN the sender is unlocked;
* the overdue-checkout section obeys the same never-hidden rule — a hidden
  item checked out past due must not leak its name or borrower;
* tap-through links appear only when PUBLIC_URL is configured (the server can't
  know its browser-facing URL under ingress otherwise), and use hash routes.
"""
from datetime import datetime, timedelta

from app.extensions import db
from app.models import Group, Item
from app.services.alerts import alert_digest


def _gid(app):
    with app.app_context():
        return db.session.query(Group).first().id


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


def test_digest_includes_low_consumables_with_amounts(auth_client, app):
    _item(auth_client, "AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    gid = _gid(app)

    with app.app_context():
        digest = alert_digest(gid)

    assert digest["isEmpty"] is False
    assert "AA batteries" in digest["text"]
    assert "11" in digest["text"], "no suggested amount — not actionable"
    assert digest["counts"]["restock"] == 1


def test_hidden_consumable_never_reaches_a_notification_even_unlocked(auth_client, app):
    it = _item(auth_client, "Secret Refill", quantity=0, minQuantity=2)
    with app.app_context():
        db.session.get(Item, it["id"]).hidden = True
        db.session.commit()
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})

    with app.app_context():
        digest = alert_digest(_gid(app))

    assert "Secret Refill" not in digest["text"]


def test_hidden_overdue_checkout_never_reaches_a_notification_even_unlocked(auth_client, app):
    """The digest's overdue-checkout section used to read the raw item table,
    so a hidden item checked out past its due date leaked its name AND its
    borrower to every phone. A notification outlives the session."""
    it = _item(auth_client, "Secret Drill")
    now = datetime(2026, 8, 8, 12, 0, 0)
    with app.app_context():
        item = db.session.get(Item, it["id"])
        item.checked_out = True
        item.checked_out_to = "Bob"
        item.checkout_due = now - timedelta(days=2)
        item.hidden = True
        db.session.commit()
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})

    with app.app_context():
        digest = alert_digest(_gid(app), now=now)

    assert "Secret Drill" not in digest["text"]
    assert "Bob" not in digest["text"], "borrower leaked with the hidden item"
    assert digest["counts"]["overdueCheckouts"] == 0
    assert digest["overdueCheckouts"] == []


def test_links_appear_only_when_public_url_is_set(auth_client, app):
    _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    gid = _gid(app)

    with app.app_context():
        plain = alert_digest(gid)
        app.config["PUBLIC_URL"] = "https://ha.example/api/hassio_ingress/tok"
        linked = alert_digest(gid)
        app.config["PUBLIC_URL"] = ""

    assert "https://" not in plain["text"], "invented a link with no base URL"
    assert "https://ha.example/api/hassio_ingress/tok/#/restock" in linked["text"]

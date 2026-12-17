"""The notifier digest is actionable: it names what to do AND links where to do it.

Three rules pinned here:
* the restock section obeys never-hidden semantics like the rest of the digest —
  a notification outlives the session, so a hidden consumable stays out EVEN
  WHEN the sender is unlocked;
* tap-through links appear only when PUBLIC_URL is configured (the server can't
  know its browser-facing URL under ingress otherwise), and use hash routes;
* the gauntlet at the bottom of this file proves EVERY section keeps hidden
  items out under both vault lock states, and its manifest guard fails any
  section added later without a booby-trap fixture.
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


# --- the visibility gauntlet ---------------------------------------------------
#
# The digest leaves the machine and outlives any session, so vault.never_hidden
# says it never names a hidden item whatever the sender's lock state. Each
# section gets a HIDDEN trap that qualifies for the section and a visible twin
# that is otherwise identical: the trap proves the filter, the twin proves the
# section is armed and the filter does not over-exclude. The checkouts section
# also carries sold and archived variants of an overdue lend — the household no
# longer keeps them, so a notification must not name them either.
#
# Dates are planted with margin (due 2 days ago, warranty 15 days out,
# maintenance in 2020, stock at zero) so no household timezone offset can flip
# a boundary.

_GAUNTLED_SECTIONS = {"restock", "overdueCheckouts", "warrantyExpiringSoon",
                      "maintenanceOverdue"}


def _flags(app, item_id, **fields):
    """The established _hide idiom: visibility-state changes the API will not
    make on your behalf go straight to the row."""
    with app.app_context():
        row = db.session.get(Item, item_id)
        for key, value in fields.items():
            setattr(row, key, value)
        db.session.commit()


def test_every_digest_section_never_names_a_hidden_item(auth_client, app):
    now = datetime.utcnow()
    due = (now - timedelta(days=2)).isoformat()    # overdue, with margin
    soon = (now + timedelta(days=15)).isoformat()  # inside the 30-day window

    def lent_out(name, person):
        item = _item(auth_client, name)
        r = auth_client.post(f"/api/v1/items/{item['id']}/checkout",
                             json={"person": person, "due": due})
        assert r.status_code == 200
        return item

    # Overdue checkouts: hidden trap, visible twin, sold + archived variants.
    trap = lent_out("Vault Spy Projector", "Cousin Vincent")
    lent_out("Visible Garden Hose", "Neighbor Ned")
    sold = lent_out("Sold Stand Mixer", "Garage Sale Sal")
    archived = lent_out("Archived Step Ladder", "Storage Unit Sam")

    # Restock: hidden trap + visible twin, both at/below threshold.
    low_trap = _item(auth_client, "Secret Refill", quantity=0, minQuantity=2)
    _item(auth_client, "AA Batteries", quantity=1, minQuantity=4)

    # Warranty expiring soon: hidden trap + visible twin.
    w_trap = _item(auth_client, "Hidden Warranty Widget", warrantyExpires=soon)
    _item(auth_client, "Visible Warranty Widget", warrantyExpires=soon)

    # Maintenance overdue: hidden trap + visible twin, scheduled long past.
    m_trap = _item(auth_client, "Hidden Maintenance Host")
    r = auth_client.post(f"/api/v1/items/{m_trap['id']}/maintenance",
                         json={"name": "Secret Service Call",
                               "scheduledDate": "2020-01-01"})
    assert r.status_code in (200, 201)
    m_twin = _item(auth_client, "Visible Maintenance Host")
    r = auth_client.post(f"/api/v1/items/{m_twin['id']}/maintenance",
                         json={"name": "Visible Service Call",
                               "scheduledDate": "2020-01-01"})
    assert r.status_code in (200, 201)

    _flags(app, trap["id"], hidden=True)
    _flags(app, sold["id"], sold_date=now - timedelta(days=1))
    _flags(app, archived["id"], archived=True)
    _flags(app, low_trap["id"], hidden=True)
    _flags(app, w_trap["id"], hidden=True)
    _flags(app, m_trap["id"], hidden=True)

    # LOCKED run: a bare app context carries no credential, so the vault is
    # locked for this caller whatever the client session did.
    with app.app_context():
        locked = alert_digest(_gid(app))

    # Unlock through the API with the client's own credential, then PROVE the
    # unlock took — an "unlocked" run without that proof passes vacuously.
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    assert auth_client.post(
        "/api/v1/vault/unlock", json={"phrase": "open sesame"}).status_code == 200
    assert "Secret Refill" in auth_client.get(
        "/api/v1/restock").get_data(as_text=True), "unlock did not take"

    # UNLOCKED run: dispatch computes the digest inside a request carrying the
    # same credential, so alert_digest sees the vault unlocked. Nothing is
    # sent — no notifiers are configured — but the response carries the digest.
    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.status_code == 200
    unlocked = r.get_json()["digest"]

    # In both runs: no trap name and no borrower value anywhere in the text
    # (checkouts first — that is the section the leak lived in); each
    # structured list exactly its twin; every count equals its list length.
    leaks = {
        "overdueCheckouts": ["Vault Spy Projector", "Cousin Vincent",
                             "Sold Stand Mixer", "Garage Sale Sal",
                             "Archived Step Ladder", "Storage Unit Sam"],
        "restock": ["Secret Refill"],
        "warrantyExpiringSoon": ["Hidden Warranty Widget"],
        "maintenanceOverdue": ["Hidden Maintenance Host", "Secret Service Call"],
    }
    for label, digest in (("locked", locked), ("unlocked", unlocked)):
        for section, needles in leaks.items():
            for needle in needles:
                assert needle not in digest["text"], \
                    f"{label} digest leaked {section!r}: {needle!r} in text"
        for twin in ("Visible Garden Hose", "AA Batteries",
                     "Visible Warranty Widget", "Visible Service Call"):
            assert twin in digest["text"], f"{label} digest lost its twin"
        assert [e["name"] for e in digest["overdueCheckouts"]] == \
            ["Visible Garden Hose"]
        assert [e["name"] for e in digest["warrantyExpiringSoon"]] == \
            ["Visible Warranty Widget"]
        assert [e["name"] for e in digest["maintenanceOverdue"]] == \
            ["Visible Service Call"]
        assert digest["counts"] == {"restock": 1, "overdueCheckouts": 1,
                                    "warrantyExpiringSoon": 1,
                                    "maintenanceOverdue": 1}
        for key in ("overdueCheckouts", "warrantyExpiringSoon",
                    "maintenanceOverdue"):
            assert digest["counts"][key] == len(digest[key])
        assert digest["isEmpty"] is False

    # The lock state must not change what the digest says: never_hidden is
    # unconditional, so a hidden item is out whether or not the sender is in.
    assert locked["text"] == unlocked["text"]
    assert locked["counts"] == unlocked["counts"]
    for key in ("overdueCheckouts", "warrantyExpiringSoon", "maintenanceOverdue"):
        assert locked[key] == unlocked[key]


def test_manifest_guard_no_digest_section_without_a_trap(auth_client, app):
    """A new digest section must carry a hidden-trap fixture before it ships.

    Sections get added by hand; this enumerates the digest's top-level section
    keys (every structured list plus every counts key) and fails any section
    the gauntlet does not cover, instead of waiting for a leak to a phone."""
    with app.app_context():
        digest = alert_digest(_gid(app))
    sections = ({key for key, value in digest.items()
                 if isinstance(value, list)} | set(digest["counts"]))
    uncovered = sorted(sections - _GAUNTLED_SECTIONS)
    assert not uncovered, "; ".join(
        f"section {name} has no booby-trap - plant one" for name in uncovered)

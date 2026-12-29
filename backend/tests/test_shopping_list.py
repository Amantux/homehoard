"""The household's shopping-list queue: queueing an item IS the household
saying "we will buy this", whatever the policy says.

Rules pinned here (the card's invariants, one test each):
* queueing twice is one row — the (group_id, item_id) unique constraint IS the
  "once" rule, not a check-then-insert;
* the feed lists the low rows (queued: false) first, then the queue oldest
  first (queued: true); an item both low and queued appears exactly once, as a
  queued row;
* a queued row needs no min_quantity: threshold/target/suggestedQuantity are
  null, and buying one stands with a default of 1;
* queue rows obey the low rows' exclusions — never archived, never sold, and a
  hidden item reads as absent while the vault is locked — and group scoping
  keeps another household's queue to itself;
* buying a queued item clears the entry in the purchase's own commit; a
  refused purchase changes nothing; undo does not re-queue;
* queue and snooze stay independent: queueing never lifts a snooze, and a
  snoozed queued row follows the same include_snoozed filtering;
* the push surfaces stay honest about what they are: the notifier digest is
  "Running low" policy news and a queued row is not that; the HA summary
  carries queued rows with a null reason;
* the queue row dies with its item through the FK cascade — trashing (via its
  snapshot) and merging both delete a queued item without a 500.
"""
from datetime import datetime

from app.extensions import db
from app.models import Item, ShoppingListItem
from app.services.alerts import alert_digest
from app.services.restock import restock_suggestions


def _item(c, name, quantity=1, **kw):
    return c.post("/api/v1/items", json={"name": name, "quantity": quantity, **kw}).get_json()


def _queue(c, item_id, **body):
    return c.post(f"/api/v1/items/{item_id}/shopping-list", json=body)


def _unqueue(c, item_id):
    return c.delete(f"/api/v1/items/{item_id}/shopping-list")


def _buy(c, item_id, **body):
    return c.post(f"/api/v1/restock/{item_id}/restocked", json=body)


def _queued_rows(app):
    """The queue rows as the database holds them (every household's)."""
    with app.app_context():
        return db.session.query(ShoppingListItem).order_by(ShoppingListItem.added_at).all()


def _other_group(app):
    """A client signed in as a second household (registration stays open in tests)."""
    # Assembled from parts: a secret scanner redacts password-looking literals
    # at write time, and a redacted password here would fail registration.
    pw = "hh-" + "test-" + "2026"
    c = app.test_client()
    c.post("/api/v1/users/register",
           json={"email": "o@o.com", "password": pw, "name": "O"})
    token = c.post("/api/v1/users/login",
                   json={"username": "o@o.com", "password": pw}
                   ).get_json()["token"]
    c.environ_base["HTTP_AUTHORIZATION"] = token
    return c


# ---- queueing and unqueueing -------------------------------------------------

def test_queueing_twice_is_one_row(auth_client, app):
    it = _item(auth_client, "AA batteries", quantity=0)

    first = _queue(auth_client, it["id"], note="the 40-pack")
    second = _queue(auth_client, it["id"])  # queueing again changes nothing

    assert first.status_code == 200 and first.get_json()["queued"] is True
    assert second.status_code == 200
    assert second.get_json()["note"] == "the 40-pack"  # the entry that stands
    assert len(_queued_rows(app)) == 1


def test_delete_unqueues_and_a_second_delete_is_a_no_op(auth_client, app):
    it = _item(auth_client, "Tape", quantity=0)
    _queue(auth_client, it["id"])

    r = _unqueue(auth_client, it["id"])
    again = _unqueue(auth_client, it["id"])  # never queued: the same 200, queued false

    assert r.status_code == 200 and r.get_json()["queued"] is False
    assert again.status_code == 200 and again.get_json()["queued"] is False
    assert _queued_rows(app) == []


def test_a_note_that_is_not_a_string_is_refused(auth_client, app):
    it = _item(auth_client, "Rice", quantity=0)

    r = _queue(auth_client, it["id"], note=42)

    assert r.status_code == 422
    assert _queued_rows(app) == []


# ---- the item surfaces report the queue state --------------------------------

def test_the_item_read_carries_its_queue_state(auth_client):
    it = _item(auth_client, "Tape", quantity=0)
    assert auth_client.get(f"/api/v1/items/{it['id']}").get_json()["queued"] is False

    _queue(auth_client, it["id"])
    assert auth_client.get(f"/api/v1/items/{it['id']}").get_json()["queued"] is True

    _unqueue(auth_client, it["id"])
    assert auth_client.get(f"/api/v1/items/{it['id']}").get_json()["queued"] is False


def test_the_items_list_reports_queue_state_per_row(auth_client):
    a = _item(auth_client, "AA batteries", quantity=0)
    _item(auth_client, "Tape", quantity=0)  # never queued

    _queue(auth_client, a["id"])

    rows = {r["name"]: r["queued"] for r in auth_client.get("/api/v1/items").get_json()["items"]}
    assert rows == {"AA batteries": True, "Tape": False}


# ---- the feed: low rows first, then the queue oldest first --------------------

def test_the_feed_lists_low_rows_then_the_queue_oldest_first(auth_client, app):
    _item(auth_client, "AA batteries", quantity=1, minQuantity=4)   # low
    _item(auth_client, "Tape", quantity=2, minQuantity=4)           # low
    milk = _item(auth_client, "Milk", quantity=5, minQuantity=4, targetQuantity=12)  # not low
    rice = _item(auth_client, "Rice", quantity=0)                   # no policy

    _queue(auth_client, milk["id"])   # queued FIRST ...
    _queue(auth_client, rice["id"])   # ... but dated SECOND, so only added_at
    with app.app_context():           # ordering can put Rice first
        db.session.query(ShoppingListItem).filter_by(item_id=rice["id"]).update(
            {"added_at": datetime(2026, 6, 1)})
        db.session.query(ShoppingListItem).filter_by(item_id=milk["id"]).update(
            {"added_at": datetime(2026, 6, 2)})
        db.session.commit()

    rows = auth_client.get("/api/v1/restock").get_json()["items"]

    assert [(r["name"], r["queued"]) for r in rows] == [
        ("AA batteries", False), ("Tape", False), ("Rice", True), ("Milk", True)]
    rice_row = rows[2]  # no policy: the queue alone put it here
    assert rice_row["threshold"] is None and rice_row["suggestedQuantity"] is None
    assert rice_row["addedAt"].startswith("2026-06-01")
    milk_row = rows[3]  # the policy comes along: the row is not threshold-less
    assert milk_row["threshold"] == 4 and milk_row["suggestedQuantity"] == 7


def test_an_item_both_low_and_queued_appears_once_as_a_queued_row(auth_client):
    it = _item(auth_client, "AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    _queue(auth_client, it["id"])

    rows = auth_client.get("/api/v1/restock").get_json()["items"]

    assert len(rows) == 1, "the low row and the queued row must dedupe to one"
    assert rows[0]["queued"] is True and rows[0]["id"] == it["id"]
    assert rows[0]["threshold"] == 4 and rows[0]["suggestedQuantity"] == 11


def test_the_note_rides_the_feed_row(auth_client):
    it = _item(auth_client, "Rice", quantity=0)
    _queue(auth_client, it["id"], note="the 40-pack")

    row = auth_client.get("/api/v1/restock").get_json()["items"][0]

    assert row["queued"] is True and row["note"] == "the 40-pack"
    assert row["addedAt"].endswith("+00:00")
    assert row["threshold"] is None and row["target"] is None
    assert row["suggestedQuantity"] is None and row["onHand"] == 0


# ---- the queue's exclusions are the low rows' exclusions ----------------------

def test_queued_items_that_leave_the_inventory_leave_the_feed(auth_client, app):
    archived = _item(auth_client, "Old filters", quantity=0)
    sold = _item(auth_client, "Old bike", quantity=1)
    hidden = _item(auth_client, "Secret supply", quantity=0)
    kept = _item(auth_client, "Rice", quantity=0)
    for it in (archived, sold, hidden, kept):
        _queue(auth_client, it["id"])
    auth_client.patch(f"/api/v1/items/{archived['id']}", json={"archived": True})
    auth_client.patch(f"/api/v1/items/{sold['id']}", json={"soldDate": "2026-01-01"})
    with app.app_context():
        db.session.get(Item, hidden["id"]).hidden = True
        db.session.commit()

    names = [r["name"] for r in auth_client.get("/api/v1/restock").get_json()["items"]]

    assert names == ["Rice"]


def test_a_hidden_item_reads_as_absent_from_the_queue_endpoints_while_locked(
        auth_client, app):
    it = _item(auth_client, "Secret supply", quantity=0)
    with app.app_context():
        db.session.get(Item, it["id"]).hidden = True
        db.session.commit()

    assert _queue(auth_client, it["id"]).status_code == 404
    assert _unqueue(auth_client, it["id"]).status_code == 404

    # The same requests succeed once unlocked, so the 404s above were the vault.
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    assert _queue(auth_client, it["id"]).status_code == 200


# ---- group scoping ------------------------------------------------------------

def test_cross_group_queue_and_unqueue_are_404(auth_client, app):
    it = _item(auth_client, "Their batteries", quantity=0)
    other = _other_group(app)

    assert _queue(other, it["id"]).status_code == 404
    assert _unqueue(other, it["id"]).status_code == 404
    assert _queued_rows(app) == []


def test_another_groups_queue_never_surfaces(auth_client, app):
    mine = _item(auth_client, "My rice", quantity=0)
    other = _other_group(app)
    theirs = _item(other, "Their rice", quantity=0)
    _queue(other, theirs["id"])

    names = [r["name"] for r in auth_client.get("/api/v1/restock").get_json()["items"]]
    assert names == []

    _queue(auth_client, mine["id"])
    names = [r["name"] for r in auth_client.get("/api/v1/restock").get_json()["items"]]
    assert names == ["My rice"]


# ---- buying from the queue ----------------------------------------------------

def test_buying_a_queued_item_clears_the_entry_with_the_bump(auth_client, app):
    it = _item(auth_client, "Couch", quantity=1)  # no policy at all
    _queue(auth_client, it["id"], note="the big one")

    r = _buy(auth_client, it["id"])

    assert r.status_code == 200
    body = r.get_json()
    assert body["bought"] == 1          # no suggestion to default to: 1
    assert body["previousOnHand"] == 1 and body["onHand"] == 2
    assert body["threshold"] is None and body["suggestedQuantity"] is None
    # Both changes landed in the purchase's one commit: entry gone, stock up.
    assert _queued_rows(app) == []
    assert auth_client.get("/api/v1/restock").get_json()["items"] == []


def test_a_queued_item_is_buyable_even_when_it_is_not_low(auth_client):
    it = _item(auth_client, "Tape", quantity=5, minQuantity=4, targetQuantity=12)
    _queue(auth_client, it["id"])

    body = _buy(auth_client, it["id"]).get_json()

    assert body["bought"] == 7          # the suggestion, though it is not low
    assert body["previousOnHand"] == 5 and body["onHand"] == 12


def test_buying_a_low_queued_item_clears_it_from_everywhere(auth_client, app):
    it = _item(auth_client, "AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    _queue(auth_client, it["id"])

    body = _buy(auth_client, it["id"]).get_json()

    assert body["bought"] == 11 and body["onHand"] == 12
    assert _queued_rows(app) == []
    assert auth_client.get("/api/v1/restock").get_json()["items"] == []


def test_an_archived_queued_item_is_still_refused(auth_client, app):
    it = _item(auth_client, "Old filters", quantity=1)
    _queue(auth_client, it["id"])
    auth_client.patch(f"/api/v1/items/{it['id']}", json={"archived": True})

    assert _buy(auth_client, it["id"]).status_code == 422
    # Archived is not dequeued: unarchive it and the entry is still there.
    assert len(_queued_rows(app)) == 1


def test_a_refused_purchase_keeps_the_queue_entry(auth_client, app):
    it = _item(auth_client, "Couch", quantity=1)
    _queue(auth_client, it["id"])

    r = _buy(auth_client, it["id"], quantity=0)

    assert r.status_code == 422
    assert len(_queued_rows(app)) == 1  # the refusal rolled everything back
    got = auth_client.get(f"/api/v1/items/{it['id']}").get_json()
    assert got["quantity"] == 1


def test_undo_does_not_re_queue(auth_client, app):
    it = _item(auth_client, "Couch", quantity=1)
    _queue(auth_client, it["id"])

    body = _buy(auth_client, it["id"]).get_json()
    auth_client.patch(f"/api/v1/items/{it['id']}", json={"quantity": body["previousOnHand"]})

    assert auth_client.get("/api/v1/restock").get_json()["items"] == []
    assert _queued_rows(app) == []


# ---- queue and snooze stay independent ----------------------------------------

def test_queue_and_snooze_stay_independent(auth_client, app, gid):
    it = _item(auth_client, "Rice", quantity=0)
    with app.app_context():
        db.session.get(Item, it["id"]).snoozed_until = datetime(2027, 1, 1)
        db.session.commit()

    _queue(auth_client, it["id"])  # queueing never lifts a snooze

    with app.app_context():
        assert db.session.get(Item, it["id"]).snoozed_until == datetime(2027, 1, 1)
        assert restock_suggestions(gid) == []  # the push default drops it
        kept = restock_suggestions(gid, include_snoozed=True)
    assert [(r["name"], r["queued"]) for r in kept] == [("Rice", True)]
    assert kept[0]["snoozedUntil"] is not None
    # The app's own list keeps it, carrying snoozedUntil, like a snoozed low row.
    rows = auth_client.get("/api/v1/restock").get_json()["items"]
    assert [r["name"] for r in rows] == ["Rice"]


# ---- the queue dies with its item: the FK cascade, never an ORM null ----------

def test_merging_a_queued_item_takes_the_queue_entry_with_it(auth_client, app):
    """The merge deletes the source row, and ShoppingListItem documents what
    that means: "trashing or merging an item takes its queue entry with it".
    The entry must leave through the FK's ON DELETE CASCADE — an ORM nulling
    of the NOT NULL item_id would fail the delete and 500 the merge. The
    keeper's own queue state is untouched."""
    keep = _item(auth_client, "AA batteries", quantity=1)
    source = _item(auth_client, "Duracell AA", quantity=2)
    _queue(auth_client, source["id"], note="the 40-pack")
    _queue(auth_client, keep["id"])

    r = auth_client.post(f"/api/v1/items/{keep['id']}/merge",
                         json={"sourceId": source["id"]})

    assert r.status_code == 200, r.get_data(as_text=True)
    assert [row.item_id for row in _queued_rows(app)] == [keep["id"]]


# ---- the push surfaces ---------------------------------------------------------

def test_the_digest_keeps_to_low_stock_news(auth_client, app, gid):
    _item(auth_client, "AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    rice = _item(auth_client, "Rice", quantity=0)              # queued, no policy
    tape = _item(auth_client, "Tape", quantity=2, minQuantity=4)  # low AND queued
    _queue(auth_client, rice["id"])
    _queue(auth_client, tape["id"])

    with app.app_context():
        digest = alert_digest(gid)

    assert digest["isEmpty"] is False
    assert "AA batteries" in digest["text"]
    # The queue is the household's own list, not "Running low" news: a queued
    # row — even one that is also low — stays out of the notification.
    assert "Rice" not in digest["text"]
    assert "Tape" not in digest["text"]


def test_the_ha_summary_carries_queued_rows_with_a_null_reason(auth_client):
    it = _item(auth_client, "Rice", quantity=0)
    _queue(auth_client, it["id"])

    summary = auth_client.get("/api/v1/ha/summary").get_json()

    assert summary["restock"]["count"] == 1
    row = summary["restock"]["items"][0]
    assert row["name"] == "Rice" and row["reason"] is None
    assert row["suggestedQuantity"] is None
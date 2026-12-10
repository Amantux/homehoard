"""Home-inventory valuation/insurance report."""
from datetime import datetime, timedelta

from app.extensions import db
from app.models import Group, Item, Location, utcnow
from app.timeutil import to_local


def test_inventory_report_totals_and_breakdown(app, auth_client, gid):

    with app.app_context():
        loc = Location(name="Garage", group_id=gid)
        db.session.add(loc)
        db.session.flush()
        db.session.add(Item(name="Drill", purchase_price=100, quantity=1, insured=True,
                            location_id=loc.id, group_id=gid,
                            warranty_expires=utcnow() + timedelta(days=400)))
        db.session.add(Item(name="Ladder", purchase_price=50, quantity=2, insured=False,
                            group_id=gid, warranty_expires=utcnow() - timedelta(days=10)))
        db.session.commit()

    r = auth_client.get("/api/v1/reports/inventory").get_json()

    s = r["summary"]
    assert s["totalItems"] == 2
    assert s["totalValue"] == 200.0        # 100*1 + 50*2
    assert s["insuredValue"] == 100.0
    assert s["uninsuredValue"] == 100.0
    assert s["warranty"]["active"] == 1    # drill: 400d out
    assert s["warranty"]["expired"] == 1   # ladder: past
    assert any(b["name"] == "Garage" and b["value"] == 100.0 for b in r["byLocation"])


def test_inventory_report_csv(app, auth_client, gid):

    with app.app_context():
        db.session.add(Item(name="Drill", purchase_price=100, quantity=1, group_id=gid))
        db.session.commit()

    r = auth_client.get("/api/v1/reports/inventory.csv")

    assert r.status_code == 200 and "text/csv" in r.content_type
    body = r.get_data(as_text=True)
    assert "Drill" in body and "Line value" in body


def test_report_requires_auth(client):
    assert client.get("/api/v1/reports/inventory").status_code == 401


def test_report_is_group_scoped(app, auth_client, gid):

    with app.app_context():
        other = Group(name="Other", currency="usd")
        db.session.add(other)
        db.session.flush()
        db.session.add(Item(name="Secret", purchase_price=999, group_id=other.id))
        db.session.add(Item(name="Mine", purchase_price=10, group_id=gid))
        db.session.commit()

    r = auth_client.get("/api/v1/reports/inventory").get_json()

    names = [it["name"] for it in r["items"]]
    assert "Mine" in names and "Secret" not in names
    assert r["summary"]["totalValue"] == 10.0  # other group's 999 excluded


def test_inventory_report_expiring_buckets(app, auth_client, gid):
    """Warranties and checkout dues bucket against the household's local today;
    lifetime warranties, items not actually lent out, far-future dates and
    other groups' items stay out of the section entirely."""
    today = to_local(utcnow()).date()

    def on(day):
        # Calendar dates are stored at UTC midnight, the way the UI's date
        # input saves them — the bucket compares .date(), never a shifted value.
        return datetime(day.year, day.month, day.day)

    with app.app_context():
        other = Group(name="Other", currency="usd")
        db.session.add(other)
        db.session.flush()
        fixtures = [
            Item(name="Expired warranty", group_id=gid,
                 warranty_expires=on(today - timedelta(days=1))),
            Item(name="Week warranty", group_id=gid,
                 warranty_expires=on(today + timedelta(days=3))),
            Item(name="Month warranty", group_id=gid,
                 warranty_expires=on(today + timedelta(days=20))),
            Item(name="Far warranty", group_id=gid,
                 warranty_expires=on(today + timedelta(days=400))),
            Item(name="Lifetime", group_id=gid, lifetime_warranty=True,
                 warranty_expires=on(today - timedelta(days=1))),
            Item(name="Overdue loan", group_id=gid, checked_out=True,
                 checkout_due=on(today - timedelta(days=1))),
            Item(name="Not lent", group_id=gid,
                 checkout_due=on(today + timedelta(days=3))),
            Item(name="Secret", group_id=other.id, checked_out=True,
                 checkout_due=on(today - timedelta(days=1))),
        ]
        db.session.add_all(fixtures)
        db.session.commit()
        ids = {i.name: i.id for i in fixtures}

    r = auth_client.get("/api/v1/reports/inventory").get_json()
    exp = r["expiring"]

    assert exp["counts"] == {"expired": 2, "thisWeek": 1, "thisMonth": 1}

    by_name = {e["name"]: e for e in exp["items"]}
    assert by_name["Expired warranty"] == {
        "id": ids["Expired warranty"], "name": "Expired warranty",
        "kind": "warranty", "due": (today - timedelta(days=1)).isoformat(),
        "bucket": "expired"}
    assert by_name["Week warranty"] == {
        "id": ids["Week warranty"], "name": "Week warranty",
        "kind": "warranty", "due": (today + timedelta(days=3)).isoformat(),
        "bucket": "thisWeek"}
    assert by_name["Month warranty"] == {
        "id": ids["Month warranty"], "name": "Month warranty",
        "kind": "warranty", "due": (today + timedelta(days=20)).isoformat(),
        "bucket": "thisMonth"}
    assert by_name["Overdue loan"] == {
        "id": ids["Overdue loan"], "name": "Overdue loan",
        "kind": "checkoutDue", "due": (today - timedelta(days=1)).isoformat(),
        "bucket": "expired"}

    # Far-future, lifetime-warranty, not-checked-out and other-group items
    # never appear; items come back sorted by due ascending.
    assert set(by_name) == {"Expired warranty", "Week warranty",
                            "Month warranty", "Overdue loan"}
    dues = [e["due"] for e in exp["items"]]
    assert dues == sorted(dues)

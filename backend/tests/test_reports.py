"""Home-inventory valuation/insurance report."""
from datetime import timedelta

from app.extensions import db
from app.models import Group, Item, Location, utcnow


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


def test_inventory_report_rejects_a_stale_schema_version(auth_client, app, gid, monkeypatch):
    """The versioned ReportRow contract is enforced at the API boundary: a row
    from a stale schema version is refused with a clear 422, not rendered."""
    with app.app_context():
        db.session.add(Item(name="Drill", purchase_price=100, quantity=1, group_id=gid))
        db.session.commit()

    import app.api.reports as reports_api
    monkeypatch.setattr(reports_api, "SCHEMA_VERSION", 2)

    r = auth_client.get("/api/v1/reports/inventory")
    assert r.status_code == 422
    assert "schema_version" in r.get_json()["error"]


def test_inventory_report_rejects_a_malformed_row(auth_client, app, gid, monkeypatch):
    """A row that does not fit the current shape is refused with a clear 422
    rather than rendered as a blank/broken row."""
    with app.app_context():
        db.session.add(Item(name="Drill", purchase_price=100, quantity=1, group_id=gid))
        db.session.commit()

    import app.api.reports as reports_api
    monkeypatch.setattr(reports_api, "_value", lambda i: None)

    r = auth_client.get("/api/v1/reports/inventory")
    assert r.status_code == 422
    assert "value" in r.get_json()["error"]


def test_inventory_csv_rejects_a_stale_schema_version(auth_client, app, gid, monkeypatch):
    with app.app_context():
        db.session.add(Item(name="Drill", purchase_price=100, quantity=1, group_id=gid))
        db.session.commit()

    import app.api.reports as reports_api
    monkeypatch.setattr(reports_api, "SCHEMA_VERSION", 2)

    assert auth_client.get("/api/v1/reports/inventory.csv").status_code == 422


def test_inventory_report_warranty_expiring_status(app, auth_client, gid):

    with app.app_context():
        db.session.add(Item(name="Soon", purchase_price=10, quantity=1, group_id=gid,
                            warranty_expires=utcnow() + timedelta(days=30)))  # < 60d window
        db.session.add(Item(name="Far", purchase_price=10, quantity=1, group_id=gid,
                            warranty_expires=utcnow() + timedelta(days=400)))
        db.session.commit()

    r = auth_client.get("/api/v1/reports/inventory").get_json()
    statuses = {it["name"]: it["warrantyStatus"] for it in r["items"]}
    assert statuses["Soon"] == "expiring"   # within the _EXPIRING_SOON_DAYS window
    assert statuses["Far"] == "active"      # comfortably beyond it


def test_inventory_report_fails_loudly_on_unknown_item_ref(auth_client, app, gid, monkeypatch):
    """The registry validator is the single gate: a row whose item_ref does not
    resolve must fail loudly — the report 500s — never emit a stale row."""
    from app.services import report_registry

    real_build = report_registry.build_item_row

    def _stale_ref(item, *, now=None, action_url=""):
        row = real_build(item, now=now, action_url=action_url)
        row.item_ref = "item:00000000-0000-0000-0000-000000000000"
        return row

    monkeypatch.setattr(report_registry, "build_item_row", _stale_ref)

    with app.app_context():
        db.session.add(Item(name="Drill", purchase_price=10, group_id=gid))
        db.session.commit()

    r = auth_client.get("/api/v1/reports/inventory")
    assert r.status_code == 500

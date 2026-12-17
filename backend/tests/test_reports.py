"""Home-inventory valuation/insurance report."""
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.extensions import db
from app.models import Attachment, Document, Group, Item, Label, Location, utcnow
from app.timeutil import to_local


# The report reads `utcnow()` for its warranty / urgency thresholds; freeze it so
# the attention-list boundaries below are deterministic, not wall-clock dependent.
NOW = datetime(2026, 3, 1, 13, 0, tzinfo=timezone.utc)


@pytest.fixture()
def frozen_now(monkeypatch):
    import app.api.reports_registry as reports_module
    monkeypatch.setattr(reports_module, "utcnow", lambda: NOW)
    return NOW


def _attention(auth_client):
    return auth_client.get("/api/v1/reports/inventory").get_json()["summary"]["attention"]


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


def test_inventory_report_attention_expired_warranty(app, auth_client, gid, frozen_now):

    with app.app_context():
        db.session.add(Item(name="Drill", purchase_price=100, quantity=1, insured=True,
                            group_id=gid, purchase_date=datetime(2025, 1, 1),
                            warranty_expires=datetime(2026, 2, 19, 13, 0)))
        db.session.commit()

    attention = _attention(auth_client)

    assert len(attention) == 1
    row = attention[0]
    assert row["name"] == "Drill"
    assert row["severity"] == "expired"
    assert row["reasons"] == ["warranty_expired"]
    assert row["gap"] == "warranty expired on 2026-02-19"
    assert row["due"] == "2026-02-19T13:00:00+00:00"


def test_inventory_report_attention_expiring_warranty(app, auth_client, gid, frozen_now):

    with app.app_context():
        db.session.add(Item(name="Drill", group_id=gid, purchase_price=25,
                            purchase_date=datetime(2025, 1, 1),
                            warranty_expires=datetime(2026, 3, 31, 13, 0)))
        db.session.commit()

    row = _attention(auth_client)[0]
    assert row["severity"] == "expiring"
    assert row["reasons"] == ["warranty_expiring"]
    assert row["gap"] == "warranty expires on 2026-03-31"
    assert row["due"] == "2026-03-31T13:00:00+00:00"


def test_inventory_report_attention_overdue_checkout(app, auth_client, gid, frozen_now):

    with app.app_context():
        db.session.add(Item(name="Drill", group_id=gid, purchase_price=40,
                            purchase_date=datetime(2025, 1, 1), lifetime_warranty=True,
                            checked_out=True, checked_out_to="Sam",
                            checkout_due=datetime(2026, 2, 27, 13, 0)))
        db.session.commit()

    row = _attention(auth_client)[0]
    assert row["severity"] == "stale"
    assert row["reasons"] == ["checkout_overdue"]
    assert row["gap"] == "still out (to Sam) past due 2026-02-27"
    assert row["due"] == "2026-02-27T13:00:00+00:00"


def test_inventory_report_attention_incomplete_key_facts(app, auth_client, gid, frozen_now):

    with app.app_context():
        db.session.add(Item(name="Saw", group_id=gid, purchase_price=Decimal("0.00")))
        db.session.commit()

    row = _attention(auth_client)[0]
    assert row["severity"] == "incomplete"
    assert row["reasons"] == ["incomplete_key_facts"]
    assert row["gap"] == "missing no purchase price, no purchase date, no warranty"
    assert row["due"] is None


def test_inventory_report_attention_merges_reasons_into_one_row(app, auth_client, gid, frozen_now):

    with app.app_context():
        db.session.add(Item(name="Drill", purchase_price=100, quantity=1, group_id=gid,
                            purchase_date=datetime(2025, 1, 1),
                            warranty_expires=datetime(2026, 2, 19, 13, 0),
                            checked_out=True, checked_out_to="Sam",
                            checkout_due=datetime(2026, 2, 27, 13, 0)))
        db.session.commit()

    attention = _attention(auth_client)
    assert len(attention) == 1  # deduped: merged reasons collapse to a single row
    row = attention[0]
    assert row["name"] == "Drill"
    assert row["severity"] == "expired"  # the worst reason leads the row
    assert row["reasons"] == ["warranty_expired", "checkout_overdue"]
    assert row["gap"] == "warranty expired on 2026-02-19"
    assert row["due"] == "2026-02-19T13:00:00+00:00"


def test_inventory_report_attention_sorted_by_severity_then_due(app, auth_client, gid, frozen_now):

    with app.app_context():
        db.session.add_all([
            Item(name="Old Drill", purchase_price=100, quantity=1, group_id=gid,
                 purchase_date=datetime(2025, 1, 1), insured=True,
                 warranty_expires=datetime(2026, 2, 19, 13, 0)),
            Item(name="Soon Drill", group_id=gid, purchase_price=25,
                 purchase_date=datetime(2025, 1, 1), warranty_expires=datetime(2026, 3, 11, 13, 0)),
            Item(name="Later Drill", group_id=gid, purchase_price=25,
                 purchase_date=datetime(2025, 1, 1), warranty_expires=datetime(2026, 3, 31, 13, 0)),
            Item(name="Overdue Saw", group_id=gid, purchase_price=40,
                 purchase_date=datetime(2025, 1, 1), lifetime_warranty=True,
                 checked_out=True, checked_out_to="Sam",
                 checkout_due=datetime(2026, 2, 27, 13, 0)),
            Item(name="Bare Saw", group_id=gid, purchase_price=Decimal("0.00")),
            Item(name="Healthy Drill", group_id=gid, purchase_price=10, quantity=1,
                 purchase_date=datetime(2025, 1, 1), lifetime_warranty=True),
        ])
        db.session.commit()

    attention = _attention(auth_client)

    # Urgency first, due date ascending within a level; the healthy item is absent.
    assert [r["name"] for r in attention] == [
        "Old Drill", "Soon Drill", "Later Drill", "Overdue Saw", "Bare Saw",
    ]
    assert [r["severity"] for r in attention] == [
        "expired", "expiring", "expiring", "stale", "incomplete",
    ]
    # Within the expiring level the soonest warranty comes first.
    assert [r["due"] for r in attention[1:3]] == [
        "2026-03-11T13:00:00+00:00", "2026-03-31T13:00:00+00:00",
    ]


def test_inventory_report_attention_empty_state(app, auth_client, gid, frozen_now):

    with app.app_context():
        db.session.add(Item(name="Healthy Drill", group_id=gid, purchase_price=10, quantity=1,
                            purchase_date=datetime(2025, 1, 1), lifetime_warranty=True))
        db.session.commit()

    assert _attention(auth_client) == []


def test_inventory_report_csv(app, auth_client, gid):

    with app.app_context():
        db.session.add(Item(name="Drill", purchase_price=100, group_id=gid))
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


def test_inventory_report_completeness(app, auth_client, gid):

    with app.app_context():
        loc = Location(name="Garage", group_id=gid)
        db.session.add(loc)
        db.session.flush()
        lbl = Label(name="Tools", group_id=gid)
        db.session.add(lbl)
        db.session.flush()

        def _photo(it):
            # A real primary attachment, so the item's photo key fact counts as held.
            doc = Document(title=f"{it.name}.png", path=f"attachments/{it.name}.png", group_id=gid)
            db.session.add(doc)
            db.session.flush()
            db.session.add(Attachment(type="photo", primary=True, item_id=it.id, document_id=doc.id))

        # Value missing: a zero price means the line value is zero — nothing valued.
        no_value = Item(name="NoValue", purchase_price=Decimal("0.00"), quantity=1,
                        location_id=loc.id, group_id=gid,
                        warranty_expires=utcnow() + timedelta(days=30),
                        purchase_date=utcnow() - timedelta(days=5))
        db.session.add(no_value)
        no_value.labels.append(lbl)
        _photo(no_value)

        # Photo missing: no attachment on the item.
        no_photo = Item(name="NoPhoto", purchase_price=Decimal("20.00"), quantity=1,
                        location_id=loc.id, group_id=gid,
                        warranty_expires=utcnow() + timedelta(days=30),
                        purchase_date=utcnow() - timedelta(days=5))
        db.session.add(no_photo)
        no_photo.labels.append(lbl)

        # Location missing: nothing placed it.
        no_location = Item(name="NoLocation", purchase_price=Decimal("30.00"), quantity=1,
                           group_id=gid, warranty_expires=utcnow() + timedelta(days=30),
                           purchase_date=utcnow() - timedelta(days=5))
        db.session.add(no_location)
        no_location.labels.append(lbl)
        _photo(no_location)

        # Label missing: no labels on the item.
        no_label = Item(name="NoLabel", purchase_price=Decimal("40.00"), quantity=1,
                        location_id=loc.id, group_id=gid,
                        warranty_expires=utcnow() + timedelta(days=30),
                        purchase_date=utcnow() - timedelta(days=5))
        db.session.add(no_label)
        _photo(no_label)

        # Warranty date missing: no warranty on file.
        no_warranty = Item(name="NoWarranty", purchase_price=Decimal("50.00"), quantity=1,
                           location_id=loc.id, group_id=gid,
                           purchase_date=utcnow() - timedelta(days=5))
        db.session.add(no_warranty)
        no_warranty.labels.append(lbl)
        _photo(no_warranty)

        # Purchase date missing: nothing bought-recorded on the item.
        no_purchase_date = Item(name="NoPurchaseDate", purchase_price=Decimal("60.00"), quantity=1,
                                location_id=loc.id, group_id=gid,
                                warranty_expires=utcnow() + timedelta(days=30))
        db.session.add(no_purchase_date)
        no_purchase_date.labels.append(lbl)
        _photo(no_purchase_date)

        db.session.commit()
        no_value_id, no_photo_id = no_value.id, no_photo.id
        no_location_id, no_label_id = no_location.id, no_label.id
        no_warranty_id, no_purchase_date_id = no_warranty.id, no_purchase_date.id

    r = auth_client.get("/api/v1/reports/inventory").get_json()
    s = r["summary"]
    comp = s["completeness"]

    by_name = {it["name"]: it for it in r["items"]}
    assert set(by_name) == {"NoValue", "NoPhoto", "NoLocation", "NoLabel", "NoWarranty", "NoPurchaseDate"}

    # Per-item flags: the gap fixture is missing exactly its own key fact, and
    # holds the others the report treats as the shape of a complete item.
    nv = by_name["NoValue"]["completeness"]
    assert nv["value"] is False and nv["photo"] is True and nv["location"] is True
    assert nv["label"] is True and nv["warrantyDate"] is True and nv["purchaseDate"] is True

    np_ = by_name["NoPhoto"]["completeness"]
    assert np_["value"] is True and np_["photo"] is False and np_["location"] is True
    assert np_["label"] is True and np_["warrantyDate"] is True and np_["purchaseDate"] is True

    nloc = by_name["NoLocation"]["completeness"]
    assert nloc["value"] is True and nloc["photo"] is True and nloc["location"] is False
    assert nloc["label"] is True and nloc["warrantyDate"] is True and nloc["purchaseDate"] is True

    nlbl = by_name["NoLabel"]["completeness"]
    assert nlbl["value"] is True and nlbl["photo"] is True and nlbl["location"] is True
    assert nlbl["label"] is False and nlbl["warrantyDate"] is True and nlbl["purchaseDate"] is True

    nwarr = by_name["NoWarranty"]["completeness"]
    assert nwarr["value"] is True and nwarr["photo"] is True and nwarr["location"] is True
    assert nwarr["label"] is True and nwarr["warrantyDate"] is False and nwarr["purchaseDate"] is True

    npur = by_name["NoPurchaseDate"]["completeness"]
    assert npur["value"] is True and npur["photo"] is True and npur["location"] is True
    assert npur["label"] is True and npur["warrantyDate"] is True and npur["purchaseDate"] is False

    # Per-field missing counts: exactly one gap fixture per key fact, pointing at
    # the item that is missing it.
    assert comp["value"]["count"] == 1 and comp["value"]["items"] == [no_value_id]
    assert comp["photo"]["count"] == 1 and comp["photo"]["items"] == [no_photo_id]
    assert comp["location"]["count"] == 1 and comp["location"]["items"] == [no_location_id]
    assert comp["label"]["count"] == 1 and comp["label"]["items"] == [no_label_id]
    assert comp["warrantyDate"]["count"] == 1 and comp["warrantyDate"]["items"] == [no_warranty_id]
    assert comp["purchaseDate"]["count"] == 1 and comp["purchaseDate"]["items"] == [no_purchase_date_id]


def test_reports_index_lists_registered_reports(auth_client):
    from app.api.reports_registry import REPORTS

    r = auth_client.get("/api/v1/reports")
    assert r.status_code == 200
    data = r.get_json()
    assert isinstance(data, list)
    # The index mirrors the registry exactly: id + title per registered report.
    assert data == [{"id": s.id, "title": s.title} for s in REPORTS]


def test_reports_index_requires_auth(client):
    assert client.get("/api/v1/reports").status_code == 401


def test_report_unknown_id_returns_404(auth_client):
    assert auth_client.get("/api/v1/reports/nope").status_code == 404


def test_attention_digest_report_reuses_alert_logic(auth_client, app, gid):
    with app.app_context():
        db.session.add(Item(name="AA batteries", quantity=1, min_quantity=4,
                            target_quantity=12, group_id=gid))
        db.session.add(Item(name="Drill", purchase_price=100, quantity=1, group_id=gid,
                            warranty_expires=utcnow() + timedelta(days=10)))
        db.session.commit()

    r = auth_client.get("/api/v1/reports/attention").get_json()

    assert r["isEmpty"] is False
    assert r["currency"] == "usd"
    assert r["counts"]["restock"] == 1
    assert r["counts"]["warrantyExpiringSoon"] == 1
    assert {e["name"] for e in r["warrantyExpiringSoon"]} == {"Drill"}


def test_completeness_report_flags_missing_facts(auth_client, app, gid):
    with app.app_context():
        db.session.add(Item(name="Drill", group_id=gid, quantity=1))
        db.session.commit()

    r = auth_client.get("/api/v1/reports/completeness").get_json()

    assert r["summary"]["totalItems"] == 1
    # A bare item is missing its value, photo, location, label, warranty and date.
    assert r["summary"]["missing"]["hasValue"] == 1
    assert r["summary"]["missing"]["hasWarranty"] == 1
    assert r["items"][0]["missingFields"] == [
        "hasValue", "hasPhoto", "hasLocation", "hasLabel", "hasWarranty", "hasPurchaseDate",
    ]


def test_stale_report_lists_expired_warranty(auth_client, app, gid):
    with app.app_context():
        db.session.add(Item(name="Old Drill", purchase_price=50, group_id=gid,
                            warranty_expires=utcnow() - timedelta(days=10)))
        db.session.commit()

    r = auth_client.get("/api/v1/reports/stale").get_json()

    assert r["summary"]["staleCount"] == 1
    assert r["summary"]["warranty"]["expired"] == 1
    assert r["items"][0]["warrantyStatus"] == "expired"


def test_registry_every_report_builds_and_exports(auth_client):
    """Registry-wide sweep: every registered report builds a payload, and any
    report that declares CSV columns exports exactly those columns."""
    from app.api.reports_registry import REPORTS

    for spec in REPORTS:
        # Iterate the registry: each registered report resolves and builds.
        r = auth_client.get(f"/api/v1/reports/{spec.id}")
        assert r.status_code == 200, f"registered report {spec.id!r} failed to build"
        payload = r.get_json()
        assert isinstance(payload, dict)
        assert payload.get("generatedAt")
        assert payload.get("currency")

        if spec.csv_columns is None:
            # No export declared yet for this report — nothing to export.
            continue
        assert spec.csv_columns, f"report {spec.id!r} declares no CSV columns"
        cr = auth_client.get(f"/api/v1/reports/{spec.id}.csv")
        assert cr.status_code == 200
        assert "text/csv" in cr.content_type
        rows = list(csv.reader([cr.get_data(as_text=True)]))
        assert rows and list(rows[0]) == list(spec.csv_columns)


def test_registry_failing_builder_surfaces_and_stays_listed(auth_client, app, monkeypatch):
    """A failing builder must surface as a 500 — and stay a registered report."""
    from app.api.reports_registry import REPORTS

    spec = next(s for s in REPORTS if s.id == "inventory")

    def _boom(db, group_id):
        raise RuntimeError("report builder exploded")

    monkeypatch.setattr(spec, "build", _boom)
    app.config["PROPAGATE_EXCEPTIONS"] = False

    idx = auth_client.get("/api/v1/reports")
    assert idx.status_code == 200
    assert any(e["id"] == "inventory" for e in idx.get_json())

    r = auth_client.get("/api/v1/reports/inventory")
    assert r.status_code == 500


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

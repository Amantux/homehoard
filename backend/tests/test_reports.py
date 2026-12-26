"""Home-inventory valuation/insurance report."""
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.api.reports_registry import _EXPIRING_SOON_DAYS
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
    assert row["gap"] == "Warranty expired on 2026-02-19"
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
    assert row["gap"] == "Warranty expires on 2026-03-31"
    assert row["due"] == "2026-03-31T13:00:00+00:00"


def test_inventory_report_attention_overdue_checkout(app, auth_client, gid, frozen_now):

    with app.app_context():
        db.session.add(Item(name="Drill", group_id=gid, purchase_price=40,
                            purchase_date=datetime(2025, 1, 1), lifetime_warranty=True,
                            checked_out=True, checked_out_to="Sam",
                            checkout_due=datetime(2026, 2, 27, 13, 0)))
        db.session.commit()

    row = _attention(auth_client)[0]
    assert row["severity"] == "overdue"
    assert row["reasons"] == ["checkout_overdue"]
    assert row["gap"] == "Lent out to Sam. Due back on 2026-02-27"
    assert row["due"] == "2026-02-27T13:00:00+00:00"


def test_inventory_report_attention_incomplete_key_facts(app, auth_client, gid, frozen_now):

    with app.app_context():
        db.session.add(Item(name="Saw", group_id=gid, purchase_price=Decimal("0.00")))
        db.session.commit()

    row = _attention(auth_client)[0]
    assert row["severity"] == "incomplete"
    assert row["reasons"] == ["incomplete_key_facts"]
    assert row["gap"] == "No purchase price, no purchase date, no warranty"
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
    assert row["gap"] == "Warranty expired on 2026-02-19"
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
        "expired", "expiring", "expiring", "overdue", "incomplete",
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


def test_warranty_flagged_rows_carry_matching_reasons(app, auth_client, gid):
    """Flagged rows explain themselves with the rule that set their status, and
    the params are exactly the branch's terms: expiring rows carry the window
    (days=_EXPIRING_SOON_DAYS) and the item's own expiry date; expired rows
    carry the expiry date. Unflagged statuses (active/none/lifetime) omit the
    optional reason — the report is a full listing, so there is no selection
    rule to report for them. Statuses and summary counts are unchanged."""
    soon = utcnow() + timedelta(days=30)     # inside the window
    lapsed = utcnow() - timedelta(days=10)   # past
    with app.app_context():
        db.session.add_all([
            Item(name="Kettle", group_id=gid, warranty_expires=soon),
            Item(name="Ladder", group_id=gid, warranty_expires=lapsed),
            Item(name="Drill", group_id=gid,
                 warranty_expires=utcnow() + timedelta(days=400)),
            Item(name="Oven", group_id=gid),  # no warranty on file
            # Lifetime wins over an expired date — the status logic checks it
            # first, and a lifetime row still carries no reason.
            Item(name="Freezer", group_id=gid, lifetime_warranty=True,
                 warranty_expires=lapsed),
        ])
        db.session.commit()

    r = auth_client.get("/api/v1/reports/inventory").get_json()
    rows = {it["name"]: it for it in r["items"]}

    # Status logic and summary counts are exactly what they were before reasons.
    assert {n: rows[n]["warrantyStatus"] for n in rows} == {
        "Kettle": "expiring", "Ladder": "expired", "Drill": "active",
        "Oven": "none", "Freezer": "lifetime"}
    assert r["summary"]["warranty"] == {"lifetime": 1, "active": 1,
                                        "expiring": 1, "expired": 1, "none": 1}

    kettle = rows["Kettle"]
    assert kettle["reason"] == {
        "rule": "warranty_expiring_soon",
        "params": {"days": _EXPIRING_SOON_DAYS,
                   "expires": soon.date().isoformat()},
    }

    ladder = rows["Ladder"]
    assert ladder["reason"] == {
        "rule": "warranty_expired",
        "params": {"expires": lapsed.date().isoformat()},
    }

    # Unflagged rows omit the optional reason and still serialize.
    for name in ("Drill", "Oven", "Freezer"):
        assert "reason" not in rows[name]


def test_inventory_report_csv_unaffected_by_reasons(app, auth_client, gid):
    """The CSV export keeps its exact columns: reasons live on the JSON rows
    only, so a flagged item's CSV output is unchanged apart from the status
    column it already had."""
    with app.app_context():
        db.session.add_all([
            Item(name="Kettle", group_id=gid,
                 warranty_expires=utcnow() + timedelta(days=30)),
            Item(name="Drill", group_id=gid),
        ])
        db.session.commit()

    r = auth_client.get("/api/v1/reports/inventory.csv")
    body = r.get_data(as_text=True)
    lines = body.strip().splitlines()

    assert r.status_code == 200 and "text/csv" in r.content_type
    assert lines[0] == ("Name,Location,Labels,Serial,Purchased from,"
                        "Purchase date,Purchase price,Quantity,Line value,"
                        "Insured,Warranty")
    assert len(lines) == 3  # header + one row per item; no reason column
    assert "warranty_expiring_soon" not in body
    kettle_row = next(ln for ln in lines[1:] if ln.startswith("Kettle"))
    drill_row = next(ln for ln in lines[1:] if ln.startswith("Drill"))
    assert kettle_row.endswith(",expiring")
    assert drill_row.endswith(",none")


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
    # The index mirrors the registry exactly, and says what each report shows.
    assert data == [{"id": s.id, "title": s.title, "description": s.description} for s in REPORTS]
    assert all(e["description"].endswith(".") for e in data)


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


def test_attention_digest_report_carries_the_expiring_rows_its_counts_name(auth_client, app, gid):
    """counts.expiringSoon came through from the digest; its rows must too, or
    the report says "1" with nothing to show for it."""
    with app.app_context():
        db.session.add(Item(name="Milk", group_id=gid,
                            expires_on=utcnow().replace(tzinfo=None) + timedelta(days=3)))
        db.session.commit()

    r = auth_client.get("/api/v1/reports/attention").get_json()

    assert r["counts"]["expiringSoon"] == 1
    (row,) = r["expiringSoon"]
    assert row["name"] == "Milk" and row["reason"]["rule"] == "item_expiring_soon"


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

        assert (payload["title"], payload["description"]) == (spec.title, spec.description)
        assert spec.csv_columns, f"report {spec.id!r} declares no CSV columns"
        cr = auth_client.get(f"/api/v1/reports/{spec.id}.csv")
        assert cr.status_code == 200
        assert "text/csv" in cr.content_type
        rows = list(csv.reader(cr.get_data(as_text=True).splitlines()))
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
        "id": ids["Expired warranty"], "name": "Expired warranty", "hidden": False,
        "kind": "warranty", "due": (today - timedelta(days=1)).isoformat(),
        "bucket": "expired"}
    assert by_name["Week warranty"] == {
        "id": ids["Week warranty"], "name": "Week warranty", "hidden": False,
        "kind": "warranty", "due": (today + timedelta(days=3)).isoformat(),
        "bucket": "thisWeek"}
    assert by_name["Month warranty"] == {
        "id": ids["Month warranty"], "name": "Month warranty", "hidden": False,
        "kind": "warranty", "due": (today + timedelta(days=20)).isoformat(),
        "bucket": "thisMonth"}
    assert by_name["Overdue loan"] == {
        "id": ids["Overdue loan"], "name": "Overdue loan", "hidden": False,
        "kind": "checkoutDue", "due": (today - timedelta(days=1)).isoformat(),
        "bucket": "expired"}

    # Far-future, lifetime-warranty, not-checked-out and other-group items
    # never appear; items come back sorted by due ascending.
    assert set(by_name) == {"Expired warranty", "Week warranty",
                            "Month warranty", "Overdue loan"}
    dues = [e["due"] for e in exp["items"]]
    assert dues == sorted(dues)


# --- every report as a table (page + CSV) -------------------------------------

def _post(c, path, **body):
    r = c.post(f"/api/v1{path}", json=body)
    assert r.status_code in (200, 201), r.get_data(as_text=True)
    return r.get_json()


def _day(n):
    return (to_local(utcnow()).date() + timedelta(days=n)).isoformat()


def _csv_rows(c, url):
    r = c.get(url)
    assert r.status_code == 200, r.get_data(as_text=True)
    return list(csv.reader(r.get_data(as_text=True).splitlines()))


def test_the_attention_report_lists_every_row_its_counts_name(auth_client):
    saw = _post(auth_client, "/items", name="Saw")["id"]
    _post(auth_client, f"/items/{saw}/checkout", person="Sam", due=_day(-3))
    tent = _post(auth_client, "/items", name="Tent")["id"]
    _post(auth_client, f"/items/{tent}/checkout", person="Priya", due=_day(1))
    mower = _post(auth_client, "/items", name="Mower")["id"]
    _post(auth_client, f"/items/{mower}/maintenance", name="Change the oil", scheduledDate=_day(-10))
    _post(auth_client, "/items", name="Milk", expiresOn=_day(-1))
    _post(auth_client, "/items", name="Laptop", warrantyExpires=_day(5))
    _post(auth_client, "/items", name="Batteries", quantity=1, minQuantity=4, targetQuantity=12)

    r = auth_client.get("/api/v1/reports/attention").get_json()

    rows = [[row[c["key"]] for c in r["columns"]] for row in r["rows"]]
    assert rows == [
        ["Saw", "Overdue", "Lent out to Sam", _day(-3)],
        ["Mower", "Overdue", "Maintenance: Change the oil", _day(-10)],
        ["Milk", "Expired", "Expiry date", _day(-1)],
        ["Laptop", "Expiring soon", "Warranty", _day(5)],
        ["Batteries", "Running low", "1 in stock. Buy 11", ""],
        ["Tent", "Due soon", "Lent out to Priya", _day(1)],
    ]
    assert len(rows) == sum(r["counts"].values())
    # The maintenance row opens the item, not the job.
    assert r["rows"][1]["itemId"] == mower
    assert _csv_rows(auth_client, "/api/v1/reports/attention.csv") == [
        ["Item", "State", "Details", "Date"], *rows]


def test_the_completeness_and_warranty_reports_are_tables_too(auth_client):
    garage = _post(auth_client, "/locations", name="Garage")["id"]
    _post(auth_client, "/items", name="=Drill", locationId=garage, purchasePrice="40",
          purchaseDate="2025-01-01", warrantyExpires=_day(-2), serialNumber="S1")

    r = auth_client.get("/api/v1/reports/completeness").get_json()
    assert [(x["name"], x["location"], x["missing"]) for x in r["rows"]] == [
        ("=Drill", "Garage", ["Photo", "Label"])]
    assert _csv_rows(auth_client, "/api/v1/reports/completeness.csv")[1] == [
        "'=Drill", "Garage", "Photo; Label"]  # formula-safe
    assert _csv_rows(auth_client, "/api/v1/reports/stale.csv")[1] == [
        "'=Drill", "Expired", _day(-2), "Garage", "S1", "40.0"]


# --- location and label filters -----------------------------------------------

@pytest.fixture()
def rooms(auth_client):
    garage = _post(auth_client, "/locations", name="Garage")["id"]
    bench = _post(auth_client, "/locations", name="Workbench", parentId=garage)["id"]
    office = _post(auth_client, "/locations", name="Office")["id"]
    tools = _post(auth_client, "/labels", name="Tools")["id"]
    _post(auth_client, "/items", name="Ladder", locationId=garage, purchasePrice="100", labelIds=[tools])
    _post(auth_client, "/items", name="Drill", locationId=bench, purchasePrice="30")
    _post(auth_client, "/items", name="Laptop", locationId=office, purchasePrice="900", labelIds=[tools])
    cable = _post(auth_client, "/items", name="Cable", locationId=office, quantity=5, purchasePrice="2")["id"]
    _post(auth_client, f"/items/{cable}/holdings", locationId=bench, quantity=3)
    return {"garage": garage, "bench": bench, "office": office, "tools": tools}


def test_a_location_filter_covers_sub_locations_and_only_what_is_there(auth_client, rooms):
    url = f"/api/v1/reports/inventory?location={rooms['garage']}"
    r = auth_client.get(url).get_json()

    # The cable is mostly in the office: only the 3 on the workbench count here.
    assert {i["name"]: (i["location"], i["quantity"], i["lineValue"]) for i in r["items"]} == {
        "Ladder": ("Garage", 1, 100.0), "Drill": ("Workbench", 1, 30.0),
        "Cable": ("Workbench", 3, 6.0)}
    assert (r["summary"]["totalItems"], r["summary"]["totalValue"]) == (3, 136.0)
    assert {b["name"]: b["value"] for b in r["byLocation"]} == {
        "Garage": 100.0, "Garage › Workbench": 36.0}
    assert {i["locationPath"] for i in r["items"]} == {"Garage", "Garage › Workbench"}
    assert r["filters"] == {"location": {"id": rooms["garage"], "name": "Garage"}}
    rows = _csv_rows(auth_client, url.replace("inventory", "inventory.csv"))
    assert sorted(row[0] for row in rows[1:]) == ["Cable", "Drill", "Ladder"]
    assert sum(float(row[8]) for row in rows[1:]) == 136.0


def test_the_rooms_add_up_to_the_whole_report(auth_client, rooms):
    r = auth_client.get("/api/v1/reports/inventory").get_json()
    assert r["filters"] == {}
    assert sum(b["value"] for b in r["byLocation"]) == r["summary"]["totalValue"] == 1046.0
    office = auth_client.get(f"/api/v1/reports/inventory?location={rooms['office']}").get_json()
    assert office["summary"]["totalValue"] == next(
        b["value"] for b in r["byLocation"] if b["name"] == "Office") == 910.0


def test_label_and_location_filters_combine(auth_client, rooms):
    r = auth_client.get(f"/api/v1/reports/inventory?label={rooms['tools']}").get_json()
    assert {i["name"] for i in r["items"]} == {"Ladder", "Laptop"}
    r = auth_client.get("/api/v1/reports/completeness"
                        f"?label={rooms['tools']}&location={rooms['garage']}").get_json()
    assert [i["name"] for i in r["rows"]] == ["Ladder"]
    assert r["summary"]["totalItems"] == 1


def test_a_filter_that_does_not_exist_is_never_ignored(auth_client, rooms, app):
    with app.app_context():
        other = Group(name="Other", currency="usd")
        db.session.add(other)
        db.session.flush()
        foreign = Location(name="Their attic", group_id=other.id)
        foreign_label = Label(name="Theirs", group_id=other.id)
        db.session.add_all([foreign, foreign_label])
        db.session.commit()
        ids = foreign.id, foreign_label.id
    for path in ("inventory", "inventory.csv", "stale"):
        for query in (f"location={ids[0]}", f"label={ids[1]}", "location=nope"):
            r = auth_client.get(f"/api/v1/reports/{path}?{query}")
            assert r.status_code == 404, (path, query)
            assert "Clear the" in r.get_json()["error"]
            assert "Their" not in r.get_data(as_text=True)
    assert auth_client.get(
        f"/api/v1/reports/attention?location={rooms['garage']}").status_code == 422


def test_a_filtered_report_leaves_out_hidden_items(auth_client, rooms, app):
    secret = _post(auth_client, "/items", name="Secret safe", locationId=rooms["bench"],
                   purchasePrice="5000", labelIds=[rooms["tools"]])["id"]
    with app.app_context():
        db.session.get(Item, secret).hidden = True
        db.session.commit()
    for query, total in ((f"location={rooms['garage']}", 136.0), (f"label={rooms['tools']}", 1000.0)):
        r = auth_client.get(f"/api/v1/reports/inventory?{query}")
        assert "Secret safe" not in r.get_data(as_text=True)
        assert r.get_json()["summary"]["totalValue"] == total
        assert "Secret safe" not in auth_client.get(
            f"/api/v1/reports/inventory.csv?{query}").get_data(as_text=True)


def test_missing_information_can_be_one_gap(auth_client, rooms):
    """The gap that makes the total wrong comes first, and each gap can be shown alone."""
    _post(auth_client, "/items", name="Zither", labelIds=[rooms["tools"]])
    _post(auth_client, "/items", name="Anvil", locationId=rooms["garage"])

    def names(query=""):
        r = auth_client.get(f"/api/v1/reports/completeness{query}")
        assert r.status_code == 200, r.get_json()
        return [x["name"] for x in r.get_json()["rows"]], r.get_json()

    everything, body = names()
    assert everything[:2] == ["Anvil", "Zither"]
    assert everything[2:] == sorted(everything[2:]) and len(everything) == 6
    assert names("?missing=value")[0] == ["Anvil", "Zither"]
    only, one = names("?missing=location")
    assert only == ["Zither"] and one["filters"] == {"missing": {"id": "location"}}
    assert one["summary"]["missing"] == body["summary"]["missing"]  # what the others would show
    assert names(f"?missing=value&location={rooms['garage']}")[0] == ["Anvil"]
    csv_rows = _csv_rows(auth_client, "/api/v1/reports/completeness.csv?missing=value")
    assert [row[0] for row in csv_rows[1:]] == ["Anvil", "Zither"]
    for path in ("completeness?missing=nonsense", "inventory?missing=value", "stale?missing=value"):
        assert auth_client.get(f"/api/v1/reports/{path}").status_code == 422, path

"""The digest, /ha/summary and the MCP tools are three renderings of ONE rule
table — this pins that they cannot drift.

One household (``household``) exercises all five attention rules at their
boundaries at once, and ``surfaces`` feeds it through every consumer:

* ``alert_digest(gid)`` — the notifier's digest, called directly;
* ``GET /api/v1/ha/summary`` — over HTTP with the vault UNLOCKED, the one
  context where session visibility widens;
* ``mcp_server.warranties_expiring`` / ``maintenance_due`` /
  ``inventory_statistics`` — with ``_get`` serving that same summary response,
  so the comparison is between surfaces, not between two fixtures.

Household contents:

* checkouts — one overdue, one due TODAY (the due-soon nudge's first day —
  not overdue), one hidden + overdue;
* warranties — expiring today, +30, +31, +90 (the 30-day window keeps
  today/+30; the summary's 90-day list keeps all four), a lifetime-warranty
  item and a sold item (both excluded), plus a hidden one inside the 30-day
  window;
* maintenance — overdue, today, +30, +31, completed, and one on the sold
  item (all boundaries pinned below), plus a hidden item's overdue entry;
* restock — 25 visible low consumables (12+ so the digest's 10-name text cap
  and the summary's 20-item list cap both bite), one of them stocked in two
  places (no one-tap "Bought" button), one healthy item with a minimum, and
  one hidden low consumable.

The hidden items are created LAST, so they are also the newest — the summary's
``recentItems`` list must not carry them either — and the vault is left
UNLOCKED: hidden items are then visible to the app itself, so every surface is
checked against the widest possible visibility and still must not name them.

Agreement contract (the counts): digest ``counts.restock`` == summary
``restock.count``; ``counts.overdueCheckouts`` == the checkedOutItems flagged
overdue; ``counts.checkoutDueSoon`` — the digest's own nudge window, the
summary carries no due dates — is pinned below as a projection of the
summary's checked-out rows; ``counts.warrantyExpiringSoon`` ==
``warrantiesExpiring.days30``; ``counts.maintenanceOverdue`` ==
``maintenance.overdue``. Rows agree by id-set and shared-field equality; the
MCP wrappers must return the summary's rows verbatim.

Verification sweep (read-only — every downstream consumer still reads fields
this endpoint returns; no production change was needed):

* ``backend/mcp_server.py``: ``warranties_expiring`` → ``warrantiesExpiring
  .items``, ``maintenance_due`` → ``maintenance.entries``,
  ``inventory_statistics`` → ``totals`` + ``warrantiesExpiring.days30`` +
  ``maintenance.overdue`` — all present, and proven here by feeding the live
  summary response through them.
* ``custom_components/homehoard/sensor.py`` SENSORS:
  ``totals.{items,value,insuredValue,locations,bins,labels,checkedOut}``,
  ``recentItems``, ``locations``, ``checkedOutItems``,
  ``warrantiesExpiring.{days30,days90,items}``,
  ``maintenance.{overdue,upcoming30,entries}``, ``restock.{count,items}`` —
  every key exists in the shape ``test_shapes_are_stable`` pins.
* ``blueprints/automation/homehoard/homehoard_daily_digest.yaml``: reads the
  restock sensor's ``items`` attribute, the maintenance sensor's ``entries``
  attribute and the checked-out sensor's ``items`` attribute (the SENSORS
  attrs_fn passthroughs above), then uses ``oneTap``/``name``/
  ``suggestedQuantity``/``id`` on restock rows, ``overdue``/``name``/
  ``itemName``/``itemId``/``id`` on entries and ``overdue``/``name``/``to``/
  ``daysOverdue`` on checked-out rows (most-overdue-first) — all still in the
  rows this test pins.
* ``frontend/src/views/Dashboard.vue`` attention: ``checkedOutItems[].overdue``
  (and ``.name``/``.to``), ``warrantiesExpiring?.days30``,
  ``maintenance?.overdue``, ``restock?.count`` — all present.
"""
from datetime import timedelta
from types import SimpleNamespace

import pytest

import mcp_server
from app.extensions import db
from app.models import Item
from app.services.alerts import alert_digest, local_today
from app.timeutil import utcnow


@pytest.fixture()
def household(auth_client, app, gid, make_item):
    """One household exercising all five attention rules at their boundaries.

    Built through the public API — the same routes the real clients use — and
    left vault-UNLOCKED, so every surface is checked against the widest
    visibility there is.
    """
    with app.app_context():
        now = utcnow()
        today = local_today(now)

    def day(offset):
        return (today + timedelta(days=offset)).isoformat()

    pantry = auth_client.post("/api/v1/locations",
                              json={"name": "Pantry"}).get_json()

    # Warranties: the window edges, plus a lifetime and a sold item the rule
    # excludes outright.
    w_today = make_item("Warranty today", warrantyExpires=day(0))
    w_30 = make_item("Warranty +30", warrantyExpires=day(30))
    w_31 = make_item("Warranty +31", warrantyExpires=day(31))
    w_90 = make_item("Warranty +90", warrantyExpires=day(90))
    lifetime = make_item("Forever Drill", lifetimeWarranty=True,
                         warrantyExpires=day(5))
    sold = make_item("Sold Router", warrantyExpires=day(10))

    # Checkouts: overdue, and due today (which is NOT overdue).
    late = make_item("Lent late")
    auth_client.post(f"/api/v1/items/{late['id']}/checkout",
                     json={"person": "Bob", "due": day(-2)})
    due_today = make_item("Due today")
    auth_client.post(f"/api/v1/items/{due_today['id']}/checkout",
                     json={"person": "Carol", "due": day(0)})

    # Maintenance on one item: overdue, today, +30, +31, and a completed one.
    furnace = make_item("Furnace")

    def schedule(name, when):
        return auth_client.post(
            f"/api/v1/items/{furnace['id']}/maintenance",
            json={"name": name, "scheduledDate": when}).get_json()

    filt = schedule("Filter change", day(-5))
    inspection = schedule("Annual inspection", day(0))
    oil = schedule("Oil change", day(30))
    belt = schedule("Belt replacement", day(31))
    done = schedule("Deep clean", day(-5))
    # Completed: nobody's business anymore.
    auth_client.put(
        f"/api/v1/items/{furnace['id']}/maintenance/{done['id']}",
        json={"completedDate": day(-1)})

    # The sold item had maintenance before it was sold.
    auth_client.post(f"/api/v1/items/{sold['id']}/maintenance",
                     json={"name": "Descale", "scheduledDate": day(-5)})
    auth_client.patch(f"/api/v1/items/{sold['id']}",
                      json={"soldDate": day(-1), "soldTo": "Alice"})

    # Restock: 25 low consumables. Cell 13 is stocked in TWO places (0.5 +
    # 0.5), so a one-tap "Bought" has no single placement to add to; plus a
    # healthy item that has a minimum but is not low.
    cells = {}
    for i in range(1, 26):
        cells[i] = make_item(f"Cell {i:02d}",
                             quantity=0.5 if i == 13 else 1,
                             minQuantity=4, targetQuantity=12)
    auth_client.post(f"/api/v1/items/{cells[13]['id']}/holdings",
                     json={"locationId": pantry["id"], "quantity": 0.5})
    make_item("Healthy Stock", quantity=10, minQuantity=4, targetQuantity=12)

    # Hidden items LAST (so they are also the newest — recentItems must not
    # carry them): a low consumable, an overdue checkout, and a warranty +
    # maintenance pair inside the alert windows.
    refill = make_item("Secret Refill", quantity=0, minQuantity=2)
    lender = make_item("Secret Lender")
    auth_client.post(f"/api/v1/items/{lender['id']}/checkout",
                     json={"person": "Dave", "due": day(-3)})
    secret_w = make_item("Secret Warranty", warrantyExpires=day(5))
    auth_client.post(f"/api/v1/items/{secret_w['id']}/maintenance",
                     json={"name": "Secret Service", "scheduledDate": day(-5)})
    with app.app_context():
        for row in (refill, lender, secret_w):
            db.session.get(Item, row["id"]).hidden = True
        db.session.commit()

    # Leave the vault UNLOCKED — the integration's credential can be the
    # unlocked one (the MCP server shares it), so a lock check proves nothing.
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    assert auth_client.post(
        "/api/v1/vault/unlock", json={"phrase": "open sesame"}).status_code == 200

    return SimpleNamespace(
        gid=gid, today=today, now=now,
        w_today=w_today, w_30=w_30, w_31=w_31, w_90=w_90,
        lifetime=lifetime, sold=sold, late=late, due_today=due_today,
        filt=filt, inspection=inspection, oil=oil, belt=belt, done=done,
        cells=cells, pantry=pantry,
        refill=refill, lender=lender, secret_w=secret_w,
    )


@pytest.fixture()
def surfaces(household, app, auth_client, monkeypatch, call_tool):
    """The one household, rendered by all three consumer surfaces."""
    h = household
    with app.app_context():
        digest = alert_digest(h.gid, now=h.now)

    summary_response = auth_client.get("/api/v1/ha/summary")
    assert summary_response.status_code == 200
    summary = summary_response.get_json()

    # The MCP wrappers reach the app over HTTP; serve them the summary
    # response itself, so the comparison is surface-vs-surface.
    def fake_get(path, params=None):
        assert path == "/ha/summary"
        return summary

    monkeypatch.setattr(mcp_server, "_get", fake_get)
    return SimpleNamespace(
        digest=digest, summary=summary, raw=summary_response,
        warranties=call_tool(mcp_server.warranties_expiring),
        maintenance=call_tool(mcp_server.maintenance_due),
        stats=call_tool(mcp_server.inventory_statistics),
    )


def test_counts_agree_across_surfaces(surfaces, household):
    """The five counts, pinned to the fixture AND equal across surfaces."""
    h = household
    s = surfaces
    assert s.digest["counts"] == {"restock": 25, "overdueCheckouts": 1,
                                  "checkoutDueSoon": 1,
                                  "warrantyExpiringSoon": 2,
                                  "maintenanceOverdue": 1}
    assert s.summary["restock"]["count"] == 25
    assert s.summary["warrantiesExpiring"]["days30"] == 2
    assert s.summary["maintenance"]["overdue"] == 1
    overdue = [r for r in s.summary["checkedOutItems"] if r["overdue"]]
    assert s.digest["counts"]["overdueCheckouts"] == len(overdue) == 1
    # The due-soon nudge is the digest's own window: its only member is the
    # checkout due today, and it is disjoint from the overdue rows.
    due_soon = s.digest["checkoutDueSoon"]
    assert {r["id"] for r in due_soon} == {h.due_today["id"]}
    assert not {r["id"] for r in due_soon} & {r["id"] for r in overdue}


def test_digest_rows_are_the_summary_rows(surfaces, household):
    """Row-for-row: the digest's sections are projections of the summary's
    own rows — same ids, same shared fields, no third version of the truth."""
    h = household
    d, s = surfaces.digest, surfaces.summary

    # Warranties: the digest's 30-day rows are the summary's 90-day items,
    # same projection, subset by id.
    w_summary = {r["id"]: r for r in s["warrantiesExpiring"]["items"]}
    w_digest = {r["id"]: r for r in d["warrantyExpiringSoon"]}
    assert set(w_digest) == {h.w_today["id"], h.w_30["id"]}
    assert set(w_digest) <= set(w_summary)
    for item_id, row in w_digest.items():
        assert row == w_summary[item_id], "shared field drifted"

    # Maintenance: the digest's overdue rows == the summary's overdue entries.
    entries = {e["id"]: e for e in s["maintenance"]["entries"]}
    m_digest = {r["id"]: r for r in d["maintenanceOverdue"]}
    assert set(m_digest) == {e["id"] for e in entries.values() if e["overdue"]}
    assert set(m_digest) == {h.filt["id"]}
    for entry_id, row in m_digest.items():
        entry = entries[entry_id]
        assert (row["name"], row["itemId"], row["scheduled"]) == (
            entry["name"], entry["itemId"], entry["scheduled"])

    # Checkouts: same — the overdue subset, shared fields equal.
    checked = {r["id"]: r for r in s["checkedOutItems"]}
    c_digest = {r["id"]: r for r in d["overdueCheckouts"]}
    assert set(c_digest) == {i for i, r in checked.items() if r["overdue"]}
    assert set(c_digest) == {h.late["id"]}
    for item_id, row in c_digest.items():
        assert (row["name"], row["to"]) == (checked[item_id]["name"],
                                            checked[item_id]["to"])

    # Due-soon: the digest's own window, still a projection — the same ids and
    # shared fields as the summary's checked-out rows (the due date itself is
    # digest-only), and disjoint from the overdue section.
    ds_digest = {r["id"]: r for r in d["checkoutDueSoon"]}
    assert set(ds_digest) == {h.due_today["id"]}
    assert not set(ds_digest) & set(c_digest)
    for item_id, row in ds_digest.items():
        assert (row["name"], row["to"]) == (checked[item_id]["name"],
                                            checked[item_id]["to"])


def test_mcp_tools_serve_the_summary_verbatim(surfaces):
    """The MCP wrappers are thin reads of /ha/summary — they must return its
    rows unchanged, so a phone's assistant can never disagree with HA."""
    s = surfaces
    assert s.warranties == s.summary["warrantiesExpiring"]["items"]
    assert s.maintenance == s.summary["maintenance"]["entries"]
    assert s.stats["warrantiesExpiring30d"] == s.summary["warrantiesExpiring"]["days30"]
    assert s.stats["maintenanceOverdue"] == s.summary["maintenance"]["overdue"]
    assert s.stats["items"] == s.summary["totals"]["items"]
    # Not vacuously equal: the feeds really carry the household's rows.
    assert len(s.warranties) == 4 and len(s.maintenance) == 4


def test_hidden_items_reach_no_surface(surfaces, household, auth_client):
    """Hidden names ride push notifications and HA sensor history out of the
    house, and they outlive any unlock — so with the vault UNLOCKED (the one
    credential state that could widen visibility), no surface may show them:
    not counts, not rows, not text.

    Subsumes the per-surface hidden tests that used to live in
    test_actionable_digest.py and test_ha.py — the dispatch assertion below
    covers the notification path's own request context, the one place the old
    overdue-checkout rule leaked a hidden lent item.
    """
    h = household
    s = surfaces
    hidden_names = ("Secret Refill", "Secret Lender", "Secret Warranty",
                    "Secret Service", "Dave")
    hidden_ids = {h.refill["id"], h.lender["id"], h.secret_w["id"]}

    # The unlock took: the app itself shows the hidden consumable now.
    assert "Secret Refill" in auth_client.get("/api/v1/restock").get_data(as_text=True)

    # Digest: exact counts, no hidden rows, no hidden (or hidden borrower's)
    # name in the text.
    assert s.digest["counts"] == {"restock": 25, "overdueCheckouts": 1,
                                  "checkoutDueSoon": 1,
                                  "warrantyExpiringSoon": 2,
                                  "maintenanceOverdue": 1}
    for name in hidden_names:
        assert name not in s.digest["text"]
    for section in ("overdueCheckouts", "checkoutDueSoon",
                    "warrantyExpiringSoon", "maintenanceOverdue"):
        assert not hidden_ids & {r["id"] for r in s.digest[section]}

    # Summary: the raw JSON never even mentions them, and no named list
    # carries them.
    raw = s.raw.get_data(as_text=True)
    for name in hidden_names:
        assert name not in raw
    assert "Secret Refill" not in [r["name"] for r in s.summary["restock"]["items"]]
    assert s.summary["restock"]["count"] == 25
    assert "Secret Lender" not in [r["name"] for r in s.summary["checkedOutItems"]]
    assert s.summary["totals"]["checkedOut"] == 2
    assert not hidden_ids & {r["id"] for r in s.summary["warrantiesExpiring"]["items"]}
    assert not hidden_ids & {e["itemId"] for e in s.summary["maintenance"]["entries"]}
    assert not hidden_ids & {r["id"] for r in s.summary["recentItems"]}

    # MCP: serves the summary verbatim, so hidden rows cannot reappear there.
    assert s.warranties == s.summary["warrantiesExpiring"]["items"]
    assert s.maintenance == s.summary["maintenance"]["entries"]

    # The notifier's own path: dispatch runs the digest INSIDE this unlocked
    # request — the one context where session visibility widens — and must
    # produce exactly the digest asserted above.
    body = auth_client.post("/api/v1/notifiers/dispatch").get_json()
    assert body["digest"] == s.digest


def test_rule_boundaries_hold_on_every_surface(surfaces, household):
    """The windows and the overdue flag, on both rendering surfaces at once."""
    h = household
    d, summ = surfaces.digest, surfaces.summary

    # Warranty: today and +30 are "soon"; +31 falls out of the 30-day window
    # but stays in the summary's 90-day list; +90 is its edge. Lifetime and
    # sold items are excluded outright.
    soon_ids = {h.w_today["id"], h.w_30["id"]}
    all90_ids = soon_ids | {h.w_31["id"], h.w_90["id"]}
    assert summ["warrantiesExpiring"]["days30"] == 2
    assert summ["warrantiesExpiring"]["days90"] == 4
    assert {r["id"] for r in d["warrantyExpiringSoon"]} == soon_ids
    assert {r["id"] for r in summ["warrantiesExpiring"]["items"]} == all90_ids
    assert h.lifetime["id"] not in all90_ids
    assert h.sold["id"] not in all90_ids
    # The digest's warranty line carries the expiry date itself.
    assert {r["expires"] for r in d["warrantyExpiringSoon"]} == {
        h.today.isoformat(), (h.today + timedelta(days=30)).isoformat()}

    # Maintenance: overdue is strictly-before; TODAY is due, not overdue, but
    # inside upcoming30; +30 is that window's edge; +31 is outside; completed
    # and sold-item entries are gone from the list entirely.
    assert summ["maintenance"]["overdue"] == 1
    assert summ["maintenance"]["upcoming30"] == 2  # today + 30
    entries = {e["name"]: e for e in summ["maintenance"]["entries"]}
    assert set(entries) == {"Filter change", "Annual inspection",
                            "Oil change", "Belt replacement"}
    assert entries["Filter change"]["overdue"] is True
    assert entries["Annual inspection"]["overdue"] is False  # due today
    assert entries["Oil change"]["overdue"] is False
    assert entries["Belt replacement"]["overdue"] is False
    assert {r["id"] for r in d["maintenanceOverdue"]} == {h.filt["id"]}

    # Checkouts: due today is NOT overdue — it is the due-soon window's first
    # day and its only member; only the past-due one counts as overdue, and
    # its daysOverdue is the whole-day count the blueprint prints.
    checked = {r["name"]: r for r in summ["checkedOutItems"]}
    assert checked["Lent late"]["overdue"] is True
    assert checked["Lent late"]["daysOverdue"] == 2  # due day(-2)
    assert checked["Due today"]["overdue"] is False
    assert checked["Due today"]["daysOverdue"] == 0
    assert {r["name"] for r in d["overdueCheckouts"]} == {"Lent late"}
    assert {r["name"] for r in d["checkoutDueSoon"]} == {"Due today"}
    assert d["checkoutDueSoon"][0]["due"] == h.today.isoformat()


def test_text_and_list_caps_are_enforced(surfaces, household):
    """The digest text caps each line's NAMES at the rule cap (10); the
    summary lists at most its own cap (20) — but both counts stay full."""
    h = household
    d, summ = surfaces.digest, surfaces.summary

    line = next(ln for ln in d["text"].splitlines() if ln.startswith("Running low"))
    assert line.startswith("Running low (25): ")
    named = [f"Cell {i:02d}" for i in range(1, 26) if f"Cell {i:02d}" in line]
    assert named == [f"Cell {i:02d}" for i in range(1, 11)]
    assert "Cell 10 (buy 11)" in line  # the amount travels with the name

    items = summ["restock"]["items"]
    assert summ["restock"]["count"] == 25
    assert len(items) == 20
    assert [r["name"] for r in items] == [f"Cell {i:02d}" for i in range(1, 21)]
    assert all(r["suggestedQuantity"] == 11 for r in items)

    # The item kept in two places is the one without a one-tap button.
    by_id = {r["id"]: r for r in items}
    assert by_id[h.cells[13]["id"]]["oneTap"] is False
    assert by_id[h.cells[1]["id"]]["oneTap"] is True

    # The other lines carry every flagged name (each is under the cap).
    assert "Lent late (to Bob)" in d["text"]
    assert "Due today (to Carol)" in d["text"]
    assert "Warranty today — " in d["text"] and "Warranty +30 — " in d["text"]
    assert "Warranty +31" not in d["text"]  # outside the 30-day line
    assert "Filter change [Furnace]" in d["text"]


def test_shapes_are_stable(surfaces):
    """The key sets the consumers above are written against."""
    d, summ = surfaces.digest, surfaces.summary
    # The digest's counts carry exactly the five rule keys; its rows sections
    # are exactly the rules that project rows (restock counts but does not
    # list).
    assert set(d["counts"]) == {"restock", "overdueCheckouts",
                                "checkoutDueSoon", "warrantyExpiringSoon",
                                "maintenanceOverdue"}
    assert set(d) == {"counts", "overdueCheckouts", "checkoutDueSoon",
                      "warrantyExpiringSoon", "maintenanceOverdue",
                      "isEmpty", "text"}
    # The summary's top-level keys — the contract the HA sensors, the digest
    # blueprint and the Dashboard read.
    assert set(summ) == {"health", "restock", "group", "recentItems",
                         "checkedOutItems", "locations", "totals",
                         "warrantiesExpiring", "maintenance"}
    assert d["isEmpty"] is False
"""Invariant checks for the household alert digest (services/alerts).

The digest is the ONE definition of "what should I look at" shared by the HA
summary sensor and the notifier dispatch, so the result it returns has to stay
internally consistent. These checks run it against seeded fixture households.

The reusable helper asserts each invariant independently, naming the failure:

1. counts-vs-rows: len(counts[k]) == len(rows[k]) for every bucket that carries
   surfaced rows — the bucket's real total equals its surfaced rows.
2. isEmpty: True iff not any(counts.values()).
3. hidden: a hidden item never reaches the text or the rows.
4. resolve: every row's id resolves to an item in the group.
5. text cap: the digest text names at most 10 items while the counts carry the
   real total (surfaced names == min(real total, 10)).
6. sorted: rows within a bucket come back sorted.

Seeded fixture households: empty group, a thousand items, duplicate names,
unicode/emoji names, checked-out-to-self, maintenance rows whose item went
missing (sold/archived), and warranty boundaries (expiring exactly today and
exactly today + WARRANTY_SOON_DAYS).

Every fixture runs the full invariant set against each ``now`` in NOW_CASES:
local midnight, the DST-transition boundaries, and the naive-vs-aware mix.
"""
import re
from datetime import datetime, timedelta, timezone

import pytest

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import Item, User
from app.services.alerts import WARRANTY_SOON_DAYS, alert_digest
from app.timeutil import as_utc, to_local

# The digest text caps the named items per section at 10 ...
TEXT_NAME_CAP = 10
# ... and the parenthesised number in each section line is the REAL total.
_TEXT_LINE = re.compile(r"^\s*(?P<title>.+?)\s*\((?P<count>\d+)\):\s*(?P<names>.*)$")
# Buckets that surface a row list alongside their count.
ROW_BUCKETS = ("overdueCheckouts", "warrantyExpiringSoon", "maintenanceOverdue")
ALL_BUCKETS = ("overdueCheckouts", "warrantyExpiringSoon", "maintenanceOverdue", "restock")

# The aware UTC instant the naive-vs-aware mix is anchored on, plus the local
# midnights of the fixture day 2026-06-15 in the zones under test. Auckland (June)
# is UTC+12, so its local midnight of 06-15 is 2026-06-14T12:00Z; UTC's is 06-15T00:00Z.
_NOW = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
_LOCAL_MIDNIGHT_AKLDN = datetime(2026, 6, 14, 12, 0, 0, tzinfo=timezone.utc)
_LOCAL_MIDNIGHT_UTC = datetime(2026, 6, 15, 0, 0, 0, tzinfo=timezone.utc)


def _utc(*args, **kwargs) -> datetime:
    """An aware UTC datetime — the ``now`` shape the digest API contract carries."""
    return datetime(*args, tzinfo=timezone.utc, **kwargs)


# Every instant the digest has to stay internally consistent under. Each seeded
# fixture runs the full invariant set against each of these:
NOW_CASES = [
    # now = local midnight of the fixture day (2026-06-15): Auckland is UTC+12 in
    # June, so local midnight there is 2026-06-14T12:00Z; UTC's is 2026-06-15T00:00Z.
    pytest.param(_LOCAL_MIDNIGHT_AKLDN, id="local-midnight-akldn"),
    pytest.param(_LOCAL_MIDNIGHT_UTC, id="local-midnight-utc"),
    # now = just before / just after each DST transition (Pacific/Auckland, 2026:
    # forward 2026-09-27 02:00->03:00, backward 2026-04-05 03:00->02:00 — the latter
    # repeats the 02:30 hour, so the two sides are genuinely different instants).
    pytest.param(_utc(2026, 9, 26, 13, 59, 59), id="dst-before-forward"),
    pytest.param(_utc(2026, 9, 26, 14, 0, 0), id="dst-after-forward"),
    pytest.param(_utc(2026, 4, 4, 13, 30, 0), id="dst-before-backward"),
    pytest.param(_utc(2026, 4, 4, 14, 30, 0), id="dst-after-backward"),
    # naive-vs-aware mix: the same instant, naive (read as UTC) vs aware (UTC).
    pytest.param(datetime(2026, 6, 15, 12, 0, 0), id="naive"),
    pytest.param(_NOW, id="aware"),
]


def _item(auth_client, name, **kw):
    return auth_client.post("/api/v1/items", json={"name": name, **kw}).get_json()


# ---- the reusable invariant helper -----------------------------------------

def _failures_counts_vs_rows(digest):
    failures = []
    counts = digest.get("counts") or {}
    for bucket in ROW_BUCKETS:
        rows = digest.get(bucket) or []
        if counts.get(bucket) != len(rows):
            failures.append(
                f"{bucket}: len(counts[{bucket}]) == {counts.get(bucket)} "
                f"but len(rows[{bucket}]) == {len(rows)}"
            )
    # The running-low bucket folds its surfaced names into the text instead of
    # a row list; its real total is the parenthesised number in the text.
    return failures


def _failures_is_empty(digest):
    counts = digest.get("counts") or {}
    expected = not any(counts.values())
    if digest.get("isEmpty") is not expected:
        return [f"isEmpty is {digest.get('isEmpty')}, expected {expected} for counts {counts}"]
    return []


def _failures_hidden(digest, hidden_names):
    failures = []
    text = digest.get("text") or ""
    row_lists = [digest.get(bucket) or [] for bucket in ROW_BUCKETS]
    for name in hidden_names or []:
        if not name:
            continue
        if name in text:
            failures.append(f"hidden item {name!r} leaked into the digest text")
        for bucket, rows in zip(ROW_BUCKETS, row_lists):
            if any(name in (row.get("name") or "") for row in rows):
                failures.append(f"hidden item {name!r} leaked into the {bucket} rows")
    return failures


def _failures_resolve(digest, group_items):
    failures = []
    items_by_id = {i.id: i for i in group_items}
    for bucket in ROW_BUCKETS:
        for row in digest.get(bucket) or []:
            # Maintenance rows carry the ITEM id in itemId (their own entry id
            # lives in id); lend/warranty rows carry the item id in id.
            row_item_id = row.get("itemId") if bucket == "maintenanceOverdue" else row.get("id")
            if items_by_id.get(row_item_id) is None:
                failures.append(f"{bucket} row {row} does not resolve to an item in the group")
    return failures


def _row_sort_key(bucket, row, items_by_id):
    rid = row.get("id") or ""
    if bucket == "overdueCheckouts":
        item = items_by_id.get(row.get("id"))
        due = str(getattr(item, "checkout_due", None) or "") if item else ""
        return (due, rid)
    if bucket == "warrantyExpiringSoon":
        return (row.get("expires") or "", rid)
    return (row.get("scheduled") or "", rid)  # maintenanceOverdue


def _failures_sorted(digest, group_items):
    failures = []
    items_by_id = {i.id: i for i in group_items}
    for bucket in ROW_BUCKETS:
        rows = digest.get(bucket) or []
        keys = [_row_sort_key(bucket, row, items_by_id) for row in rows]
        if keys != sorted(keys):
            failures.append(f"{bucket} rows are not sorted")
    return failures


def _failures_text(digest, counts):
    failures = []
    text = digest.get("text") or ""
    reported = []
    for line in text.splitlines():
        match = _TEXT_LINE.match(line)
        if not match:
            continue
        count = int(match.group("count"))
        names = [n.strip() for n in re.split(r",\s*", (match.group("names") or "").strip()) if n.strip()]
        reported.append((match.group("title"), count, names))
        if len(names) > TEXT_NAME_CAP:
            failures.append(
                f"text names {len(names)} items in {match.group('title')!r} — at most "
                f"{TEXT_NAME_CAP} allowed"
            )
        if len(names) != min(count, TEXT_NAME_CAP):
            failures.append(
                f"text names {len(names)} items for {match.group('title')!r} but the real "
                f"total is {count}"
            )
    for bucket in ALL_BUCKETS:
        if counts.get(bucket) and not any(count == counts[bucket] for _t, count, _n in reported):
            failures.append(f"{bucket}: text never named the real total {counts[bucket]}")
    return failures


def assert_digest_invariants(digest, group_items, *, hidden_names=()):
    """Assert every digest invariant independently; each failure is named."""
    failures = []
    failures += _failures_counts_vs_rows(digest)
    failures += _failures_is_empty(digest)
    failures += _failures_hidden(digest, hidden_names)
    failures += _failures_resolve(digest, group_items)
    failures += _failures_text(digest, digest.get("counts") or {})
    failures += _failures_sorted(digest, group_items)
    assert not failures, "digest invariant failures: " + "; ".join(failures)


@pytest.fixture(params=["Pacific/Auckland", "UTC"])
def app(request, tmp_path):
    """The local-day zone under test: a real DST zone plus UTC itself."""
    class TZConfig(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/test.db"
        DISABLE_AUTH = False
        # No signing-key override: the invariants don't depend on which key
        # signs the app's tokens, only that create_app's fail-closed check
        # accepts it. Left blank, ensure_secret_key generates one per fixture
        # and persists it under DATA_DIR (tmp_path) — the documented path for
        # a deployment with no operator-supplied key, so the fixture pins no
        # literal of any kind here.
        RATELIMIT_ENABLED = False
        PROXY_HOPS = 0
        WORKER_ENABLED = False
        TZ = request.param

    app = create_app(TZConfig)
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


# ---- seeded fixture households ---------------------------------------------


@pytest.mark.parametrize("now", NOW_CASES)
def test_empty_group_satisfies_every_digest_invariant(app, gid, now):
    with app.app_context():
        digest = alert_digest(gid, now=now)
        items = db.session.query(Item).filter_by(group_id=gid).all()
    assert_digest_invariants(digest, items, hidden_names=[])
    assert digest["isEmpty"] is True
    assert digest["text"] == "No HomeHoard alerts."


@pytest.mark.parametrize("now", NOW_CASES)
def test_thousand_item_household_satisfies_every_digest_invariant(app, gid, now):
    with app.app_context():
        db.session.add_all(
            [Item(name=f"Consumable {i:03d}", group_id=gid, quantity=1, min_quantity=5, target_quantity=10)
             for i in range(12)]
            + [Item(name=f"Household {i:03d}", group_id=gid, quantity=2) for i in range(988)]
        )
        db.session.commit()
        digest = alert_digest(gid, now=now)
        items = db.session.query(Item).filter_by(group_id=gid).all()
    assert_digest_invariants(digest, items, hidden_names=[])
    # Twelve running low: the text names at most 10 ...
    assert len(digest["text"].splitlines()) == 1
    # ... while the count carries the real total.
    assert digest["counts"]["restock"] == 12


@pytest.mark.parametrize("now", NOW_CASES)
def test_duplicate_names_satisfy_the_digest_invariants(auth_client, app, gid, now):
    with app.app_context():
        today = to_local(as_utc(now)).date()
        _item(auth_client, "Hammer", warrantyExpires=(today + timedelta(days=5)).isoformat())
        _item(auth_client, "Hammer", warrantyExpires=(today + timedelta(days=10)).isoformat())
        digest = alert_digest(gid, now=now)
        items = db.session.query(Item).filter_by(group_id=gid).all()
    assert_digest_invariants(digest, items, hidden_names=[])
    assert digest["counts"]["warrantyExpiringSoon"] == 2
    assert [r["name"] for r in digest["warrantyExpiringSoon"]] == ["Hammer", "Hammer"]


@pytest.mark.parametrize("now", NOW_CASES)
def test_unicode_and_emoji_names_satisfy_the_digest_invariants(auth_client, app, gid, now):
    with app.app_context():
        today = to_local(as_utc(now)).date()
        _item(auth_client, "🔧 Wrench — Café München", warrantyExpires=(today + timedelta(days=5)).isoformat())
        digest = alert_digest(gid, now=now)
        items = db.session.query(Item).filter_by(group_id=gid).all()
    assert_digest_invariants(digest, items, hidden_names=[])
    assert digest["counts"]["warrantyExpiringSoon"] == 1
    assert "🔧 Wrench — Café München" in digest["text"]


@pytest.mark.parametrize("now", NOW_CASES)
def test_checked_out_to_self_satisfies_the_digest_invariants(auth_client, app, gid, now):
    item = _item(auth_client, "Drill")
    with app.app_context():
        me = db.session.query(User).filter_by(email="t@t.com").first()
        person = me.name
        auth_client.post(
            f"/api/v1/items/{item['id']}/checkout",
            json={"person": person, "due": "2026-01-01"},
        )
        digest = alert_digest(gid, now=now)
        items = db.session.query(Item).filter_by(group_id=gid).all()
    assert_digest_invariants(digest, items, hidden_names=[])
    assert digest["counts"]["overdueCheckouts"] == 1
    assert digest["overdueCheckouts"][0]["to"] == person


@pytest.mark.parametrize("now", NOW_CASES)
def test_maintenance_rows_for_missing_items_satisfy_the_digest_invariants(auth_client, app, gid, now):
    gone = _item(auth_client, "Furnace")
    live = _item(auth_client, "Kettle")
    auth_client.post(
        f"/api/v1/items/{gone['id']}/maintenance",
        json={"name": "Filter change", "scheduledDate": "2026-01-01"},
    )
    auth_client.post(
        f"/api/v1/items/{live['id']}/maintenance",
        json={"name": "Oil change", "scheduledDate": "2026-01-01"},
    )
    # The maintenance item's household no longer keeps it → the row goes missing.
    auth_client.patch(f"/api/v1/items/{gone['id']}", json={"archived": True})
    with app.app_context():
        digest = alert_digest(gid, now=now)
        items = db.session.query(Item).filter_by(group_id=gid).all()
    assert_digest_invariants(digest, items, hidden_names=[])
    assert digest["counts"]["maintenanceOverdue"] == 1
    assert digest["maintenanceOverdue"][0]["itemId"] == live["id"]


@pytest.mark.parametrize("now", NOW_CASES)
def test_warranty_boundaries_satisfy_the_digest_invariants(auth_client, app, gid, now):
    with app.app_context():
        today = to_local(as_utc(now)).date()
        boundary = (today + timedelta(days=WARRANTY_SOON_DAYS)).isoformat()  # exactly today + WARRANTY_SOON_DAYS
        _item(auth_client, "Kettle", warrantyExpires=today.isoformat())   # expiring exactly on today
        _item(auth_client, "Washer", warrantyExpires=boundary)          # expiring exactly on today + WARRANTY_SOON_DAYS
        _item(auth_client, "Dryer", warrantyExpires=(today + timedelta(days=WARRANTY_SOON_DAYS + 1)).isoformat())  # one day past the window → out
        digest = alert_digest(gid, now=now)
        items = db.session.query(Item).filter_by(group_id=gid).all()
    assert_digest_invariants(digest, items, hidden_names=[])
    assert digest["counts"]["warrantyExpiringSoon"] == 2
    assert [r["expires"] for r in digest["warrantyExpiringSoon"]] == [today.isoformat(), boundary]


@pytest.mark.parametrize("now", NOW_CASES)
def test_hidden_item_satisfies_the_digest_invariants(auth_client, app, gid, now):
    secret = _item(auth_client, "Secret Refill", warrantyExpires="2026-06-20")
    with app.app_context():
        db.session.get(Item, secret["id"]).hidden = True
        db.session.commit()
        digest = alert_digest(gid, now=now)
        items = db.session.query(Item).filter_by(group_id=gid).all()
    assert_digest_invariants(digest, items, hidden_names=["Secret Refill"])
    assert digest["counts"]["warrantyExpiringSoon"] == 0

"""The Trash: a delete can be taken back for 30 days, whole, by the household it belongs to."""
import io
import json
import os
import threading
import time
import zipfile
from datetime import date, datetime, timedelta

import pytest

from app import worker
from app.extensions import db
from app.models import (AiSuggestion, Attachment, Bin, CheckoutEntry, Document, Group, Item,
                        ItemEvent, ItemField, ItemHolding, Label, Location, MaintenanceEntry,
                        QrTag, Stocktake, StocktakeLine, TrashEntry, User)
from app.services import thumbnails, trash

H = "/api/v1"
ID = "X-HomeHoard-Trash-Id"


def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, "PNG")
    return buf.getvalue()


class Api:
    def __init__(self, c):
        self.c = c

    def __call__(self, method, path, expect=None, **body):
        r = self.c.open(H + path, method=method, json=body or None)
        assert r.status_code == expect if expect else r.status_code < 300, (
            method, path, r.status_code, r.get_data(as_text=True))
        return r.get_json(silent=True)

    def post(self, path, expect=None, **body):
        r = self.c.post(H + path, json=body)
        assert r.status_code == expect if expect else r.status_code < 300, (
            path, r.status_code, r.get_data(as_text=True))
        return r.get_json(silent=True)

    def get(self, path, expect=200):
        r = self.c.get(H + path)
        assert r.status_code == expect, (path, r.status_code, r.get_data(as_text=True))
        return r.get_json(silent=True)

    def delete(self, path):
        """Move it to the Trash; its trash id."""
        r = self.c.delete(H + path)
        assert r.status_code == 204, r.get_data(as_text=True)
        assert r.get_data() == b""
        return r.headers[ID]

    def restore(self, trash_id, expect=200):
        return self.post(f"/trash/{trash_id}/restore", expect=expect)

    def trash(self):
        return [e["name"] for e in self.get("/trash")["items"]]

    def upload(self, path, name="p.png", kind="photo", body=None):
        r = self.c.post(H + path, data={"file": (io.BytesIO(body or _png()), name), "type": kind},
                        content_type="multipart/form-data")
        assert r.status_code == 201, r.get_data(as_text=True)
        return r.get_json()


@pytest.fixture()
def api(auth_client):
    return Api(auth_client)


def _login(app, email, password="password", register=True):
    c = app.test_client()
    if register:
        c.post(f"{H}/users/register", json={"email": email, "password": password, "name": email[0]})
    c.environ_base["HTTP_AUTHORIZATION"] = c.post(
        f"{H}/users/login", json={"username": email, "password": password}).get_json()["token"]
    return c


def _rows(app):
    """Every row of every table a delete can touch, as the database holds it. Not
    updated_at: a restore recomputes the totals."""
    with app.app_context():
        return {m.__tablename__: sorted(
            [{k: v for k, v in trash._dump(r).items() if k != "updated_at"}
             for r in db.session.query(m)], key=lambda r: r["id"])
            for m in (Item, ItemEvent, ItemField, ItemHolding, Attachment, Document,
                      MaintenanceEntry, CheckoutEntry, QrTag, AiSuggestion, Stocktake,
                      StocktakeLine, Location, Bin)}


def _files(app):
    return sorted(os.listdir(app.config["attachments_dir"]()))


@pytest.fixture()
def full(app, api):
    """A house with an item that has everything an item can have."""
    house = api.post("/locations", name="House")["id"]
    shed = api.post("/locations", name="Shed", parentId=house)["id"]
    box = api.post("/bins", name="Box", locationId=shed)["id"]
    label = api.post("/labels", name="Tools")["id"]
    parent = api.post("/items", name="Cabinet")["id"]
    drill = api.post("/items", name="Drill", binId=box, quantity=2.5, labelIds=[label],
                     parentId=parent, purchasePrice="19.99", serialNumber="S1", notes="n",
                     expiresOn="2030-01-02", minQuantity=50, purchaseDate="2024-01-02",
                     fields=[{"name": "Volts", "type": "number", "numberValue": 18},
                             {"name": "Bought", "type": "time", "timeValue": "2024-01-02"}])["id"]
    child = api.post("/items", name="Bit", parentId=drill)["id"]
    api.post(f"/items/{drill}/holdings", locationId=house, quantity=1, notes="spare")
    entry = api.post(f"/items/{drill}/maintenance", name="Oil", cost=3.5,
                     scheduledDate="2020-01-01", recurMonths=2)["id"]
    api.upload(f"/items/{drill}/attachments")
    api.upload(f"/items/{drill}/attachments", "manual.txt", "manual", b"read me")
    api.post(f"/items/{drill}/videos", url="https://youtu.be/dQw4w9WgXcQ", title="How")
    api.c.post(f"{H}/items/{drill}/maintenance/{entry}/videos",
               data={"file": (io.BytesIO(b"clip"), "job.mp4")}, content_type="multipart/form-data")
    api.upload(f"/bins/{box}/attachments", "box.png")
    api.post("/qr-tags", kind="item", targetId=drill)
    api.post("/qr-tags", kind="item", targetId=drill, source="external", code="UPC-1")
    api.post("/qr-tags", kind="bin", targetId=box, source="external", code="BOX-1")
    api.post("/qr-tags", kind="location", targetId=shed)
    count = api.post("/stocktakes", locationId=shed)
    row = count["rows"][0]
    api.post(f"/stocktakes/{count['id']}/lines", holdingId=row["holdingId"], outcome="found",
             recorded=row["recorded"])
    later = (date.today() + timedelta(days=9)).isoformat()
    api.post(f"/items/{drill}/checkout", person="Sam", due="2020-03-01")
    api.post(f"/items/{drill}/snooze", until=later)
    api.post(f"/items/{drill}/checkout/snooze", until=later)
    api.post(f"/items/{drill}/maintenance/{entry}/snooze", until=later)
    with app.app_context():
        gid = db.session.get(Item, drill).group_id
        db.session.add(AiSuggestion(kind="categorize", status="accepted", label="Tools",
                                    confidence=0.75, item_id=drill, group_id=gid))
        db.session.add(ItemEvent(item_id=drill, actor="T", kind="edit", field="name",
                                 old_value="Drill", new_value="Drill press"))
        db.session.commit()
    before = _rows(app)
    empty = [t for t, rows in before.items() if not rows]
    assert not empty, f"the round trip below proves nothing about {empty}"
    return type("Full", (), dict(house=house, shed=shed, box=box, label=label, parent=parent,
                                 drill=drill, child=child, count=count["id"], before=before))


@pytest.mark.parametrize("what", ["items/drill", "bins/box", "locations/shed", "locations/house"])
def test_a_restore_brings_back_every_row_as_it_was(what, app, api, full):
    path, name = what.split("/")
    files = _files(app)
    page = api.get(f"/{path}/{getattr(full, name)}")

    trash_id = api.delete(f"/{path}/{getattr(full, name)}")

    api.get(f"/{path}/{getattr(full, name)}", expect=404)
    assert _rows(app) != full.before
    assert _files(app) == files, "a file went with the delete"
    done = api.restore(trash_id)
    assert (done["kind"], done["id"]) == (path[:-1], getattr(full, name))
    assert _rows(app) == full.before
    assert _files(app) == files

    def still(page):   # updatedAt moves, and the order of a relation is not a promise
        return {k: v for k, v in page.items() if k != "updatedAt" and not isinstance(v, (list, dict))}
    assert still(api.get(f"/{path}/{getattr(full, name)}")) == still(page)
    assert api.trash() == []


def test_a_restored_item_keeps_its_label_and_its_photo_can_be_read(api, full):
    item = api.get(f"/items/{full.drill}")
    doc = next(a["document"]["id"] for a in item["attachments"] if a["type"] == "photo")
    trash_id = api.delete(f"/items/{full.drill}")
    api.get(f"/documents/{doc}", expect=404)

    assert api.restore(trash_id)["notices"] == []

    api.get(f"/documents/{doc}")
    back = api.get(f"/items/{full.drill}")
    assert [lbl["id"] for lbl in back["labels"]] == [full.label]
    assert [c["id"] for c in back["children"]] == [full.child]
    assert api.get("/qr-tags/resolve/UPC-1")["targetId"] == full.drill


def test_every_column_of_a_deleted_row_is_in_the_snapshot(app, api, full):
    """By the models, so a column added later can't be left behind without a word."""
    api.delete(f"/items/{full.drill}")
    with app.app_context():
        payload = json.loads(db.session.query(TrashEntry).one().payload)
        assert payload["item"].keys() == {c.key for c in Item.__table__.columns}


def test_a_table_that_points_at_a_deletable_row_is_in_the_snapshot():
    """A new table with a foreign key to one of these would go with the row, or stop the
    delete, and not come back. Add it to services/trash.py and to `full` above."""
    known = {m.__tablename__ for m in (Item, ItemEvent, ItemField, ItemHolding, Attachment,
                                       MaintenanceEntry, CheckoutEntry, QrTag, AiSuggestion,
                                       Stocktake, StocktakeLine, Location, Bin)} | {"item_labels"}
    pointing = {t.name for t in db.metadata.sorted_tables for fk in t.foreign_keys
                if fk.column.table.name in ("items", "bins", "locations", "item_holdings",
                                            "maintenance_entries", "stocktakes")}
    assert pointing == known


# ---- the list ---------------------------------------------------------------

def test_the_list_says_what_was_deleted_when_and_by_whom(api, full):
    api.delete(f"/items/{full.child}")
    api.delete(f"/bins/{full.box}")
    api.delete(f"/locations/{full.house}")
    got = api.get("/trash")
    assert [(e["kind"], e["name"], e["deletedBy"]) for e in got["items"]] == [
        ("location", "House", "T"), ("bin", "Box", "T"), ("item", "Bit", "T")]
    assert got["total"] == 3 and got["retentionDays"] == 30
    e = got["items"][0]
    assert (datetime.fromisoformat(e["expiresAt"]) - datetime.fromisoformat(e["deletedAt"])).days == 30


def test_what_is_in_the_trash_is_in_no_list_export_or_backup(api):
    item = api.post("/items", name="Zqxjgone Lamp", barcode="123", purchasePrice="999")["id"]
    api.upload(f"/items/{item}/attachments", "zqxjgone.png")
    api.delete(f"/items/{item}")
    for path in ("/items", "/search?q=Zqxjgone", "/items/export", "/reports/inventory",
                 "/barcode/123", "/ha/summary"):
        assert "Zqxjgone" not in api.c.get(H + path).get_data(as_text=True), path
    assert api.get("/groups/statistics")["totalItemPrice"] == 0
    zf = zipfile.ZipFile(io.BytesIO(api.c.get(f"{H}/backup").get_data()))
    assert zf.namelist() == ["homehoard.db"]
    assert b"Zqxjgone" not in zf.read("homehoard.db")
    assert api.trash() == ["Zqxjgone Lamp"], "the backup emptied the real one"


# ---- for good ---------------------------------------------------------------

def test_delete_for_good_takes_the_files_and_a_second_try_is_a_404(app, api):
    item = api.post("/items", name="Lamp")["id"]
    api.upload(f"/items/{item}/attachments")
    trash_id = api.delete(f"/items/{item}")
    assert len(_files(app)) == 2
    assert api.c.delete(f"{H}/trash/{trash_id}").status_code == 204
    assert _files(app) == [] and api.trash() == []
    assert api.c.delete(f"{H}/trash/{trash_id}").status_code == 404
    api.restore(trash_id, expect=404)


def test_empty_counts_first_and_deletes_only_what_was_counted(app, api):
    for n in ("A", "B"):
        api.delete(f"/items/{api.post('/items', name=n)['id']}")
    assert api.post("/trash/empty") == {"willDelete": 2, "confirmed": False}
    for confirm in ("true", 1):
        assert api.post("/trash/empty", confirm=confirm)["confirmed"] is False
    api.post("/trash/empty", confirm=True, expect=422)
    api.post("/trash/empty", confirm=True, willDelete=True, expect=422)
    api.delete(f"/items/{api.post('/items', name='C')['id']}")
    assert api.post("/trash/empty", confirm=True, willDelete=2, expect=409)["willDelete"] == 3
    assert len(api.trash()) == 3
    assert api.post("/trash/empty", confirm=True, willDelete=3) == {"deleted": 3, "confirmed": True}
    assert api.trash() == []


def _age(app, trash_id, **ago):
    with app.app_context():
        db.session.get(TrashEntry, trash_id).deleted_at = datetime.utcnow() - timedelta(**ago)
        db.session.commit()


def test_the_worker_purges_after_30_days_and_not_before(app, api):
    old, young = (api.post("/items", name=n)["id"] for n in ("Old", "Young"))
    api.upload(f"/items/{old}/attachments", "old.png")
    api.upload(f"/items/{young}/attachments", "young.png")
    _age(app, api.delete(f"/items/{old}"), days=30, minutes=1)
    _age(app, api.delete(f"/items/{young}"), days=29, hours=23)
    with app.app_context():
        due = worker.purge_trash_if_due(0.0)
    assert due > time.monotonic() + 3000
    assert api.trash() == ["Young"]
    assert [f for f in _files(app) if "old" in f] == [] and len(_files(app)) == 2


def test_the_worker_purges_once_an_hour_and_a_failure_does_not_stop_it(app, monkeypatch):
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("disk")
    monkeypatch.setattr(trash, "purge_expired", boom)
    with app.app_context():
        due = worker.purge_trash_if_due(0.0)
        assert worker.purge_trash_if_due(due) == due
    assert calls == [1]


def test_a_household_keeps_a_limited_number(app, api, monkeypatch):
    monkeypatch.setattr(trash, "MAX_ENTRIES", 2)
    first = api.post("/items", name="0")["id"]
    api.upload(f"/items/{first}/attachments")
    _age(app, api.delete(f"/items/{first}"), days=3)
    for n in ("1", "2"):
        _age(app, api.delete(f"/items/{api.post('/items', name=n)['id']}"), days=2 - int(n) / 2)
    assert api.trash() == ["2", "1"]
    assert _files(app) == []


def test_the_orphan_sweep_leaves_the_files_of_the_trash(app, api):
    item = api.post("/items", name="Lamp")["id"]
    api.upload(f"/items/{item}/attachments")
    trash_id = api.delete(f"/items/{item}")
    folder = app.config["attachments_dir"]()
    for name in os.listdir(folder):
        os.utime(os.path.join(folder, name), (1, 1))
    with app.app_context():
        assert thumbnails.sweep_orphans(folder)["removed"] == 0
    api.restore(trash_id)
    assert len(_files(app)) == 2


@pytest.mark.parametrize("meanwhile", ["delete", "restore"])
def test_a_file_that_moves_while_the_sweep_looks_is_kept(meanwhile, app, api, monkeypatch):
    """From its row to the Trash, or back, between two of the sweep's reads."""
    item = api.post("/items", name="Lamp")["id"]
    api.upload(f"/items/{item}/attachments")
    trash_id = api.delete(f"/items/{item}") if meanwhile == "restore" else None
    folder = app.config["attachments_dir"]()
    for name in os.listdir(folder):
        os.utime(os.path.join(folder, name), (1, 1))
    real, calls = trash.trashed_files, []

    def look():
        calls.append(1)
        if meanwhile == "restore" and len(calls) == 2:
            api.restore(trash_id)
        found = real()
        if meanwhile == "delete" and len(calls) == 1:
            api.delete(f"/items/{item}")
        return found
    monkeypatch.setattr(trash, "trashed_files", look)
    with app.app_context():
        assert thumbnails.sweep_orphans(folder)["removed"] == 0
    assert len(_files(app)) == 2 and len(calls) == 2


def test_a_file_goes_only_after_the_commit(app, api, monkeypatch):
    item = api.post("/items", name="Lamp")["id"]
    api.upload(f"/items/{item}/attachments")
    trash_id = api.delete(f"/items/{item}")

    def refuse():
        raise RuntimeError("no")
    monkeypatch.setattr(db.session, "commit", refuse)
    assert api.c.delete(f"{H}/trash/{trash_id}").status_code == 500
    monkeypatch.undo()
    assert len(_files(app)) == 2
    api.restore(trash_id)


def test_a_restore_that_fails_changes_nothing(app, api, full, monkeypatch):
    trash_id = api.delete(f"/items/{full.drill}")
    before = _rows(app)

    def refuse(*_a):
        raise RuntimeError("no")
    monkeypatch.setattr(trash, "_restore_tags", refuse)
    api.restore(trash_id, expect=500)
    monkeypatch.undo()
    assert _rows(app) == before
    api.restore(trash_id)
    assert _rows(app) == full.before


def test_two_restores_at_once_make_one_item(app, api):
    trash_id = api.delete(f"/items/{api.post('/items', name='Lamp')['id']}")
    token = api.c.environ_base["HTTP_AUTHORIZATION"]
    gate, codes = threading.Barrier(2), []

    def go():
        gate.wait()
        codes.append(app.test_client().post(f"{H}/trash/{trash_id}/restore", json={},
                                            headers={"Authorization": token}).status_code)
    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200, 404]
    assert api.get("/items")["total"] == 1


def test_an_entry_someone_else_took_is_not_restored(app, api):
    """The entry was read, then a purge got it first: its files are going."""
    trash_id = api.delete(f"/items/{api.post('/items', name='Lamp')['id']}")
    with app.app_context():
        entry = db.session.get(TrashEntry, trash_id)
        with db.engine.connect() as other:
            other.exec_driver_sql("DELETE FROM trash_entries")
            other.commit()
        assert trash.restore(entry) is None
        db.session.rollback()
        assert db.session.query(Item).count() == 0


# ---- what changed since -----------------------------------------------------

def test_an_item_whose_bin_or_place_is_gone_comes_back_without_it(api):
    shed = api.post("/locations", name="Shed")["id"]
    box = api.post("/bins", name="Box", locationId=shed)["id"]
    item = api.post("/items", name="Saw", binId=box, quantity=3)["id"]
    trash_id = api.delete(f"/items/{item}")
    api.delete(f"/bins/{box}")
    assert "bin no longer exists" in api.restore(trash_id)["notices"][0]
    back = api.get(f"/items/{item}")
    assert back["bin"] is None and back["location"]["id"] == shed and back["quantity"] == 3

    trash_id = api.delete(f"/items/{item}")
    api.delete(f"/locations/{shed}")
    assert "Select a new place" in api.restore(trash_id)["notices"][0]
    back = api.get(f"/items/{item}")
    assert back["location"] is None and back["quantity"] == 3


def test_an_item_follows_its_bin_to_where_that_is_now(api):
    a, b = (api.post("/locations", name=n)["id"] for n in "AB")
    box = api.post("/bins", name="Box", locationId=a)["id"]
    item = api.post("/items", name="Saw", binId=box)["id"]
    trash_id = api.delete(f"/items/{item}")
    api("PUT", f"/bins/{box}", locationId=b)
    assert api.restore(trash_id)["notices"] == []
    assert api.get(f"/items/{item}")["location"]["id"] == b


def test_a_used_asset_id_and_a_used_code_stay_with_what_has_them_now(api):
    item = api.post("/items", name="Saw")
    api.post("/qr-tags", kind="item", targetId=item["id"], source="external", code="C-1")
    trash_id = api.delete(f"/items/{item['id']}")
    other = api.post("/items", name="New")
    assert other["assetId"] == item["assetId"]
    api.post("/qr-tags", kind="item", targetId=other["id"], source="external", code="C-1")

    notices = api.restore(trash_id)["notices"]

    back = api.get(f"/items/{item['id']}")
    assert back["assetId"] not in (item["assetId"], None)
    assert any(back["assetId"] in n for n in notices)
    assert any("one of its codes" in n for n in notices)
    assert api.get("/qr-tags/resolve/C-1")["targetId"] == other["id"]
    assert api.get(f"/items/{other['id']}")["assetId"] == item["assetId"]


def test_a_deleted_label_is_said(api):
    label = api.post("/labels", name="L")["id"]
    item = api.post("/items", name="Saw", labelIds=[label])["id"]
    trash_id = api.delete(f"/items/{item}")
    api.c.delete(f"{H}/labels/{label}")
    assert api.restore(trash_id)["notices"] == ["Some of its labels no longer exist."]


def test_items_go_back_in_a_restored_place_only_if_they_have_no_other(api):
    a, b = (api.post("/locations", name=n)["id"] for n in "AB")
    box = api.post("/bins", name="Box", locationId=a)["id"]
    stay, moved, loose = (api.post("/items", name=n, binId=box)["id"] for n in ("S", "M", "L"))
    in_a = api.post("/items", name="InA", locationId=a)["id"]
    for path, ids in ((f"/bins/{box}", (stay, loose)), (f"/locations/{a}", (stay, loose, in_a))):
        trash_id = api.delete(path)
        api("PATCH", f"/items/{moved}", binId=None, locationId=b)
        done = api.restore(trash_id)
        assert done["notices"] == [f"{len(ids)} items are back in it.",
                                   "1 item has another place now and stays there."], path
        assert {i["id"] for i in api.get(f"/items?bins={box}")["items"]} == {stay, loose}
        assert api.get(f"/items/{moved}")["location"]["id"] == b
        api("PATCH", f"/items/{moved}", binId=box)
    assert api.get(f"/items/{in_a}")["location"]["id"] == a


def test_a_place_whose_outer_place_is_gone_comes_back_at_the_top(api):
    a = api.post("/locations", name="A")["id"]
    b = api.post("/locations", name="B", parentId=a)["id"]
    box = api.post("/bins", name="Box", locationId=a)["id"]
    inner, box_id = api.delete(f"/locations/{b}"), api.delete(f"/bins/{box}")
    api.delete(f"/locations/{a}")
    assert "top level" in api.restore(inner)["notices"][0]
    assert api.get(f"/locations/{b}")["parent"] is None
    assert "Select a new location" in api.restore(box_id)["notices"][0]


@pytest.mark.parametrize("parent_first", [True, False])
def test_undo_in_reverse_order_puts_an_item_back_in_its_parent(api, parent_first):
    """What the Undo of a bulk delete does (useTrash.js)."""
    box = api.post("/items", name="Toolbox")["id"]
    spanner = api.post("/items", name="Spanner", parentId=box)["id"]
    order = [box, spanner] if parent_first else [spanner, box]
    gone = [api.delete(f"/items/{i}") for i in order]
    assert [n for t in reversed(gone) for n in api.restore(t)["notices"]] == []
    assert api.get(f"/items/{spanner}")["parent"]["id"] == box


@pytest.mark.parametrize("kind", ["items", "bins", "locations"])
def test_a_restore_moves_the_change_cursor(api, kind):
    """Also while something deleted later is still in the Trash."""
    first, second = (api.post(f"/{kind}", name=n)["id"] for n in "AB")
    entry = api.delete(f"/{kind}/{first}")
    api.delete(f"/{kind}/{second}")
    before = api.get("/changes")["cursor"]
    api.restore(entry)
    assert api.get("/changes")["cursor"] > before


def test_a_restore_never_closes_a_circle_of_items(api):
    """Out of the Trash, A would be in B, which is now in C, which was in A."""
    b = api.post("/items", name="B")["id"]
    a = api.post("/items", name="A", parentId=b)["id"]
    c = api.post("/items", name="C", parentId=a)["id"]
    trash_id = api.delete(f"/items/{a}")
    api("PATCH", f"/items/{b}", parentId=c)
    api.restore(trash_id)
    assert api.get(f"/items/{c}")["parent"] is None
    assert api.get(f"/items/{a}")["parent"]["id"] == b


# ---- who --------------------------------------------------------------------

def test_another_household_sees_and_reaches_nothing(app, api):
    trash_id = api.delete(f"/items/{api.post('/items', name='Mine')['id']}")
    other = Api(_login(app, "o@o.com"))
    assert other.trash() == []
    other.restore(trash_id, expect=404)
    assert other.c.delete(f"{H}/trash/{trash_id}").status_code == 404
    assert other.post("/trash/empty")["willDelete"] == 0
    assert other.post("/trash/empty", confirm=True, willDelete=0)["deleted"] == 0
    assert api.trash() == ["Mine"]


def test_a_read_only_key_can_look_and_nothing_else(app, api):
    trash_id = api.delete(f"/items/{api.post('/items', name='Mine')['id']}")
    key = api.post("/tokens", name="k", access="read")["token"]
    c = app.test_client()
    c.environ_base["HTTP_AUTHORIZATION"] = f"Bearer {key}"
    assert Api(c).trash() == ["Mine"]
    for method, path in (("POST", f"/trash/{trash_id}/restore"), ("DELETE", f"/trash/{trash_id}"),
                         ("POST", "/trash/empty")):
        assert c.open(H + path, method=method, json={}).status_code == 403, path
    assert api.trash() == ["Mine"]


def test_the_trash_outlives_the_account_that_filled_it_but_not_the_household(app, api, gid):
    member = _login(app, "m@m.com")
    with app.app_context():
        u = db.session.query(User).filter_by(email="m@m.com").one()
        u.group_id, u.is_owner = gid, False
        db.session.commit()
    m = Api(member)
    m.delete(f"/items/{m.post('/items', name='Lamp')['id']}")
    assert api.get("/trash")["items"][0]["deletedBy"] == "m"
    assert member.delete(f"{H}/users/self").status_code == 204
    assert [(e["name"], e["deletedBy"]) for e in api.get("/trash")["items"]] == [("Lamp", None)]
    with app.app_context():
        g = Group(name="Going", currency="usd")
        g.trash_entries.append(TrashEntry(kind="item", target_id="x", payload="{}"))
        db.session.add(g)
        db.session.commit()
        db.session.delete(g)
        db.session.commit()
        assert db.session.query(TrashEntry).count() == 1


# ---- the vault --------------------------------------------------------------

PHRASE = "open sesame"


@pytest.fixture()
def vaulted(api):
    """A hidden item deleted while the vault was open, which is locked again. With an
    ordinary one beside it."""
    api.post("/vault/passphrase", phrase=PHRASE)
    ring = api.post("/items", name="Zqxj Ring")
    api.upload(f"/items/{ring['id']}/attachments", "zqxj.png")
    api("PATCH", f"/items/{ring['id']}", hidden=True)
    api.post("/vault/unlock", phrase=PHRASE)
    trash_id = api.delete(f"/items/{ring['id']}")
    api.delete(f"/items/{api.post('/items', name='Lamp')['id']}")
    api.post("/vault/lock")
    return type("Vaulted", (), dict(id=ring["id"], trash_id=trash_id))


def test_a_hidden_item_in_the_trash_is_absent_while_locked(app, api, vaulted):
    absent = "0" * 36
    got = api.get("/trash")
    assert [e["name"] for e in got["items"]] == ["Lamp"] and got["total"] == 1
    for method, path in (("POST", "/trash/{}/restore"), ("DELETE", "/trash/{}")):
        real, none = (api.c.open(H + path.format(i), method=method, json={})
                      for i in (vaulted.trash_id, absent))
        assert real.status_code == none.status_code == 404
        assert real.get_json() == none.get_json()
    assert api.post("/trash/empty")["willDelete"] == 1
    assert api.post("/trash/empty", confirm=True, willDelete=1)["deleted"] == 1
    assert api.get("/vault/status")["hiddenCount"] is None

    api.post("/vault/unlock", phrase=PHRASE)
    assert api.trash() == ["Zqxj Ring"], "a locked session emptied what it could not see"
    api.restore(vaulted.trash_id)
    api.get(f"/items/{vaulted.id}")
    api.post("/vault/lock")
    api.get(f"/items/{vaulted.id}", expect=404)


def test_a_vault_reset_empties_the_trash_of_hidden_items_only(app, api, vaulted):
    assert [f for f in _files(app) if "zqxj" in f]
    assert api.post("/vault/reset")["willDestroy"] is None
    assert api.post("/vault/reset", confirm=True, willDestroy=None)["destroyed"] is None
    assert [f for f in _files(app) if "zqxj" in f] == []
    with app.app_context():
        assert [e.name for e in db.session.query(TrashEntry)] == ["Lamp"]


def test_no_copy_of_the_database_carries_a_trashed_hidden_item(app, api, vaulted, tmp_path, monkeypatch):
    api.post("/vault/unlock", phrase=PHRASE)
    r = api.c.get(f"{H}/backup")
    assert r.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r.get_data()))
    assert not [n for n in zf.namelist() if "zqxj" in n]
    assert b"Zqxj" not in zf.read("homehoard.db") and b"zqxj" not in zf.read("homehoard.db")

    from app.services import db_copy
    target = f"sqlite:///{tmp_path}/copy.db"
    monkeypatch.setattr(db_copy, "rebuild_target_url", lambda _url: target)
    db_copy.migrate_sqlite_to_postgres(app.config["SQLALCHEMY_DATABASE_URI"], "postgresql://h/d")
    import sqlite3
    conn = sqlite3.connect(tmp_path / "copy.db")
    assert conn.execute("SELECT count(*) FROM trash_entries").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM users").fetchone() == (1,)
    conn.close()


def test_a_chat_about_a_hidden_item_stays_withheld_when_it_goes_to_the_trash(app, api, gid):
    from app.models import ChatMessage, ChatSession
    from app.services import vault
    api.post("/vault/passphrase", phrase=PHRASE)
    ring = api.post("/items", name="Zqxj Ring")["id"]
    api("PATCH", f"/items/{ring}", hidden=True)
    with app.app_context():
        uid = db.session.query(User).filter_by(email="t@t.com").one().id
        s = ChatSession(title="hello", group_id=gid, user_id=uid)
        db.session.add(s)
        db.session.flush()
        trace = json.dumps([{"tool": "search_items", "result": [{"id": ring}]},
                            {"tool": "vault_locked", "hidden": []}])
        db.session.add_all([ChatMessage(role="user", content="hello", position=0, session_id=s.id),
                            ChatMessage(role="assistant", content="The Zqxj Ring", position=1,
                                        session_id=s.id, tool_trace=trace)])
        db.session.commit()
        sid = s.id

    def said():
        return api.c.get(f"{H}/chat/sessions/{sid}").get_data(as_text=True)
    assert "Zqxj" not in said()
    api.post("/vault/unlock", phrase=PHRASE)
    assert "Zqxj" in said()
    api.delete(f"/items/{ring}")
    api.post("/vault/lock")
    assert "Zqxj" not in said()
    api.post("/vault/reset", confirm=True, willDestroy=None)
    assert "Zqxj" not in said() and vault.SEALED in said()


def test_a_restored_place_takes_its_hidden_items_back_without_a_word(app, api):
    api.post("/vault/passphrase", phrase=PHRASE)
    shed = api.post("/locations", name="Shed")["id"]
    box = api.post("/bins", name="Box", locationId=shed)["id"]
    ids = {n: api.post("/items", name=n, binId=box, notes="mine")["id"]
           for n in ("Saw", "Zqxj Back", "Zqxj Moved")}
    for n in ("Zqxj Back", "Zqxj Moved"):
        api("PATCH", f"/items/{ids[n]}", hidden=True)
    for path in (f"/bins/{box}", f"/locations/{shed}"):
        trash_id = api.delete(path)
        with app.app_context():
            attic = Location(name="Attic", group_id=db.session.query(Item).first().group_id)
            db.session.add(attic)
            db.session.flush()
            moved = db.session.query(ItemHolding).filter_by(item_id=ids["Zqxj Moved"]).one()
            moved.location_id = attic.id
            back = db.session.get(Item, ids["Zqxj Back"])
            assert "until that was deleted" in back.notes
            db.session.commit()
        assert api.restore(trash_id)["notices"] == ["1 item is back in it."]
        with app.app_context():
            back = db.session.get(Item, ids["Zqxj Back"])
            assert back.bin_id == box and back.notes == "mine"
            moved = db.session.query(ItemHolding).filter_by(item_id=ids["Zqxj Moved"]).one()
            assert moved.bin_id is None
            moved.bin_id, moved.location_id = box, shed
            db.session.commit()


@pytest.mark.parametrize("now", ["hidden", "gone"])
def test_a_missing_parent_reads_the_same_whether_it_is_hidden_or_gone(now, app, api):
    parent = api.post("/items", name="Zqxj Safe")["id"]
    child = api.post("/items", name="Coin", parentId=parent)["id"]
    trash_id = api.delete(f"/items/{child}")
    if now == "hidden":
        api.post("/vault/passphrase", phrase=PHRASE)
        api("PATCH", f"/items/{parent}", hidden=True)
    else:
        api.delete(f"/items/{parent}")
    assert api.restore(trash_id)["notices"] == ["The item that contained it is not available now."]


def test_a_parent_nobody_was_told_of_is_not_mentioned(app, api):
    parent = api.post("/items", name="Zqxj Safe")["id"]
    child = api.post("/items", name="Coin", parentId=parent)["id"]
    api.post("/vault/passphrase", phrase=PHRASE)
    api("PATCH", f"/items/{parent}", hidden=True)
    trash_id = api.delete(f"/items/{child}")
    assert api.restore(trash_id)["notices"] == []
    with app.app_context():
        assert db.session.get(Item, child).parent_id == parent


def test_a_code_a_hidden_item_holds_reads_as_free(api):
    lamp = api.post("/items", name="Lamp")["id"]
    api.post("/qr-tags", kind="item", targetId=lamp, source="external", code="C-9")
    trash_id = api.delete(f"/items/{lamp}")
    ring = api.post("/items", name="Zqxj Ring")["id"]
    api.post("/qr-tags", kind="item", targetId=ring, source="external", code="C-9")
    api.post("/vault/passphrase", phrase=PHRASE)
    api("PATCH", f"/items/{ring}", hidden=True)
    assert not [n for n in api.restore(trash_id)["notices"] if "code" in n]
    assert api.get("/qr-tags/resolve/C-9")["targetId"] == lamp


def test_deleting_moves_the_change_cursor(api):
    lamp = api.post("/items", name="Lamp")["id"]
    before = api.get("/changes")["cursor"]
    api.delete(f"/items/{lamp}")
    assert api.get("/changes")["cursor"] > before


def test_labels_are_still_deleted_at_once(app, api):
    label = api.post("/labels", name="L")["id"]
    r = api.c.delete(f"{H}/labels/{label}")
    assert r.status_code == 204 and ID not in r.headers
    with app.app_context():
        assert db.session.query(Label).count() == 0

"""Full-backup download endpoint (GET /api/v1/backup)."""
import io
import os
import sqlite3
import zipfile

import pytest

from app.extensions import db
from app.models import Document, Item, User


def _make_item(auth_client, name="Cordless Drill"):
    r = auth_client.post("/api/v1/items", json={"name": name})
    assert r.status_code in (200, 201), r.get_json()
    return r.get_json()


def _attach(auth_client, item, name, type_="attachment"):
    """Upload a file to an item; returns its document's id."""
    r = auth_client.post(f"/api/v1/items/{item['id']}/attachments", content_type="multipart/form-data",
                         data={"file": (io.BytesIO(_png()), name), "type": type_})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["attachments"][-1]["document"]["id"]


def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, "PNG")
    return buf.getvalue()


def _path(app, doc_id):
    with app.app_context():
        return db.session.get(Document, doc_id).path


def _attachments_in(r):
    assert r.status_code == 200, r.get_data(as_text=True)
    return {n.removeprefix("attachments/") for n in zipfile.ZipFile(io.BytesIO(r.data)).namelist()
            if n.startswith("attachments/")}


def test_backup_download_zip_contains_valid_db_with_callers_items(app, auth_client):
    item = _make_item(auth_client, "Cordless Drill")
    # An attachment's file on disk must ride along in the zip.
    doc = _attach(auth_client, item, "photo-1.jpg")

    r = auth_client.get("/api/v1/backup")

    assert r.status_code == 200
    assert r.mimetype == "application/zip"
    cd = r.headers.get("Content-Disposition", "")
    assert "attachment" in cd and "homehoard-backup-" in cd and ".zip" in cd

    zf = zipfile.ZipFile(io.BytesIO(r.data))
    names = zf.namelist()
    assert "homehoard.db" in names
    assert f"attachments/{os.path.basename(_path(app, doc))}" in names

    # The DB member must be a *valid* sqlite database holding the caller's item.
    tmp = os.path.join(str(app.config["DATA_DIR"]), "extracted.db")
    with open(tmp, "wb") as f:
        f.write(zf.read("homehoard.db"))
    conn = sqlite3.connect(tmp)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        rows = conn.execute("SELECT name FROM items").fetchall()
    finally:
        conn.close()
    assert ("Cordless Drill",) in rows


def test_backup_does_not_carry_deleted_rows(auth_client):
    """A page copied whole brings its free space, where a deleted row's text sits until
    the space is reused. Anyone could read it there with `strings`."""
    item = _make_item(auth_client, "Zqxjdeleted Drill")
    assert auth_client.delete(f"/api/v1/items/{item['id']}").status_code == 204

    r = auth_client.get("/api/v1/backup")

    assert r.status_code == 200
    assert b"Zqxjdeleted" not in zipfile.ZipFile(io.BytesIO(r.data)).read("homehoard.db")


def test_backup_non_owner_returns_403(app, auth_client):
    with app.app_context():
        u = db.session.query(User).filter_by(email="t@t.com").first()
        u.is_owner = False
        db.session.commit()

    r = auth_client.get("/api/v1/backup")

    assert r.status_code == 403


def test_backup_unauthenticated_returns_401(client):
    r = client.get("/api/v1/backup")

    assert r.status_code == 401


def test_backup_carries_each_attachments_file_and_thumbnail(app, auth_client):
    item = _make_item(auth_client, "Cordless Drill")
    photo = os.path.basename(_path(app, _attach(auth_client, item, "photo.png", "photo")))
    manual = os.path.basename(_path(app, _attach(auth_client, item, "manual.png")))
    bin_ = auth_client.post("/api/v1/bins", json={"name": "Crate"}).get_json()
    r = auth_client.post(f"/api/v1/bins/{bin_['id']}/attachments", content_type="multipart/form-data",
                         data={"file": (io.BytesIO(_png()), "crate.png"), "type": "photo"})
    crate = os.path.basename(_path(app, r.get_json()["attachments"][-1]["document"]["id"]))

    assert _attachments_in(auth_client.get("/api/v1/backup")) == {
        photo, photo + ".thumb.jpg", manual, crate, crate + ".thumb.jpg"}


def test_backup_carries_no_file_nothing_points_at(app, auth_client):
    """A file outlives its row: a delete leaves it behind, and a reset removes it only after
    committing, so anyone polling this while one runs read what it was destroying. What the
    snapshot can't name isn't part of the backup."""
    item = _make_item(auth_client, "Cordless Drill")
    gone = _attach(auth_client, item, "gone-item.png", "photo")
    on_disk = _path(app, gone)
    assert auth_client.delete(f"/api/v1/items/{item['id']}").status_code == 204
    # Deleting now removes the file, so recreate what an older version's delete left
    # behind: a Document row and its file with no attachment pointing at them.
    with app.app_context():
        from app.extensions import db
        from app.models import Document, Group
        with open(on_disk, "wb") as f:
            f.write(_png())
        db.session.add(Document(title="gone", path=on_disk, group_id=db.session.query(Group).first().id))
        db.session.commit()
        assert os.path.exists(on_disk)
        with open(os.path.join(app.config["attachments_dir"](), "stray-file.jpg"), "wb") as f:
            f.write(b"jpegbytes")

    assert _attachments_in(auth_client.get("/api/v1/backup")) == set()


def test_backup_survives_a_file_gone_from_disk(app, auth_client):
    """It could be deleted while the zip is being built."""
    item = _make_item(auth_client, "Cordless Drill")
    os.remove(_path(app, _attach(auth_client, item, "missing.png")))

    assert _attachments_in(auth_client.get("/api/v1/backup")) == set()


def test_backup_still_answers_on_a_damaged_database(app, auth_client, gid):
    """VACUUM INTO has to read every row, so one bad page refused the backup at the moment it
    matters most. The rows around the damage are still worth having."""
    item = _make_item(auth_client, "Cordless Drill")
    doc = _attach(auth_client, item, "photo.png")
    with app.app_context():
        db.session.add_all(Item(name=f"filler {i:05}", group_id=gid) for i in range(2000))
        db.session.commit()
        src_db = db.engine.url.database
        db.session.remove()
        db.engine.dispose()
    conn = sqlite3.connect(src_db)
    conn.execute("PRAGMA wal_checkpoint(FULL)")
    page = conn.execute("PRAGMA page_size").fetchone()[0]
    conn.close()
    with open(src_db, "rb") as f:
        at = f.read().find(b"filler 01000") // page * page
    with open(src_db, "r+b") as f:
        f.seek(at)
        good = f.read(page)
        f.seek(at)
        f.write(os.urandom(page))
    try:
        r = auth_client.get("/api/v1/backup")

        assert _attachments_in(r) == {os.path.basename(_path(app, doc))}
        copy = os.path.join(str(app.config["DATA_DIR"]), "copy.db")
        with open(copy, "wb") as f:
            f.write(zipfile.ZipFile(io.BytesIO(r.data)).read("homehoard.db"))
        conn = sqlite3.connect(copy)
        assert conn.execute("SELECT email FROM users").fetchone() == ("t@t.com",)
        conn.close()
    finally:
        with app.app_context():
            db.session.remove()
            db.engine.dispose()
        with open(src_db, "r+b") as f:     # or the fixture can't clean up
            f.seek(at)
            f.write(good)


@pytest.mark.parametrize("table", ["documents", "attachments"])
def test_a_damaged_file_list_still_backs_up_every_file(app, auth_client, table):
    """Which files are attached is read from those two tables. When one can't be read, the
    backup answered 200 with no photos at all, and said so only in the log."""
    item = _make_item(auth_client, "Cordless Drill")
    photos = [os.path.basename(_path(app, _attach(auth_client, item, f"p{i}.png", "photo")))
              for i in range(3)]
    with app.app_context():
        src_db = db.engine.url.database
        db.session.remove()
        db.engine.dispose()
    conn = sqlite3.connect(src_db)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    page = conn.execute("PRAGMA page_size").fetchone()[0]
    root = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
    conn.close()
    at = (root - 1) * page
    with open(src_db, "r+b") as f:
        f.seek(at)
        good = f.read(page)
        f.seek(at)
        f.write(os.urandom(page))
    try:
        assert _attachments_in(auth_client.get("/api/v1/backup")) == {
            *photos, *(p + ".thumb.jpg" for p in photos)}
    finally:
        with app.app_context():
            db.session.remove()
            db.engine.dispose()
        with open(src_db, "r+b") as f:     # or the fixture can't clean up
            f.seek(at)
            f.write(good)

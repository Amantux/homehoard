"""HH-19: deleting an item or bin for good removes its uploaded files; orphans can be swept.
A delete moves them to the Trash first (test_trash.py), where the files stay."""
import io
import os
import time

from app.extensions import db
from app.models import Document

H = "/api/v1"
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
       b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00"
       b"\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")


def _upload(c, base, name="p.png"):
    r = c.post(f"{H}{base}/attachments",
               data={"file": (io.BytesIO(PNG), name), "type": "photo", "name": name},
               content_type="multipart/form-data")
    assert r.status_code == 201, r.get_data(as_text=True)


def _paths(app):
    with app.app_context():
        return [d.path for d in db.session.query(Document)]


def _files(app):
    d = app.config["attachments_dir"]()
    return sorted(os.listdir(d))


def _delete_for_good(c, path):
    r = c.delete(f"{H}{path}")
    assert r.status_code == 204
    return c.delete(f"{H}/trash/{r.headers['X-HomeHoard-Trash-Id']}").status_code


def test_deleting_an_item_removes_its_files_and_documents(app, auth_client):
    item = auth_client.post(f"{H}/items", json={"name": "Drill"}).get_json()
    _upload(auth_client, f"/items/{item['id']}")
    assert _files(app), "upload left nothing on disk?"
    assert _delete_for_good(auth_client, f"/items/{item['id']}") == 204
    assert _files(app) == []  # original and thumbnail both gone
    assert _paths(app) == []


def test_deleting_a_bin_removes_its_files(app, auth_client):
    b = auth_client.post(f"{H}/bins", json={"name": "B"}).get_json()
    _upload(auth_client, f"/bins/{b['id']}")
    assert _files(app)
    assert _delete_for_good(auth_client, f"/bins/{b['id']}") == 204
    assert _files(app) == []


def test_merge_keeps_files_and_undo_restores_them(app, auth_client):
    keep = auth_client.post(f"{H}/items", json={"name": "A", "quantity": 1}).get_json()
    dupe = auth_client.post(f"{H}/items", json={"name": "A", "quantity": 1}).get_json()
    _upload(auth_client, f"/items/{dupe['id']}")
    before = _files(app)
    r = auth_client.post(f"{H}/items/{keep['id']}/merge", json={"sourceId": dupe["id"]})
    assert r.status_code == 200
    assert _files(app) == before  # the keeper owns the file now
    u = auth_client.post(f"{H}/items/undo-merge", json=r.get_json()["undo"])
    assert u.status_code == 201
    assert len(u.get_json()["attachments"]) == 1
    assert all(os.path.isfile(p) for p in _paths(app))


def test_sweep_removes_only_files_without_a_row(app, auth_client):
    item = auth_client.post(f"{H}/items", json={"name": "Drill"}).get_json()
    _upload(auth_client, f"/items/{item['id']}")
    d = app.config["attachments_dir"]()
    kept = _files(app)
    orphan = os.path.join(d, "old-orphan.pdf")
    orphan_thumb = os.path.join(d, "old-orphan.pdf.thumb.jpg")
    fresh = os.path.join(d, "fresh-upload.pdf")
    for p in (orphan, orphan_thumb, fresh):
        open(p, "wb").write(b"x")
    old = time.time() - 3600
    # The attached file and its thumbnail are aged too: only the row may save them.
    for p in (orphan, orphan_thumb, *(os.path.join(d, n) for n in kept)):
        os.utime(p, (old, old))

    r = auth_client.post(f"{H}/actions/sweep-orphan-files")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["removed"] == 2
    assert not os.path.exists(orphan) and not os.path.exists(orphan_thumb)
    assert os.path.exists(fresh)  # too young: its row may not be committed yet
    assert len(kept) == 2  # the photo and its thumbnail
    for name in kept:
        assert name in _files(app)  # file (and thumb) with a row survive
    # idempotent
    assert auth_client.post(f"{H}/actions/sweep-orphan-files").get_json()["removed"] == 0


def test_sweep_is_instance_admin_only(app, auth_client, client):
    client.post(f"{H}/users/register",
                json={"email": "b@b.com", "password": "password", "name": "B"})
    tok = client.post(f"{H}/users/login",
                      json={"username": "b@b.com", "password": "password"}).get_json()["token"]
    r = client.post(f"{H}/actions/sweep-orphan-files", headers={"Authorization": tok})
    assert r.status_code == 403


def _age_rows(app, seconds=3600):
    from datetime import timedelta
    from app.timeutil import utcnow
    with app.app_context():
        for doc in db.session.query(Document):
            doc.created_at = utcnow().replace(tzinfo=None) - timedelta(seconds=seconds)
        db.session.commit()


def _age_files(app, seconds=3600):
    d = app.config["attachments_dir"]()
    old = time.time() - seconds
    for n in os.listdir(d):
        os.utime(os.path.join(d, n), (old, old))


def test_sweep_removes_an_old_style_orphan_whose_document_row_was_kept(app, auth_client):
    """Before HH-19 deleting an item cascaded its Attachment rows but kept the
    Document rows, so on an upgraded install every orphaned file still has a row."""
    gone = auth_client.post(f"{H}/items", json={"name": "Gone"}).get_json()
    kept = auth_client.post(f"{H}/items", json={"name": "Kept"}).get_json()
    _upload(auth_client, f"/items/{gone['id']}", name="gone.png")
    _upload(auth_client, f"/items/{kept['id']}", name="kept.png")
    from app.models import Attachment
    with app.app_context():  # what a pre-HH-19 item delete left behind
        att = db.session.query(Attachment).filter_by(item_id=gone["id"]).one()
        orphan_path = att.document.path
        att.document_id = None
        db.session.delete(att)
        db.session.commit()
    _age_rows(app)
    _age_files(app)

    r = auth_client.post(f"{H}/actions/sweep-orphan-files")

    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["removed"] == 2 and r.get_json()["documentsRemoved"] == 1
    assert not os.path.exists(orphan_path)
    assert not os.path.exists(orphan_path + ".thumb.jpg")
    assert len(_paths(app)) == 1 and os.path.isfile(_paths(app)[0])
    assert len(_files(app)) == 2  # the kept photo and its thumbnail


def test_sweep_keeps_a_young_unattached_document(app, auth_client):
    item = auth_client.post(f"{H}/items", json={"name": "Drill"}).get_json()
    _upload(auth_client, f"/items/{item['id']}")
    from app.models import Attachment
    with app.app_context():
        att = db.session.query(Attachment).one()
        att.document_id = None
        db.session.delete(att)
        db.session.commit()
    _age_files(app)  # the row is fresh: an upload may be mid-flight
    assert auth_client.post(f"{H}/actions/sweep-orphan-files").get_json()["removed"] == 0
    assert len(_paths(app)) == 1


def test_sweep_matches_by_name_so_a_moved_data_dir_loses_nothing(app, auth_client):
    """A restored or moved data dir leaves every stored path under the old prefix;
    matching full paths would have deleted every photo."""
    item = auth_client.post(f"{H}/items", json={"name": "Drill"}).get_json()
    _upload(auth_client, f"/items/{item['id']}")
    with app.app_context():
        doc = db.session.query(Document).one()
        doc.path = os.path.join("/old/data/dir/attachments", os.path.basename(doc.path))
        db.session.commit()
    _age_rows(app)
    _age_files(app)
    before = _files(app)
    assert len(before) == 2

    r = auth_client.post(f"{H}/actions/sweep-orphan-files")

    assert r.get_json()["removed"] == 0
    assert _files(app) == before

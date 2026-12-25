"""HH-19: deleting an item or bin removes its uploaded files; orphans can be swept."""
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


def test_deleting_an_item_removes_its_files_and_documents(app, auth_client):
    item = auth_client.post(f"{H}/items", json={"name": "Drill"}).get_json()
    _upload(auth_client, f"/items/{item['id']}")
    assert _files(app), "upload left nothing on disk?"
    assert auth_client.delete(f"{H}/items/{item['id']}").status_code == 204
    assert _files(app) == []  # original and thumbnail both gone
    assert _paths(app) == []


def test_deleting_a_bin_removes_its_files(app, auth_client):
    b = auth_client.post(f"{H}/bins", json={"name": "B"}).get_json()
    _upload(auth_client, f"/bins/{b['id']}")
    assert _files(app)
    assert auth_client.delete(f"{H}/bins/{b['id']}").status_code == 204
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
    for p in (orphan, orphan_thumb):
        os.utime(p, (old, old))

    r = auth_client.post(f"{H}/actions/sweep-orphan-files")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["removed"] == 2
    assert not os.path.exists(orphan) and not os.path.exists(orphan_thumb)
    assert os.path.exists(fresh)  # too young: its row may not be committed yet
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

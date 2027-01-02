"""Attachment label validation and missing-file handling."""
import io
import os

import pytest


def _item(c):
    return c.post("/api/v1/items", json={"name": "Drill", "quantity": 1}).get_json()


def _upload(c, item, **form):
    data = {"file": (io.BytesIO(b"hello"), "a.txt"), **form}
    return c.post(f"/api/v1/items/{item['id']}/attachments", data=data,
                  content_type="multipart/form-data")


def _att(c, item):
    r = _upload(c, item)
    assert r.status_code == 201
    return r.get_json()["attachments"][0]


def test_upload_rejects_unknown_type(auth_client):
    assert _upload(auth_client, _item(auth_client), type="bogus").status_code == 422


def test_update_rejects_unknown_and_non_string_type(auth_client):
    item = _item(auth_client)
    a = _att(auth_client, item)
    url = f"/api/v1/items/{item['id']}/attachments/{a['id']}"
    assert auth_client.put(url, json={"type": "bogus"}).status_code == 422
    assert auth_client.put(url, json={"type": {"a": 1}}).status_code == 422
    assert auth_client.put(url, json={"type": "photo"}).status_code == 200


def test_update_rejects_long_title(auth_client):
    item = _item(auth_client)
    a = _att(auth_client, item)
    url = f"/api/v1/items/{item['id']}/attachments/{a['id']}"
    assert auth_client.put(url, json={"title": "x" * 300}).status_code == 422
    assert auth_client.put(url, json={"title": "x" * 200}).status_code == 200


@pytest.mark.parametrize("length", [201, 218, 219, 300])
def test_upload_shortens_a_long_file_name(auth_client, length):
    """The Items page sends the file's own name, so a long one was refused, and v1.1.56
    answered 500 from 219 characters, its stored name too long for the disk. Only a title
    typed in afterwards is refused for its length."""
    name = "x" * (length - 4) + ".pdf"
    data = {"file": (io.BytesIO(b"hello"), name), "name": name}

    r = auth_client.post(f"/api/v1/items/{_item(auth_client)['id']}/attachments", data=data,
                         content_type="multipart/form-data")

    assert r.status_code == 201, r.get_data(as_text=True)
    title = r.get_json()["attachments"][0]["title"]
    assert len(title) == min(length, 200) and title.endswith(".pdf")


def test_download_of_missing_file_is_404(auth_client, app):
    from app.extensions import db
    from app.models import Attachment
    item = _item(auth_client)
    a = _att(auth_client, item)
    with app.app_context():
        os.remove(db.session.get(Attachment, a["id"]).document.path)
    r = auth_client.get(f"/api/v1/items/{item['id']}/attachments/{a['id']}")
    assert r.status_code == 404
    assert "cannot find this file" in r.get_json()["error"]


@pytest.mark.parametrize("kind", ["attachment", "manual", "warranty", "wifi", "photo", "receipt"])
def test_every_kind_the_model_documents_can_be_uploaded_and_echoed_back(kind, auth_client):
    """The list was cut to what the UI sends, and refused the rest with a 422, including a
    client echoing back a row it had uploaded before that."""
    item = _item(auth_client)

    r = _upload(auth_client, item, type=kind)

    assert r.status_code == 201, r.get_data(as_text=True)
    att = r.get_json()["attachments"][-1]
    assert att["type"] == kind
    assert auth_client.put(f"/api/v1/items/{item['id']}/attachments/{att['id']}",
                           json={"type": kind}).status_code == 200


def test_downloading_a_link_is_a_404_not_a_crash(auth_client):
    """A linked video has no file. It's in the same table, under the same routes."""
    item = _item(auth_client)
    video = auth_client.post(f"/api/v1/items/{item['id']}/videos",
                             json={"url": "https://youtu.be/dQw4w9WgXcQ"}).get_json()

    assert auth_client.get(f"/api/v1/items/{item['id']}/attachments/{video['id']}").status_code == 404


def test_generic_update_cannot_retype_a_file_as_video(auth_client):
    """HH-23: only the video routes vet a video, so the generic PUT can't make one."""
    item = _item(auth_client)
    a = _att(auth_client, item)
    url = f"/api/v1/items/{item['id']}/attachments/{a['id']}"
    assert auth_client.put(url, json={"type": "video"}).status_code == 422


def test_generic_update_cannot_retype_a_video(auth_client):
    item = _item(auth_client)
    r = auth_client.post(f"/api/v1/items/{item['id']}/videos",
                         data={"file": (io.BytesIO(b"\x00\x00"), "c.mp4"), "title": "c"},
                         content_type="multipart/form-data")
    assert r.status_code == 201, r.get_data(as_text=True)
    vid = r.get_json()
    url = f"/api/v1/items/{item['id']}/attachments/{vid['id']}"
    assert auth_client.put(url, json={"type": "photo"}).status_code == 422
    assert auth_client.put(url, json={"type": "video"}).status_code == 200  # unchanged is fine


@pytest.mark.parametrize("route", ["items", "bins"])
def test_the_generic_upload_cannot_create_a_video(auth_client, route):
    """Only the videos routes vet a file as playable (HH-23), so an .html sent to
    the generic upload typed "video" is refused rather than stored as a video."""
    if route == "items":
        base = f"/api/v1/items/{_item(auth_client)['id']}"
    else:
        base = f"/api/v1/bins/{auth_client.post('/api/v1/bins', json={'name': 'B'}).get_json()['id']}"
    r = auth_client.post(
        f"{base}/attachments",
        data={"file": (io.BytesIO(b"<script>1</script>"), "evil.html"), "type": "video"},
        content_type="multipart/form-data")
    assert r.status_code == 422
    assert "type" in r.get_json()["fields"]

def test_bin_download_of_a_linked_attachment_is_404_not_500(app, auth_client):
    """A link has no Document, so bin_download used to read att.document.path and
    500. It now returns the same 404 as the item download does for a link."""
    from app.extensions import db
    from app.models import Attachment
    b = auth_client.post("/api/v1/bins", json={"name": "B"}).get_json()
    with app.app_context():
        att = Attachment(type="attachment", bin_id=b["id"], url="https://example.com/m")
        db.session.add(att)
        db.session.commit()
        aid = att.id
    assert auth_client.get(f"/api/v1/bins/{b['id']}/attachments/{aid}").status_code == 404


def test_a_photo_that_becomes_a_receipt_is_no_longer_the_main_photo(auth_client):
    item = _item(auth_client)
    url = f"/api/v1/items/{item['id']}/attachments"
    first = _upload(auth_client, item, type="photo").get_json()["attachments"][0]
    assert first["primary"] is True
    second = next(a for a in _upload(auth_client, item, type="photo").get_json()["attachments"]
                  if a["id"] != first["id"])

    def main_photo(att_id, kind):
        r = auth_client.put(f"{url}/{att_id}", json={"type": kind})
        assert r.status_code == 200, r.get_json()
        return [a["id"] for a in r.get_json()["attachments"] if a["primary"]]

    assert main_photo(first["id"], "receipt") == [second["id"]]
    assert main_photo(second["id"], "manual") == []
    assert main_photo(second["id"], "photo") == [second["id"]]
    assert main_photo(first["id"], "photo") == [second["id"]]   # and it keeps the place

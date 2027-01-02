"""HH-24 data items: hidden SQL parameters, negative prices, control characters."""
import io

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.extensions import db

H = "/api/v1"


def test_failed_statements_do_not_carry_their_parameters(app):
    with app.app_context():
        with pytest.raises(DBAPIError) as ei:
            db.session.execute(
                text("INSERT INTO items (id, name) VALUES (:i, :n)"),
                {"i": "s3cret-row-value", "n": "hidden item name"})  # NOT NULL columns missing
        assert "s3cret-row-value" not in str(ei.value)
        assert "hidden item name" not in str(ei.value)
        db.session.rollback()


@pytest.mark.parametrize("field", ["purchasePrice", "soldPrice"])
def test_negative_price_is_422(auth_client, field):
    r = auth_client.post(f"{H}/items", json={"name": "Drill", field: -5})
    assert r.status_code == 422
    item = auth_client.post(f"{H}/items", json={"name": "Saw"}).get_json()
    assert auth_client.patch(f"{H}/items/{item['id']}", json={field: "-0.01"}).status_code == 422
    assert auth_client.patch(f"{H}/items/{item['id']}", json={field: 0}).status_code == 200


def test_attachment_title_control_characters_are_stripped(auth_client):
    item = auth_client.post(f"{H}/items", json={"name": "Drill"}).get_json()
    r = auth_client.post(f"{H}/items/{item['id']}/attachments",
                         data={"file": (io.BytesIO(b"x"), "a.txt"), "name": "bad\r\nname\x00.txt"},
                         content_type="multipart/form-data")
    assert r.status_code == 201
    att = r.get_json()["attachments"][0]
    url = f"{H}/items/{item['id']}/attachments/{att['id']}"
    assert auth_client.put(url, json={"title": "x\r\nSet-Cookie: a=b"}).status_code == 200
    dl = auth_client.get(url)
    assert dl.status_code == 200  # was a 500 with CR/LF in the filename
    assert "\r" not in dl.headers["Content-Disposition"]

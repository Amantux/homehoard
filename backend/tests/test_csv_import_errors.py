"""Malformed CSV uploads get a curated 422 and import nothing (was a 500)."""
import io

from app.services import csv_io


def _upload(client, raw: bytes):
    return client.post(
        "/api/v1/items/import",
        data={"file": (io.BytesIO(raw), "a.csv")},
        content_type="multipart/form-data",
    )


def _count(client):
    return len(client.get("/api/v1/items").get_json()["items"])


def test_non_utf8_file_is_422(auth_client):
    r = _upload(auth_client, b"HB.name\ncaf\xe9\n")
    assert r.status_code == 422
    assert r.get_json()["error"] == "The file is not UTF-8 text. Save it as UTF-8 CSV, then try again."
    assert _count(auth_client) == 0


def test_nul_byte_is_422(auth_client):
    r = _upload(auth_client, b"HB.name\nok\x00nul\n")
    assert r.status_code == 422
    assert "NUL" in r.get_json()["error"]
    assert _count(auth_client) == 0


def test_oversized_field_is_422_and_imports_nothing(auth_client):
    raw = b"HB.name,HB.description\nGood,x\nA," + b"x" * 200000 + b"\n"
    r = _upload(auth_client, raw)
    assert r.status_code == 422
    assert r.get_json()["error"].startswith("The file is not valid CSV:")
    assert _count(auth_client) == 0


def test_row_cap_is_422_and_imports_nothing(auth_client):
    rows = "HB.name\n" + "".join(f"i{n}\n" for n in range(csv_io.MAX_IMPORT_ROWS + 1))
    r = _upload(auth_client, rows.encode())
    assert r.status_code == 422
    assert r.get_json()["error"] == "The file has too many rows. The maximum is 10000."
    assert _count(auth_client) == 0


def test_json_body_shapes_are_422(auth_client):
    for body in ([1], {"data": {"a": 1}}, {"data": 5}):
        r = auth_client.post("/api/v1/items/import", json=body)
        assert r.status_code == 422, body


def test_valid_csv_still_imports(auth_client):
    r = _upload(auth_client, b"HB.name\nHammer\n")
    assert r.status_code == 201
    assert _count(auth_client) == 1


# --- HH-24: CSV import follows the API's rules --------------------------------
def _csv(c, text):
    return _upload(c, text.encode())


def test_csv_hidden_refused_without_vault_passphrase(auth_client):
    r = _csv(auth_client, "HB.name,HB.hidden\nSecret,true\n")
    assert r.status_code == 422, r.get_data(as_text=True)
    assert "passphrase" in r.get_json()["error"]
    assert _count(auth_client) == 0  # nothing imported


def test_csv_negative_price_refused(auth_client):
    r = _csv(auth_client, "HB.name,HB.purchase_price\nDrill,-5\n")
    assert r.status_code == 422
    assert _count(auth_client) == 0


def test_csv_long_cells_are_capped_to_the_column(auth_client, app):
    from app.extensions import db
    from app.models import Item
    r = _csv(auth_client, f"HB.name,HB.manufacturer,HB.import_ref\n{'n' * 400},{'m' * 400},{'r' * 400}\n")
    assert r.status_code == 201, r.get_data(as_text=True)
    with app.app_context():
        it = db.session.query(Item).one()
        assert (len(it.name), len(it.manufacturer), len(it.import_ref)) == (255, 255, 100)


def test_csv_hidden_allowed_once_a_vault_passphrase_exists(auth_client):
    assert auth_client.post("/api/v1/vault/passphrase", json={"phrase": "correct horse"}
                            ).status_code in (200, 201, 204)
    assert _csv(auth_client, "HB.name,HB.hidden\nSecret,true\n").status_code == 201

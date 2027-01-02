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


# --- the user learns what the file means, before and after --------------------

def _preview(c, text):
    return c.post("/api/v1/items/import/preview", json={"data": text})


PLAIN = "\ufeffName,Qty,Room,Label,Price,Shoe size\nDrill,2,Garage,Tools,12.50,9\n,1,Attic,,,\nLamp,many,Hall,,cheap,\n,,,,,\n"


def test_plain_headers_are_understood_and_previewed(auth_client):
    r = _preview(auth_client, PLAIN)
    assert r.status_code == 200, r.get_data(as_text=True)
    p = r.get_json()
    assert [(c["header"], c["meaning"]) for c in p["columns"]] == [
        ("Name", "Name"), ("Qty", "Quantity"), ("Room", "Location"), ("Label", "Labels"),
        ("Price", "Purchase price")]
    assert p["unknownColumns"] == ["Shoe size"]
    assert p["importable"] == 2
    assert p["skipped"] == [{"row": 3, "reason": "This row has no item name."}]
    assert [w["row"] for w in p["warnings"]] == [4, 4]
    # A preview changes nothing.
    assert _count(auth_client) == 0
    assert auth_client.get("/api/v1/locations").get_json() == []


def test_the_import_does_what_the_preview_said(auth_client):
    r = _upload(auth_client, PLAIN.encode())
    assert r.status_code == 201
    body = r.get_json()
    assert (body["imported"], body["skippedCount"], body["unknownColumns"]) == (2, 1, ["Shoe size"])
    items = {i["name"]: i for i in auth_client.get("/api/v1/items").get_json()["items"]}
    assert set(items) == {"Drill", "Lamp"}
    drill = items["Drill"]
    assert (drill["quantity"], drill["purchasePrice"], drill["location"]["name"],
            [x["name"] for x in drill["labels"]]) == (2, 12.5, "Garage", ["Tools"])


def test_a_file_without_a_name_column_says_so_and_changes_nothing(auth_client):
    for send in (_preview, _csv):
        r = send(auth_client, "Colour,Room\nRed,Garage\n")
        assert r.status_code == 422
        body = r.get_json()
        assert body["error"] == (
            "Nothing was imported. The file has no column for the item name. It has: Colour, "
            "Room. Name one column “Name”, then import the file again.")
        assert body["unknownColumns"] == ["Colour"]
    assert auth_client.get("/api/v1/locations").get_json() == []


def test_a_file_with_no_usable_row_changes_nothing(auth_client):
    r = _csv(auth_client, "Name,Room\n,Garage\n")
    assert r.status_code == 422 and "No row has an item name" in r.get_json()["error"]
    assert r.get_json()["skippedCount"] == 1
    assert "no items" in _csv(auth_client, "HB.name\n").get_json()["error"]
    assert auth_client.get("/api/v1/locations").get_json() == []


def test_an_exact_homebox_column_wins_over_a_plain_one(auth_client):
    p = _preview(auth_client, "Name,HB.name,hb.Purchase_Price\nplain,exact,3\n").get_json()
    assert p["unknownColumns"] == ["Name"]
    assert [c["header"] for c in p["columns"]] == ["HB.name", "hb.Purchase_Price"]
    assert _csv(auth_client, "Name,HB.name\nplain,exact\n").status_code == 201
    assert auth_client.get("/api/v1/items").get_json()["items"][0]["name"] == "exact"


def test_semicolon_files_and_short_rows_import(auth_client):
    assert _csv(auth_client, "Name;Qty;Notes\nDrill;2,5\nLamp\n").status_code == 201
    assert _count(auth_client) == 2


def test_the_sample_file_imports_as_it_is(auth_client):
    r = auth_client.get("/api/v1/items/import/sample")
    assert r.status_code == 200 and r.mimetype == "text/csv"
    assert "attachment" in r.headers["Content-Disposition"]
    p = _preview(auth_client, r.get_data(as_text=True)).get_json()
    assert (p["importable"], p["unknownColumns"], p["skipped"], p["warnings"]) == (2, [], [], [])
    assert _csv(auth_client, r.get_data(as_text=True)).get_json()["imported"] == 2


def test_an_export_previews_without_unknown_columns(auth_client):
    assert _csv(auth_client, "HB.name,HB.field.Shoe size\nBoot,9\n").status_code == 201
    p = _preview(auth_client, auth_client.get("/api/v1/items/export").get_data(as_text=True)).get_json()
    assert p["unknownColumns"] == [] and p["warnings"] == [] and p["importable"] == 1


def test_a_forged_header_does_not_forge_a_log_line(auth_client, caplog):
    _csv(auth_client, '"Bad\nCRITICAL forged",b\n1,2\n')
    lines = [rec.getMessage() for rec in caplog.records if "CSV import" in rec.getMessage()]
    assert lines and all("\n" not in line for line in lines)

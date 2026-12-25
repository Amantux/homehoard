"""Undoing an item merge — the safety net for the Duplicates view's one
destructive action.

The merge deletes the source row, so the merge response carries an ``undo``
payload: a snapshot of the source in the exact shape POST /items accepts, plus
the ids of the holdings/attachments/maintenance/checkout rows that were MOVED to
the keeper. POST /items/undo-merge recreates the source and moves those same
rows back (append-only re-parenting — the collections cascade delete-orphan), so
history is restored, not duplicated. A stale or replayed payload gets a 409,
never a crash; a cross-group payload is refused like any foreign item.
"""
import io

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
       b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00"
       b"\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


def _loc(c, name):
    return c.post("/api/v1/locations", json={"name": name}).get_json()


def _merge(c, keep_id, source_id):
    r = c.post(f"/api/v1/items/{keep_id}/merge", json={"sourceId": source_id})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def test_undo_restores_quantities_placements_labels_and_attachments(auth_client):
    kitchen, garage = _loc(auth_client, "Kitchen"), _loc(auth_client, "Garage")
    lab = auth_client.post("/api/v1/labels", json={"name": "power"}).get_json()
    keep = _item(auth_client, "AA batteries", quantity=6, locationId=kitchen["id"])
    dupe = _item(auth_client, "AA batteries", quantity=4, locationId=garage["id"],
                 minQuantity=2, notes="garage stash")
    auth_client.patch(f"/api/v1/items/{dupe['id']}", json={"labelIds": [lab["id"]]})
    auth_client.post(f"/api/v1/items/{dupe['id']}/attachments",
                     data={"file": (io.BytesIO(PNG), "p.png"), "type": "photo",
                           "name": "p.png"}, content_type="multipart/form-data")

    merged = _merge(auth_client, keep["id"], dupe["id"])
    assert "undo" in merged, "merge response carries no undo payload"

    r = auth_client.post("/api/v1/items/undo-merge", json=merged["undo"])
    assert r.status_code == 201, r.get_data(as_text=True)
    restored = r.get_json()

    # The source is back: quantity from its holding, placement, labels, photo.
    assert restored["name"] == "AA batteries"
    assert restored["quantity"] == 4, "quantity did not travel back"
    assert restored["placementCount"] == 1
    assert restored["location"]["id"] == garage["id"], "placement not restored"
    assert [lb["name"] for lb in restored["labels"]] == ["power"]
    assert len(restored["attachments"]) == 1, "the photo did not travel back"
    assert restored["minQuantity"] == 2
    assert restored["notes"] == "garage stash"

    # ...and the keeper is back to its own numbers.
    got = auth_client.get(f"/api/v1/items/{keep['id']}").get_json()
    assert got["quantity"] == 6, "keeper still holds the source's quantity"
    assert got["placementCount"] == 1
    assert len(got["attachments"]) == 0, "photo duplicated onto the keeper"


def test_a_merged_items_qr_codes_follow_it_and_come_back_on_undo(auth_client):
    """The source's tags cascaded with its row, so a code printed for it scanned as
    nothing after a merge, and an undo couldn't bring it back."""
    keep = _item(auth_client, "Drill")
    dupe = _item(auth_client, "Drill (garage)")
    r = auth_client.post("/api/v1/qr-tags", json={"kind": "item", "targetId": dupe["id"],
                                                  "source": "external", "code": "PRINTED-42"})
    assert r.status_code == 201, r.get_data(as_text=True)

    merged = _merge(auth_client, keep["id"], dupe["id"])

    scan = auth_client.get("/api/v1/qr-tags/resolve/PRINTED-42")
    assert scan.status_code == 200 and scan.get_json()["targetId"] == keep["id"]
    restored = auth_client.post("/api/v1/items/undo-merge", json=merged["undo"]).get_json()
    assert auth_client.get("/api/v1/qr-tags/resolve/PRINTED-42").get_json()["targetId"] == \
        restored["id"]


def test_undo_after_keeper_deleted_is_404(auth_client):
    keep = _item(auth_client, "AA batteries", quantity=6)
    dupe = _item(auth_client, "AA batteries", quantity=4)
    merged = _merge(auth_client, keep["id"], dupe["id"])
    auth_client.delete(f"/api/v1/items/{keep['id']}")

    r = auth_client.post("/api/v1/items/undo-merge", json=merged["undo"])
    assert r.status_code == 404, r.get_data(as_text=True)
    assert "error" in r.get_json()


def test_undo_twice_is_409_not_a_duplicate(auth_client):
    keep = _item(auth_client, "AA batteries", quantity=6)
    dupe = _item(auth_client, "AA batteries", quantity=4)
    merged = _merge(auth_client, keep["id"], dupe["id"])

    assert auth_client.post("/api/v1/items/undo-merge",
                            json=merged["undo"]).status_code == 201
    r = auth_client.post("/api/v1/items/undo-merge", json=merged["undo"])
    assert r.status_code == 409, "a replayed undo minted a duplicate item"


def test_cross_group_undo_payload_refused(auth_client, app):
    keep = _item(auth_client, "AA batteries", quantity=6)
    dupe = _item(auth_client, "AA batteries", quantity=4)
    merged = _merge(auth_client, keep["id"], dupe["id"])

    other = app.test_client()
    other.post("/api/v1/users/register",
               json={"email": "b@b.com", "password": "password", "name": "B"})
    tok = other.post("/api/v1/users/login",
                     json={"email": "b@b.com",
                           "password": "password"}).get_json()["token"]
    other.environ_base["HTTP_AUTHORIZATION"] = tok

    r = other.post("/api/v1/items/undo-merge", json=merged["undo"])
    assert r.status_code == 404, "another household replayed our undo payload"
    # ... and says exactly what a missing keeper says (no existence oracle).
    auth_client.delete(f"/api/v1/items/{merged['undo']['keepId']}")
    gone = auth_client.post("/api/v1/items/undo-merge", json=merged["undo"])
    assert (gone.status_code, gone.get_json()) == (r.status_code, r.get_json())


def test_merge_carries_expiry_and_warranty_dates_and_undo_takes_them_back(auth_client):
    """A keeper with no expiry/warranty date takes the duplicate's (its stock and
    paperwork now live there, so dropping the date would silence an alert); undo
    restores them on the source and clears them off the keeper again."""
    keep = _item(auth_client, "Milk", quantity=1)
    dupe = _item(auth_client, "Milk", quantity=2, expiresOn="2026-12-28",
                 warrantyExpires="2027-06-30")

    merged = _merge(auth_client, keep["id"], dupe["id"])
    assert merged["expiresOn"].startswith("2026-12-28")
    assert merged["warrantyExpires"].startswith("2027-06-30")
    assert merged["undo"]["source"]["expiresOn"] == "2026-12-28"
    assert merged["undo"]["source"]["warrantyExpires"] == "2027-06-30"

    restored = auth_client.post("/api/v1/items/undo-merge", json=merged["undo"]).get_json()
    assert restored["expiresOn"].startswith("2026-12-28")
    assert restored["warrantyExpires"].startswith("2027-06-30")
    got = auth_client.get(f"/api/v1/items/{keep['id']}").get_json()
    assert got["expiresOn"] is None and got["warrantyExpires"] is None


def test_merge_keeps_the_keepers_own_dates(auth_client):
    keep = _item(auth_client, "Milk", quantity=1, expiresOn="2026-12-30",
                 warrantyExpires="2027-01-31")
    dupe = _item(auth_client, "Milk", quantity=2, expiresOn="2026-12-28",
                 warrantyExpires="2027-06-30")

    merged = _merge(auth_client, keep["id"], dupe["id"])
    assert merged["expiresOn"].startswith("2026-12-30")
    assert merged["warrantyExpires"].startswith("2027-01-31")
    assert merged["undo"]["filled"] == {}

    auth_client.post("/api/v1/items/undo-merge", json=merged["undo"])
    got = auth_client.get(f"/api/v1/items/{keep['id']}").get_json()
    assert got["expiresOn"].startswith("2026-12-30"), "undo cleared a date it never filled"


def test_undo_leaves_a_keeper_date_edited_since_the_merge(auth_client):
    keep = _item(auth_client, "Milk", quantity=1)
    dupe = _item(auth_client, "Milk", quantity=2, expiresOn="2026-12-28")
    merged = _merge(auth_client, keep["id"], dupe["id"])
    auth_client.patch(f"/api/v1/items/{keep['id']}", json={"expiresOn": "2027-01-05"})

    auth_client.post("/api/v1/items/undo-merge", json=merged["undo"])

    got = auth_client.get(f"/api/v1/items/{keep['id']}").get_json()
    assert got["expiresOn"].startswith("2027-01-05")

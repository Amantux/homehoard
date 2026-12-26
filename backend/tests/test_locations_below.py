"""GET /locations/<id>/below: items in sub-locations, and what a delete reaches.

Also the vault side of the bin and location pages: with only hidden items in it,
a place must answer exactly as an empty one does."""
from app.api import locations as locations_api
from app.extensions import db
from app.models import Item

from test_locations_perf import _count_queries


def _post(c, path, **body):
    r = c.post(f"/api/v1/{path}", json=body)
    assert r.status_code == 201, r.get_data(as_text=True)
    return r.get_json()["id"]


def _below(c, loc):
    r = c.get(f"/api/v1/locations/{loc}/below")
    assert r.status_code == 200
    return r.get_json()


def _hide(app, *ids):
    with app.app_context():
        for i in ids:
            db.session.get(Item, i).hidden = True
        db.session.commit()


def _garage(c):
    garage = _post(c, "locations", name="Garage")
    bench = _post(c, "locations", name="Workbench", parentId=garage)
    shelf = _post(c, "locations", name="Shelf", parentId=bench)
    crate = _post(c, "bins", name="Crate", locationId=bench)
    return garage, bench, shelf, crate


def test_items_below_are_grouped_by_sub_location_with_path_and_count(auth_client):
    garage, bench, shelf, crate = _garage(auth_client)
    _post(auth_client, "locations", name="Empty nook", parentId=garage)
    other = _post(auth_client, "locations", name="Attic")
    _post(auth_client, "items", name="Ladder", locationId=garage)
    _post(auth_client, "items", name="Drill", locationId=bench, quantity=2)
    _post(auth_client, "items", name="Bits", binId=crate)
    _post(auth_client, "items", name="Glue", locationId=shelf)
    _post(auth_client, "items", name="Coat", locationId=other)

    below = _below(auth_client, garage)

    assert [(g["path"], g["itemCount"], [i["name"] for i in g["items"]]) for g in below["groups"]] == [
        ("Workbench", 2, ["Bits", "Drill"]), ("Workbench › Shelf", 1, ["Glue"])]
    assert below["groups"][0]["items"][1]["quantityHere"] == 2
    assert below["itemCount"] == 3
    assert below["onDelete"] == {"items": 4, "bins": 1, "locations": 3}
    # The location's own list and totals are what they were.
    own = auth_client.get(f"/api/v1/locations/{garage}").get_json()
    assert [i["name"] for i in own["items"]] == ["Ladder"] and own["itemCount"] == 1


def test_an_item_in_two_places_below_is_one_item_on_delete(auth_client):
    garage, bench, shelf, _crate = _garage(auth_client)
    item = _post(auth_client, "items", name="Tape", locationId=bench)
    r = auth_client.post(f"/api/v1/items/{item}/holdings", json={"locationId": shelf, "quantity": 1})
    assert r.status_code in (200, 201), r.get_data(as_text=True)

    below = _below(auth_client, garage)

    assert below["itemCount"] == 2
    assert below["onDelete"]["items"] == 1


def test_the_query_count_does_not_grow(app, auth_client):
    garage, bench, _shelf, crate = _garage(auth_client)

    def queries():
        with _count_queries(app) as n:
            _below(auth_client, garage)
        return n["n"]

    def fill(tag, count):
        for i in range(count):
            _post(auth_client, "items", name=f"{tag}{i}", binId=crate)
            sub = _post(auth_client, "locations", name=f"{tag}{i}", parentId=bench)
            _post(auth_client, "items", name=f"{tag}sub{i}", locationId=sub)

    fill("a", 2)
    few = queries()
    fill("b", 12)
    assert queries() == few


def test_past_the_limit_the_count_is_still_the_full_one(auth_client, monkeypatch):
    monkeypatch.setattr(locations_api, "SUB_ITEM_LIMIT", 2)
    garage, bench, shelf, _crate = _garage(auth_client)
    for n in "abc":
        _post(auth_client, "items", name=n, locationId=bench)
    _post(auth_client, "items", name="d", locationId=shelf)

    below = _below(auth_client, garage)

    assert [(g["itemCount"], len(g["items"])) for g in below["groups"]] == [(3, 2), (1, 0)]
    assert below["itemCount"] == 4


def test_a_parent_cycle_ends(app, auth_client):
    from app.models import Location
    a = _post(auth_client, "locations", name="A")
    b = _post(auth_client, "locations", name="B", parentId=a)
    with app.app_context():
        db.session.get(Location, a).parent_id = b
        db.session.commit()
    assert _below(auth_client, a)["onDelete"]["locations"] == 1


def test_another_household_gets_a_404(app, auth_client):
    garage, *_ = _garage(auth_client)
    c = app.test_client()
    c.post("/api/v1/users/register", json={"email": "o@o.com", "password": "password", "name": "O"})
    token = c.post("/api/v1/users/login",
                   json={"username": "o@o.com", "password": "password"}).get_json()["token"]
    r = c.get(f"/api/v1/locations/{garage}/below", headers={"Authorization": token})
    assert r.status_code == 404


def test_places_with_only_hidden_items_answer_as_empty_ones(app, auth_client):
    """While locked: the same place, before a hidden item goes in and after."""
    garage, bench, _shelf, crate = _garage(auth_client)
    urls = [f"/api/v1/locations/{garage}/below", f"/api/v1/locations/{garage}",
            f"/api/v1/locations/{bench}", f"/api/v1/bins/{crate}", "/api/v1/locations", "/api/v1/bins"]
    empty = [auth_client.get(u).data for u in urls]

    ids = [_post(auth_client, "items", name="Secret A", binId=crate, purchasePrice="999"),
           _post(auth_client, "items", name="Secret B", locationId=bench),
           _post(auth_client, "items", name="Secret C", locationId=garage)]
    assert [auth_client.get(u).data for u in urls] != empty  # the check can see an item
    _hide(app, *ids)

    assert [auth_client.get(u).data for u in urls] == empty

    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    assert auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"}).status_code == 200
    below = _below(auth_client, garage)
    assert below["itemCount"] == 2 and below["onDelete"]["items"] == 3


def test_a_split_item_shows_the_placement_of_the_page(app, auth_client):
    """It showed the bin of its largest placement on every page (#21)."""
    attic = _post(auth_client, "locations", name="Attic")
    loft = _post(auth_client, "locations", name="Attic loft", parentId=attic)
    christmas = _post(auth_client, "bins", name="Christmas", locationId=attic)
    camping = _post(auth_client, "bins", name="Camping gear", locationId=loft)
    bag = _post(auth_client, "items", name="Sleeping bag", binId=christmas, quantity=3)
    assert auth_client.post(f"/api/v1/items/{bag}/holdings",
                            json={"binId": camping, "quantity": 1}).status_code == 201

    def places(items):
        return [(i["bin"]["name"], i["location"]["name"], i["quantityHere"]) for i in items]

    def get(path):
        return auth_client.get(f"/api/v1/{path}").get_json()["items"]
    here, there = ("Christmas", "Attic", 3), ("Camping gear", "Attic loft", 1)
    assert places(get(f"locations/{attic}")) == [here]
    assert places(get(f"locations/{loft}")) == [there]
    assert places(_below(auth_client, attic)["groups"][0]["items"]) == [there]
    assert places(get(f"bins/{camping}")) == [there]


def test_below_costs_the_same_with_more_bins(app, auth_client):
    def count(n):
        top = _post(auth_client, "locations", name="Top")
        for i in range(n):
            sub = _post(auth_client, "locations", name=f"Sub {i}", parentId=top)
            crate = _post(auth_client, "bins", name=f"Crate {i}", locationId=sub)
            _post(auth_client, "items", name=f"Item {i}", binId=crate)
        with _count_queries(app) as queries:
            _below(auth_client, top)
        return queries["n"]
    assert count(2) == count(8)

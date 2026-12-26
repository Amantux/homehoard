"""The Items page search: exact results as before, and near matches (the search
palette's own matcher) only when there are none. Plus the counts beside it."""
import pytest

H = "/api/v1"
PHRASE = "open sesame please"


@pytest.fixture()
def seeded(auth_client):
    c = auth_client
    kids = c.post(f"{H}/labels", json={"name": "Kids"}).get_json()["id"]
    c.post(f"{H}/labels", json={"name": "Unused"})
    ids = {}
    for name, extra in {
        "AA batteries": {"labelIds": [kids], "purchasePrice": 4},
        "Drill": {},
        "Old toy": {"labelIds": [kids], "archived": True},
        "Secret batterys": {"labelIds": [kids]},
    }.items():
        ids[name] = c.post(f"{H}/items", json={"name": name, **extra}).get_json()["id"]
    c.post(f"{H}/vault/passphrase", json={"phrase": PHRASE})
    c.patch(f"{H}/items/{ids['Old toy']}", json={"archived": True})
    c.patch(f"{H}/items/{ids['Secret batterys']}", json={"hidden": True})
    c.post(f"{H}/vault/lock", json={})
    return c


def _items(c, query):
    r = c.get(f"{H}/items?{query}").get_json()
    return [i["name"] for i in r["items"]], r["total"], r["similar"]


def test_near_matches_only_when_the_exact_search_is_empty(seeded):
    assert _items(seeded, "q=batteries&similar=true") == (["AA batteries"], 1, False)
    # "batterys" is exactly the hidden item's word: while locked that must read as
    # no exact match, the same as when the item is not there.
    assert _items(seeded, "q=batterys&similar=true") == (["AA batteries"], 1, True)
    assert _items(seeded, "q=zzz&similar=true") == ([], 0, False)


def test_a_typo_finds_the_same_names_here_as_in_the_palette(seeded):
    for typo, name in (("dirll", "Drill"), ("bateries", "AA batteries")):
        assert _items(seeded, f"q={typo}&similar=true") == ([name], 1, True)
        near = seeded.get(f"{H}/search?near=true&q={typo}").get_json()["near"]
        assert [r["name"] for r in near] == [name]
    # A typo of the hidden item's name finds nothing, and neither does an archived one.
    assert _items(seeded, "q=secrte&similar=true") == ([], 0, False)
    seeded.post(f"{H}/vault/unlock", json={"phrase": PHRASE})
    assert _items(seeded, "q=secrte&similar=true") == (["Secret batterys"], 1, True)


def test_callers_that_do_not_ask_get_the_exact_search(seeded):
    assert _items(seeded, "q=batterys") == ([], 0, False)


def test_unlocked_the_hidden_item_is_an_exact_match(seeded):
    seeded.post(f"{H}/vault/unlock", json={"phrase": PHRASE})
    assert _items(seeded, "q=batterys&similar=true") == (["Secret batterys"], 1, False)


def test_near_matches_never_include_a_hidden_item_and_keep_the_filters(seeded):
    names, _, similar = _items(seeded, "q=secret batteries&similar=true")
    assert (names, similar) == ([], False)
    assert _items(seeded, "q=toys&similar=true") == ([], 0, False)          # archived
    assert _items(seeded, "q=toys&similar=true&includeArchived=true") == (["Old toy"], 1, True)


def test_near_matches_stay_in_the_household(seeded, client):
    client.post(f"{H}/users/register",
                json={"email": "o@o.com", "password": "password", "name": "O"})
    token = client.post(f"{H}/users/login", json={
        "username": "o@o.com", "password": "password"}).get_json()["token"]
    r = client.get(f"{H}/items?q=batterys&similar=true", headers={"Authorization": token})
    assert r.get_json()["total"] == 0
    r = client.get(f"{H}/labels", headers={"Authorization": token})
    assert r.get_json() == []


def test_label_counts_match_the_list_the_label_opens(seeded):
    def counts():
        return {lbl["name"]: lbl["itemCount"] for lbl in seeded.get(f"{H}/labels").get_json()}
    assert counts() == {"Kids": 1, "Unused": 0}
    seeded.post(f"{H}/vault/unlock", json={"phrase": PHRASE})
    assert counts() == {"Kids": 2, "Unused": 0}


def test_items_without_value_matches_the_missing_value_list(seeded):
    def both():
        return (seeded.get(f"{H}/groups/statistics").get_json()["itemsWithoutValue"],
                _items(seeded, "missing=value")[1])
    assert both() == (1, 1)
    seeded.post(f"{H}/vault/unlock", json={"phrase": PHRASE})
    assert both() == (2, 2)


def test_a_location_filter_can_include_what_is_below_it(auth_client):
    H = "/api/v1"
    post = lambda p, **b: auth_client.post(H + p, json=b).get_json()["id"]  # noqa: E731
    garage = post("/locations", name="Garage")
    bench = post("/locations", name="Workbench", parentId=garage)
    attic = post("/locations", name="Attic")
    post("/items", name="Ladder", locationId=garage)
    post("/items", name="Drill", locationId=bench)
    split = post("/items", name="Rope", locationId=attic, quantity=5)
    auth_client.post(f"{H}/items/{split}/holdings", json={"locationId": bench, "quantity": 1})
    post("/items", name="Suitcase", locationId=attic)

    def names(query):
        return sorted(i["name"] for i in auth_client.get(f"{H}/items?locations={garage}{query}").get_json()["items"])
    assert names("") == ["Ladder"]  # other callers: unchanged
    assert names("&includeSubLocations=true") == ["Drill", "Ladder", "Rope"]

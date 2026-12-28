"""consume_item through the real REST app: the MCP mirror of the one-tap
"used N". The tool copies no validation rule — it resolves the item and POSTs
/items/<id>/consume, so the endpoint's own 422/409 surface as the tool's error
text and the rules live in exactly one place (api/items.py)."""
import asyncio

import httpx
import pytest

import mcp_server
from app.integration_token import ensure_integration_token


@pytest.fixture()
def rest(app, monkeypatch):
    client = httpx.Client(transport=httpx.WSGITransport(app=app),
                          base_url="http://hh.test/api/v1",
                          headers={"Authorization": f"Bearer {ensure_integration_token(app)}"})
    monkeypatch.setattr(mcp_server, "_HTTP", client)
    monkeypatch.setattr(mcp_server, "_BARE_TOKEN", "")
    yield client
    client.close()


def _make(rest, path, **body):
    r = rest.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _item(rest, name, **body):
    return _make(rest, "/items", name=name, **body)


def _qty(rest, item):
    return rest.get(f"/items/{item['id']}").json()["quantity"]


def _reply(tool, /, **args):
    blocks = asyncio.run(mcp_server.mcp.call_tool(tool, args))
    assert len(blocks) == 1, blocks
    return blocks[0].text


def test_consume_item_decrements_the_stock(rest):
    item = _item(rest, "Rice", quantity=5)
    assert _reply("consume_item", name="Rice", quantity=2) == "Used 2 Rice (3 left)."
    assert _qty(rest, item) == 3
    # "Used it up": the last of it is allowed, and the next use is refused.
    assert _reply("consume_item", name="Rice", quantity=3) == "Used 3 Rice (0 left)."
    assert _qty(rest, item) == 0
    with pytest.raises(Exception) as info:
        _reply("consume_item", name="Rice", quantity=1)
    assert "422" in str(info.value)


@pytest.mark.parametrize("quantity", [0, -1, 1.1234, 1e12])
def test_a_garbage_quantity_surfaces_the_endpoints_422(rest, quantity):
    item = _item(rest, "Rice", quantity=5)
    with pytest.raises(Exception) as info:
        _reply("consume_item", name="Rice", quantity=quantity)
    text = str(info.value)
    assert "422" in text
    # HH-24: a tool error carries the curated status, never the internal URL.
    for leak in ("127.0.0.1", "hh.test", "/api/v1", "http://"):
        assert leak not in text
    assert _qty(rest, item) == 5  # refused, nothing changed


def test_an_item_in_several_places_surfaces_the_409(rest):
    ids = [_make(rest, "/locations", name=n)["id"] for n in ("Kitchen", "Garage")]
    item = _item(rest, "Olive oil", quantity=2, locationId=ids[0])
    _make(rest, f"/items/{item['id']}/holdings", locationId=ids[1], quantity=1)
    with pytest.raises(Exception) as info:
        _reply("consume_item", name="Olive oil", quantity=1)
    assert "409" in str(info.value)
    assert _qty(rest, item) == 3  # the total across both places, untouched
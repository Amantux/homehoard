import asyncio


def test_mcp_tools_registered():
    import mcp_server

    tools = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    for expected in (
        "where_is",
        "search_inventory",
        "get_item",
        "get_bin_contents",
        "get_location_contents",
        "list_checkouts",
        "check_out_item",
        "check_in_item",
        "update_item",
        "move_item",
        "set_checkout_details",
        "inventory_statistics",
        "suggest_placement",
        "inventory_value",
        "warranties_expiring",
        "items_expiring",
        "maintenance_due",
        "describe_item",
    ):
        assert expected in tools
    # Adding and deleting items are intentionally NOT exposed to Home Assistant.
    assert "create_item" not in tools
    assert "delete_item" not in tools


def test_items_expiring_is_a_thin_read_only_wrapper(monkeypatch):
    """Reads the HA summary's expiringSoon rows (REST owns the policy) and is on
    the read-only allowlist, so a read key may ask what is about to go off."""
    import mcp_server

    rows = [{"id": "a", "name": "Milk", "expires": "2026-12-20", "expired": False}]
    seen = []
    monkeypatch.setattr(mcp_server, "_get",
                        lambda path, params=None: seen.append(path) or {"expiringSoon": {"items": rows}})
    assert mcp_server.items_expiring() == rows
    assert seen == ["/ha/summary"]
    assert "items_expiring" in mcp_server.READ_TOOLS

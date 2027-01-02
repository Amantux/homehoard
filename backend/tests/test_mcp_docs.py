"""The MCP tool docs are generated from the tool registry and cannot drift.

README.md advertised "13" inventory tools while the server registered 25.
tools/gen_mcp_docs.py now renders docs/mcp-tools.md and the tool lists in
docs/wiki and homehoard/DOCS.md from the registry; these fail when they differ.
"""
import importlib.util
import os
import re

import pytest

import mcp_server

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def _domain_names():
    return {n for n, m in mcp_server.TOOL_CATALOG.items()
            if m.group != mcp_server.DEBUG_GROUP}


@pytest.fixture(scope="module")
def gen():
    path = os.path.join(ROOT, "tools", "gen_mcp_docs.py")
    spec = importlib.util.spec_from_file_location("gen_mcp_docs", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generated_docs_match_the_registry(gen):
    assert gen.drifted() == [], "run: python3 tools/gen_mcp_docs.py"


def test_docs_list_every_tool_and_nothing_else(gen):
    with open(os.path.join(ROOT, gen.REFERENCE), encoding="utf-8") as fh:
        reference = fh.read()
    rows = re.findall(r"^\| `([a-z_]+)` \|", reference, flags=re.M)
    assert sorted(rows) == sorted(_domain_names())
    for rel in gen.EMBEDDED_IN:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            text = fh.read()
        block = text[text.index(gen.START):text.index(gen.END)]
        assert sorted(re.findall(r"`([a-z_]+)`", block)) == sorted(_domain_names()), rel


def test_no_doc_states_a_stale_tool_count():
    """README said "13" inventory tools for twelve releases after it stopped
    being true. Any "<n> MCP/inventory tools" in the docs must be the real n.
    (The changelogs are history and are left alone.)"""
    paths = [os.path.join(ROOT, "README.md"), os.path.join(ROOT, "homehoard", "DOCS.md")]
    for base, _dirs, files in os.walk(os.path.join(ROOT, "docs")):
        # Dated reports are a record of their day (and count other tool sets).
        paths += [os.path.join(base, f) for f in files if f.endswith(".md")
                  and not f.lower().startswith(("security-audit-", "security-review"))]
    real = len(_domain_names())
    pattern = re.compile(r"\*{0,2}(\d+)\*{0,2}\s+(?:MCP|inventory)?\s*tools\b")
    seen = 0
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            for count in pattern.findall(fh.read()):
                seen += 1
                assert int(count) == real, (path, count)
    assert seen >= 4  # README, the wiki page, DOCS.md and the reference

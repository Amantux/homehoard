"""Visible severity labels for the shipped HomeHoard Lovelace card.

The card (``custom_components/homehoard/homehoard-card.js``) is a dependency-free
vanilla JS custom element -- no ES modules, no build step -- so its rendered
output is pinned here at the source level:

* the plain-language severity mapping stays inlined (the card must stay
  dependency-free, so it cannot import the frontend util module),
* every colored status renders a visible text label through that mapping, and
* the colored chips keep their color classes,
* the status is mirrored into a polite live region (visually hidden) so screen
  readers announce it -- the dot is otherwise color-only.
"""

from pathlib import Path

CARD_PATH = (
    Path(__file__).resolve().parents[3] / "custom_components" / "homehoard" / "homehoard-card.js"
)


def _card_source() -> str:
    return CARD_PATH.read_text(encoding="utf-8")


def test_card_keeps_colored_chip_classes() -> None:
    """Colored chips/dots keep their color classes -- color is not the only signal."""
    src = _card_source()
    # The warning badge (overdue) and the online dot keep their color classes.
    assert ".badge.warn" in src
    assert ".dot.on" in src


def test_card_renders_visible_severity_labels() -> None:
    """Status text is a visible plain-language label, not a bare token / color-only."""
    src = _card_source()
    # The dependency-free plain-language severity mapping + lookup are inlined.
    assert "const SEVERITY_LABELS" in src
    assert "function severityLabel" in src
    # The colored overdue badge renders the mapped plain-language label as text.
    assert 'class="badge warn">${severityLabel("overdue")}' in src
    # The online dot renders a visible label span beside the colored dot.
    assert 'id="dot_label"' in src


def test_card_announces_status_via_polite_live_region() -> None:
    """The colored dot is not spoken on its own: a polite live region carries it."""
    src = _card_source()
    # The visually hidden polite live region exists in the built DOM.
    assert 'id="live_status"' in src
    assert 'aria-live="polite"' in src
    assert ".visually-hidden" in src
    # The update path fills the region with the spoken status, once it changes.
    assert "live.textContent = statusLine" in src
    assert "live.textContent !== statusLine" in src


def _bare_interpolations(code: str) -> list[str]:
    """Return every ``${...}`` in template literals of ``code`` that is not an
    escaped value, recursing into templates nested in other interpolations."""
    bare: list[str] = []

    def skip_template(text: str, i: int, record: bool = True) -> int:
        """``text[i]`` is an opening backtick; scan it, return index after it."""
        i += 1
        while i < len(text):
            ch = text[i]
            if ch == "\\":
                i += 2
            elif ch == "`":
                return i + 1
            elif text.startswith("${", i):
                depth, j = 1, i + 2
                while j < len(text) and depth:
                    if text[j] == "`":
                        j = skip_template(text, j, record=False)
                        continue
                    depth += {"{": 1, "}": -1}.get(text[j], 0)
                    j += 1
                expr = text[i + 2: j - 1].strip()
                if not record:
                    pass
                elif "`" in expr:
                    # Conditional / map-join wrapper: judge the templates inside.
                    bare.extend(_bare_interpolations(expr))
                elif not expr.startswith(("this._esc(", "severityLabel(")):
                    bare.append(expr)
                i = j
            else:
                i += 1
        return i

    i = 0
    while i < len(code):
        i = skip_template(code, i) if code[i] == "`" else i + 1
    return bare


def test_bare_interpolation_scanner_recurses_into_nested_templates() -> None:
    """Mutation check: an unescaped value inside a conditional template is found."""
    ok = '`<li>${i.to ? `<span>${this._esc(i.to)}</span>` : ""}</li>`'
    bad = '`<li>${i.to ? `<span>${i.to}</span>` : ""}</li>`'
    deep = '`${a ? `${b ? `${c}` : ""}` : ""}`'
    assert _bare_interpolations(ok) == []
    assert _bare_interpolations(bad) == ["i.to"]
    assert _bare_interpolations(deep) == ["c"]


def test_card_escapes_every_value_interpolated_into_inner_html() -> None:
    """HH-22: values written via innerHTML (tiles, counts) go through ``_esc``.

    Every ``${...}`` inside the ``_update`` rendering, including those nested in
    conditional templates, must be an escaped value or a constant label from
    ``severityLabel`` -- never a bare variable such as ``${v}`` or ``${i.to}``.
    """
    src = _card_source()
    body = src[src.index("  _update() {"): src.index("  _fmtValue(")]
    bare = _bare_interpolations(body)
    assert bare == [], f"unescaped interpolations in innerHTML: {bare}"
    assert "'\\''" not in src and "&#39;" in src  # quote escaping for attribute safety

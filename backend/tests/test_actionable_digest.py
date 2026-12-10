"""The notifier digest is actionable: it names what to do AND links where to do it.

Rules pinned here:
* tap-through links appear only when PUBLIC_URL is configured (the server can't
  know its browser-facing URL under ingress otherwise), and use hash routes.

The hidden-item and shape guarantees that used to be pinned here live once in
test_attention_agreement.py, which feeds one household through the digest,
/ha/summary and the MCP tools together — a cross-surface agreement test
subsumes per-surface copies of the same assertion (and checks more contexts:
dispatch runs the digest inside an unlocked request, which the old direct-call
tests could not).
"""
from app.extensions import db
from app.models import Group
from app.services.alerts import alert_digest


def _gid(app):
    with app.app_context():
        return db.session.query(Group).first().id


def test_digest_includes_low_consumables_with_amounts(auth_client, app, make_item):
    make_item("AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    gid = _gid(app)

    with app.app_context():
        digest = alert_digest(gid)

    assert digest["isEmpty"] is False
    assert "AA batteries" in digest["text"]
    assert "11" in digest["text"], "no suggested amount — not actionable"
    assert digest["counts"]["restock"] == 1


def test_links_appear_only_when_public_url_is_set(auth_client, app, make_item):
    make_item("AA batteries", quantity=1, minQuantity=4)
    gid = _gid(app)

    with app.app_context():
        plain = alert_digest(gid)
        app.config["PUBLIC_URL"] = "https://ha.example/api/hassio_ingress/tok"
        linked = alert_digest(gid)
        app.config["PUBLIC_URL"] = ""

    assert "https://" not in plain["text"], "invented a link with no base URL"
    assert "https://ha.example/api/hassio_ingress/tok/#/restock" in linked["text"]
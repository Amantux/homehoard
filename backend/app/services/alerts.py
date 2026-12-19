"""The household alert digest — overdue lends, checkouts due back soon,
warranties expiring soon, overdue maintenance. One definition, consumed by the
HA summary sensor and the notifier dispatch so the two never disagree about
what counts as an alert.

Each attention rule is declared exactly once, as an ``AttentionRule`` entry in
``ATTENTION_RULES``: the canonical rows it reads (``rows_fn`` — the superset
every surface projects from), what counts as an alert today (``select_fn``,
built on the one window/overdue comparison below), and how the digest renders
it (``title``, ``cap``, ``name_fn``, ``link``). ``alert_digest`` is a loop over
that table; no rule's window, cap or visibility is re-declared anywhere else.
"""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.orm import joinedload

from ..extensions import db
from ..models import Item, MaintenanceEntry
from . import vault
from ..timeutil import as_utc, to_local, utcnow

# Warranties within this window are "expiring soon" for alerting purposes.
WARRANTY_SOON_DAYS = 30

# Checkouts due back within this window (inclusive of today and day N) are
# "due soon": nudge the borrower or extend the date before it goes overdue.
CHECKOUT_DUE_SOON_DAYS = 3


# ---- the date semantics, in one place ---------------------------------------

def local_today(now):
    """The household's calendar "today" for an instant; ``None`` means now.

    Warranty/maintenance/checkout-due dates are calendar dates (stored as UTC
    midnight), so they compare by .date() against the household's local "today"
    — the day rolls over at local midnight, not UTC's. Never shift the stored
    value.
    """
    return to_local(as_utc(now) or utcnow()).date()


def in_window(today, day, days):
    """The inclusive alert window: today <= day <= today + days."""
    return today <= day <= today + timedelta(days=days)


def is_overdue(today, day):
    """Past due: strictly before today. A date landing ON today is due today,
    not overdue."""
    return day < today


def active_warranty_items(group_id):
    """Items with a future warranty expiry (excludes lifetime + sold)."""
    return (
        vault.never_hidden(db.session.query(Item))
        .filter(
            Item.group_id == group_id,
            Item.sold_date.is_(None),
            Item.lifetime_warranty.is_(False),
            Item.warranty_expires.isnot(None),
        )
        .all()
    )


def open_maintenance(group_id):
    """Scheduled, not-yet-completed maintenance entries for the items the group
    still keeps: nobody services what they sold or archived."""
    return (
        vault.never_hidden(db.session.query(MaintenanceEntry)
                           .join(Item, Item.id == MaintenanceEntry.item_id))
        .options(joinedload(MaintenanceEntry.item))  # digest reads m.item.name
        .filter(
            Item.group_id == group_id,
            Item.archived.is_(False),
            Item.sold_date.is_(None),
            MaintenanceEntry.completed_date.is_(None),
            MaintenanceEntry.scheduled_date.isnot(None),
        )
        .all()
    )


# ---- canonical rows: the superset every surface projects from ----------------

def _checkout_rows(group_id, today):
    """Every never-hidden checked-out item, flagged overdue.

    never_hidden, like every other rule: the digest's names ride push
    notifications out of the house, and they outlive the sender's session.
    """
    items = (
        vault.never_hidden(db.session.query(Item))
        .filter(Item.group_id == group_id, Item.checked_out.is_(True))
        .all()
    )
    return [
        {
            "id": i.id,
            "name": i.name,
            "to": i.checked_out_to,
            "checkout_due": i.checkout_due,
            "overdue": bool(i.checkout_due)
                       and is_overdue(today, i.checkout_due.date()),
        }
        for i in items
    ]


def _warranty_rows(group_id, today):
    """Active warranties (never-hidden, kept, not lifetime), soonest first."""
    return [
        {"id": i.id, "name": i.name, "warranty_expires": i.warranty_expires}
        for i in sorted(active_warranty_items(group_id),
                        key=lambda i: i.warranty_expires)
    ]


def _maintenance_rows(group_id, today):
    """Open maintenance entries, soonest first, each flagged overdue."""
    return [
        {
            "id": m.id,
            "name": m.name,
            "item_id": m.item_id,
            "item_name": m.item.name if m.item else None,
            "scheduled": m.scheduled_date,
            "overdue": is_overdue(today, m.scheduled_date.date()),
        }
        for m in sorted(open_maintenance(group_id),
                        key=lambda m: m.scheduled_date)
    ]


def _restock_rows(group_id, today):
    """Low consumables, lowest on hand first — the restock service's own order.

    include_hidden=False, NOT the default: the dispatcher runs inside a
    request, and if that session happened to be vault-unlocked the default
    visibility would put a hidden consumable's NAME on someone's phone. A
    notification outlives the session; never-hidden, like everything above.
    """
    from .restock import restock_suggestions
    return restock_suggestions(group_id, include_hidden=False)


# ---- selection: what counts as an alert today --------------------------------

def _overdue_only(rows, today):
    return [r for r in rows if r["overdue"]]


def _checkout_due_soon(rows, today):
    """Checkouts due back within the nudge window, soonest first.

    The window starts today — a checkout due today nudges, it is not overdue —
    and runs through day CHECKOUT_DUE_SOON_DAYS inclusive, so it is disjoint
    from _overdue_only by construction. Sorted by due date: the digest's text
    line and rows section mirror that order.
    """
    due_soon = [r for r in rows
                if r["checkout_due"]
                and in_window(today, r["checkout_due"].date(), CHECKOUT_DUE_SOON_DAYS)]
    return sorted(due_soon, key=lambda r: r["checkout_due"])


def _warranty_soon(rows, today):
    return [r for r in rows
            if in_window(today, r["warranty_expires"].date(), WARRANTY_SOON_DAYS)]


def _all_rows(rows, today):
    return rows


@dataclass(frozen=True)
class AttentionRule:
    """One attention rule, declared once.

    The scalar fields are the rule's data; the ``*_fn`` callables are its
    behaviour. ``rows_fn(group_id, today)`` returns the canonical rows — the
    superset every surface projects from, already in the order surfaces read
    them. ``select_fn(rows, today)`` picks the rows that count as an alert.
    ``name_fn``/``project_fn`` render a row into the digest's text line and
    into its rows section (``project_fn`` is None for rules the digest counts
    but does not list). The text line shows at most ``cap`` names; the section
    carries at most ``section_cap`` rows (``None``: every flagged row).
    ``link`` is the tap-through hash route, rendered only when PUBLIC_URL is
    set.
    """

    key: str                                # digest counts/rows key
    title: str                              # digest text-line title
    visibility: str                         # "never_hidden": session-proof, all rules
    window_days: int | None                 # inclusive alert window from today
    extended_window_days: int | None        # longer window, /ha/summary only
    cap: int                                # names per digest text line
    rows_fn: Callable[[int, date], list[dict]]
    select_fn: Callable[[list[dict], date], list[dict]]
    name_fn: Callable[[dict], str]
    project_fn: Callable[[dict], dict] | None
    link: str | None
    end: str = "."                          # punctuation after the name list
    section_cap: int | None = None          # rows per digest section; None = all


# Table order is the digest's text-line order.
ATTENTION_RULES: tuple[AttentionRule, ...] = (
    AttentionRule(
        key="overdueCheckouts",
        title="Overdue for return",
        visibility="never_hidden",
        window_days=None,
        extended_window_days=None,
        cap=10,
        rows_fn=_checkout_rows,
        select_fn=_overdue_only,
        name_fn=lambda r: r["name"] + (f" (to {r['to']})" if r["to"] else ""),
        project_fn=lambda r: {"id": r["id"], "name": r["name"], "to": r["to"]},
        link="/checkouts",
    ),
    AttentionRule(
        key="checkoutDueSoon",
        title=f"Due back within {CHECKOUT_DUE_SOON_DAYS} days",
        visibility="never_hidden",
        window_days=CHECKOUT_DUE_SOON_DAYS,
        extended_window_days=None,
        cap=10,
        rows_fn=_checkout_rows,
        select_fn=_checkout_due_soon,
        name_fn=lambda r: r["name"] + (f" (to {r['to']})" if r["to"] else ""),
        project_fn=lambda r: {"id": r["id"], "name": r["name"], "to": r["to"],
                              "due": r["checkout_due"].date().isoformat()},
        link="/checkouts",
        # The section mirrors the text line's 10 names (the sibling sections
        # are uncapped on purpose — they are the actionable lists, this is the
        # heads-up that something is due back before it is overdue).
        section_cap=10,
    ),
    AttentionRule(
        key="restock",
        title="Running low",
        visibility="never_hidden",
        window_days=None,
        extended_window_days=None,
        cap=10,
        rows_fn=_restock_rows,
        select_fn=_all_rows,
        name_fn=lambda r: f"{r['name']} (buy {r['suggestedQuantity']:g})",
        # The digest counts restock but carries no rows section for it.
        project_fn=None,
        link="/restock",
    ),
    AttentionRule(
        key="warrantyExpiringSoon",
        title=f"Warranty expiring within {WARRANTY_SOON_DAYS} days",
        visibility="never_hidden",
        window_days=WARRANTY_SOON_DAYS,
        extended_window_days=90,  # /ha/summary days90/items only
        cap=10,
        rows_fn=_warranty_rows,
        select_fn=_warranty_soon,
        name_fn=lambda r: f"{r['name']} — {r['warranty_expires'].date().isoformat()}",
        project_fn=lambda r: {"id": r["id"], "name": r["name"],
                              "expires": r["warranty_expires"].date().isoformat()},
        link=None,
        end="",
    ),
    AttentionRule(
        key="maintenanceOverdue",
        title="Maintenance overdue",
        visibility="never_hidden",
        window_days=None,
        extended_window_days=30,  # /ha/summary upcoming30 only
        cap=10,
        rows_fn=_maintenance_rows,
        select_fn=_overdue_only,
        name_fn=lambda r: r["name"] + (f" [{r['item_name']}]"
                                       if r["item_name"] is not None else ""),
        project_fn=lambda r: {"id": r["id"], "name": r["name"],
                              "itemId": r["item_id"],
                              "scheduled": r["scheduled"].date().isoformat()},
        link="/maintenance",
    ),
)


def alert_digest(group_id, now=None):
    """Structured digest plus a plain-text summary for a notification body.

    One loop over ATTENTION_RULES: counts and the rows sections key off each
    rule, text lines follow the table in order — names capped at ``rule.cap``,
    sections at ``rule.section_cap``, tap-through links only when PUBLIC_URL
    is set. `now` is injectable for testing. `isEmpty` is True when nothing
    needs attention, so a caller can skip sending a "nothing to report"
    message."""
    today = local_today(now)

    # Tap-through links make the digest actionable — but only when the operator
    # told us the browser-facing URL (PUBLIC_URL): under ingress the server
    # cannot derive it, and a wrong guess is a broken link on a phone.
    from flask import current_app, has_app_context
    base = ""
    if has_app_context():
        base = (current_app.config.get("PUBLIC_URL") or "").rstrip("/")

    def _link(path):
        return f" {base}/#{path}" if base else ""

    counts: dict[str, int] = {}
    sections: dict[str, list] = {}
    lines = []
    for rule in ATTENTION_RULES:
        flagged = rule.select_fn(rule.rows_fn(group_id, today), today)
        counts[rule.key] = len(flagged)
        if rule.project_fn is not None:
            shown = flagged if rule.section_cap is None else flagged[:rule.section_cap]
            sections[rule.key] = [rule.project_fn(r) for r in shown]
        if flagged:
            names = ", ".join(rule.name_fn(r) for r in flagged[:rule.cap])
            line = f"{rule.title} ({len(flagged)}): {names}{rule.end}"
            if rule.link:
                line += _link(rule.link)
            lines.append(line)

    return {
        "counts": counts,
        **sections,
        "isEmpty": not any(counts.values()),
        "text": "\n".join(lines) if lines else "No HomeHoard alerts.",
    }
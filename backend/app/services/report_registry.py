"""The report registry — the one producer of report rows and the integrity gate.

Every report and digest surface (the alerts digest, the inventory report, and
whatever comes next) renders the same typed row instead of hand-rolling its own
shape:

* ``ActionableRow`` — one actionable entry: the shared, versioned
  :class:`~app.services.report_row.ReportRow` contract (schema_version / kind /
  label / value) plus the presentation fields every surface renders (status
  label and tone, reason, action link). The contract itself is defined once,
  in ``services/report_row`` — the registry consumes it, it never redefines it.
* ``validate_report_row`` — the integrity gate: a row's contract must pass the
  shared validator, and its ``item_ref`` must resolve to a real subject of the
  household before it is rendered or sent.
* ``serialize_report_row`` — the JSON-ready dict both sides agree on.

A row's ``item_ref`` names what it is about, prefixed by kind: ``item:<id>`` for
an inventory item, ``maintenance:<id>`` for a maintenance entry.
"""
from dataclasses import dataclass
from typing import Any, Callable

from ..models import Item, MaintenanceEntry
from ..timeutil import as_utc, utcnow
from .report_dates import is_expiring, today_local
from .report_row import SCHEMA_VERSION, ReportRow, ReportRowError

# Warranties within this window of the expiry date are "expiring" for report
# purposes. (The alert digest applies its own shorter window — services/alerts.)
_EXPIRING_SOON_DAYS = 60

_STATUS_LABELS = {
    "lifetime": "Lifetime",
    "active": "Active",
    "expiring": "Expiring soon",
    "expired": "Expired",
    "none": "—",
}

# Plain-language tone for a warranty status: 'ok' healthy, 'warn' watch,
# 'bad' past due. Derived here so every report surface renders one tone.
_STATUS_TONES = {
    "lifetime": "ok",
    "active": "ok",
    "expiring": "warn",
    "expired": "bad",
    "none": "ok",
}


@dataclass
class ActionableRow:
    """One actionable report/digest entry.

    The contract half is the shared, versioned :class:`ReportRow` from
    :mod:`app.services.report_row` — there is deliberately no second row
    contract here. The presentation half (status label and tone, reason,
    action link) and the integrity half (``item_ref``) are what every surface
    renders and what the registry's gate resolves.

    ``status_tone`` is the plain-language tone ('ok' / 'warn' / 'bad');
    consumers render from the field rather than re-deriving presentation per
    surface.
    """

    contract: ReportRow
    item_ref: str
    status_label: str
    status_tone: str
    reason: str
    action_url: str = ""

    @property
    def title(self) -> str:
        """The row's label — the shared contract owns the name."""
        return self.contract.label


def _contract(kind: str, label: str, value: float) -> ReportRow:
    """Build a row's contract half through the shared module's own validator.

    The row is checked against :data:`SCHEMA_VERSION` at build time, so a
    malformed row fails loudly here instead of at render time.
    """
    return ReportRow.from_dict({
        "schema_version": SCHEMA_VERSION,
        "kind": kind,
        "label": label,
        "value": value,
    })


def _item_value(item: Item) -> float:
    """The documented value of an item (purchase price × quantity) — the worth
    the household gets out of the row, the same figure the report boundary
    validates."""
    from ..services import money  # local: money is a service peer
    return money.out(money.line_total(item.purchase_price, item.quantity))


def serialize_report_row(row: ActionableRow) -> dict:
    """The JSON-ready dict for a row — the wire shape of the registry contract."""
    return {
        "item_ref": row.item_ref,
        "title": row.title,
        "status_label": row.status_label,
        "status_tone": row.status_tone,
        "reason": row.reason,
        "action_url": row.action_url,
    }


def validate_report_row(
    row: ActionableRow,
    resolver: Callable[[str], Any] = None,
    *,
    group_id: str | None = None,
    db: Any = None,
) -> ActionableRow:
    """Validate a report row before it is rendered or sent.

    Two gates, both loud. First the shared contract gate: the row's versioned
    payload must pass :meth:`ReportRow.from_dict` — the one validator for every
    row, wherever the row came from. Then the integrity gate: the row's
    ``item_ref`` must resolve to a real subject of the household. ``resolver``
    lets a caller that already holds the queried rows supply its own lookup;
    without one the row is checked via ``group_id`` + ``db`` (the same standard
    session lookups every service uses).

    Raises ``ValueError`` — the shared :class:`ReportRowError` for a malformed
    contract — when the row fails: a report that points at a deleted or unknown
    item is a bug, not a row to render.
    """
    # The shared contract gate: re-run the row's payload through the module that
    # owns the contract, so a hand-built or corrupted row fails here instead of
    # rendering wrong.
    ReportRow.from_dict(row.contract.to_dict())
    ref = row.item_ref
    if resolver is not None:
        resolved = resolver(ref)
    else:
        resolved = _lookup(ref, group_id=group_id, db=db)
    if resolved is None:
        raise ValueError(
            f"report row item_ref does not resolve to a real item: {ref!r}"
        )
    return row


def _lookup(item_ref: str, *, group_id: str | None = None, db: Any = None):
    """Resolve an item_ref ('item:<id>' / 'maintenance:<id>') within a group."""
    kind, _, rid = item_ref.partition(":")
    if kind == "item" and rid:
        q = db.session.query(Item).filter(Item.id == rid)
        if group_id is not None:
            q = q.filter(Item.group_id == group_id)
        return q.first()
    if kind == "maintenance" and rid:
        entry = db.session.get(MaintenanceEntry, rid)
        if entry is None:
            return None
        # An entry whose item was deleted still resolves: the entry is the row's
        # subject, and the missing item is an integrity finding the digest flags
        # as an orphan — not a resolution failure. (services/alerts surfaces it;
        # nothing here repairs or hides the dangling reference.)
        if group_id is not None and entry.item is not None and (
            entry.item.group_id != group_id
        ):
            return None
        return entry
    return None


def warranty_status(item: Item, now) -> str:
    """One of: lifetime, active, expiring, expired, none — the row's status source."""
    if item.lifetime_warranty:
        return "lifetime"
    if not item.warranty_expires:
        return "none"
    if as_utc(item.warranty_expires) < now:
        return "expired"
    # Warranty dates are calendar days (stored as UTC midnight), so the
    # "expiring soon" window compares the stored day against the household's
    # local today — the same rule the alert digest applies, through the shared
    # date helper, so report and notification never fall over two different
    # days. The stored value is never shifted.
    today = today_local(None, now=now)
    if is_expiring(item.warranty_expires.date(), _EXPIRING_SOON_DAYS, today):
        return "expiring"
    return "active"


def build_item_row(item: Item, *, now=None, action_url: str = "") -> ActionableRow:
    """Build the actionable report row for one inventory item.

    The registry is the only producer of rows: a surface hands over the item and
    gets an ActionableRow back instead of hand-rolling its own row dict. The
    row's contract half is validated against the shared schema at build time;
    the ``item_ref`` names the item the row is about (`item:<id>`), which is
    what the registry's validator resolves later.
    """
    now = as_utc(now) or utcnow()
    status = warranty_status(item, now)
    return ActionableRow(
        contract=_contract("item", item.name, _item_value(item)),
        item_ref=f"item:{item.id}",
        status_label=_STATUS_LABELS.get(status, status),
        status_tone=_STATUS_TONES.get(status, "ok"),
        reason=_status_reason(item, status),
        action_url=action_url,
    )


def serialize_item_row(row: ActionableRow, item: Item, *, now) -> dict:
    """Map a registry-built row back onto the inventory row keys.

    The inventory report's item-row shape (valuation + warranty fields) is owned
    here as well, so reports.py only calls into the registry and never builds the
    row dict itself. The row's contract fields ride along on the row, so report
    consumers render from the row contract rather than re-deriving a label or a
    link per surface.
    """
    from ..schemas.serializers import iso, num  # local: schemas imports services
    from ..services import money

    out = {
        "id": item.id,
        "name": row.title,
        "location": item.location.name if item.location else "",
        "labels": [lbl.name for lbl in item.labels],
        "serialNumber": item.serial_number or "",
        "purchaseFrom": item.purchase_from or "",
        "purchaseDate": iso(item.purchase_date),
        "purchasePrice": money.out(item.purchase_price) or 0,
        "quantity": num(item.quantity) or 1,
        "lineValue": _item_value(item),
        "insured": bool(item.insured),
        "warrantyStatus": warranty_status(item, now),
        "imageId": next((a.document_id for a in item.attachments if a.primary), None),
    }
    # The row's contract fields ride along on the inventory row as well: the SPA
    # renders report rows from these fields instead of re-deriving a label or a
    # link per surface. The valuation keys above stay for the CSV / insurance doc.
    out.update(serialize_report_row(row))
    return out


def build_checkout_overdue_row(item: Item, *, action_url: str = "") -> ActionableRow:
    """Overdue lend: the item went out and its due date has passed.

    The report registry is the only producer of rows, so the digest's
    ``overdueCheckouts`` kind gets its row here rather than in the alert service.
    The operator acts from the item's own page, which carries the check-out flow.
    """
    due = item.checkout_due.date().isoformat() if item.checkout_due else ""
    reason = f"Was due back before {due}."
    if item.checked_out_to:
        reason = f"{reason} (to {item.checked_out_to})"
    return ActionableRow(
        contract=_contract("checkout", item.name, _item_value(item)),
        item_ref=f"item:{item.id}",
        status_label="Overdue for return",
        status_tone="bad",
        reason=reason,
        action_url=action_url,
    )


def build_warranty_soon_row(item: Item, *, action_url: str = "") -> ActionableRow:
    """Warranty expiring within the alert window — still covered, lapsing soon."""
    expires = item.warranty_expires.date().isoformat() if item.warranty_expires else ""
    return ActionableRow(
        contract=_contract("warranty", item.name, _item_value(item)),
        item_ref=f"item:{item.id}",
        status_label=_STATUS_LABELS["expiring"],
        status_tone=_STATUS_TONES["expiring"],
        reason=f"Warranty expires {expires}.",
        action_url=action_url,
    )


def build_maintenance_overdue_row(entry: MaintenanceEntry, *, action_url: str = "") -> ActionableRow:
    """Overdue maintenance: scheduled before today, not yet completed.

    An entry whose item was deleted is an orphan (the digest flags it, never
    drops it): its row carries value 0.0 — there is no item left to value.
    """
    scheduled = entry.scheduled_date.date().isoformat() if entry.scheduled_date else ""
    value = _item_value(entry.item) if entry.item is not None else 0.0
    return ActionableRow(
        contract=_contract("maintenance", entry.name, value),
        item_ref=f"maintenance:{entry.id}",
        status_label="Overdue",
        status_tone="warn",
        reason=f"Scheduled before {scheduled}.",
        action_url=action_url,
    )


def serialize_checkout_overdue_row(row: ActionableRow, item: Item) -> dict:
    """Map an overdue-checkout row back onto the digest's per-entry keys."""
    return {"id": item.id, "name": row.title, "to": item.checked_out_to}


def serialize_warranty_soon_row(row: ActionableRow, item: Item) -> dict:
    """Map a warranty-soon row back onto the digest's per-entry keys."""
    return {
        "id": item.id,
        "name": row.title,
        "expires": item.warranty_expires.date().isoformat() if item.warranty_expires else "",
    }


def serialize_maintenance_overdue_row(row: ActionableRow, entry: MaintenanceEntry) -> dict:
    """Map an overdue-maintenance row back onto the digest's per-entry keys."""
    return {
        "id": entry.id,
        "name": row.title,
        "itemId": entry.item_id,
        "scheduled": entry.scheduled_date.date().isoformat() if entry.scheduled_date else "",
    }


def _status_reason(item: Item, status: str) -> str:
    """A short, plain-language why-this-row-exists reason."""
    if status == "lifetime":
        return "Covered by the lifetime warranty."
    if status == "none":
        return "No warranty on file."
    expires = as_utc(item.warranty_expires).date().isoformat() if item.warranty_expires else ""
    if status == "expired":
        return f"Warranty expired {expires}."
    if status == "expiring":
        return f"Warranty expires {expires}."
    return f"Covered until {expires}."
"""Serialization helpers producing homebox-compatible camelCase JSON."""
import json
from datetime import datetime, date, timedelta
from decimal import Decimal
from ..services.videos import embed_url, video_mime
from ..services import money
from ..services import vault
from ..timeutil import iso_utc, to_local, utcnow


def iso(dt):
    """Timestamps leave the API with an explicit +00:00 offset (see timeutil)."""
    if dt is None:
        return None
    if isinstance(dt, (datetime, date)):
        return iso_utc(dt)
    return dt


def num(v):
    """A Numeric quantity as a JSON NUMBER. Flask's JSON provider writes Decimal
    as a STRING ("2.500"), which would change the wire type for every client;
    whole values go out as int (2), fractional as float (2.5)."""
    if not isinstance(v, Decimal):
        return v  # None (and an unflushed int/float) pass through
    return int(v) if v == v.to_integral_value() else float(v)


def job_out(j):
    return {
        "id": j.id,
        "kind": j.kind,
        "status": j.status,
        "total": j.total,
        "done": j.done,
        "result": json.loads(j.result) if j.result else None,
        "error": j.error or None,
        "params": json.loads(j.params) if j.params else {},
        "createdAt": iso(j.created_at),
        "updatedAt": iso(j.updated_at),
    }


def chat_message_out(m, withheld=False):
    trace = json.loads(m.tool_trace) if m.tool_trace and not withheld else []
    return {
        "id": m.id,
        "role": m.role,
        "content": vault.WITHHELD if withheld else m.content,
        "toolTrace": vault.served_trace(trace),
        "createdAt": iso(m.created_at),
    }


def chat_session_summary(s, withhold):
    """``withhold`` is ``vault.locked_terms``: what this session may not read."""
    return {
        "id": s.id,
        "title": vault.chat_title(s, withhold),
        "createdAt": iso(s.created_at),
        "updatedAt": iso(s.updated_at),
    }


def chat_session_out(s, withhold):
    data = chat_session_summary(s, withhold)
    withheld = vault.withheld_lines(s, withhold)
    data["messages"] = [chat_message_out(m, m.id in withheld) for m in s.messages]
    return data


def group_out(g):
    return {
        "id": g.id,
        "name": g.name,
        "currency": g.currency,
        "createdAt": iso(g.created_at),
        "updatedAt": iso(g.updated_at),
    }


def user_out(u):
    return {
        "id": u.id,
        "name": u.name,
        "email": u.email,
        "isOwner": u.is_owner,
        "isSuperuser": u.is_superuser,
        "groupId": u.group_id,
        "groupName": u.group.name if u.group else None,
        "mustChangePassword": bool(u.must_change_password),
    }


def label_summary(lbl):
    return {
        "id": lbl.id,
        "name": lbl.name,
        "description": lbl.description,
        "color": lbl.color,
        "icon": lbl.icon,
        "parentId": lbl.parent_id,
        "createdAt": iso(lbl.created_at),
        "updatedAt": iso(lbl.updated_at),
    }


def label_out(lbl):
    data = label_summary(lbl)
    # Vault: a label/location/bin reaches its items through a RELATIONSHIP, which
    # a query-level filter never sees. Counts and totals are filtered too — a
    # count reveals that something is there, and a total reveals its price.
    data["items"] = [item_summary(i) for i in vault.readable_items(lbl.items)]
    data["children"] = [label_summary(c) for c in lbl.children]
    return data


def location_summary(loc):
    return {
        "id": loc.id,
        "name": loc.name,
        "description": loc.description,
        "createdAt": iso(loc.created_at),
        "updatedAt": iso(loc.updated_at),
    }


def location_out(loc, with_items=True, counts=None):
    """``counts`` — ``{"location": {id: n}, "bin": {id: n}}`` of READABLE
    holdings, precomputed by the list endpoint in one grouped query so a list
    of N locations doesn't load every holding row. Only with ``with_items=False``."""
    data = location_summary(loc)
    data["parent"] = location_summary(loc.parent) if loc.parent else None
    data["children"] = [location_summary(c) for c in loc.children]
    data["bins"] = [
        {"id": b.id, "name": b.name,
         "itemCount": (counts["bin"].get(b.id, 0) if counts is not None
                       else len(vault.readable_holdings(b.holdings)))}
        for b in loc.bins
    ]
    if counts is not None and not with_items:
        data["itemCount"] = counts["location"].get(loc.id, 0)
        data["childCount"] = len(loc.children)
        return data
    # Holding-aware: every placement in this location (directly or in one of its
    # bins), each with the quantity HERE rather than the item's household total.
    holdings = sorted((h for h in loc.holdings if h.item),
                      key=lambda h: (h.item.name or "").lower())
    holdings = vault.readable_holdings(holdings)
    data["itemCount"] = len(holdings)
    data["childCount"] = len(loc.children)
    if with_items:
        data["items"] = [placed_item(h) for h in holdings]
        data["totalPrice"] = money.out(money.total(
            (h.item.purchase_price, h.quantity) for h in holdings))
    return data


def location_tree(loc, children, seen=None):
    """``children`` maps a location id to its child Locations (built from one
    query by the caller). ``seen`` mirrors ``location_path``: a node already on
    the walk is emitted without children, so a parent cycle can't recurse."""
    seen = set() if seen is None else seen
    revisited = loc.id in seen
    seen.add(loc.id)
    return {
        "id": loc.id,
        "name": loc.name,
        "type": "location",
        "children": [] if revisited else
        [location_tree(c, children, seen) for c in children.get(loc.id, [])],
    }


def field_out(f):
    return {
        "id": f.id,
        "name": f.name,
        "type": f.type,
        "textValue": f.text_value,
        "numberValue": f.number_value,
        "booleanValue": f.boolean_value,
        "timeValue": iso(f.time_value),
    }


def document_out(d):
    return {"id": d.id, "title": d.title, "path": f"/api/v1/documents/{d.id}"}


def attachment_out(a):
    return {
        "id": a.id,
        "type": a.type,
        "primary": a.primary,
        "createdAt": iso(a.created_at),
        "updatedAt": iso(a.updated_at),
        "document": document_out(a.document) if a.document else None,
        # A link has no document; a file has no url. Exactly one is set.
        "url": a.url or None,
        # Only set for a provider we are allowed to frame (see the CSP);
        # everything else the UI renders as a plain external link.
        "embedUrl": embed_url(a.url) if a.url else None,
        # Whether this file can be played inline, decided by the server's own
        # allowlist rather than by the client sniffing a filename.
        "title": a.title or (a.document.title if a.document else ""),
        "streamUrl": (f"/api/v1/videos/{a.id}/stream"
                      if a.document and video_mime(a.document.title) else None),
    }


def maintenance_out(m):
    return {
        "id": m.id,
        "name": m.name,
        "description": m.description,
        "cost": money.out(m.cost),
        "scheduledDate": iso(m.scheduled_date),
        "completedDate": iso(m.completed_date),
        "recurMonths": m.recur_months,
        "itemId": m.item_id,
        # The calendar day the job's snooze ends (null = not snoozed): the app
        # list keeps a snoozed job and dims it; the digest and HA summary go
        # quiet on it (services/report_dates.is_snoozed).
        "snoozedUntil": iso(m.snoozed_until),
        # Videos for THIS job. Ride along in the existing per-item maintenance
        # payload, matching how the item detail page already loads its tabs.
        "videos": [attachment_out(a) for a in m.attachments],
    }


def checkout_flags(due, today=None):
    """`overdue` and `dueSoon`, by the household-local calendar date: the rule of the alert
    digest and the HA summary (report_dates.is_past_due). Due today is due soon, not
    overdue, and an overdue checkout is never also due soon."""
    from ..services.alerts import CHECKOUT_DUE_SOON_DAYS  # local: alerts loads the models
    from ..services.report_dates import is_past_due
    today = today or to_local(utcnow()).date()
    overdue = is_past_due(due, today)
    return {"overdue": overdue,
            "dueSoon": bool(due and not overdue
                            and today <= due.date() <= today + timedelta(days=CHECKOUT_DUE_SOON_DAYS))}


def checkout_out(e):
    return {
        "id": e.id,
        "action": e.action,
        "person": e.person,
        "notes": e.notes,
        "due": iso(e.due),
        "at": iso(e.created_at),
    }


def event_out(e):
    """One line of an item's history, as the timeline reads it: what changed, from
    what to what, by whom, when. A null stays null — no old value is not the text
    "None" — and the values are the strings log_event recorded, not re-derived."""
    return {
        "id": e.id,
        "kind": e.kind,
        "field": e.field,
        "oldValue": e.old_value,
        "newValue": e.new_value,
        "actor": e.actor,
        "createdAt": iso(e.created_at),
    }


def item_summary(i):
    primary = next((a for a in i.attachments if a.primary), None)
    return {
        "id": i.id,
        "name": i.name,
        "description": i.description,
        "quantity": num(i.quantity),
        # Number of distinct placements (bins/locations) this item is stocked in.
        "placementCount": len(i.holdings),
        "insured": i.insured,
        "archived": i.archived,
        # Only a session with the vault open ever gets a row where this is true.
        "hidden": bool(i.hidden),
        "assetId": _fmt_asset(i.asset_id),
        "purchasePrice": money.out(i.purchase_price),
        "imageId": primary.document_id if primary else None,
        "location": location_summary(i.location) if i.location else None,
        "bin": bin_summary(i.bin) if i.bin else None,
        "labels": [label_summary(lbl) for lbl in i.labels],
        "checkedOut": i.checked_out,
        "checkedOutTo": i.checked_out_to,
        # On the SUMMARY (not just item_out): list rows badge expiry, and
        # item_out inherits it via item_summary(i). Calendar date — see the
        # column comment in models/item.py.
        "expiresOn": iso(i.expires_on),
        "createdAt": iso(i.created_at),
        "updatedAt": iso(i.updated_at),
    }


def placed_item(h):
    """The item of a placement, as a row on the page of that place: the bin, location and
    quantity of this placement, not those of the item's largest one."""
    return item_summary(h.item) | {
        "quantityHere": num(h.quantity),
        "bin": bin_summary(h.bin) if h.bin else None,
        "location": location_summary(h.location) if h.location else None,
    }


def item_out(i):
    data = item_summary(i)
    data.update(
        {
            "notes": i.notes,
            "serialNumber": i.serial_number,
            "modelNumber": i.model_number,
            "manufacturer": i.manufacturer,
            "barcode": i.barcode,
            "purchaseFrom": i.purchase_from,
            "purchaseDate": iso(i.purchase_date),
            "syncChildLocations": i.sync_child_locations,
            "minQuantity": num(i.min_quantity),
            "targetQuantity": num(i.target_quantity),
            "soldPrice": money.out(i.sold_price),
            "soldTo": i.sold_to,
            "soldDate": iso(i.sold_date),
            "soldNotes": i.sold_notes,
            "lifetimeWarranty": i.lifetime_warranty,
            "warrantyExpires": iso(i.warranty_expires),
            "warrantyDetails": i.warranty_details,
            "checkedOutAt": iso(i.checked_out_at),
            "checkoutDue": iso(i.checkout_due),
            **checkout_flags(i.checkout_due),
            # The calendar day each of the item's snoozes ends (null = not
            # snoozed): snoozedUntil is the low-stock one, checkoutSnoozedUntil
            # the checkout one. The snooze endpoints answer with the item, so a
            # caller dims/un-dims the row straight from the response.
            "snoozedUntil": iso(i.snoozed_until),
            "checkoutSnoozedUntil": iso(i.checkout_snoozed_until),
            "checkoutHistory": [
                checkout_out(e)
                for e in sorted(i.checkout_entries, key=lambda e: e.created_at,
                                reverse=True)
            ],
            # A relative is reached through a RELATIONSHIP too, so through the vault.
            "parent": item_summary(i.parent) if vault.readable(i.parent) else None,
            "children": [item_summary(c) for c in vault.readable_items(i.children)],
            "fields": [field_out(f) for f in i.fields],
            "attachments": [attachment_out(a) for a in i.attachments],
            # Per-placement quantities, largest first. quantity above is the total.
            "holdings": [holding_out(h) for h in
                         sorted(i.holdings, key=lambda h: -(h.quantity or 0))],
        }
    )
    return data


def holding_out(h):
    return {
        "id": h.id,
        "quantity": num(h.quantity),
        "notes": h.notes,
        "location": location_summary(h.location) if h.location else None,
        "bin": bin_summary(h.bin) if h.bin else None,
    }


def notifier_out(n):
    return {
        "id": n.id,
        "name": n.name,
        "url": n.url,
        "isActive": n.is_active,
        "groupId": n.group_id,
        "userId": n.user_id,
        "createdAt": iso(n.created_at),
        "updatedAt": iso(n.updated_at),
    }


def bin_summary(b):
    primary = next((a for a in b.attachments if a.primary), None)
    return {
        "id": b.id,
        "name": b.name,
        "description": b.description,
        "locationId": b.location_id,
        "location": location_summary(b.location) if b.location else None,
        "imageId": primary.document_id if primary else None,
        "createdAt": iso(b.created_at),
        "updatedAt": iso(b.updated_at),
    }


def bin_out(b):
    data = bin_summary(b)
    # Holding-aware: every item stocked in this bin (even if its primary bin is
    # elsewhere), each with the quantity HERE — not its household-wide total.
    holdings = vault.readable_holdings(
        sorted((h for h in b.holdings if h.item),
               key=lambda h: (h.item.name or "").lower()))
    data["items"] = [placed_item(h) for h in holdings]
    data["itemCount"] = len(holdings)
    data["totalPrice"] = money.out(money.total(
        (h.item.purchase_price, h.quantity) for h in holdings))
    data["attachments"] = [attachment_out(a) for a in b.attachments]
    return data


def qrtag_out(t, scan_url=None):
    target = t.target
    if t.kind == "item":
        target_summary = item_summary(target) if target else None
    elif t.kind == "bin":
        target_summary = bin_summary(target) if target else None
    else:
        target_summary = location_summary(target) if target else None
    return {
        "id": t.id,
        "token": t.token,
        "description": t.description,
        "kind": t.kind,
        "source": getattr(t, "source", "generated"),
        "code": getattr(t, "code", "") or t.token,
        "codeFormat": getattr(t, "code_format", "qr"),
        "targetId": t.target_id,
        "target": target_summary,
        "scanUrl": scan_url,
        "createdAt": iso(t.created_at),
    }


def _fmt_asset(n: int) -> str:
    if not n:
        return "000-000"
    return f"{n // 1000:03d}-{n % 1000:03d}"

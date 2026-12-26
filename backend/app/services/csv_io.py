"""CSV import/export compatible with homebox's column layout.

homebox uses a tab/comma separated export with a fixed set of ``HB.*`` columns.
This implements a pragmatic superset: standard headers plus ``HB.field.*`` for
custom fields and ``HB.label`` (semicolon separated).
"""
import csv
import io
from datetime import datetime

from ..extensions import db
from .holdings import ensure_holding
from ..models import Group, Item, Label, Location, ItemField
from . import money
from . import vault
from ..schemas.serializers import num

HEADERS = [
    "HB.import_ref",
    "HB.location",
    "HB.labels",
    "HB.quantity",
    "HB.name",
    "HB.description",
    "HB.insured",
    "HB.serial_number",
    "HB.model_number",
    "HB.manufacturer",
    "HB.barcode",
    "HB.notes",
    "HB.purchase_from",
    "HB.purchase_price",
    "HB.purchase_time",
    "HB.lifetime_warranty",
    "HB.warranty_expires",
    "HB.warranty_details",
    "HB.sold_to",
    "HB.sold_price",
    "HB.sold_time",
    "HB.sold_notes",
    # Not homebox's. Unlocked, an export includes hidden rows, and restoring one must not
    # bring them back in plain view. Locked, it holds no hidden rows to mark.
    "HB.hidden",
    "HB.expires_on",
]


def _num_or(value, default):
    """A CSV cell as an exact Decimal quantity, or the default — a junk quantity
    (or one the Numeric(12, 3) column can't hold) should not 500 the whole
    import, and 2.5 must keep its fraction (the old int(float()) dropped it)."""
    from ..utils_validation import to_quantity
    v = to_quantity(value)
    return v if v is not None and v >= 0 else default


def _dt(value):
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y-%m-%dT%H:%M:%S"):
        try:
            # Naive on purpose: storage is naive UTC (see app/timeutil.py).
            return datetime.strptime(value.strip(), fmt)  # noqa: DTZ007
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def _bool(value):
    return str(value).strip().lower() in {"1", "true", "yes"}


_FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value):
    """Neutralize spreadsheet formula injection (CWE-1236): a cell starting with
    = + - @ (or a control char) is prefixed with a single quote so Excel/Sheets
    treats it as text, not a formula."""
    if value is None:
        return ""
    s = str(value)
    if s and s[0] in _FORMULA_LEAD:
        return "'" + s
    return s


def _csv_unescape(value):
    """Reverse _csv_safe on import so an export→import round-trip is lossless: strip
    the single leading quote we added before a formula-trigger char. Without this,
    ``-40C Probe`` re-imports as ``'-40C Probe`` and a negative number like
    ``-5.00`` re-imports as ``'-5.00`` (which then crashes float()/int()). A value
    a user literally typed as ``'=…`` is indistinguishable from our escaping — an
    accepted, rare ambiguity inherent to CSV-injection escaping."""
    if value and len(value) >= 2 and value[0] == "'" and value[1] in _FORMULA_LEAD:
        return value[1:]
    return value


def export_items(group_id) -> str:
    # Vault: a LOCKED export omits hidden rows (nothing surfaced), an UNLOCKED
    # one is complete — so a full backup is possible deliberately.
    items = vault.visible(
        db.session.query(Item).filter_by(group_id=group_id)).all()
    field_names = sorted(
        {f.name for i in items for f in i.fields}
    )
    headers = HEADERS + [f"HB.field.{n}" for n in field_names]

    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(headers)
    for i in items:
        row = [
            i.import_ref,
            i.location.name if i.location else "",
            ";".join(lbl.name for lbl in i.labels),
            num(i.quantity),  # 2.5 / 3, not the Numeric's "2.500" / "3.000"
            i.name,
            i.description,
            i.insured,
            i.serial_number,
            i.model_number,
            i.manufacturer,
            i.barcode,
            i.notes,
            i.purchase_from,
            i.purchase_price,
            i.purchase_date.date().isoformat() if i.purchase_date else "",
            i.lifetime_warranty,
            i.warranty_expires.date().isoformat() if i.warranty_expires else "",
            i.warranty_details,
            i.sold_to,
            i.sold_price,
            i.sold_date.date().isoformat() if i.sold_date else "",
            i.sold_notes,
            i.hidden,
            i.expires_on.date().isoformat() if i.expires_on else "",
        ]
        field_map = {f.name: f.text_value for f in i.fields}
        row += [field_map.get(n, "") for n in field_names]
        writer.writerow([_csv_safe(v) for v in row])
    return out.getvalue()


def _cap(value, limit):
    """A cell cut to its column's length, as the API does for a barcode: Postgres
    refuses an over-long string outright, which would fail the whole import."""
    return (value or "")[:limit]


def _get_or_create_location(group_id, name, cache):
    name = _cap((name or "").strip(), 255)
    if not name:
        return None
    if name in cache:
        return cache[name]
    loc = (
        db.session.query(Location)
        .filter_by(group_id=group_id, name=name)
        .first()
    )
    if not loc:
        loc = Location(name=name, group_id=group_id)
        db.session.add(loc)
        db.session.flush()
    cache[name] = loc
    return loc


def _get_or_create_label(group_id, name, cache):
    name = _cap(name.strip(), 255)
    if not name:
        return None
    if name in cache:
        return cache[name]
    label = (
        db.session.query(Label).filter_by(group_id=group_id, name=name).first()
    )
    if not label:
        label = Label(name=name, group_id=group_id)
        db.session.add(label)
        db.session.flush()
    cache[name] = label
    return label


MAX_IMPORT_ROWS = 10_000


class CsvImportError(ValueError):
    """The uploaded CSV can't be imported; the message is safe to show."""


def import_items(group_id, text: str) -> int:
    if "\x00" in text:
        raise CsvImportError("The file is not valid CSV text. It contains NUL bytes.")
    # Detect delimiter (homebox historically used tab, newer uses comma).
    sample = text.split("\n", 1)[0]
    delimiter = "\t" if sample.count("\t") > sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)

    # Parse everything first so a malformed or oversized file imports nothing.
    rows = []
    try:
        for raw_row in reader:
            if len(rows) >= MAX_IMPORT_ROWS:
                raise CsvImportError(f"The file has too many rows. The maximum is {MAX_IMPORT_ROWS}.")
            rows.append(raw_row)
    except csv.Error as exc:  # csv's own messages carry no file content
        raise CsvImportError(f"The file is not valid CSV: {exc}") from exc

    # The same rules the API applies, checked before anything is written so a file
    # that breaks one imports nothing.
    group = db.session.get(Group, group_id)
    for n, raw_row in enumerate(rows, start=2):  # row 1 is the header
        row = {k: _csv_unescape(v) for k, v in raw_row.items()}
        for col in ("HB.purchase_price", "HB.sold_price"):
            if money.is_negative(row.get(col)):
                raise CsvImportError(f"row {n}: {col[3:]} must not be negative")
        # The API creates a hidden item through the vault; with no passphrase nobody
        # could ever unlock it, and a locked session would never see it.
        if _bool(row.get("HB.hidden")) and not (group and vault.configured(group)):
            raise CsvImportError(
                f"row {n}: HB.hidden is set, but this household has no vault passphrase. "
                "Set one on the Items page, or remove the column from the file.")

    loc_cache, label_cache = {}, {}
    count = 0
    for raw_row in rows:
        # Reverse the export-side formula-injection escaping cell-by-cell so the
        # round-trip is lossless (and negatives don't crash numeric parsing).
        row = {k: _csv_unescape(v) for k, v in raw_row.items()}
        name = _cap((row.get("HB.name") or "").strip(), 255)
        if not name:
            continue
        item = Item(
            group_id=group_id,
            import_ref=_cap((row.get("HB.import_ref") or "").strip(), 100),
            name=name,
            description=row.get("HB.description", ""),
            quantity=_num_or(row.get("HB.quantity"), 1),
            insured=_bool(row.get("HB.insured")),
            serial_number=_cap(row.get("HB.serial_number"), 255),
            model_number=_cap(row.get("HB.model_number"), 255),
            manufacturer=_cap(row.get("HB.manufacturer"), 255),
            barcode=(row.get("HB.barcode") or "").strip()[:64],
            notes=row.get("HB.notes", ""),
            purchase_from=_cap(row.get("HB.purchase_from"), 255),
            purchase_price=money.to_money(row.get("HB.purchase_price")),
            purchase_date=_dt(row.get("HB.purchase_time")),
            lifetime_warranty=_bool(row.get("HB.lifetime_warranty")),
            warranty_expires=_dt(row.get("HB.warranty_expires")),
            warranty_details=row.get("HB.warranty_details", ""),
            sold_to=_cap(row.get("HB.sold_to"), 255),
            sold_price=money.to_money(row.get("HB.sold_price")),
            sold_date=_dt(row.get("HB.sold_time")),
            sold_notes=row.get("HB.sold_notes", ""),
            hidden=_bool(row.get("HB.hidden")),
            # Missing OR empty cell -> None (row.get on a legacy CSV without
            # the column yields None, which _dt maps to None): HB.* imports
            # written before HB.expires_on existed keep importing unchanged.
            expires_on=_dt(row.get("HB.expires_on")),
        )
        db.session.add(item)
        loc = _get_or_create_location(group_id, row.get("HB.location"), loc_cache)
        if loc:
            item.location = loc
        for lname in (row.get("HB.labels") or "").split(";"):
            label = _get_or_create_label(group_id, lname, label_cache)
            if label:
                item.labels.append(label)
        # Give the imported item its holding, mirroring its location — else it
        # has placementCount 0 (invisible on its location page) and the next
        # holdings action zeroes its quantity via resync.
        ensure_holding(item)
        for key, value in row.items():
            if key and key.startswith("HB.field.") and value:
                item.fields.append(
                    ItemField(name=_cap(key[len("HB.field."):], 255), text_value=value)
                )
        count += 1
    db.session.commit()
    return count

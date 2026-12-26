"""CSV import/export compatible with homebox's column layout.

homebox uses a tab/comma separated export with a fixed set of ``HB.*`` columns.
This implements a pragmatic superset: standard headers plus ``HB.field.*`` for
custom fields; ``HB.labels`` is semicolon separated. An import also accepts plain
headers ("Name", "Qty", "Room"), see ``_match_header``.
"""
import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..extensions import db
from .holdings import ensure_holding
from ..models import Group, Item, Label, Location, ItemField
from . import money
from . import vault
from ..models.base import gen_uuid
from ..schemas.serializers import iso, num
from ..timeutil import utcnow
from .trash import MAX_ENTRIES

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


# The plain names a column goes by, the one shown to the user first. A column that is
# not here is shown as its own words ("HB.serial_number" -> "Serial number").
_PLAIN_NAMES = {
    "HB.name": ("Name", "Item", "Item name"),
    "HB.quantity": ("Quantity", "Qty", "Count"),
    "HB.location": ("Location", "Room", "Place"),
    "HB.labels": ("Labels", "Label", "Tags", "Tag"),
    "HB.serial_number": ("Serial number", "Serial"),
    "HB.model_number": ("Model number", "Model"),
    "HB.manufacturer": ("Manufacturer", "Brand"),
    "HB.notes": ("Notes", "Note"),
    "HB.purchase_from": ("Purchased from", "Store"),
    "HB.purchase_price": ("Purchase price", "Price", "Cost"),
    "HB.purchase_time": ("Purchase date", "Date purchased"),
    "HB.warranty_expires": ("Warranty expires", "Warranty ends"),
    "HB.sold_time": ("Sold date", "Date sold"),
    "HB.expires_on": ("Expiry date", "Expires"),
}
_FIELD_PREFIX = "HB.field."


def _plain_name(column) -> str:
    if column.startswith(_FIELD_PREFIX):
        return f"Custom field “{column[len(_FIELD_PREFIX):]}”"
    return _PLAIN_NAMES.get(column, (column[3:].replace("_", " ").capitalize(),))[0]


def _words(header) -> str:
    """A header as lowercase words: "HB.purchase_price" and " Purchase-Price" agree."""
    header = re.sub(r"^hb\.", "", header.strip().lower())
    return re.sub(r"[\W_]+", " ", header).strip()


_COLUMN_BY_WORDS = {_words(name): column for column in HEADERS
                    for name in (column, *_PLAIN_NAMES.get(column, ()))}


def _match_header(header):
    """The ``HB.*`` column that a file's header means, or None when unknown."""
    header = header.strip()
    if header.lower().startswith(_FIELD_PREFIX.lower()) and header[len(_FIELD_PREFIX):].strip():
        return _FIELD_PREFIX + header[len(_FIELD_PREFIX):]
    return _COLUMN_BY_WORDS.get(_words(header))


# What the sample file shows: the columns most homes need, by their plain names.
_SAMPLE = (
    ("HB.name", "Cordless drill", "AA batteries"),
    ("HB.quantity", "1", "12"),
    ("HB.location", "Garage", "Kitchen"),
    ("HB.labels", "Tools;Insurance", "Consumables"),
    ("HB.purchase_price", "129.99", "0.75"),
    ("HB.purchase_time", "2025-03-14", ""),
    ("HB.warranty_expires", "2027-03-14", ""),
    ("HB.serial_number", "SN-12345", ""),
    ("HB.notes", "The charger is in the red box", ""),
)


def sample_csv() -> str:
    """A small file that imports as it is."""
    out = io.StringIO()
    csv.writer(out).writerows(zip(*((_plain_name(column), *cells) for column, *cells in _SAMPLE)))
    return out.getvalue()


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


# How many row problems a response lists. The counts always cover every row.
MAX_REPORTED_ROWS = 20


class CsvImportError(ValueError):
    """The uploaded CSV can't be imported; the message is safe to show. It can quote
    the file's own headers, so scrub it before it goes into a log line."""

    def __init__(self, message, report=None):
        super().__init__(message)
        self.report = report or {}


@dataclass
class _ParsedCsv:
    columns: list = field(default_factory=list)   # (header in the file, HB.* column)
    unknown: list = field(default_factory=list)   # headers that nothing reads
    rows: list = field(default_factory=list)      # (row number, {HB.* column: cell})
    skipped: list = field(default_factory=list)   # (row number, reason)
    warnings: list = field(default_factory=list)  # (row number, what was left out)

    def report(self) -> dict:
        def listed(problems):
            return [{"row": n, "reason": reason} for n, reason in problems[:MAX_REPORTED_ROWS]]
        return {
            "columns": [{"header": h, "meaning": _plain_name(c)} for h, c in self.columns],
            "unknownColumns": self.unknown,
            "importable": len(self.rows),
            "skippedCount": len(self.skipped), "skipped": listed(self.skipped),
            "warningCount": len(self.warnings), "warnings": listed(self.warnings),
        }


def _read_rows(text) -> list:
    if "\x00" in text:
        raise CsvImportError("The file is not valid CSV text. It contains NUL bytes.")
    text = text.removeprefix("\ufeff")
    # Detect delimiter (homebox historically used tab, newer uses comma; Excel writes
    # semicolons in many countries). A tie is a comma.
    sample = text.split("\n", 1)[0]
    delimiter = max(",\t;", key=sample.count)
    # Parse everything first so a malformed or oversized file imports nothing.
    rows = []
    try:
        for row in csv.reader(io.StringIO(text), delimiter=delimiter):
            if len(rows) > MAX_IMPORT_ROWS:  # the header is one of them
                raise CsvImportError(f"The file has too many rows. The maximum is {MAX_IMPORT_ROWS}.")
            rows.append(row)
    except csv.Error as exc:  # csv's own messages carry no file content
        raise CsvImportError(f"The file is not valid CSV: {exc}") from exc
    return rows


def _check_cells(row):
    """The cells that HomeHoard cannot read, as sentences. The item still imports."""
    if row.get("HB.quantity", "").strip() and _num_or(row["HB.quantity"], None) is None:
        yield "“Quantity” is not a valid number. HomeHoard uses 1."
    for column in ("HB.purchase_price", "HB.sold_price"):
        if money.to_money(row.get(column, "").strip(), None) is None and row.get(column, "").strip():
            yield f"“{_plain_name(column)}” is not a number. HomeHoard leaves it empty."
    for column in ("HB.purchase_time", "HB.warranty_expires", "HB.sold_time", "HB.expires_on"):
        if row.get(column, "").strip() and _dt(row[column]) is None:
            yield f"“{_plain_name(column)}” is not a date (YYYY-MM-DD). HomeHoard leaves it empty."


def _parse(group_id, text: str) -> _ParsedCsv:
    """The file as rows of ``HB.*`` cells, or a CsvImportError when it holds nothing to
    import. Writes nothing: the preview and the import both start here."""
    header, *body = _read_rows(text) or [[]]
    parsed, by_index = _ParsedCsv(), {}
    # A column named exactly wins over another header that means the same.
    for i, h in sorted(enumerate(header), key=lambda ih: ih[1].strip() not in HEADERS):
        column = _match_header(h)
        if column and column not in by_index.values():
            by_index[i] = column
    for i, h in enumerate(header):
        if i in by_index:
            parsed.columns.append((h.strip(), by_index[i]))
        elif h.strip():
            parsed.unknown.append(h.strip())

    if "HB.name" not in by_index.values():
        names = ", ".join(_cap(h.strip(), 40) for h in header[:10] if h.strip())
        found = f" It has: {names}{', …' if len(header) > 10 else ''}." if names else ""
        raise CsvImportError(
            f"Nothing was imported. The file has no column for the item name.{found} "
            "Name one column “Name”, then import the file again.", parsed.report())

    # The same rules the API applies, checked before anything is written so a file
    # that breaks one imports nothing.
    group = db.session.get(Group, group_id)
    for n, cells in enumerate(body, start=2):  # row 1 is the header
        if not any(c.strip() for c in cells):
            continue  # an empty line, as spreadsheets leave at the end
        # Reverse the export-side formula-injection escaping cell-by-cell so the
        # round-trip is lossless (and negatives don't crash numeric parsing).
        row = {column: _csv_unescape(cells[i]) for i, column in by_index.items()
               if i < len(cells)}
        for col in ("HB.purchase_price", "HB.sold_price"):
            if money.is_negative(row.get(col)):
                raise CsvImportError(
                    f"Nothing was imported. Row {n}: “{_plain_name(col)}” must not be negative.")
        # The API creates a hidden item through the vault; with no passphrase nobody
        # could ever unlock it, and a locked session would never see it.
        if _bool(row.get("HB.hidden")) and not (group and vault.configured(group)):
            raise CsvImportError(
                f"Nothing was imported. Row {n} is a hidden item, but this household has no "
                "vault passphrase. Set one on the Items page, or remove the “Hidden” column "
                "from the file.")
        if not row.get("HB.name", "").strip():
            parsed.skipped.append((n, "This row has no item name."))
            continue
        parsed.warnings += [(n, w) for w in _check_cells(row)]
        parsed.rows.append((n, row))
    if not parsed.rows:
        raise CsvImportError(
            "Nothing was imported. "
            + ("No row has an item name. Fill in the “Name” column, then import the file again."
               if parsed.skipped else "The file has a header but no items. Add one row for each item."),
            parsed.report())
    return parsed


def preview_items(group_id, text: str) -> dict:
    """What an import of this file would do. Changes nothing."""
    return _parse(group_id, text).report()


def import_items(group_id, text: str) -> dict:
    parsed = _parse(group_id, text)
    loc_cache, label_cache = {}, {}
    # One microsecond apart, in the order of the file: the first and the last time then
    # name exactly this import in GET /items?createdFrom=&createdTo=.
    made = [utcnow()]
    made += [made[0] + timedelta(microseconds=n) for n in range(1, len(parsed.rows))]
    ids = [gen_uuid() for _ in made]
    for (_n, row), created, item_id in zip(parsed.rows, made, ids):
        item = Item(
            id=item_id,
            created_at=created,
            group_id=group_id,
            import_ref=_cap((row.get("HB.import_ref") or "").strip(), 100),
            name=_cap(row["HB.name"].strip(), 255),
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
            if key.startswith(_FIELD_PREFIX) and value:
                item.fields.append(
                    ItemField(name=_cap(key[len(_FIELD_PREFIX):], 255), text_value=value)
                )
    db.session.commit()
    return {"imported": len(ids), "createdFrom": iso(made[0]), "createdTo": iso(made[-1]),
            # For POST /items/import/undo. More than the Trash can hold can't be undone.
            "itemIds": ids if len(ids) <= MAX_ENTRIES else [], **parsed.report()}

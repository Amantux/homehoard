"""JPEG thumbnails for photo attachments, stored beside the original file.

A thumbnail lives at ``<original path>.thumb.jpg`` — a pure name convention, so
no schema change is needed. Pre-existing photos simply have no thumbnail file
yet; the document route falls back to the original, and the backfill action
(``POST /actions/generate-thumbnails``) fills the gap idempotently.
"""
from __future__ import annotations

import logging
import os

_LOGGER = logging.getLogger("homehoard.thumbnails")

THUMB_SUFFIX = ".thumb.jpg"
MAX_EDGE = 400
QUALITY = 80

# Decoders a household photo can need. Without `formats`, Image.open() tries every
# decoder Pillow ships (TIFF, EPS, JPEG 2000, AVIF, ...) on bytes the upload routes
# accept unchecked. Multi-picture phone JPEGs (Pillow's "MPO") open through the
# JPEG entry; "MPO" is not a valid name here (Image.open raises KeyError). Keep it
# a tuple: a set raises TypeError, which generate() swallows as "no thumbnail".
ALLOWED_FORMATS = ("JPEG", "PNG", "WEBP", "GIF")

# Refuse to decode anything larger than this many pixels. A tiny PNG can expand to
# gigabytes of pixels; 40 MP covers every phone camera. Checked from the header,
# before any pixel data is loaded.
MAX_PIXELS = 40_000_000


def thumb_path(path: str) -> str:
    """Where ``path``'s thumbnail lives (whether or not it exists)."""
    return path + THUMB_SUFFIX


def generate(path: str) -> bool:
    """Write a thumbnail beside ``path``. Returns True if one was written.

    Never raises: a non-image, unreadable or unlisted-format file simply gets no
    thumbnail and the document route serves the original — an upload must never
    fail because its thumbnail did.
    """
    try:
        import warnings

        from PIL import Image, ImageOps

        # A decompression-bomb warning is a refusal here, not a log line. Pillow
        # warns from Image.open itself, so the filter must be in place before it.
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path, formats=ALLOWED_FORMATS) as im:
                if im.width * im.height > MAX_PIXELS:
                    _LOGGER.info("thumbnail skipped, image too large: %s",
                                 os.path.basename(path))
                    return False
                im = ImageOps.exif_transpose(im)  # bake in phone-camera rotation
                im.thumbnail((MAX_EDGE, MAX_EDGE))
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")  # JPEG has no alpha/palette
                im.save(thumb_path(path), "JPEG", quality=QUALITY)
        return True
    except Exception:  # noqa: BLE001 — any non-image/corrupt file: no thumbnail
        _LOGGER.info("no thumbnail generated for %s", os.path.basename(path))
        return False


def remove(path: str) -> None:
    """Best-effort removal of the thumbnail belonging to ``path``."""
    try:
        os.remove(thumb_path(path))
    except OSError:
        pass


def backfill(group_id: str) -> dict:
    """Generate missing thumbnails for the group's photo attachments.

    Idempotent: photos that already have a thumbnail (or whose file is gone, or
    that turn out not to be images) are skipped, so re-running is always safe.
    """
    from ..extensions import db
    from ..models import Attachment, Document
    from . import vault  # local: vault imports this module

    docs = (
        db.session.query(Document)
        .join(Attachment, Attachment.document_id == Document.id)
        .filter(Document.group_id == group_id, Attachment.type == "photo")
        .order_by(Document.created_at.asc())
        .all()
    )
    generated = skipped = 0
    for doc in docs:
        if not vault.readable_attachment(doc.attachment):
            continue
        if (not doc.path or not os.path.isfile(doc.path)
                or os.path.isfile(thumb_path(doc.path))):
            skipped += 1
            continue
        if generate(doc.path):
            generated += 1
        else:
            skipped += 1
    return {"generated": generated, "skipped": skipped}


def documents_of(owner) -> list:
    """Every stored file hanging off an item or bin (and, for an item, off its
    maintenance entries). Collected BEFORE the delete: once the owner is gone its
    attachments, and so its paths, can no longer be reached."""
    atts = list(owner.attachments)
    for entry in getattr(owner, "maintenance_entries", None) or ():
        atts.extend(entry.attachments)
    return [a.document for a in atts if a.document]


def unlink_files(paths) -> None:
    """Remove stored files and their thumbnails, AFTER the delete has committed.
    Best-effort: the row has gone, so a file that won't go is only logged."""
    for path in [*paths, *map(thumb_path, paths)]:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            # By its uuid alone: the rest of the name is the upload's.
            _LOGGER.warning("could not remove file %s: %s",
                            os.path.basename(path)[:36], type(exc).__name__)


def sweep_orphans(directory: str, min_age: float = 600.0) -> dict:
    """Delete files in ``directory`` that no attachment uses (left behind by deletes
    that predate HH-19). Before HH-19 deleting an item removed its Attachment rows
    but kept their Document rows, so a Document no Attachment points at is itself an
    orphan: those rows (older than ``min_age``) are deleted first, then their files
    go with the scan below. A thumbnail belongs to its original's row. The files of what
    is in the Trash have no row at all, and stay until the entry goes.

    Files are matched by NAME, not full path: stored names are uuid-prefixed and
    unique, and a data dir restored or moved to another path must not make every
    stored path look unknown. Never touches a file whose name a row still holds, a
    subdirectory or a symlink, and skips anything younger than ``min_age`` seconds
    so an upload that has saved its file but not yet committed its row is safe.
    Idempotent."""
    import time
    from datetime import timedelta

    from ..extensions import db
    from ..models import Attachment, Document
    from ..timeutil import utcnow

    cutoff = utcnow().replace(tzinfo=None) - timedelta(seconds=min_age)
    unattached = (db.session.query(Document)
                  .outerjoin(Attachment, Attachment.document_id == Document.id)
                  .filter(Attachment.id.is_(None), Document.created_at < cutoff)
                  .all())
    for doc in unattached:
        db.session.delete(doc)
    db.session.commit()

    from .trash import trashed_files  # local: it imports this module

    # Every row left: the attached ones, and any too young to judge. The Trash is read
    # before AND after, as a delete or a restore meanwhile moves a file from one to the other.
    known = trashed_files()
    known |= {os.path.basename(p) for (p,) in db.session.query(Document.path) if p}
    known |= trashed_files()
    removed = kept = 0
    now = time.time()
    with os.scandir(directory) as it:
        for entry in it:
            try:
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    continue
                name = entry.name
                base = name[: -len(THUMB_SUFFIX)] if name.endswith(THUMB_SUFFIX) else name
                if name in known or base in known:
                    kept += 1
                    continue
                if now - entry.stat(follow_symlinks=False).st_mtime < min_age:
                    kept += 1
                    continue
                os.remove(entry.path)
                removed += 1
            except OSError as exc:
                _LOGGER.warning("orphan sweep skipped %s: %s",
                                entry.name[:36], type(exc).__name__)
    return {"removed": removed, "kept": kept, "documentsRemoved": len(unattached)}

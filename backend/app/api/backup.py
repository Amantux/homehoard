"""Full-backup download: a consistent snapshot of everything durable.

Instance-admin download of a ZIP holding a consistent SQLite snapshot plus the
attachments directory — the on-demand, in-app counterpart of
``scripts/backup.py`` (see docs/disaster-recovery.md).
"""
import os
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify, send_file

from ..auth import no_api_key, owner_required
from ..extensions import db
from ..services import thumbnails
from .misc import _whole_database_denied

bp = Blueprint("backup", __name__)


def _drop_trash(snapshot) -> None:
    """Take what was deleted out of the copy, free pages and all. A hidden item in the
    Trash would leave with it, and refusing because of one would say that it is there."""
    conn = sqlite3.connect(snapshot)
    try:
        conn.execute("PRAGMA secure_delete=ON")      # or the text stays in the free pages
        conn.execute("DELETE FROM trash_entries")
        conn.commit()
    except sqlite3.DatabaseError:
        current_app.logger.exception("full backup: can't take the Trash out of a damaged copy")
    finally:
        conn.close()


def _attached_files(snapshot, att_dir) -> set:
    """The files this snapshot's attachments name, with their thumbnails. Only those: a
    file can outlive its row (a delete leaves it, and a reset removes it after committing),
    and holds what nothing may read any more. A damaged table can't say which they are, and
    a backup with none of its photos is worse than one with a stray file: then every file
    goes, as it did before, like the pages of the damaged copy itself."""
    names = set()
    conn = sqlite3.connect(snapshot)
    try:
        for (path,) in conn.execute("SELECT d.path FROM documents d "
                                    "JOIN attachments a ON a.document_id = d.id"):
            names |= {os.path.basename(path), os.path.basename(path) + thumbnails.THUMB_SUFFIX}
    except sqlite3.DatabaseError:
        current_app.logger.exception("full backup: can't tell which files are attached, "
                                     "so it takes them all")
        return {n for n in (os.listdir(att_dir) if os.path.isdir(att_dir) else ())
                if os.path.isfile(os.path.join(att_dir, n))}
    finally:
        conn.close()
    return names


@bp.get("/backup")
@owner_required
@no_api_key
def download_backup():
    """Stream a ZIP containing a consistent SQLite snapshot + attachments.

    The DB snapshot is taken with VACUUM INTO — never a raw file copy, which would
    tear a live WAL database mid-write, nor the online backup API, which copies
    pages whole: their free space is where a row a vault reset deleted still sits in
    plain text, and the reset is what lets a locked owner download this at all. A
    damaged file is the exception, as it can't be taken any other way.

    Instance-admin and unlocked only, deliberately: the database file inherently
    contains every household's rows, password hashes included, and hidden (vault)
    items in PLAINTEXT — the vault passphrase gates the UI/API views, not the storage —
    and that completeness is exactly what makes this a full backup. A member must not
    be able to bulk-exfiltrate the vault this way, nor an API key, whoever minted it,
    nor the owner of another household, nor the admin while this session is locked. A
    forgotten passphrase leaves the reset, which destroys the hidden items and so frees
    this; scripts/backup.py and HA's own backup are filesystem access.

    Restore is intentionally NOT offered here: restoring onto a live add-on
    (Supervisor-managed /data) is a documented open problem — see
    docs/disaster-recovery.md ("Not yet covered") and
    docs/runbooks/restore-failure.md for the manual stop→restore→verify runbook.
    """
    denied = _whole_database_denied()
    if denied:
        return denied

    uri = current_app.config["SQLALCHEMY_DATABASE_URI"]
    if not uri.startswith("sqlite"):
        return jsonify({
            "error": "The full backup is only for the built-in SQLite database. "
                     "Back up your PostgreSQL server with pg_dump."
        }), 400

    src_db = db.engine.url.database

    tmpdir = tempfile.mkdtemp(prefix="hbox-backup-")
    snap_path = os.path.join(tmpdir, "homehoard.db")
    zip_path = os.path.join(tmpdir, "backup.zip")
    try:
        # 1) Consistent snapshot of what is live (WAL-safe).
        src = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
        try:
            try:
                src.execute("VACUUM INTO ?", (snap_path,))
            except sqlite3.DatabaseError:
                # It reads every row, so a damaged file stops it, when a backup matters
                # most. Whole pages copy regardless, free space and all.
                current_app.logger.exception("full backup: database damaged, copying its pages")
                if os.path.exists(snap_path):
                    os.remove(snap_path)
                dst = sqlite3.connect(snap_path)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
        finally:
            src.close()

        _drop_trash(snap_path)

        # 2) Zip the snapshot + attachments. Written to a temp file (not RAM)
        #    so a large photo library doesn't balloon the worker.
        att_dir = current_app.config["attachments_dir"]()
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(snap_path, "homehoard.db")
            for name in sorted(_attached_files(snap_path, att_dir)):
                try:
                    zf.write(os.path.join(att_dir, name), f"attachments/{name}")
                except FileNotFoundError:
                    pass  # no thumbnail was made, or it was deleted just now
        os.remove(snap_path)

        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        resp = send_file(
            open(zip_path, "rb"),  # noqa: SIM115 - closed by Flask after streaming
            mimetype="application/zip",
            as_attachment=True,
            download_name=f"homehoard-backup-{stamp}.zip",
        )
        # The open fd keeps streaming after unlink; nothing is left on disk.
        os.remove(zip_path)
        os.rmdir(tmpdir)
        return resp
    except Exception:
        # Best-effort cleanup; never leak paths in the response.
        for p in (snap_path, zip_path):
            if os.path.exists(p):
                os.remove(p)
        if os.path.isdir(tmpdir):
            os.rmdir(tmpdir)
        current_app.logger.exception("full-backup download failed")
        return jsonify({"error": "The backup failed. Find the cause in the HomeHoard log."}), 500

import os
import re
import uuid

from flask import Blueprint, abort, current_app, jsonify, request, send_file
from werkzeug.utils import secure_filename

from ..auth import current_group, login_required
from ._scoping import get_owned_or_404
from ._validation import abort_fields, json_body
from ..extensions import db
from ..services import thumbnails, videos
from ..models import Attachment, Bin, Document, Item, MaintenanceEntry
from ..schemas.serializers import attachment_out, bin_out, item_out
from ..services import vault

bp = Blueprint("attachments", __name__)

# The kinds models/attachment.py documents; the UI itself only creates "photo",
# "attachment" and, via the videos routes, "video". Anything else is a client error,
# not a free-form label.
ATTACHMENT_TYPES = ("attachment", "manual", "warranty", "wifi", "photo", "receipt", "video")
TITLE_MAX = 200
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _clean_type(value: object) -> str:
    if value not in ATTACHMENT_TYPES:
        abort_fields({"type": "Type must be one of: " + ", ".join(ATTACHMENT_TYPES)},
                     "The attachment type is not valid")
    return value


def _retype(att, value: object) -> str:
    """The new type for an attachment edited through the generic PUT. "video" is
    what lets a file be played inline, and only the video routes vet that, so the
    generic edit can neither make a file a video nor turn a video into something else."""
    new = _clean_type(value)
    if new != att.type and "video" in (new, att.type):
        abort_fields({"type": "You cannot change a video to another type, or another type to a video"},
                     "The attachment type is not valid")
    return new


def _type_changed(att, attachments) -> None:
    """Only a photo is the main photo, as on upload: one that became a receipt gives the
    place to the next photo, and the first photo takes it."""
    if att.type != "photo":
        att.primary = False
    elif att.document:
        thumbnails.generate(att.document.path)  # best-effort, as on upload
    photos = [a for a in attachments if a.type == "photo"]
    if photos and not any(a.primary for a in photos):
        photos[0].primary = True


def _upload_type(value: object) -> str:
    """The type of a file sent to the generic upload. Only the videos routes vet a
    file as playable, so this one may not create a video."""
    if value == "video":
        abort_fields({"type": "Upload videos in the Videos section"},
                     "The attachment type is not valid")
    return _clean_type(value)


def _clean_title(value: object) -> str:
    if not isinstance(value, str) or len(value) > TITLE_MAX:
        abort_fields({"title": f"Title must be text of at most {TITLE_MAX} characters"},
                     "The attachment title is not valid")
    # CR/LF and other control characters made the file undownloadable (500).
    return _CONTROL.sub("", value)


def _fit(name):
    """An uploaded file's name cut to TITLE_MAX characters, keeping its extension. The
    Items page sends the file's own name as the title, so a long one was refused, and
    from 219 characters the stored name was more than a disk allows. Only a title typed
    in is refused for its length."""
    if not isinstance(name, str) or len(name) <= TITLE_MAX:
        return name
    stem, ext = os.path.splitext(name)
    ext = ext[:TITLE_MAX // 4]
    return stem[:TITLE_MAX - len(ext)] + ext


def _send_stored(path: str, title: str):
    """send_file for a stored attachment; a file removed out of band is a 404."""
    if not os.path.isfile(path):
        return jsonify({"error": "HomeHoard cannot find this file on the disk."}), 404
    return send_file(path, download_name=title, as_attachment=True)


def _get_item(item_id) -> Item:
    item = get_owned_or_404(Item, item_id)
    if not vault.readable(item):
        abort(404)  # hidden: indistinguishable from absent
    return item


@bp.post("/items/<item_id>/attachments")
@login_required
def upload(item_id):
    item = _get_item(item_id)
    file = request.files.get("file")
    if not file:
        return jsonify({"error": "Select a file."}), 422

    atype = _upload_type(request.form.get("type", "attachment"))
    name = _clean_title(_fit(request.form.get("name") or file.filename))
    stored = f"{uuid.uuid4()}-{_fit(secure_filename(file.filename))}"
    path = os.path.join(current_app.config["attachments_dir"](), stored)
    file.save(path)
    if atype == "photo":
        thumbnails.generate(path)  # best-effort; a non-image just gets none

    doc = Document(title=name, path=path, group_id=current_group().id)
    db.session.add(doc)
    db.session.flush()

    is_primary = atype == "photo" and not any(
        a.primary for a in item.attachments
    )
    att = Attachment(type=atype, primary=is_primary, item_id=item.id,
                     document_id=doc.id)
    db.session.add(att)
    db.session.commit()
    return jsonify(item_out(item)), 201


@bp.get("/items/<item_id>/attachments/<attachment_id>")
@login_required
def download(item_id, attachment_id):
    _get_item(item_id)
    att = db.session.get(Attachment, attachment_id)
    if not att or att.item_id != item_id or not att.document:
        abort(404)  # a linked video has no file
    return _send_stored(att.document.path, att.document.title)


@bp.put("/items/<item_id>/attachments/<attachment_id>")
@login_required
def update(item_id, attachment_id):
    item = _get_item(item_id)
    att = db.session.get(Attachment, attachment_id)
    if not att or att.item_id != item_id:
        abort(404)
    data = json_body()
    was = att.type
    if "type" in data:
        att.type = _retype(att, data["type"])
    if "title" in data and att.document:
        att.document.title = _clean_title(data["title"])
    if att.type != was:
        _type_changed(att, item.attachments)
    if data.get("primary"):
        for other in item.attachments:
            other.primary = other.id == att.id
    db.session.commit()
    return jsonify(item_out(item))


@bp.delete("/items/<item_id>/attachments/<attachment_id>")
@login_required
def delete(item_id, attachment_id):
    _get_item(item_id)
    att = db.session.get(Attachment, attachment_id)
    if not att or att.item_id != item_id:
        abort(404)
    if att.document and os.path.exists(att.document.path):
        try:
            os.remove(att.document.path)
        except OSError:
            # Best-effort: the DB row is the source of truth. A missing/locked
            # file must not block deleting the attachment record.
            pass
    if att.document:
        thumbnails.remove(att.document.path)  # don't orphan the sibling thumb
    db.session.delete(att)
    db.session.commit()
    return "", 204


# ---------------------------------------------------------------------------
# Bin attachments — same behavior as item attachments.
# ---------------------------------------------------------------------------
def _get_bin(bin_id) -> Bin:
    b = get_owned_or_404(Bin, bin_id)
    return b


@bp.post("/bins/<bin_id>/attachments")
@login_required
def bin_upload(bin_id):
    b = _get_bin(bin_id)
    file = request.files.get("file")
    if not file:
        return jsonify({"error": "Select a file."}), 422

    atype = _upload_type(request.form.get("type", "attachment"))
    name = _clean_title(_fit(request.form.get("name") or file.filename))
    stored = f"{uuid.uuid4()}-{_fit(secure_filename(file.filename))}"
    path = os.path.join(current_app.config["attachments_dir"](), stored)
    file.save(path)
    if atype == "photo":
        thumbnails.generate(path)  # best-effort; a non-image just gets none

    doc = Document(title=name, path=path, group_id=current_group().id)
    db.session.add(doc)
    db.session.flush()

    is_primary = atype == "photo" and not any(a.primary for a in b.attachments)
    att = Attachment(type=atype, primary=is_primary, bin_id=b.id,
                     document_id=doc.id)
    db.session.add(att)
    db.session.commit()
    return jsonify(bin_out(b)), 201


@bp.get("/bins/<bin_id>/attachments/<attachment_id>")
@login_required
def bin_download(bin_id, attachment_id):
    _get_bin(bin_id)
    att = db.session.get(Attachment, attachment_id)
    if not att or att.bin_id != bin_id or not att.document:
        abort(404)  # a linked video has no file
    return _send_stored(att.document.path, att.document.title)


@bp.put("/bins/<bin_id>/attachments/<attachment_id>")
@login_required
def bin_update(bin_id, attachment_id):
    b = _get_bin(bin_id)
    att = db.session.get(Attachment, attachment_id)
    if not att or att.bin_id != bin_id:
        abort(404)
    data = json_body()
    was = att.type
    if "type" in data:
        att.type = _retype(att, data["type"])
    if "title" in data and att.document:
        att.document.title = _clean_title(data["title"])
    if att.type != was:
        _type_changed(att, b.attachments)
    if data.get("primary"):
        for other in b.attachments:
            other.primary = other.id == att.id
    db.session.commit()
    return jsonify(bin_out(b))


@bp.delete("/bins/<bin_id>/attachments/<attachment_id>")
@login_required
def bin_delete(bin_id, attachment_id):
    _get_bin(bin_id)
    att = db.session.get(Attachment, attachment_id)
    if not att or att.bin_id != bin_id:
        abort(404)
    if att.document and os.path.exists(att.document.path):
        try:
            os.remove(att.document.path)
        except OSError:
            # Best-effort: the DB row is the source of truth. A missing/locked
            # file must not block deleting the attachment record.
            pass
    if att.document:
        thumbnails.remove(att.document.path)  # don't orphan the sibling thumb
    db.session.delete(att)
    db.session.commit()
    return "", 204


# Standalone document download endpoint referenced by serialized attachments.
@bp.get("/documents/<document_id>")
@login_required
def get_document(document_id):
    doc = get_owned_or_404(Document, document_id)
    # A file with no attachment left belonged to something deleted (a vault reset
    # among them): nothing links to it, so nothing may read it.
    if doc.attachment is None or not vault.readable_attachment(doc.attachment):
        abort(404)
    if request.args.get("thumb"):
        # Serve the sibling thumbnail when one exists; pre-pipeline photos and
        # non-image files fall through to the original, so ?thumb=1 is always
        # safe for the UI to request.
        tp = thumbnails.thumb_path(doc.path)
        if os.path.isfile(tp):
            return send_file(tp, mimetype="image/jpeg",
                             download_name=doc.title)
    return _send_stored(doc.path, doc.title)


# ---------------------------------------------------------------------------
# How-to videos.
#
# A video is EITHER a link (YouTube/Vimeo embed inline, anything else opens in
# a new tab) or an uploaded file. It hangs off an item ("how this thing works")
# or a maintenance entry ("how to do this job"), so the right clip is present
# when a task comes due.
# ---------------------------------------------------------------------------

def _video_from_request(parent_kwargs: dict):
    """Build an unsaved Attachment from a link or an upload. Raises VideoError.

    The file is NOT written here — only once the row has passed validation, so a
    rejected request never leaves an orphan on disk.
    """
    upload = request.files.get("file")
    title = (request.form.get("title") if upload
             else (request.get_json(silent=True) or {}).get("title")) or ""
    att = Attachment(type="video", **parent_kwargs)
    pending = None

    if upload:
        mime = videos.video_mime(upload.filename or "")
        if not mime:
            raise videos.VideoError(
                "HomeHoard cannot play this file. Use one of these types: "
                f"{', '.join(sorted(videos.VIDEO_MIME_BY_EXT))}.")
        path = os.path.join(current_app.config["attachments_dir"](),
                            _stored_video_name(upload.filename))
        doc = Document(title=upload.filename or "video", path=path,
                       group_id=current_group().id)
        db.session.add(doc)
        db.session.flush()
        att.document_id = doc.id
        att.title = str(title)[:255].strip() or (upload.filename or "Video")
        pending = (upload, path)
    else:
        att.url = videos.normalize_url((request.get_json(silent=True) or {}).get("url", ""))
        att.title = str(title)[:255].strip() or "Video"

    videos.validate(att)
    return att, pending


def _stored_video_name(filename: str) -> str:
    """uuid + secure stem + the validated, lower-case extension. The extension is
    added back explicitly: secure_filename drops non-ASCII, so "видео.mp4" became
    "mp4" with no dot, and stream_video, which reads the type from the stored
    extension, then 404'd a video it had just accepted."""
    stem, ext = os.path.splitext(filename)
    stem = secure_filename(stem)[:100]
    return f"{uuid.uuid4()}-{stem}{ext.lower()}" if stem else f"{uuid.uuid4()}{ext.lower()}"


def _stored_video_mime(doc) -> str | None:
    """The inline type of a stored video, from the video allowlist only. The stored
    extension decides; a row saved before the extension was kept explicitly (its
    stored name has none, e.g. "<uuid>-mp4") falls back to the upload's name."""
    if os.path.splitext(doc.path)[1]:
        return videos.video_mime(doc.path)
    return videos.video_mime(doc.title or "")


def _create_video(parent_kwargs: dict):
    try:
        att, pending = _video_from_request(parent_kwargs)
    except videos.VideoError as exc:
        db.session.rollback()
        # CodeQL false positive (alert #85): VideoError is a typed validation
        # error; every raise site is a curated user-facing literal (see
        # services/videos.py). New raise sites must keep that contract.
        return jsonify({"error": str(exc)}), 422
    if pending:
        upload, path = pending
        upload.save(path)
    db.session.add(att)
    db.session.commit()
    return jsonify(attachment_out(att)), 201


@bp.post("/items/<item_id>/videos")
@login_required
def add_item_video(item_id):
    item = _get_item(item_id)
    return _create_video({"item_id": item.id})


@bp.post("/items/<item_id>/maintenance/<entry_id>/videos")
@login_required
def add_maintenance_video(item_id, entry_id):
    item = _get_item(item_id)
    entry = db.session.get(MaintenanceEntry, entry_id)
    # Checked against the item we already tenant-scoped, so an entry id from
    # another household 404s rather than accepting a video.
    if not entry or entry.item_id != item.id:
        abort(404)
    return _create_video({"maintenance_entry_id": entry.id})


def _get_video(attachment_id: str) -> Attachment:
    att = db.session.get(Attachment, attachment_id)
    if not att or att.type != "video":
        abort(404)
    # Tenancy: reach the owning item either directly or through the maintenance
    # entry, and check the group. Never trust the id alone.
    item = att.item or (att.maintenance_entry.item if att.maintenance_entry else None)
    if item is None or item.group_id != current_group().id or not vault.readable(item):
        abort(404)
    return att


@bp.get("/videos/<attachment_id>/stream")
@login_required
def stream_video(attachment_id):
    """Serve an uploaded video for inline playback.

    conditional=True (send_file's default) answers Range requests, which is what
    lets the player seek. The Content-Type comes from our own extension
    allowlist, never from the uploaded filename — that is what stops a file
    called "clip.mp4" full of HTML executing in the app's origin.
    """
    att = _get_video(attachment_id)
    if not att.document:
        abort(404)  # a link has nothing to stream
    mime = _stored_video_mime(att.document)
    if not mime or not os.path.isfile(att.document.path):
        abort(404)
    return send_file(att.document.path, mimetype=mime, conditional=True)


@bp.delete("/videos/<attachment_id>")
@login_required
def delete_video(attachment_id):
    att = _get_video(attachment_id)
    if att.document and att.document.path and os.path.exists(att.document.path):
        try:
            os.remove(att.document.path)
        except OSError:
            # Best-effort, matching the other attachment paths: the row is the
            # source of truth and a missing file must not block the delete.
            pass
    db.session.delete(att)
    db.session.commit()
    return "", 204

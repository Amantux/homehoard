import logging
import secrets
from datetime import datetime, timezone, timedelta

from flask import Blueprint, current_app, jsonify

from ..extensions import db, limiter
from ..models import GroupInvitation, Item, Label, Location, User, VaultAttempt, hash_token
from ..auth import (
    DEFAULT_EMAIL, current_group, current_user, is_builtin_account, login_required, no_api_key,
    owner_required,
)
from ..schemas.serializers import group_out, iso
from ..services import money
from ..services import vault
from ..services.password_reset import give_temporary_password
from ._scoping import get_owned_or_404
from ._validation import abort_fields, json_body

bp = Blueprint("groups", __name__)
_LOGGER = logging.getLogger("homehoard.auth")


@bp.get("/groups")
@login_required
def get_group():
    return jsonify(group_out(current_group()))


@bp.put("/groups")
@owner_required
def update_group():
    data = json_body()
    group = current_group()
    if "name" in data:
        group.name = data["name"]
    if "currency" in data:
        group.currency = data["currency"]
    db.session.commit()
    return jsonify(group_out(group))


# An invitation is a reusable credential to join the household, so its reach is
# bounded rather than caller-chosen.
MAX_INVITATION_USES = 50
MAX_INVITATION_DAYS = 30


@bp.post("/groups/invitations")
@owner_required
def create_invitation():
    data = json_body()
    group = current_group()
    try:
        uses = int(data.get("uses", 1) or 1)
    except (TypeError, ValueError):
        return jsonify({"error": "uses must be a whole number"}), 422
    if not 1 <= uses <= MAX_INVITATION_USES:
        abort_fields({"uses": f"must be between 1 and {MAX_INVITATION_USES}"},
                     f"The number of uses must be from 1 to {MAX_INVITATION_USES}.")
    raw_days = data.get("expiresAt", 7)
    # A whole number of days; anything else (homebox clients send a date) keeps the
    # default, as before.
    days = raw_days if isinstance(raw_days, int) and not isinstance(raw_days, bool) else 7
    if not 1 <= days <= MAX_INVITATION_DAYS:
        abort_fields({"expiresAt": f"must be between 1 and {MAX_INVITATION_DAYS} days"},
                     f"An invitation can last from 1 to {MAX_INVITATION_DAYS} days.")
    token = secrets.token_urlsafe(24)
    inv = GroupInvitation(
        # Only the hash is stored, like an API key: the raw token is shown once, here.
        token=hash_token(token),
        uses=uses,
        expires_at=(datetime.now(timezone.utc) + timedelta(days=days)).isoformat(),
        group_id=group.id,
    )
    db.session.add(inv)
    db.session.commit()
    return jsonify({"id": inv.id, "token": token, "uses": uses,
                    "expiresAt": inv.expires_at}), 201


def _invitation_out(inv):
    # Never the token: only its hash is kept, and it would be a way in.
    return {"id": inv.id, "uses": inv.uses, "expiresAt": inv.expires_at,
            "createdAt": iso(inv.created_at)}


@bp.get("/groups/invitations")
@owner_required
def list_invitations():
    invs = (db.session.query(GroupInvitation)
            .filter_by(group_id=current_group().id)
            .order_by(GroupInvitation.created_at.asc()).all())
    return jsonify([_invitation_out(i) for i in invs])


@bp.delete("/groups/invitations/<inv_id>")
@owner_required
def revoke_invitation(inv_id):
    db.session.delete(get_owned_or_404(GroupInvitation, inv_id))
    db.session.commit()
    return "", 204


def _member_out(u):
    # builtIn: the shared local account remove_member refuses, so the UI can say so
    # up front instead of offering an action that only ever 409s.
    return {"id": u.id, "name": u.name, "email": u.email, "isOwner": bool(u.is_owner),
            "ha": bool(u.ha_user_id), "builtIn": u.email == DEFAULT_EMAIL,
            "createdAt": iso(u.created_at)}


def _other_owners(user) -> int:
    return db.session.query(User).filter(
        User.group_id == user.group_id, User.is_owner.is_(True), User.id != user.id).count()


@bp.get("/groups/members")
@owner_required
def list_members():
    users = (db.session.query(User).filter_by(group_id=current_group().id)
             .order_by(User.created_at.asc()).all())
    return jsonify([_member_out(u) for u in users])


@bp.delete("/groups/members/<user_id>")
@owner_required
@no_api_key  # membership is for a person signed in, not a key acting as its owner
def remove_member(user_id):
    """Remove someone from the household: their account, API keys, notifiers and
    vault unlocks go with it. Not yourself (that is DELETE /users/self), not the
    last owner, and not the built-in local account the HA integration token is
    bound to. An HA user removed here is provisioned again, as a member, the next
    time they open HomeHoard through Home Assistant."""
    target = get_owned_or_404(User, user_id)
    if target.id == current_user().id:
        return jsonify({"error": "You cannot remove yourself. Ask another "
                                 "owner to remove you."}), 409
    if target.email == DEFAULT_EMAIL:
        return jsonify({"error": "You cannot remove the built-in local account. "
                                 "Home Assistant uses it to connect."}), 409
    if target.is_owner and _other_owners(target) == 0:
        return jsonify({"error": "You cannot remove the last owner of this household."}), 409
    vault.lock_all_for_user(target.id)  # an unlock row names its user; commits
    db.session.query(VaultAttempt).filter_by(scope_key=f"user:{target.id}").delete(
        synchronize_session=False)
    db.session.delete(target)  # cascades to their API keys and notifiers
    db.session.commit()
    return "", 204


@bp.put("/groups/members/<user_id>/owner")
@owner_required
@no_api_key
def set_member_owner(user_id):
    """Grant (``{"isOwner": true}``) or revoke owner. Revoking is refused when it
    would leave the household with no owner."""
    target = get_owned_or_404(User, user_id)  # first: another household's id is a 404
    is_owner = json_body().get("isOwner")
    if type(is_owner) is not bool:
        abort_fields({"isOwner": "must be true or false"}, "isOwner must be true or false")
    if not is_owner and target.is_owner and _other_owners(target) == 0:
        return jsonify({"error": "This is the last owner of the household. Make "
                                 "another member an owner first."}), 409
    target.is_owner = is_owner
    db.session.commit()
    return jsonify(_member_out(target))


@bp.post("/groups/members/<user_id>/reset-password")
@owner_required
@no_api_key  # it answers with a way to sign in as someone, which could do what keys can't
@limiter.limit("10/hour")
def reset_member_password(user_id):
    """Give a member who forgot theirs a temporary password, shown once, here. Their
    sessions end, and the next one can only choose a new password. Not for another
    owner: an owner must not be able to sign in as one. That is the reset command."""
    target = get_owned_or_404(User, user_id)  # first: another household's id is a 404
    if current_app.config["DISABLE_AUTH"]:
        return jsonify({"error": "Sign-in is off, so there are no passwords to reset."}), 409
    if is_builtin_account(target):
        return jsonify({"error": "This person signs in through Home Assistant and has no "
                                 "HomeHoard password."}), 409
    if target.id == current_user().id:
        return jsonify({"error": "To change your own password, open the account menu and "
                                 "select Change password."}), 409
    if target.is_owner:
        return jsonify({"error": "You cannot reset the password of another owner. The person "
                                 "who runs the server can do it with the reset command."}), 403
    temporary = give_temporary_password(target)
    _LOGGER.warning("password reset for user %s by owner %s", target.id, current_user().id)
    return jsonify({"temporaryPassword": temporary})


@bp.get("/groups/statistics")
@login_required
def statistics():
    group = current_group()
    items = vault.visible(db.session.query(Item).filter_by(group_id=group.id)).all()
    total_price = money.total((i.purchase_price, i.quantity) for i in items)
    return jsonify(
        {
            "totalItems": len(items),
            "totalLabels": db.session.query(Label).filter_by(group_id=group.id).count(),
            "totalLocations": db.session.query(Location)
            .filter_by(group_id=group.id)
            .count(),
            "totalUsers": db.session.query(User).filter_by(group_id=group.id).count(),
            "totalWithWarranty": sum(
                1 for i in items if i.lifetime_warranty or i.warranty_expires
            ),
            "totalItemPrice": money.out(total_price),
            # The rows GET /items?missing=value lists: visible, and not archived.
            "itemsWithoutValue": sum(
                1 for i in items if not i.archived
                and not money.out(money.line_total(i.purchase_price, i.quantity))
            ),
        }
    )


@bp.get("/groups/statistics/purchase-price")
@login_required
def purchase_price_stats():
    """Time-series of purchase price. Simplified monthly aggregation."""
    group = current_group()
    items = (
        vault.visible(db.session.query(Item))
        .filter(Item.group_id == group.id, Item.purchase_date.isnot(None))
        .all()
    )
    buckets = {}
    for i in items:
        key = i.purchase_date.strftime("%Y-%m")
        buckets[key] = buckets.get(key, money.ZERO) + money.line_total(
            i.purchase_price, i.quantity)
    entries = [{"date": k, "value": money.out(v)} for k, v in sorted(buckets.items())]
    total = sum(buckets.values(), money.ZERO)
    return jsonify({"total": money.out(total), "entries": entries})


@bp.get("/groups/statistics/labels")
@login_required
def label_stats():
    group = current_group()
    labels = db.session.query(Label).filter_by(group_id=group.id).all()
    return jsonify(
        [
            {
                "id": lbl.id,
                "name": lbl.name,
                "total": money.out(money.total(
                    (i.purchase_price, i.quantity) for i in vault.readable_items(lbl.items))),
            }
            for lbl in labels
        ]
    )


@bp.get("/groups/statistics/locations")
@login_required
def location_stats():
    group = current_group()
    locs = db.session.query(Location).filter_by(group_id=group.id).all()
    return jsonify(
        [
            {
                "id": loc.id,
                "name": loc.name,
                "total": money.out(money.total(
                    (i.purchase_price, i.quantity) for i in vault.readable_items(loc.items))),
            }
            for loc in locs
        ]
    )

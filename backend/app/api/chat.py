"""Conversational HomeHoard-assistant endpoints.

A chat surface over the same inventory the app already exposes: the model looks
things up with tools and answers. Sessions + messages are persisted so a
conversation survives a reload, and each session is its starter's alone.
"""
import json
import logging
import re

from flask import Blueprint, abort, jsonify, Response, stream_with_context
from sqlalchemy import or_
from sqlalchemy.orm import selectinload

from ..extensions import db, limiter
from ..models import ChatSession, ChatMessage, utcnow
from ..auth import login_required, current_group, current_user
from ..logging_setup import request_id_var
from ..services import vault
from .vault import unlock_attempt_allowed
from ._scoping import get_owned_or_404
from ._validation import json_body
from ..schemas.serializers import (
    chat_session_out, chat_session_summary, chat_message_out,
)
from ..services.ai.base import KeyElsewhere, ModelNotFound, ProviderError, safe_upstream_detail
from ..services.ai.registry import get_provider
from ..services.ai.agent import run_chat, run_chat_stream, actions_from_trace

bp = Blueprint("chat", __name__)

_LOGGER = logging.getLogger("homehoard.chat")

# One chat message (HH-24): a question, not a document — and every later turn re-sends
# it to the provider as history.
MAX_MESSAGE_CHARS = 4000


def _provider_error_message(exc: ProviderError) -> str:
    """Curated text for a failed provider call: the upstream detail goes to the
    log (scrubbed, with the request id) and the client gets only the id. Not the word
    "provider": the chat panel takes an error holding it to mean none is set up."""
    if isinstance(exc, (KeyElsewhere, ModelNotFound)):
        return str(exc)   # curated: it names the setting to change
    rid = request_id_var.get()
    _LOGGER.warning("AI provider error (ref %s): %s", rid, safe_upstream_detail(exc))
    return f"The AI service returned an error (ref {rid}). Try again."


def _may_open(session) -> bool:
    """A chat is its starter's alone (HH-09): another member reading, deleting or
    posting into it would put words in their mouth that the model replays. A session
    from before chats had an owner (user_id NULL) is the household owners'."""
    me = current_user()
    return session.user_id == me.id or (session.user_id is None and bool(me.is_owner))


def _get_session(session_id) -> ChatSession:
    session = get_owned_or_404(ChatSession, session_id)
    if not _may_open(session):
        abort(404)  # like a foreign id: someone else's chat is indistinguishable from none
    return session


@bp.get("/chat/sessions")
@login_required
def list_sessions():
    me = current_user()
    mine = ChatSession.user_id == me.id
    if me.is_owner:
        mine = or_(mine, ChatSession.user_id.is_(None))
    sessions = (
        db.session.query(ChatSession)
        .filter(ChatSession.group_id == current_group().id, mine)
        # A title depends on the first turn alone, so that is all a listing loads.
        .options(selectinload(ChatSession.messages.and_(ChatMessage.position < 2)))
        .order_by(ChatSession.updated_at.desc())
        .all()
    )
    withhold = vault.locked_terms(current_group().id)
    return jsonify({"items": [chat_session_summary(s, withhold) for s in sessions]})


@bp.get("/chat/sessions/<session_id>")
@login_required
def get_session(session_id):
    return jsonify(chat_session_out(_get_session(session_id),
                                    vault.locked_terms(current_group().id)))


@bp.delete("/chat/sessions/<session_id>")
@login_required
def delete_session(session_id):
    db.session.delete(_get_session(session_id))
    db.session.commit()
    return "", 204


def _next_position(session) -> int:
    return (max((m.position for m in session.messages), default=-1)) + 1


def _history(session) -> list[dict]:
    """The conversation so far as the model gets it: what this session may read, or
    the assistant would repeat a hidden item's name to a locked session."""
    withheld = vault.withheld_lines(session, vault.locked_terms(session.group_id))
    return [{"role": m.role, "content": vault.WITHHELD if m.id in withheld else m.content}
            for m in session.messages]


# What lands in history instead of the phrase. The phrase itself must never be
# persisted or forwarded — history is re-sent to the provider on every later turn.
_PHRASE_PLACEHOLDER = "[vault passphrase]"


def _hands_a_phrase(t) -> bool:
    return (t.get("tool") == "unhide_items" and isinstance(t.get("args"), dict)
            and bool(t["args"].get("phrase")))


def _without_phrase(trace, text: str) -> str:
    """A line to persist: the model was handed the phrase in a message and passed it on,
    so that message holds it, however the model spelled it."""
    for t in filter(_hands_a_phrase, trace):
        words = str(t["args"]["phrase"]).split()
        if words:
            text = re.sub(r"\s+".join(map(re.escape, words)), _PHRASE_PLACEHOLDER, text,
                          flags=re.IGNORECASE)
    return text


def _stored_trace(trace, stamp) -> str:
    """The trace to persist, with the stamp taken as the turn began: open instead if the
    vault is now (a tool can open it midway; one that started open is stamped so already).
    It keeps that a phrase was tried, as a turn with one is withheld, but not the phrase."""
    kept = [{**t, "args": {**t["args"], "phrase": _PHRASE_PLACEHOLDER}} if _hands_a_phrase(t) else t
            for t in trace]
    return json.dumps([*kept, vault.OPEN_VAULT_TURN if vault.is_unlocked() else stamp])


def _trace_needs_passphrase(trace) -> bool:
    """Did this turn's unhide_items call come back asking for the passphrase?"""
    return any(t.get("tool") == "unhide_items"
               and isinstance(t.get("result"), dict)
               and t["result"].get("needsPassphrase")
               for t in trace)


def _vault_phrase_turn(session, phrase: str) -> str:
    """Consume an awaiting-vault-phrase turn entirely server-side.

    Calls vault.unlock directly with the inbound text, clears the flag either
    way (a retry goes back through the tool ask — never straight to the LLM),
    persists only a redacted placeholder as the user message, and returns the
    assistant-style reply."""
    group = current_group()
    session.awaiting_vault_phrase = False
    stamp = vault.turn_stamp(group.id, session.messages)
    if not unlock_attempt_allowed():
        # Same bucket as POST /vault/unlock: no attempt is made once exhausted.
        reply = "Too many passphrase attempts. Try again later."
    elif vault.unlock(group, current_user(), phrase):
        n = vault.hidden_count(group.id)
        reply = f"Unlocked. You can now see {n} hidden item{'s' if n != 1 else ''}."
    else:
        reply = ("The passphrase is not correct. The vault stays locked. "
                 "To try again, ask me to unlock the vault.")
    pos = _next_position(session)
    db.session.add_all([
        ChatMessage(role="user", content=_PHRASE_PLACEHOLDER, position=pos,
                    session_id=session.id),
        ChatMessage(role="assistant", content=reply, position=pos + 1,
                    tool_trace=_stored_trace([], stamp), session_id=session.id),
    ])
    session.updated_at = utcnow()
    db.session.commit()
    return reply


@bp.post("/chat")
@login_required
@limiter.limit("30 per minute")
def chat():
    """Send a message to the assistant. Creates a session if none is given."""
    data = json_body()
    message = str(data.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Enter a message."}), 422
    if len(message) > MAX_MESSAGE_CHARS:
        return jsonify({"error": f"This message is too long. Use "
                                 f"{MAX_MESSAGE_CHARS} characters or fewer."}), 422

    gid = current_group().id
    session_id = data.get("sessionId")
    if session_id:
        session = _get_session(session_id)
        # Awaiting the vault passphrase: this message IS the phrase. Handle it
        # entirely server-side — no provider call, nothing verbatim in history.
        if session.awaiting_vault_phrase:
            reply = _vault_phrase_turn(session, message)
            return jsonify({
                "sessionId": session.id,
                "reply": reply,
                "actions": [],
                "message": chat_message_out(session.messages[-1]),
            })
    else:
        session = None

    try:
        provider = get_provider()
    except ProviderError as exc:
        # CodeQL flags str(exc) at a response boundary; verified false positive
        # (alerts #87/#88): ProviderError is a TYPED domain error whose every
        # raise site is a curated literal ("No AI provider configured.") or
        # upstream detail already scrubbed by safe_upstream_detail(). New raise
        # sites must keep that contract — never embed raw upstream bodies.
        return jsonify({"error": str(exc)}), 503

    stamp = vault.turn_stamp(gid, session.messages if session else ())
    phrase_hash = current_group().vault_passphrase_hash
    if session is None:
        session = ChatSession(title=message[:60] or "New chat", group_id=gid,
                              user_id=current_user().id)
        db.session.add(session)
        db.session.flush()

    history = _history(session)

    try:
        result = run_chat(gid, provider, history, message)
    except ProviderError as exc:
        # Discard the flushed-but-uncommitted session so a failed turn leaves no
        # phantom session behind.
        db.session.rollback()
        return jsonify({"error": _provider_error_message(exc)}), 502

    pos = _next_position(session)
    stored, reply, trace = vault.sealed_if_reset(
        gid, phrase_hash, vault.is_unlocked() or stamp == vault.OPEN_VAULT_TURN,
        _without_phrase(result["trace"], message),
        _without_phrase(result["trace"], result["reply"]), _stored_trace(result["trace"], stamp))
    if not session_id:
        session.title = stored[:60]
    user_msg = ChatMessage(role="user", content=stored, position=pos, session_id=session.id)
    assistant_msg = ChatMessage(role="assistant", content=reply, tool_trace=trace,
                                position=pos + 1, session_id=session.id)
    db.session.add_all([user_msg, assistant_msg])
    # The tool asked for the passphrase: flag the session so the next inbound
    # message is intercepted before it can reach the provider or history.
    if _trace_needs_passphrase(result["trace"]):
        session.awaiting_vault_phrase = True
    # Touch the parent so most-recently-used sessions sort first (adding child
    # messages alone doesn't fire the session's onupdate).
    session.updated_at = utcnow()
    db.session.commit()

    return jsonify({
        "sessionId": session.id,
        "reply": result["reply"],
        "actions": actions_from_trace(result["trace"]),
        "message": chat_message_out(assistant_msg),
    })


@bp.post("/chat/stream")
@login_required
@limiter.limit("30 per minute")
def chat_stream():
    """Streaming twin of :func:`chat`: an NDJSON stream (one JSON object per line)
    of ``{"type":"delta","text"}`` / ``{"type":"tool","name"}`` events, ending with
    a terminal ``{"type":"done", sessionId, reply, actions, message}`` — or
    ``{"type":"error","error"}``. Same single-commit / rollback model as ``chat``;
    the persistence + commit run inside the generator once the loop finishes."""
    data = json_body()
    message = str(data.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Enter a message."}), 422
    if len(message) > MAX_MESSAGE_CHARS:
        return jsonify({"error": f"This message is too long. Use "
                                 f"{MAX_MESSAGE_CHARS} characters or fewer."}), 422

    gid = current_group().id
    session_id = data.get("sessionId")
    # Validate an existing session up front (a bad id is a normal 404, not a stream);
    # its history is read here, but ALL writes happen inside the generator so the
    # session INSERT and the message INSERTs share one transaction/commit.
    existing = _get_session(session_id) if session_id else None

    # Awaiting the vault passphrase: this message IS the phrase. Same
    # short-circuit as the plain endpoint, dressed as a two-event stream.
    if existing is not None and existing.awaiting_vault_phrase:
        reply = _vault_phrase_turn(existing, message)
        body = (json.dumps({"type": "delta", "text": reply}) + "\n"
                + json.dumps({
                    "type": "done",
                    "sessionId": existing.id,
                    "reply": reply,
                    "actions": [],
                    "message": chat_message_out(existing.messages[-1]),
                }) + "\n")
        return Response(body, mimetype="application/x-ndjson",
                        headers={"Cache-Control": "no-cache",
                                 "X-Accel-Buffering": "no"})

    try:
        provider = get_provider()
    except ProviderError as exc:
        # CodeQL flags str(exc) at a response boundary; verified false positive
        # (alerts #87/#88): ProviderError is a TYPED domain error whose every
        # raise site is a curated literal ("No AI provider configured.") or
        # upstream detail already scrubbed by safe_upstream_detail(). New raise
        # sites must keep that contract — never embed raw upstream bodies.
        return jsonify({"error": str(exc)}), 503
    history = _history(existing) if existing is not None else []
    stamp = vault.turn_stamp(gid, existing.messages if existing is not None else ())
    phrase_hash = current_group().vault_passphrase_hash
    uid = current_user().id

    def generate():
        if existing is not None:
            # This runs after the view has returned, and the database session that
            # loaded `existing` went with it: a write to that copy would be lost.
            session = db.session.get(ChatSession, existing.id)
        else:
            session = ChatSession(title=message[:60] or "New chat", group_id=gid,
                                  user_id=uid)
            db.session.add(session)
            db.session.flush()

        reply, trace = "", []
        try:
            for ev in run_chat_stream(gid, provider, history, message):
                if ev["type"] == "delta":
                    yield json.dumps({"type": "delta", "text": ev["text"]}) + "\n"
                elif ev["type"] == "tool":
                    yield json.dumps({"type": "tool", "name": ev["name"]}) + "\n"
                elif ev["type"] == "done":
                    reply, trace = ev["reply"], ev["trace"]
        except ProviderError as exc:
            db.session.rollback()
            yield json.dumps({"type": "error", "error": _provider_error_message(exc)}) + "\n"
            return
        except Exception:  # noqa: BLE001 - never leak a stack into the stream
            db.session.rollback()
            yield json.dumps({"type": "error", "error": "The assistant failed. Try again."}) + "\n"
            return

        try:
            pos = _next_position(session)
            stored, kept, kept_trace = vault.sealed_if_reset(
                gid, phrase_hash, vault.is_unlocked() or stamp == vault.OPEN_VAULT_TURN,
                _without_phrase(trace, message), _without_phrase(trace, reply),
                _stored_trace(trace, stamp))
            if existing is None:
                session.title = stored[:60]
            user_msg = ChatMessage(role="user", content=stored, position=pos,
                                   session_id=session.id)
            assistant_msg = ChatMessage(role="assistant", content=kept, tool_trace=kept_trace,
                                        position=pos + 1, session_id=session.id)
            db.session.add_all([user_msg, assistant_msg])
            if _trace_needs_passphrase(trace):
                session.awaiting_vault_phrase = True
            session.updated_at = utcnow()
            db.session.commit()
        except Exception:  # noqa: BLE001 - a commit failure must surface, not end silently
            db.session.rollback()
            yield json.dumps({"type": "error", "error": "HomeHoard could not save the reply. Try again."}) + "\n"
            return
        yield json.dumps({
            "type": "done",
            "sessionId": session.id,
            "reply": reply,
            "actions": actions_from_trace(trace),
            "message": chat_message_out(assistant_msg),
        }) + "\n"

    # NDJSON + no proxy buffering so tokens reach the browser incrementally
    # (Home Assistant ingress / nginx honour X-Accel-Buffering).
    return Response(
        stream_with_context(generate()),
        mimetype="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

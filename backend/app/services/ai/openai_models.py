"""What OpenAI's own pages say about the models HomeHoard names. Read on 26 December 2026:
https://developers.openai.com/api/docs/deprecations and .../models/gpt-6-luna
"""
from __future__ import annotations

from urllib.parse import urlsplit

from ...settings import FIELDS_BY_NAME

DEFAULT_MODEL = FIELDS_BY_NAME["OPENAI_MODEL"].default   # gpt-6-luna

SHUTDOWN_DATE = "14 January 2027"
_SHUT_DOWN = frozenset((
    "gpt-4o", "gpt-4o-2024-08-06", "gpt-4o-2024-11-20",
    "gpt-4o-mini", "gpt-4o-mini-2024-07-18",
    "gpt-4.1", "gpt-4.1-2025-04-14", "gpt-4.1-mini", "gpt-4.1-mini-2025-04-14"))


def asks_openai(base_url) -> bool:
    """OpenAI itself (also what a blank address means), not a server that speaks its
    protocol."""
    try:
        parts = urlsplit((base_url or "").strip() or "https://api.openai.com")
        return ((parts.scheme, parts.hostname, parts.port or 443)
                == ("https", "api.openai.com", 443))
    except ValueError:
        return False


def is_shut_down(model, base_url) -> bool:
    """Only at OpenAI itself: another server may keep the name."""
    return asks_openai(base_url) and (model or "").strip() in _SHUT_DOWN


def shutdown_notice(model, base_url) -> dict | None:
    """For the settings page, when OpenAI is shutting the chosen model down: what to
    say, and the model to use instead."""
    if not is_shut_down(model, base_url):
        return None
    return {"use": DEFAULT_MODEL,
            "text": f"OpenAI shuts {model.strip()} down on {SHUTDOWN_DATE}. AI features that "
                    "use it stop working then."}


def _is_default(model) -> bool:
    # Gateways put the vendor first: "openai/gpt-6-luna".
    return (model or "").strip().rpartition("/")[2] == DEFAULT_MODEL


def chat_params(model, base_url, max_tokens) -> dict:
    """What Chat Completions needs beside the messages.

    OpenAI replaced max_tokens, and its newer models may refuse it; compatible servers
    often know only max_tokens. gpt-6-luna reasons unless told not to, and takes tools
    here only when it does not. Other models may refuse that field, so they get none."""
    limit = "max_completion_tokens" if asks_openai(base_url) else "max_tokens"
    return {"model": model, limit: max_tokens,
            **({"reasoning_effort": "none"} if _is_default(model) else {})}

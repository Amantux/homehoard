"""What OpenAI's own pages say about the models HomeHoard names. Read on 26 December 2026:
https://developers.openai.com/api/docs/deprecations and .../models/gpt-6-luna
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

DEFAULT_MODEL = "gpt-6-luna"
# For any other server that speaks the protocol: a gateway or an Azure deployment may
# have only this name, so its default and its requests stay as they were.
GATEWAY_MODEL = "gpt-4o-mini"

SHUTDOWN_DATE = "14 January 2027"
_SHUT_DOWN = frozenset((
    "gpt-4o", "gpt-4o-2024-08-06", "gpt-4o-2024-11-20",
    "gpt-4o-mini", "gpt-4o-mini-2024-07-18",
    "gpt-4.1", "gpt-4.1-2025-04-14", "gpt-4.1-mini", "gpt-4.1-mini-2025-04-14"))


def asks_openai(base_url) -> bool:
    """OpenAI itself or one of its regional hosts (eu.api.openai.com), not a server that
    speaks its protocol. With no URL the SDK reads OPENAI_BASE_URL, then asks OpenAI."""
    url = ((base_url or "").strip() or os.environ.get("OPENAI_BASE_URL")
           or "https://api.openai.com/v1")
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return False
    return host == "api.openai.com" or host.endswith(".api.openai.com")


def default_model(base_url) -> str:
    return DEFAULT_MODEL if asks_openai(base_url) else GATEWAY_MODEL


def is_shut_down(model, base_url) -> bool:
    """Only at OpenAI itself: another server may keep the name."""
    return asks_openai(base_url) and (model or "").strip() in _SHUT_DOWN


def shutdown_notice(model, base_url) -> dict | None:
    """For the settings page, when OpenAI is shutting down the model in use: what to say,
    and the model to use instead."""
    if not is_shut_down(model, base_url):
        return None
    return {"use": DEFAULT_MODEL,
            "text": f"OpenAI's shutdown date for {model.strip()} is {SHUTDOWN_DATE}. After "
                    "that, AI features that use it stop working."}


def chat_params(model, base_url, max_tokens) -> dict:
    """What Chat Completions needs beside the messages.

    OpenAI replaced max_tokens, and its newer models may refuse it; compatible servers
    often know only max_tokens. gpt-6-luna reasons unless told not to, and takes tools
    here only when it does not. Other models may refuse that field, so they get none."""
    if not asks_openai(base_url):
        return {"model": model, "max_tokens": max_tokens}
    return {"model": model, "max_completion_tokens": max_tokens,
            **({"reasoning_effort": "none"} if model == DEFAULT_MODEL else {})}

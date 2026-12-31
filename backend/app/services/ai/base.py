"""Pluggable AI provider interface.

HomeHoard talks to LLMs through a single small interface so the app code never
depends on a specific vendor. Three adapters ship: Ollama, OpenAI-compatible, and
Claude (see the sibling modules); the active one is chosen by ``HBOX_AI_PROVIDER``
or the in-app setting.

Two operations cover every feature:

* ``complete_json`` — one-shot "return structured data" (item enrichment, barcode
  identification, categorization, clustering). Portable across vendors by prompting
  for JSON and parsing, rather than relying on any one vendor's structured-output API.
* ``chat`` — a conversational turn with optional tool-calling, used by the chat
  assistant. Tool wiring is exercised by the chat milestone; the shape is defined
  here so all adapters implement it uniformly.
"""
from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import NoReturn

# The credential pattern lives in app.logsafe: it is applied both here (at the
# raise site, for text that reaches an API client) and as a logging filter over
# every record we write. One definition, two consumers.
from ...logsafe import SECRETISH as _SECRETISH
from .openai_models import SHUTDOWN_DATE


_MAX_UPSTREAM_DETAIL = 200
# A ProviderError message is curated text plus (at most) one 200-char upstream
# detail, so its cap is wider: it must only stop runaway bodies, not trim the
# curated prefix.
_MAX_PROVIDER_ERROR = 500


def _redact_text(text: str, limit: int) -> str:
    """Credential-free, single-line, truncated copy of `text`."""
    text = _SECRETISH.sub("[redacted]", text or "")
    text = " ".join(text.split())  # collapse multi-line response bodies
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text


class ProviderError(RuntimeError):
    """Raised when a provider is misconfigured or the upstream call fails.

    Its message reaches API clients (endpoints and job.error return
    ``str(exc)``), so it is redacted at construction — a raise site that
    interpolates raw upstream text can't leak a credential.
    """

    def __init__(self, message: object = "", *args: object) -> None:
        super().__init__(_redact_text(str(message), _MAX_PROVIDER_ERROR), *args)


class ModelNotFound(ProviderError):
    """The server answered that it has no such model. Every other call would get the same
    answer, so a job stops instead of skipping the item. ``str()`` is for the person and
    quotes nothing upstream. It never says "provider": the chat panel takes an error with
    that word to mean that none is set up."""


class KeyElsewhere(ProviderError):
    """There is a key, but for another server. Any member can read this message, so it
    names no server, and it does not say "provider" either (see ModelNotFound)."""

    def __init__(self) -> None:
        super().__init__(
            "The API key is for another AI server, so HomeHoard does not send it to the "
            "server in use. The owner of the first household can enter the key for this "
            "server on the Tools page.")


# "The model `x` does not exist" (OpenAI, vLLM), "model 'x' not found" (Ollama) and
# "model: x" (Anthropic), but not a path with "/models/" in it.
_NO_MODEL = re.compile(r"^model: \S|(?<![/\w])model:?\s+\S+\s+(?:does not exist|not found)", re.I)


def _says_no_such_model(exc: BaseException) -> bool:
    response = getattr(exc, "response", None)
    if getattr(response, "status_code", None) not in (400, 403, 404):
        return False
    try:
        body = response.json()
        error = body.get("error") or body              # vLLM may send it flat
    except (ValueError, AttributeError, RuntimeError):   # RuntimeError: a body not read
        return False
    if isinstance(error, dict):
        if error.get("code") in ("model_not_found", "DeploymentNotFound"):   # OpenAI, Azure
            return True
        error = error.get("message")
    error = str(error or "")
    return ("invalid model name" in error.lower()      # LiteLLM, with a 400
            or response.status_code == 404 and bool(_NO_MODEL.search(error)))


def safe_upstream_detail(exc: BaseException, limit: int = _MAX_UPSTREAM_DETAIL) -> str:
    """A short, credential-free summary of an upstream failure.

    Provider SDK/HTTP exceptions get surfaced to API clients (the endpoints
    return ``str(exc)``), so the raw text must never carry an API key, a URL
    with embedded userinfo, or a full response body. Keeps the exception type
    plus a redacted, truncated message — enough to debug "connection refused"
    vs "401 unauthorized" without leaking the secret that caused it.
    """
    detail = _redact_text(str(exc), limit)
    kind = type(exc).__name__
    return f"{kind}: {detail}" if detail else kind


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class ChatResult:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class AIProvider(ABC):
    """Common surface implemented by every provider adapter."""

    #: short stable id, e.g. "ollama" | "openai" | "claude"
    name: str = "base"

    model: str = ""
    #: where the person changes ``model``; a job with its own preference says so
    model_setting: str = "on the Tools page"
    #: there is a key, but for another server
    key_withheld: bool = False

    def _failed(self, label: str, exc: BaseException, shut_down=False, use="") -> NoReturn:
        """Raise the ``ProviderError`` for a failed call. ``use``: the model to suggest."""
        if (self.key_withheld and getattr(getattr(exc, "response", None), "status_code", None)
                in (401, 403)):
            raise KeyElsewhere() from exc
        if not _says_no_such_model(exc):
            raise ProviderError(
                f"{self.name} request failed: {safe_upstream_detail(exc)}") from exc
        why = (f"OpenAI's shutdown date for it is {SHUTDOWN_DATE}." if shut_down
               else "It may be shut down, mistyped or not open to your key.")
        raise ModelNotFound(f"{label} has no model “{self.model}”. {why} Choose "
                            f"{use or 'another model'} {self.model_setting}.") from exc

    @abstractmethod
    def available(self) -> bool:
        """True when this provider has the config (key/host/model) it needs."""

    @abstractmethod
    def _complete(self, system: str, prompt: str, max_tokens: int) -> str:
        """Return the model's raw text for a single system+user exchange."""

    @abstractmethod
    def chat(
        self,
        messages: list[dict],
        system: str = "",
        tools: list[dict] | None = None,
        max_tokens: int = 2048,
    ) -> ChatResult:
        """One conversational turn. ``messages`` is a list of {role, content}.

        ``tools`` uses the neutral schema ``[{name, description, parameters}]``
        (JSON-Schema ``parameters``); adapters translate to their own format.
        """

    def chat_stream(
        self,
        messages: list[dict],
        system: str = "",
        tools: list[dict] | None = None,
        max_tokens: int = 2048,
    ):
        """Stream one conversational turn.

        Yields ``{"type": "delta", "text": str}`` events as text arrives, then
        exactly one terminal ``{"type": "final", "result": ChatResult}`` carrying
        the full content + any tool calls. The default has no real streaming — it
        runs the blocking :meth:`chat` and emits its whole content as one delta;
        adapters override this with true token streaming.
        """
        result = self.chat(messages, system=system, tools=tools, max_tokens=max_tokens)
        if result.content:
            yield {"type": "delta", "text": result.content}
        yield {"type": "final", "result": result}

    def complete_json(
        self, prompt: str, system: str = "", max_tokens: int = 4096
    ) -> dict:
        """Prompt for JSON and return the parsed object.

        A JSON-only instruction is appended to whatever ``system`` is given so
        the contract holds regardless of vendor.
        """
        sys = (system + "\n\n" if system else "") + (
            "Respond with a single valid JSON value and nothing else — no prose, "
            "no markdown fences, no explanation."
        )
        raw = self._complete(sys, prompt, max_tokens)
        return extract_json(raw)


def extract_json(text: str) -> dict:
    """Parse a JSON *object* from model output, tolerating fences/prose.

    Raises ``ProviderError`` on anything that isn't a JSON object — including
    valid-but-wrong-shape output like a bare array or scalar — so callers never
    have to defend against a non-dict return.
    """
    text = (text or "").strip()
    # Strip a ```json … ``` fence if present.
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    parsed = None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        # Last resort: grab the outermost {...} span.
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
            except json.JSONDecodeError as exc:
                raise ProviderError(
                    f"model did not return valid JSON: {exc}"
                ) from exc
    if not isinstance(parsed, dict):
        raise ProviderError("model did not return a JSON object")
    return parsed

"""Chat resource bounds and error normalisation (HH-24).

One model response can't fan out into unbounded tool runs; a long chat isn't re-sent
whole every turn; one message can't be a document; one huge tool result can't flood
the context; and a non-streaming SDK failure or bad tool-argument JSON surfaces as the
curated 502, never a 500.
"""
import json
from types import SimpleNamespace

import pytest

from app.extensions import db
from app.models import Item
from app.services.ai import agent
from app.services.ai.agent import run_chat
from app.services.ai.base import ChatResult, ProviderError, ToolCall


class _Many:
    name = "fake"

    def __init__(self, n):
        self.n, self.calls, self.seen = n, 0, []

    def available(self):
        return True

    def chat(self, messages, system="", tools=None, max_tokens=2048):
        self.calls += 1
        self.seen.append(list(messages))
        if self.calls == 1:
            return ChatResult(tool_calls=[
                ToolCall(id=str(i), name="list_labels", arguments={}) for i in range(self.n)])
        return ChatResult(content="done")


def test_tool_calls_per_response_are_capped(app, gid):
    prov = _Many(50)
    with app.app_context():
        out = run_chat(gid, prov, [], "go")
        db.session.rollback()
    assert len(out["trace"]) == agent.MAX_TOOL_CALLS_PER_RESPONSE
    assert "were not run" in prov.seen[1][-1]["content"], "the model wasn't told"


def test_history_sent_to_the_provider_is_bounded(app, gid):
    history = []
    for i in range(200):
        history += [{"role": "user", "content": f"q{i} " + "x" * 300},
                    {"role": "assistant", "content": f"a{i}"}]
    prov = _Many(0)
    with app.app_context():
        run_chat(gid, prov, history, "latest")
    sent = prov.seen[0]
    assert len(sent) <= agent.MAX_HISTORY_MESSAGES + 1
    assert sum(len(m["content"]) for m in sent[:-1]) <= agent.MAX_HISTORY_CHARS
    assert sent[0]["role"] == "user" and sent[-1]["content"] == "latest"
    assert sent[-2]["content"] == "a199", "the newest history must be what's kept"


def test_a_huge_tool_result_is_truncated_for_the_model(auth_client, app, gid):
    with app.app_context():
        for i in range(15):
            db.session.add(Item(name=f"Widget {i}", description="d" * 2000, group_id=gid))
        db.session.commit()

    class _Search(_Many):
        def chat(self, messages, system="", tools=None, max_tokens=2048):
            self.calls += 1
            self.seen.append(list(messages))
            if self.calls == 1:
                return ChatResult(tool_calls=[
                    ToolCall(id="1", name="search_items", arguments={"query": "Widget"})])
            return ChatResult(content="done")

    prov = _Search(0)
    with app.app_context():
        out = run_chat(gid, prov, [], "find widgets")
    fed = prov.seen[1][-1]["content"]
    assert len(fed) < agent.MAX_TOOL_RESULT_CHARS + 1000
    assert json.loads(fed[len("<tool_result>\n"):-len("\n</tool_result>")])["truncated"] is True
    assert len(json.dumps(out["trace"][0]["result"])) > agent.MAX_TOOL_RESULT_CHARS


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
def test_an_overlong_message_is_refused(path, auth_client, monkeypatch):
    called = []
    monkeypatch.setattr("app.api.chat.get_provider", lambda: called.append(1) or _Many(0))
    r = auth_client.post(f"/api/v1{path}", json={"message": "x" * 4001})
    assert r.status_code == 422 and not called
    assert auth_client.get("/api/v1/chat/sessions").get_json()["items"] == []
    assert auth_client.post("/api/v1/chat", json={"message": "x" * 4000}).status_code == 200


# ---- non-streaming adapters: SDK errors and bad tool JSON ------------------------

def _eff(**kw):
    base = dict(OPENAI_API_KEY="sk", OPENAI_MODEL="m", OPENAI_BASE_URL="http://x/v1",
                AI_TIMEOUT_SECONDS=5, ANTHROPIC_API_KEY="sk", CLAUDE_MODEL="m",
                OLLAMA_HOST="http://x:11434", OLLAMA_MODEL="m", OLLAMA_API_KEY="")
    base.update(kw)
    return SimpleNamespace(**base)


class _Boom(Exception):
    pass


def _openai_client(create):
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def test_openai_sdk_error_is_a_provider_error():
    from app.services.ai.openai import OpenAIProvider
    p = OpenAIProvider(_eff())

    def create(**kw):
        raise _Boom("connection reset; api_key=sk-live-123")
    p._client = _openai_client(create)
    with pytest.raises(ProviderError) as e:
        p.chat([{"role": "user", "content": "hi"}])
    assert "sk-live-123" not in str(e.value)


def test_openai_bad_tool_json_does_not_crash():
    from app.services.ai.openai import OpenAIProvider
    p = OpenAIProvider(_eff())
    call = SimpleNamespace(id="c1", function=SimpleNamespace(name="get_item",
                                                             arguments="{not json"))
    msg = SimpleNamespace(content="", tool_calls=[call])
    p._client = _openai_client(lambda **kw: SimpleNamespace(choices=[SimpleNamespace(message=msg)]))
    out = p.chat([{"role": "user", "content": "hi"}], tools=[{"name": "get_item"}])
    assert out.tool_calls[0].name == "get_item" and out.tool_calls[0].arguments == {}


def test_claude_sdk_error_is_a_provider_error():
    from app.services.ai.claude import ClaudeProvider
    p = ClaudeProvider(_eff())

    def create(**kw):
        raise _Boom("overloaded")
    p._client = SimpleNamespace(messages=SimpleNamespace(create=create))
    with pytest.raises(ProviderError):
        p.chat([{"role": "user", "content": "hi"}])


def test_ollama_unreadable_reply_is_a_provider_error(monkeypatch):
    import httpx
    from app.services.ai.ollama import OllamaProvider
    req = httpx.Request("POST", "http://x:11434/api/chat")
    monkeypatch.setattr(httpx, "post",
                        lambda *a, **kw: httpx.Response(200, text="<html>bad gateway</html>",
                                                        request=req))
    with pytest.raises(ProviderError):
        OllamaProvider(_eff()).chat([{"role": "user", "content": "hi"}])


def test_an_sdk_error_in_plain_chat_is_the_curated_502(auth_client, monkeypatch):
    from app.services.ai.openai import OpenAIProvider
    p = OpenAIProvider(_eff())

    def create(**kw):
        raise _Boom("Traceback secret-internal-detail")
    p._client = _openai_client(create)
    monkeypatch.setattr("app.api.chat.get_provider", lambda: p)
    r = auth_client.post("/api/v1/chat", json={"message": "hi"})
    assert r.status_code == 502
    assert "secret-internal-detail" not in r.get_data(as_text=True)
    assert "The AI service returned an error" in r.get_json()["error"]

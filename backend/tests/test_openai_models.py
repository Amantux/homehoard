"""gpt-6-luna as the default OpenAI model, and models that are shut down.

`vendor` answers by the rules OpenAI documents (26 December 2026): gpt-6-luna takes
tools in Chat Completions only with reasoning_effort "none", and an unknown model is a
404 with code "model_not_found". It also refuses max_tokens at OpenAI, as OpenAI says
"some" newer models do. The real SDKs send the requests; no real server was asked.
"""
import json
from types import SimpleNamespace

import anthropic
import httpx
import openai
import pytest

from app.services import jobs, tooling
from app.services.ai import openai_models, registry
from app.services.ai.base import ModelNotFound, ProviderError
from app.services.ai.claude import ClaudeProvider
from app.services.ai.ollama import OllamaProvider
from app.services.ai.openai import OpenAIProvider
from app.settings import FIELDS

GATEWAY = "https://93.184.216.34/v1"
OLD = "gpt-4o-mini"
API = "/api/v1/settings/ai"
TOOLS = [{"name": "t"}]
ASK = [{"role": "user", "content": "hello"}]


@pytest.fixture
def vendor(monkeypatch):
    class Vendor(list):
        gone = ()
        refusal = None

    sent = Vendor()

    def handler(request):
        body = json.loads(request.content or b"{}")
        sent.append(body)
        if body.get("model") in sent.gone:
            return sent.refusal or httpx.Response(404, json={"error": {
                "message": "sk-echoed-secret", "code": "model_not_found"}})
        if str(request.url).startswith("https://api.openai.com/") and (
                "max_tokens" in body or (body["model"] == "gpt-6-luna" and body.get("tools")
                                         and body.get("reasoning_effort") != "none")):
            return httpx.Response(400, json={"error": {"code": "unsupported_parameter"}})
        if body.get("stream"):
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text='data: {"choices":[{"index":0,"delta":{"content":"{}"}}]}'
                                       "\n\ndata: [DONE]\n\n")
        return httpx.Response(200, json={"choices": [{"index": 0, "message": {
            "role": "assistant", "content": "{}"}}]})

    real = openai.OpenAI
    monkeypatch.setattr(openai, "OpenAI", lambda **k: real(
        **k, max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handler))))
    return sent


def _provider(model, url=""):
    return OpenAIProvider(SimpleNamespace(OPENAI_API_KEY="k", OPENAI_MODEL=model,
                                          OPENAI_BASE_URL=url, AI_TIMEOUT_SECONDS=5))


CALLS = [lambda p: p._complete("s", "u", 9),
         lambda p: p.chat(ASK, tools=TOOLS, max_tokens=9).content,
         lambda p: list(p.chat_stream(ASK, tools=TOOLS, max_tokens=9))[-1]["result"].content]


@pytest.mark.parametrize("url", ["", "https://api.openai.com/v1/", "https://API.openai.com:443/v1"])
def test_openai_gets_the_new_names_in_every_call(vendor, url):
    assert [call(_provider("gpt-6-luna", url)) for call in CALLS] == ["{}"] * 3
    for body in vendor:
        assert body["max_completion_tokens"] == 9 and "max_tokens" not in body
        assert body["reasoning_effort"] == "none"


@pytest.mark.parametrize("model", ["llama-3.3-70b", "gpt-4o-mini", "gpt-6-luna-healthcare"])
@pytest.mark.parametrize("url", [GATEWAY, "http://api.openai.com/v1",
                                 "https://api.openai.com.example.org/v1"])
def test_a_compatible_server_sees_no_change(vendor, model, url):
    assert [call(_provider(model, url)) for call in CALLS] == ["{}"] * 3
    for body in vendor:
        assert set(body) <= {"model", "max_tokens", "messages", "tools", "stream"}
        assert body["max_tokens"] == 9


def test_the_new_model_behind_a_gateway_keeps_the_old_limit(vendor):
    CALLS[1](_provider("openai/gpt-6-luna", GATEWAY))
    assert vendor[0]["max_tokens"] == 9 and vendor[0]["reasoning_effort"] == "none"


# ---- a model that is gone ----

@pytest.mark.parametrize("call", CALLS)
def test_a_shut_down_model_says_which_setting_to_change_and_to_what(vendor, call):
    vendor.gone = (OLD,)
    with pytest.raises(ModelNotFound) as e:
        call(_provider(OLD))
    assert str(e.value) == (
        "OpenAI has no model “gpt-4o-mini”. OpenAI's shutdown date for it is 14 January 2027. "
        "Choose gpt-6-luna on the Tools page.")
    assert "provider" not in str(e.value)   # the chat panel would say that none is set up
    assert [b["model"] for b in vendor] == [OLD]        # never swapped for another


@pytest.mark.parametrize("url, status, answer, label", [
    (GATEWAY, 404, {"error": {"message": "The model `m` does not exist"}}, "The AI server"),
    (GATEWAY, 404, {"error": "model 'm' not found"}, "The AI server"),
    ("", 403, {"error": {"code": "model_not_found"}}, "OpenAI")])
def test_every_server_says_it_plainly(vendor, url, status, answer, label):
    vendor.gone, vendor.refusal = ("m",), httpx.Response(status, json=answer)
    for call in CALLS:
        with pytest.raises(ModelNotFound, match=f"^{label} has no model “m”. It may be"):
            call(_provider("m", url))


def test_claude_says_it_too():
    def gone(**k):
        raise anthropic.NotFoundError("gone", body=None, response=httpx.Response(
            404, request=httpx.Request("POST", "https://api.anthropic.com"),
            json={"type": "error", "error": {"type": "not_found_error", "message": "model: m"}}))

    p = ClaudeProvider(SimpleNamespace(ANTHROPIC_API_KEY="k", CLAUDE_MODEL="m",
                                       AI_TIMEOUT_SECONDS=5))
    p._client = SimpleNamespace(messages=SimpleNamespace(create=gone, stream=gone))
    for call in CALLS:
        with pytest.raises(ModelNotFound, match="^Claude has no model “m”. It may be"):
            call(p)


@pytest.mark.parametrize("answer", [
    httpx.Response(404, json={"error": "path not found"}), httpx.Response(404, text="model?"),
    httpx.Response(404, json=["model"]), httpx.Response(400, json={"error": "bad model options"}),
    httpx.Response(500, json={"error": {"code": "model_not_found"}})])
def test_another_failure_is_not_blamed_on_the_model(vendor, answer):
    vendor.gone, vendor.refusal = ("m",), answer
    for call in CALLS:
        with pytest.raises(ProviderError, match="openai request failed") as e:
            call(_provider("m", GATEWAY))
        assert not isinstance(e.value, ModelNotFound)


def test_ollama_says_it_too(monkeypatch):
    answer = {"error": "model 'm' not found"}
    monkeypatch.setattr(httpx, "post", lambda url, **k: httpx.Response(
        404, json=answer, request=httpx.Request("POST", url)))
    real = httpx.Client
    monkeypatch.setattr(httpx, "stream", lambda method, url, **k: real(
        # an iterator: a body that arrives later, as from a real server
        transport=httpx.MockTransport(lambda r: httpx.Response(
            404, content=iter([json.dumps(answer).encode()])))
    ).stream(method, url))
    p = OllamaProvider(SimpleNamespace(OLLAMA_HOST="http://x:11434", OLLAMA_MODEL="m",
                                       OLLAMA_API_KEY="", AI_TIMEOUT_SECONDS=5))
    for call in CALLS:
        with pytest.raises(ModelNotFound, match="^Ollama has no model “m”. It may be"):
            call(p)


# ---- through the app ----

@pytest.fixture
def home(auth_client, vendor, monkeypatch):
    """A household that uses OpenAI with a model that is gone, and has two items."""
    vendor.gone = (OLD,)
    assert auth_client.put(API, json={"provider": "openai", "model": OLD, "apiKey": "k",
                                      "ollamaSearchKey": "k"}).status_code == 200
    for name in ("Drill", "Saw"):
        assert auth_client.post("/api/v1/items", json={"name": name}).status_code < 300
    monkeypatch.setattr("app.services.enrich.web_search", lambda q, **k: [
        {"title": "Drill", "content": "a snippet", "url": "https://x.example"}])
    return auth_client


def test_chat_shows_it(home):
    r = home.post("/api/v1/chat", json={"message": "hi"})
    assert r.status_code == 502
    streamed = home.post("/api/v1/chat/stream", json={"message": "hi"}).get_data(as_text=True)
    for said in (r.get_json()["error"], json.loads(streamed.splitlines()[-1])["error"]):
        assert "Choose gpt-6-luna on the Tools page" in said


@pytest.mark.parametrize("opts, saved, where", [
    ({}, True, "under “AI for background tasks” on the Tools page"),
    ({"model": OLD}, False, "for this run"), ({}, False, "on the Tools page")])
@pytest.mark.parametrize("run", [tooling.run_categorize, tooling.run_cluster, jobs._enrich_job])
def test_a_job_stops_and_names_its_own_setting(app, gid, home, vendor, run, opts, saved, where):
    from app.extensions import db
    from app.models import Job
    if saved:
        home.put(f"{API}/jobs", json={a: {"model": OLD} for a in ("enrich", "organize")})
    with app.app_context():
        job = Job(group_id=gid, kind="x", params=json.dumps(opts))
        db.session.add(job)
        db.session.commit()
        with pytest.raises(jobs.JobError, match=f"Choose gpt-6-luna {where}"):
            run(job)
    assert len(vendor) == 1                             # not once per item


def test_describing_one_item_still_falls_back_to_the_search_result(app, home):
    from app.services import enrich
    with app.app_context():
        assert enrich.describe({"name": "Drill"})["description"] == "a snippet"


@pytest.mark.parametrize("model, url, warned", [
    ("gpt-4o-mini", "", True), ("gpt-4o", "", True), ("gpt-4.1", "", True),
    ("gpt-4.1-mini-2025-04-14", "https://api.openai.com/v1/", True),
    ("gpt-6-luna", "", False), ("gpt-4o-mini", GATEWAY, False)])
def test_settings_warn_about_a_saved_model_and_keep_it(auth_client, model, url, warned):
    got = auth_client.put(API, json={"provider": "openai", "model": model,
                                     "baseUrl": url}).get_json()
    assert got["model"] == model
    assert bool(got["modelNotice"]) is warned
    if warned:
        assert f"{model} down on 14 January 2027" in got["modelNotice"]["text"]
        assert got["modelNotice"]["use"] == "gpt-6-luna"
    auth_client.put(f"{API}/jobs", json={"enrich": {"model": model}})
    prefs = auth_client.get(f"{API}/jobs").get_json()
    assert bool(prefs["enrich"]["modelNotice"]) is warned
    assert prefs["enrich"]["model"] == model and prefs["organize"]["modelNotice"] is None


def test_no_warning_for_another_vendor(auth_client):
    got = auth_client.put(API, json={"provider": "claude", "model": OLD}).get_json()
    assert got["modelNotice"] is None


def test_the_default_is_not_one_that_is_shut_down():
    default = next(f for f in FIELDS if f.name == "OPENAI_MODEL").default
    assert default == openai_models.DEFAULT_MODEL
    assert not openai_models.is_shut_down(default, "")
    assert registry._REGISTRY["openai"] is OpenAIProvider

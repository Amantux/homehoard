"""A saved AI key is sent only to the server it was entered for."""
import httpx
import pytest

from app.extensions import db
from app.services.ai import provider_config as pc
from app.services.ai.base import KeyElsewhere, ProviderError
from app.services.ai.registry import get_provider, provider_for, resolve_job_provider
from app.services.settings_store import get_overrides, set_values

OPENAI = "https://api.openai.com"
A, B = "http://192.168.1.20:4000/v1", "http://192.168.1.30:4000/v1"
AI, JOBS = "/api/v1/settings/ai", "/api/v1/settings/ai/jobs"


@pytest.fixture
def ctx(app, auth_client, monkeypatch):
    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    with app.app_context():
        yield app.config


def key(provider="openai", **kw):
    eff = pc.effective_for(provider, **kw)
    return getattr(eff, pc._ENDPOINT[provider][1])


def save_jobs(client, **enrich):
    r = client.put(JOBS, json={"enrich": enrich})
    assert r.status_code == 200, r.text
    return r.get_json()["enrich"]


@pytest.mark.parametrize("provider", ["openai", "ollama"])
def test_a_key_stays_with_its_server_and_works_again_there(ctx, provider):
    pc.set_overrides(provider=provider, base_url=A, api_key="k-a")
    assert key(provider) == "k-a"
    for other in (B, "", A.replace("http", "https"), A.replace("4000", "4001"),
                  A.replace("//", "//192.168.1.20:4000@evil.example/")):
        pc.set_overrides(base_url=other)
        assert key(provider) == ""
    pc.set_overrides(base_url=A.replace("/v1", "/v2/"))        # the same server
    assert key(provider) == "k-a"


def test_a_key_for_the_default_server_does_not_follow_to_a_gateway(ctx):
    pc.set_overrides(provider="openai", api_key="k-openai")
    assert provider_for().api_key == "k-openai"
    pc.set_overrides(base_url=A)
    assert provider_for().api_key == ""         # a gateway may need none, so it is asked
    pc.set_overrides(base_url=A, api_key="k-a")
    pc.set_overrides(base_url="")
    with pytest.raises(KeyElsewhere):
        provider_for()


def test_the_add_on_key_goes_only_to_the_add_on_address(ctx):
    ctx["OPENAI_API_KEY"] = "k-env"
    assert key() == "k-env"
    pc.set_overrides(provider="openai", base_url=A)
    assert key() == ""
    ctx["OPENAI_BASE_URL"] = B
    assert key() == "" and key(base_url=B) == "k-env"
    pc.set_overrides(api_key="k-a")                # both are kept, each for its own
    assert key() == "k-a" and key(base_url=B) == "k-env"


# --- the model list ---

@pytest.fixture
def sent(monkeypatch):
    seen, real = [], httpx.Client

    def answer(request):
        seen.append((request.headers["host"], request.headers.get("authorization")))
        return httpx.Response(200, json={"data": []})
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(
        transport=httpx.MockTransport(answer), **kw))
    return seen


def test_an_emptied_address_is_the_default_server_for_the_model_list(auth_client, ctx, sent):
    auth_client.put(AI, json={"provider": "openai", "baseUrl": A, "apiKey": "k-saved"})
    for form in ({}, {"baseUrl": ""}, {"baseUrl": "", "apiKey": "k-typed"}):
        auth_client.post(AI + "/models", json={"provider": "openai", **form})
    assert auth_client.post(AI + "/models", json={"baseUrl": 0}).status_code == 200
    assert sent == [("192.168.1.20:4000", "Bearer k-saved"), ("api.openai.com", None),
                    ("api.openai.com", "Bearer k-typed")]


def test_the_model_list_asks_the_server_chat_uses(ctx, sent, monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", A)
    pc.set_overrides(provider="openai", api_key="k-a")
    pc.list_models(pc.probe_config())
    assert sent == [("192.168.1.20:4000", "Bearer k-a")]
    assert str(provider_for()._get_client().base_url).startswith(A)
    monkeypatch.delenv("OPENAI_BASE_URL")
    assert key() == ""


def test_the_claude_key_does_not_follow_a_changed_address(ctx, monkeypatch):
    pc.set_overrides(provider="claude", api_key="k-c")
    assert provider_for().api_key == "k-c"
    monkeypatch.setenv("ANTHROPIC_BASE_URL", B)
    assert str(provider_for(api_key="x")._get_client().base_url).startswith(B)
    with pytest.raises(KeyElsewhere):
        provider_for()


# --- background tasks ---

def test_a_task_with_its_own_address_does_not_get_chats_key(auth_client, ctx):
    pc.set_overrides(provider="ollama", base_url=A, api_key="k-chat")
    save_jobs(auth_client, provider="ollama", baseUrl=B)
    p = resolve_job_provider("enrich")
    assert (p.host, p.api_key) == (B, "")
    save_jobs(auth_client, baseUrl=A)
    assert resolve_job_provider("enrich").api_key == "k-chat"


def test_a_task_on_another_address_does_not_get_the_cloud_key(auth_client, ctx):
    pc.set_overrides(provider="ollama_cloud", model="m", api_key="k-cloud")
    assert provider_for().api_key == "k-cloud"
    save_jobs(auth_client, provider="ollama_cloud", baseUrl=B)
    with pytest.raises(KeyElsewhere):
        resolve_job_provider("enrich")


def test_same_as_chat_ignores_an_address_left_from_before(auth_client, ctx):
    pc.set_overrides(provider="openai", base_url=A, api_key="k-chat")
    save_jobs(auth_client, provider="ollama", model="m", baseUrl=B)
    save_jobs(auth_client, provider="", model="m", baseUrl=B)
    p = resolve_job_provider("enrich")
    assert (p.base_url, p.api_key) == (A, "k-chat")


def test_a_tasks_own_key_stays_with_its_server(auth_client, ctx):
    pc.set_overrides(provider="claude", api_key="k-claude")
    save_jobs(auth_client, provider="openai", baseUrl=A, apiKey="k-task")
    assert resolve_job_provider("enrich").api_key == "k-task"
    save_jobs(auth_client, provider="claude", baseUrl="")
    assert resolve_job_provider("enrich").api_key == "k-claude"
    save_jobs(auth_client, provider="openai", baseUrl="")
    with pytest.raises(KeyElsewhere):
        resolve_job_provider("enrich")
    save_jobs(auth_client, provider="ollama")
    assert resolve_job_provider("enrich").api_key == ""


# --- saved before servers were kept ---

def test_an_older_key_belongs_to_the_address_in_use_at_the_first_start(auth_client, ctx):
    set_values({"ai_provider": "openai", "openai_base_url": A, "openai_api_key": "k-old",
                "claude_api_key": "k-claude", "enrich_provider": "ollama", "enrich_base_url": B,
                "enrich_api_key": "k-task", "organize_provider": "openai",
                "organize_api_key": "k-same"})
    assert key() == ""              # not known yet: not sent
    pc.bind_saved_keys(ctx)
    assert key() == "k-old" and key("claude") == "k-claude"
    assert resolve_job_provider("enrich").api_key == "k-task"
    assert resolve_job_provider("categorize").api_key == "k-same"
    pc.set_overrides(base_url=B)
    pc.bind_saved_keys(ctx)                 # the next start does not move it
    assert key() == ""


def test_a_probe_with_a_typed_key(ctx):
    cloud = pc.probe_config(provider="ollama_cloud", base_url=B, api_key="k-typed")
    assert (cloud.OLLAMA_CLOUD_HOST, pc.server_of(cloud)) == (pc.OLLAMA_CLOUD_HOST,) * 2
    pc.set_overrides(provider="openai", base_url=A, api_key="k-a")
    assert pc.key_withheld(pc.probe_config(base_url=B))
    assert not pc.key_withheld(pc.probe_config(base_url=B, api_key="k-typed"))


@pytest.mark.parametrize("chat", ["ollama", "claude"])
@pytest.mark.parametrize("left, server", [(B, "http://192.168.1.30:4000"), ("", pc.UNKNOWN_SERVER)])
def test_a_key_left_on_same_as_chat_is_not_taken_for_chats(ctx, chat, left, server):
    """It was entered for another choice, which only an address left with it can tell."""
    set_values({"ai_provider": chat, "ollama_url": A, "ollama_api_key": "k-chat",
                "claude_api_key": "k-claude", "enrich_base_url": left, "enrich_api_key": "k-task"})
    pc.bind_saved_keys(ctx)
    assert pc.job_override("enrich")["api_key_server"] == server
    assert resolve_job_provider("enrich") is None           # chat's own is used
    set_values({"enrich_provider": chat, "enrich_base_url": ""})
    assert resolve_job_provider("enrich").api_key == {"ollama": "k-chat", "claude": "k-claude"}[chat]


def test_a_key_entered_after_a_downgrade_does_not_take_over_the_noted_server(auth_client, ctx):
    pc.set_overrides(provider="openai", base_url=A, api_key="k-a")
    save_jobs(auth_client, provider="openai", baseUrl=A, apiKey="k-a")
    set_values({"openai_base_url": B, "openai_api_key": "k-b",      # what an earlier
                "enrich_base_url": B, "enrich_api_key": "k-b"})     # version writes
    assert key(base_url=A) == ""
    assert resolve_job_provider("enrich", {"baseUrl": A}).api_key == ""
    pc.bind_saved_keys(ctx)
    assert key() == "k-b" and key(base_url=A) == ""
    assert resolve_job_provider("enrich").api_key == "k-b"


def test_starting_the_app_does_it_and_nothing_there_stops_it(app, ctx, auth_client, monkeypatch, caplog):
    from app import _init_schema
    set_values({"ai_provider": "openai", "openai_api_key": "k-old"})
    _init_schema(app)
    assert pc._key_server(get_overrides(), "openai_api_key") == OPENAI
    set_values({"openai_base_url": "http://xn--a/", "openai_api_key": "k-other"})
    _init_schema(app)
    assert auth_client.get(AI).status_code == 200

    def boom(config):
        raise RuntimeError("k-secret")
    monkeypatch.setattr(pc, "bind_saved_keys", boom)
    _init_schema(app)
    assert "RuntimeError" in caplog.text and "k-secret" not in caplog.text


def test_nothing_is_sent_when_the_address_cannot_be_read(ctx):
    pc.set_overrides(provider="openai", base_url="not a url", api_key="k")
    assert key() == ""
    pc.set_overrides(base_url=A)
    pc.bind_saved_keys(ctx)                 # nor does it become this one's later
    assert key() == ""


# --- being told why ---

def test_the_app_says_why_ai_stopped_and_names_no_server(auth_client, ctx):
    pc.set_overrides(provider="openai", base_url=A, api_key="k-a")
    diagnostics = "/api/v1/diagnostics"
    for usable in (A, B):       # B may need no key, so the chat stays open
        pc.set_overrides(base_url=usable)
        assert auth_client.get(diagnostics).get_json()["aiKeyElsewhere"] is False
    pc.set_overrides(base_url="")
    r = auth_client.get(diagnostics)
    assert r.get_json()["aiKeyElsewhere"] is True and "192.168" not in r.text
    for path in ("/api/v1/chat", "/api/v1/chat/stream"):
        r = auth_client.post(path, json={"message": "hi"})
        assert r.status_code == 503
        assert "for another AI server" in r.get_json()["error"]
        assert "192.168" not in r.text and "provider" not in r.text
    pc.set_overrides(provider="")
    assert auth_client.get(diagnostics).get_json()["aiKeyElsewhere"] is False


@pytest.mark.parametrize("provider", ["ollama", "openai"])
@pytest.mark.parametrize("status, why", [(401, True), (403, True), (500, False)])
def test_a_server_that_wants_the_unsent_key(ctx, provider, status, why):
    asked = httpx.Request("POST", B)
    refused = httpx.HTTPStatusError("", request=asked, response=httpx.Response(status, request=asked))
    pc.set_overrides(provider=provider, base_url=A, api_key="k")
    for base_url, elsewhere in ((A, False), (B, why)):
        pc.set_overrides(base_url=base_url)
        with pytest.raises(ProviderError) as got:
            get_provider()._failed("AI", refused)
        assert isinstance(got.value, KeyElsewhere) is elsewhere


def test_a_chat_that_was_refused_says_why(auth_client, ctx, monkeypatch):
    pc.set_overrides(provider="ollama", base_url=A, api_key="k")
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Response(
        401, request=httpx.Request("POST", url)))
    for base_url, why in ((A, "returned an error"), (B, "for another AI server")):
        pc.set_overrides(base_url=base_url)
        r = auth_client.post("/api/v1/chat", json={"message": "hi"})
        assert r.status_code == 502 and why in r.get_json()["error"]


def test_tasks_say_why_and_do_not_go_on_without_the_ai(auth_client, ctx, gid, monkeypatch):
    import json

    from app.models import Item, Job
    from app.services import enrich, tooling
    from app.services.jobs import JobError, _enrich_job

    ctx["OLLAMA_SEARCH_KEY"] = "s"
    monkeypatch.setattr(enrich, "web_search", lambda *a, **kw: [{"title": "t", "content": "c"}])
    item = Item(name="Drill", group_id=gid)
    job = Job(kind="enrich", group_id=gid, params=json.dumps({}))
    db.session.add_all([item, job])
    db.session.commit()
    pc.set_overrides(provider="openai", model="m", base_url=A, api_key="k-a")

    def refuse(self, *a):
        response = httpx.Response(401, request=httpx.Request("POST", B))
        self._failed("AI", httpx.HTTPStatusError("", request=response.request, response=response))
    from app.services.ai.openai import OpenAIProvider
    monkeypatch.setattr(OpenAIProvider, "_complete", refuse)
    for address in ("", B):         # it cannot be asked at all, or it refuses
        pc.set_overrides(base_url=address)
        with pytest.raises(JobError, match="for another AI server"):
            _enrich_job(job)
        with pytest.raises(JobError, match="for another AI server"):
            tooling.categorize_item(item, [], "", "", tooling._job_provider({}))
        assert not item.search_text


# --- what the Tools page is told ---

def test_the_admin_sees_which_server_a_key_is_for_and_never_the_key(auth_client, ctx):
    url = "http://me:hidden@192.168.1.20:4000/v1"
    auth_client.put(AI, json={"provider": "openai", "baseUrl": url, "apiKey": "k-secret with a space"})
    r = auth_client.put(AI, json={"provider": "openai", "baseUrl": B})
    assert r.get_json()["connections"]["openai"] == {
        "baseUrl": B, "model": pc.openai_model(pc.effective()),
        "server": "http://192.168.1.30:4000", "defaultServer": OPENAI,
        "keyServers": ["http://192.168.1.20:4000"]}
    assert r.get_json()["apiKeySet"] is True         # still saved, and can be cleared
    assert not any(s in r.text for s in ("k-secret", "hidden", " space"))
    r = auth_client.put(AI, json={"provider": "openai", "clearApiKey": True})
    assert r.get_json()["connections"]["openai"]["keyServers"] == []
    assert get_overrides().get("openai_api_key_server") is None
    assert save_jobs(auth_client, provider="openai", baseUrl=url, apiKey="k-secret")[
        "keyServers"] == ["http://192.168.1.20:4000"]


@pytest.mark.parametrize("url,want", [
    ("HTTPS://API.OpenAI.com:443/v1", OPENAI), ("http://[::1]:11434/x", "http://[::1]:11434"),
    ("http://u:p@h:80/", "http://h"), ("h:11434", ""), ("", ""), ("http://h:port", ""),
    ("http://xn--a/", "http://xn--a"), ("http://" + "é" * 80 + ".x/", ""),
    ("http://\ud800@h/", "")])
def test_origin(url, want):
    assert pc.origin(url) == want

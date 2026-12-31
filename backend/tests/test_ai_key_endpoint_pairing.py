"""A configured AI key is only ever sent to the server it was set for (HH-10).

The admin may change the base URL, but a key that came from the environment / add-on
options (or was saved earlier and is write-only) must not follow a request-supplied
URL to a listener: the probe drops it, a save keeps it for its own server, and a job
pointed at its own server gets only the key stored with it. See test_ai_key_server.py.
"""
import httpx
import pytest

from app.services.ai.provider_config import bind_saved_keys, effective
from app.services.ai.registry import provider_for, resolve_job_provider
from app.services.settings_store import get_overrides, set_values


class _Recorder:
    """Stands in for httpx.Client in list_models and records every request."""
    sent: list = []

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, headers=None):
        _Recorder.sent.append((url, dict(headers or {})))
        return httpx.Response(200, json={"models": [{"name": "m1"}], "data": [{"id": "m1"}]},
                              request=httpx.Request("GET", url))


@pytest.fixture()
def recorder(monkeypatch):
    _Recorder.sent = []
    monkeypatch.setattr(httpx, "Client", _Recorder)
    return _Recorder.sent


def _probe(c, **body):
    r = c.post("/api/v1/settings/ai/models", json=body)
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()["models"]


@pytest.mark.parametrize("provider, url_key, key_key, env_key, env_url", [
    ("ollama", "ollama_url", "ollama_api_key", "OLLAMA_API_KEY", "OLLAMA_URL"),
    ("openai", "openai_base_url", "openai_api_key", "OPENAI_API_KEY", "OPENAI_BASE_URL"),
])
@pytest.mark.parametrize("where", ["db", "env"])
def test_probe_of_a_new_url_sends_no_configured_key(provider, url_key, key_key, env_key, env_url,
                                                    where, auth_client, app, recorder):
    with app.app_context():
        set_values({"ai_provider": provider, url_key: "http://10.0.0.5:11434"})
        if where == "db":
            set_values({key_key: "sk-stored-secret"})
            bind_saved_keys(app.config)
        else:
            app.config[env_key] = "sk-env-secret"
            app.config[env_url] = "http://10.0.0.5:11434"

    _probe(auth_client, provider=provider, baseUrl="http://10.0.0.99:9000")
    url, headers = recorder[-1]
    assert url.startswith("http://10.0.0.99:9000")
    assert "Authorization" not in headers, "the configured key went to a URL the request named"

    # Control, so the assertion above can't pass vacuously: the configured server
    # still gets its key, and a key typed with the new URL goes with it.
    _probe(auth_client, provider=provider, baseUrl="http://10.0.0.5:11434/")
    assert recorder[-1][1].get("Authorization", "").endswith("-secret")
    _probe(auth_client, provider=provider, baseUrl="http://10.0.0.99:9000", apiKey="sk-typed")
    assert recorder[-1][1]["Authorization"] == "Bearer sk-typed"


def test_save_of_a_new_url_leaves_the_key_with_its_server(auth_client, app):
    with app.app_context():
        set_values({"ai_provider": "ollama", "ollama_url": "http://10.0.0.5:11434",
                    "ollama_api_key": "sk-stored-secret"})
        bind_saved_keys(app.config)

    def save(**form):
        r = auth_client.put("/api/v1/settings/ai", json={"provider": "ollama", **form})
        assert r.status_code == 200
        with app.app_context():
            return provider_for().api_key

    assert save(baseUrl="http://10.0.0.99:9000") == ""
    assert save(baseUrl="http://10.0.0.5:11434", model="x") == "sk-stored-secret"
    assert save(baseUrl="http://10.0.0.99:9000", apiKey="sk-new") == "sk-new"
    assert save(baseUrl="http://10.0.0.5:11434") == ""


def test_clearing_the_saved_key_does_not_free_an_env_key_to_move(auth_client, app):
    with app.app_context():
        app.config["OPENAI_API_KEY"] = "sk-env-secret"
        set_values({"ai_provider": "openai", "openai_api_key": "sk-stored-secret"})
        bind_saved_keys(app.config)
    r = auth_client.put("/api/v1/settings/ai", json={
        "provider": "openai", "baseUrl": "http://10.0.0.99:9000/v1", "clearApiKey": True})
    assert r.status_code == 200
    with app.app_context():
        assert effective().OPENAI_API_KEY == ""


def test_a_keyless_install_can_still_move_its_server(auth_client, app):
    """A plain local Ollama has no key: nothing to protect, nothing to ask for."""
    with app.app_context():
        set_values({"ai_provider": "ollama", "ollama_url": "http://10.0.0.5:11434"})
    assert auth_client.put("/api/v1/settings/ai", json={
        "provider": "ollama", "baseUrl": "http://10.0.0.99:11434"}).status_code == 200


def test_a_job_on_its_own_server_gets_no_chat_key(app):
    with app.app_context():
        set_values({"ai_provider": "ollama", "ollama_url": "http://fast-box:11434",
                    "ollama_api_key": "sk-chat-secret", "enrich_provider": "ollama",
                    "enrich_base_url": "http://slow-box:11434"})
        bind_saved_keys(app.config)
        assert resolve_job_provider("enrich").api_key == ""
        # Same server as chat: the chat key is the right one.
        set_values({"enrich_base_url": "http://fast-box:11434"})
        assert resolve_job_provider("enrich").api_key == "sk-chat-secret"
        # Its own server with its own key.
        set_values({"enrich_base_url": "http://slow-box:11434", "enrich_api_key": "sk-job"})
        bind_saved_keys(app.config)
        assert resolve_job_provider("enrich").api_key == "sk-job"


def test_a_per_run_server_never_gets_the_stored_job_key(app):
    with app.app_context():
        set_values({"enrich_provider": "ollama", "enrich_base_url": "http://stored:11434",
                    "enrich_api_key": "sk-job-secret"})
        bind_saved_keys(app.config)
        p = resolve_job_provider("enrich", opts={"baseUrl": "http://per-run:11434"})
        assert p.host == "http://per-run:11434" and p.api_key == ""
        assert resolve_job_provider("enrich").api_key == "sk-job-secret"


def test_job_save_of_a_new_url_leaves_the_key_with_its_server(auth_client, app):
    with app.app_context():
        set_values({"enrich_provider": "ollama", "enrich_base_url": "http://stored:11434",
                    "enrich_api_key": "sk-job-secret"})
        bind_saved_keys(app.config)

    def save(**form):
        r = auth_client.put("/api/v1/settings/ai/jobs", json={"enrich": form})
        assert r.status_code == 200
        with app.app_context():
            return resolve_job_provider("enrich").api_key

    assert save(baseUrl="http://elsewhere:11434") == ""
    assert save(baseUrl="http://stored:11434", model="m") == "sk-job-secret"
    assert save(baseUrl="http://elsewhere:11434", apiKey="sk-2") == "sk-2"
    with app.app_context():
        assert get_overrides()["enrich_api_key_server"].startswith("http://elsewhere:11434\n")

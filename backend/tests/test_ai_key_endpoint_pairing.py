"""A configured AI key is only ever sent to the server it was set for (HH-10).

The admin may change the base URL, but a key that came from the environment / add-on
options (or was saved earlier and is write-only) must not follow a request-supplied
URL to a listener: the probe drops it, the save refuses without a fresh key, and a
job pointed at its own server gets only the key stored with it.
"""
import httpx
import pytest

from app.services.ai.registry import resolve_job_provider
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


@pytest.mark.parametrize("provider, url_key, key_key, env_key", [
    ("ollama", "ollama_url", "ollama_api_key", "OLLAMA_API_KEY"),
    ("openai", "openai_base_url", "openai_api_key", "OPENAI_API_KEY"),
])
@pytest.mark.parametrize("where", ["db", "env"])
def test_probe_of_a_new_url_sends_no_configured_key(provider, url_key, key_key, env_key, where,
                                                    auth_client, app, recorder):
    with app.app_context():
        set_values({"ai_provider": provider, url_key: "http://10.0.0.5:11434"})
        if where == "db":
            set_values({key_key: "sk-stored-secret"})
        else:
            app.config[env_key] = "sk-env-secret"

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


def test_save_of_a_new_url_needs_the_new_servers_key(auth_client, app):
    with app.app_context():
        set_values({"ai_provider": "ollama", "ollama_url": "http://10.0.0.5:11434",
                    "ollama_api_key": "sk-stored-secret"})

    r = auth_client.put("/api/v1/settings/ai",
                        json={"provider": "ollama", "baseUrl": "http://10.0.0.99:9000"})
    assert r.status_code == 422
    with app.app_context():
        assert get_overrides()["ollama_url"] == "http://10.0.0.5:11434", "saved anyway"

    # Unchanged URL (the form re-sends it) and a URL with its own key both save.
    assert auth_client.put("/api/v1/settings/ai", json={
        "provider": "ollama", "baseUrl": "http://10.0.0.5:11434", "model": "x"}).status_code == 200
    assert auth_client.put("/api/v1/settings/ai", json={
        "provider": "ollama", "baseUrl": "http://10.0.0.99:9000",
        "apiKey": "sk-new"}).status_code == 200
    with app.app_context():
        o = get_overrides()
        assert o["ollama_url"] == "http://10.0.0.99:9000" and o["ollama_api_key"] == "sk-new"


def test_clearing_the_saved_key_does_not_free_an_env_key_to_move(auth_client, app):
    with app.app_context():
        set_values({"ai_provider": "openai", "openai_base_url": "http://10.0.0.5:8000/v1",
                    "openai_api_key": "sk-stored-secret"})
        app.config["OPENAI_API_KEY"] = "sk-env-secret"
    r = auth_client.put("/api/v1/settings/ai", json={
        "provider": "openai", "baseUrl": "http://10.0.0.99:9000/v1", "clearApiKey": True})
    assert r.status_code == 422

    app.config["OPENAI_API_KEY"] = ""
    r = auth_client.put("/api/v1/settings/ai", json={
        "provider": "openai", "baseUrl": "http://10.0.0.99:9000/v1", "clearApiKey": True})
    assert r.status_code == 200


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
        assert resolve_job_provider("enrich").api_key == ""
        # Same server as chat: the chat key is the right one.
        set_values({"enrich_base_url": "http://fast-box:11434"})
        assert resolve_job_provider("enrich").api_key == "sk-chat-secret"
        # Its own server with its own key.
        set_values({"enrich_base_url": "http://slow-box:11434", "enrich_api_key": "sk-job"})
        assert resolve_job_provider("enrich").api_key == "sk-job"


def test_a_per_run_server_never_gets_the_stored_job_key(app):
    with app.app_context():
        set_values({"enrich_provider": "ollama", "enrich_base_url": "http://stored:11434",
                    "enrich_api_key": "sk-job-secret"})
        p = resolve_job_provider("enrich", opts={"baseUrl": "http://per-run:11434"})
        assert p.host == "http://per-run:11434" and p.api_key == ""
        assert resolve_job_provider("enrich").api_key == "sk-job-secret"


def test_job_save_of_a_new_url_needs_its_key(auth_client, app):
    with app.app_context():
        set_values({"enrich_provider": "ollama", "enrich_base_url": "http://stored:11434",
                    "enrich_api_key": "sk-job-secret"})
    r = auth_client.put("/api/v1/settings/ai/jobs",
                        json={"enrich": {"baseUrl": "http://elsewhere:11434"}})
    assert r.status_code == 422
    with app.app_context():
        assert get_overrides()["enrich_base_url"] == "http://stored:11434"
    assert auth_client.put("/api/v1/settings/ai/jobs", json={
        "enrich": {"baseUrl": "http://stored:11434", "model": "m"}}).status_code == 200
    assert auth_client.put("/api/v1/settings/ai/jobs", json={
        "enrich": {"baseUrl": "http://elsewhere:11434", "apiKey": "sk-2"}}).status_code == 200

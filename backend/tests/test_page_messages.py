"""Messages that a page shows name a page and a field, never an environment variable:
the person who reads them cannot set one."""
import io

import pytest

from app.services.ai import registry
from app.services.ai.base import ProviderError


def test_messages_shown_on_a_page_name_no_environment_variable(auth_client, app):
    app.config["BARCODE_LOOKUP"] = False
    app.config["OLLAMA_SEARCH_KEY"] = ""
    app.config["AI_PROVIDER"] = ""
    app.config["MAX_CONTENT_LENGTH"] = 1000
    item = auth_client.post("/api/v1/items", json={"name": "Drill"}).get_json()
    describe = auth_client.post(f"/api/v1/items/{item['id']}/describe", json={})
    identify = auth_client.get("/api/v1/items/identify/012345678905")
    upload = auth_client.post(f"/api/v1/items/{item['id']}/attachments",
                              data={"file": (io.BytesIO(b"x" * 5000), "a.png")},
                              content_type="multipart/form-data")
    assert (describe.status_code, identify.status_code, upload.status_code) == (409, 409, 413)
    with app.app_context(), pytest.raises(ProviderError) as no_provider:
        registry.get_provider()
    said = [r.get_json()["error"] for r in (describe, identify, upload)] + [str(no_provider.value)]
    assert [m for m in said if "HBOX_" in m] == []
    assert "Tools → AI provider" in said[0] and "Tools → AI provider" in said[3]

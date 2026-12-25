"""HH-24: seed.py prints a random demo password rather than creating a fixed login."""
import importlib
import re
import sys


def _run_seed(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("HBOX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HBOX_SECRET_KEY", "k" * 40)
    monkeypatch.setenv("HBOX_DISABLE_AUTH", "false")
    monkeypatch.setenv("HBOX_WORKER_ENABLED", "false")
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
    try:
        importlib.import_module("seed").run()
    finally:
        sys.path.pop(0)
    return capsys.readouterr().out


def test_seed_prints_a_random_password_and_it_works(monkeypatch, tmp_path, capsys):
    out = _run_seed(monkeypatch, tmp_path, capsys)
    m = re.search(r"demo@homehoard\.local / (\S+)\)", out)
    assert m, out
    assert m.group(1) != "demodemo" and len(m.group(1)) >= 12
    from app import create_app
    from app.config import Config

    class C(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/homehoard.db"
        SECRET_KEY = "k" * 40
        DISABLE_AUTH = False
        WORKER_ENABLED = False
        RATELIMIT_ENABLED = False
    r = create_app(C).test_client().post(
        "/api/v1/users/login", json={"username": "demo@homehoard.local", "password": m.group(1)})
    assert r.status_code == 200, r.get_data(as_text=True)

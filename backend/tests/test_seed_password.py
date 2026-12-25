"""HH-24: seed.py creates a random demo password, kept in a private file, not printed."""
import os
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


def test_seed_writes_a_random_password_to_a_private_file_and_it_works(monkeypatch, tmp_path, capsys):
    out = _run_seed(monkeypatch, tmp_path, capsys)
    path = tmp_path / ".demo_password"
    password = path.read_text().strip()
    assert password != "demodemo" and len(password) >= 12
    assert password not in out, out  # never printed
    assert os.stat(path).st_mode & 0o777 == 0o600
    m = re.match(r"(.+)", password)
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

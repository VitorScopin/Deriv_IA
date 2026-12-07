import os

from fastapi.testclient import TestClient

os.environ.setdefault("BOT_DB_PATH", ":memory:")
import server  # noqa: E402
from bot.envfile import update_env_file  # noqa: E402

H = {"origin": "http://127.0.0.1:5173", "x-deriv-office": "1"}


def test_update_env_file_keeps_other_lines(tmp_path, monkeypatch):
    p = tmp_path / ".env"
    p.write_text("# comentario\nDERIV_APP_ID=old\nBOT_MODE=public\n")
    monkeypatch.setattr(os, "environ", dict(os.environ))
    update_env_file(str(p), {"DERIV_APP_ID": "123", "DERIV_DEMO_TOKEN": "abc"})
    assert p.read_text() == "# comentario\nDERIV_APP_ID=123\nBOT_MODE=public\nDERIV_DEMO_TOKEN=abc\n"


def test_config_endpoint_saves_and_masks(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ENV_PATH", str(tmp_path / ".env"))
    for k in ("DERIV_APP_ID", "DERIV_DEMO_ACCOUNT_ID", "DERIV_DEMO_TOKEN", "DERIV_REAL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(server.settings, "app_id", "")
    monkeypatch.setattr(server.settings, "enable_real", False)
    monkeypatch.setattr(server.settings, "real_max_order", 0.0)
    c = TestClient(server.app, client=("127.0.0.1", 5000))
    body = {"app_id": "12345", "demo_account": "DOT90001", "demo_token": "tok_SECRET_abcd1234"}
    r = c.post("/api/config", headers=H, json=body)
    assert r.status_code == 200
    data = r.json()
    assert data["app_id"] == "12345" and data["demo_account"] == "DOT90001"
    assert "SECRET" not in r.text and data["demo_token"].endswith("1234")
    assert "DERIV_DEMO_TOKEN=tok_SECRET_abcd1234" in (tmp_path / ".env").read_text()
    # token vazio mantém o atual
    r = c.post("/api/config", headers=H, json={**body, "demo_token": ""})
    assert "DERIV_DEMO_TOKEN=tok_SECRET_abcd1234" in (tmp_path / ".env").read_text()
    # modo real exige teto
    assert c.post("/api/config", headers=H, json={**body, "enable_real": True}).status_code == 400
    # sem o cabeçalho local, recusado
    assert c.get("/api/config").status_code == 403
    assert c.get("/api/config", headers={"origin": "https://evil.example", "x-deriv-office": "1"}).status_code == 403
    assert c.get("/api/config", headers={"x-deriv-office": "1"}).status_code == 200

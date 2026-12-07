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


ACCOUNTS = [
    {"account_id": "DOT90001", "account_type": "demo", "currency": "USD", "balance": 10000, "status": "active", "group": ""},
    {"account_id": "ROT55555", "account_type": "real", "currency": "USD", "balance": 12, "status": "active", "group": ""},
]


def test_pick_account():
    from bot.auth import pick_account
    rows = [{**ACCOUNTS[1], "account_id": "ROTOLD", "status": "inactive"}, *ACCOUNTS]
    assert pick_account(rows, "real") == "ROT55555"
    assert pick_account(rows, "demo") == "DOT90001"
    assert pick_account([], "demo") == ""


def test_config_saves_token_and_detects_accounts(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ENV_PATH", str(tmp_path / ".env"))
    for k in ("DERIV_APP_ID", "DERIV_TOKEN", "DERIV_DEMO_ACCOUNT_ID", "DERIV_REAL_ACCOUNT_ID", "DERIV_DEMO_TOKEN", "DERIV_REAL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(server.settings, "app_id", "")
    monkeypatch.setattr(server.settings, "enable_real", False)
    monkeypatch.setattr(server.settings, "real_max_order", 0.0)
    seen = {}

    async def fake_list(settings, token=None):
        seen["token"] = settings.credentials("demo")[1]
        return ACCOUNTS

    monkeypatch.setattr(server, "list_accounts", fake_list)
    c = TestClient(server.app, client=("127.0.0.1", 5000))
    r = c.post("/api/config", headers=H, json={"app_id": "12345", "token": "tok_SECRET_abcd1234"})
    assert r.status_code == 200
    data = r.json()
    assert seen["token"] == "tok_SECRET_abcd1234"
    assert data["demo_account"] == "DOT90001" and data["real_account"] == "ROT55555"
    assert "SECRET" not in r.text and data["token"].endswith("1234")
    env = (tmp_path / ".env").read_text()
    assert "DERIV_TOKEN=tok_SECRET_abcd1234" in env and "DERIV_DEMO_ACCOUNT_ID=DOT90001" in env
    # token vazio mantém o atual; escolha manual de conta é respeitada
    c.post("/api/config", headers=H, json={"app_id": "12345", "token": "", "demo_account": "DOT90001"})
    assert "DERIV_TOKEN=tok_SECRET_abcd1234" in (tmp_path / ".env").read_text()
    # modo real exige teto
    assert c.post("/api/config", headers=H, json={"app_id": "12345", "enable_real": True}).status_code == 400
    # sem o cabeçalho local, recusado
    assert c.get("/api/config").status_code == 403
    assert c.get("/api/config", headers={"origin": "https://evil.example", "x-deriv-office": "1"}).status_code == 403
    assert c.get("/api/config", headers={"x-deriv-office": "1"}).status_code == 200

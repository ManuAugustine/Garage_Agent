"""Access code for starting calls."""
from test_app import client  # noqa: F401  (fixture)


def test_access_code(client, monkeypatch):  # noqa: F811
    import app as app_module
    import napster
    monkeypatch.setenv("NAPSTER_API_KEY", "fake-key")
    monkeypatch.setattr(napster, "create_session", lambda d, b: {"token": "t", "session_id": "s"})

    monkeypatch.setattr(app_module, "ACCESS_CODE", "")          # no code set: open to everyone
    assert client.post("/api/access-check", json={}).status_code == 200
    assert client.post("/api/avatar-session", json={}).status_code == 200

    monkeypatch.setattr(app_module, "ACCESS_CODE", "right")
    for body in ({}, {"code": ""}, {"code": "wrong"}, {"code": 5}, {"code": "é"}, []):
        assert client.post("/api/access-check", json=body).status_code == 403
        r = client.post("/api/avatar-session", json=body)
        assert r.status_code == 403 and "token" not in r.get_json()
    assert client.post("/api/access-check", json={"code": "right"}).status_code == 200
    assert client.post("/api/avatar-session", json={"code": "right"}).get_json()["token"] == "t"
    assert client.get("/access.js").status_code == 200
    # Napster's tool calls and the dashboard keep working without the code
    assert client.post("/api/tools/get_job_status", json={"plate": "A 12345"}).get_json()["ok"]
    assert client.get("/api/state").status_code == 200

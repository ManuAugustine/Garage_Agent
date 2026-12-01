"""End-to-end tests of the demo flows through the HTTP API.

Run:  cd backend && python -m pytest -q
Each test gets a fresh database.
"""
import base64
import importlib
import os
import tempfile

import pytest

PNG_1PX = "data:image/png;base64," + base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")).decode()


@pytest.fixture()
def client(monkeypatch):
    tmp = tempfile.mkdtemp()
    monkeypatch.setenv("DB_PATH", os.path.join(tmp, "test.db"))
    monkeypatch.setenv("UPLOAD_DIR", os.path.join(tmp, "uploads"))
    import db, tools, app as app_module
    importlib.reload(db)
    importlib.reload(tools)
    importlib.reload(app_module)
    return app_module.app.test_client()


def tool(client, name, **args):
    return client.post(f"/api/tools/{name}", json=args).get_json()


def test_pages_load(client):
    for path in ["/", "/console.html", "/photo.html", "/dashboard.js", "/avatar.js", "/phone.js", "/api/state", "/api/tool-schemas"]:
        assert client.get(path).status_code == 200, path


def test_schemas_match_tools(client):
    import tools
    names = {t["name"] for t in client.get("/api/tool-schemas").get_json()}
    assert names == set(tools.TOOLS)


def test_inbound_status_call(client):
    r = tool(client, "find_customer", phone="050 000 0001")
    assert r["ok"] and r["customer"]["name"] == "Ahmed Al Mansoori"
    r = tool(client, "get_job_status", plate="dubai a12345")
    assert r["ok"] and r["status"] == "in_progress" and r["eta_spoken"]


def test_unknown_plate_and_price(client):
    assert tool(client, "get_job_status", plate="Z 999")["ok"] is False
    assert tool(client, "get_quote", service="engine rebuild")["ok"] is False
    assert len(tool(client, "get_quote", service="brakes")["matches"]) == 3


def test_booking_and_double_booking(client):
    slot = tool(client, "list_free_slots")["slots"][0]["slot"]
    r = tool(client, "book_slot", customer_id="C5", plate="R 5520", service="wheel alignment", slot=slot)
    assert r["ok"] and r["price_aed"] == 160
    again = tool(client, "book_slot", customer_id="C2", plate="K 48210", service="AC regas", slot=slot)
    assert again["ok"] is False
    wrong_owner = tool(client, "book_slot", customer_id="C1", plate="R 5520", service="x", slot=slot)
    assert wrong_owner["ok"] is False


def test_full_approval_flow(client):
    # Mechanic flags work with a photo -> approval call queued
    r = client.post("/api/jobs/J1001/flag", json={
        "description": "Rear brake pads", "price_aed": "400",
        "mechanic_note": "Rear pads at 2 mm.", "photo": PNG_1PX}).get_json()
    assert r["ok"]
    item_id, call_id = r["item_id"], r["call_id"]
    state = client.get("/api/state").get_json()
    assert any(c["id"] == call_id and c["status"] == "queued" for c in state["calls"])

    # Agent starts the call and gets its briefing
    b = client.post(f"/api/calls/{call_id}/start").get_json()
    assert "Rear brake pads" in b["briefing"] and b["customer_id"] == "C1"

    # Agent sends the photo; the photo page data works; the image is served
    link = tool(client, "send_photo_link", item_id=item_id)
    assert link["ok"]
    item = client.get(f"/api/items/{item_id}").get_json()
    assert client.get(item["photo_url"]).status_code == 200

    # Customer approves
    d = tool(client, "record_decision", item_id=item_id, decision="approved", customer_words="yes")
    assert d["ok"] and d["job_status"] == "in_progress" and d["job_total_aed"] == 1350
    assert tool(client, "record_decision", item_id=item_id, decision="declined")["ok"] is False

    tool(client, "send_confirmation", customer_id="C1", text="Approved: rear pads, AED 400.")
    tool(client, "log_call", summary="Approved rear pads", outcome="approved",
         customer_id="C1", call_id=call_id)
    state = client.get("/api/state").get_json()
    assert not state["calls"] and state["stats"]["approved"] == 1
    assert len(state["messages"]) == 2


def test_agent_gets_item_ids_and_discount(client):
    r = client.post("/api/jobs/J1001/flag", json={
        "description": "rear brake pads", "price_aed": 350,
        "mechanic_note": "Rear pads at 2 mm.", "photo": PNG_1PX}).get_json()
    seen = [
        tool(client, "find_customer", plate="A 12345")["open_jobs"][0]["items"][-1],
        tool(client, "get_job_status", plate="A 12345")["items"][-1],
        tool(client, "get_pending_approvals", customer_id="C1")["pending"][0],
    ]
    for i in seen:
        assert i["item_id"] == r["item_id"] and i["has_photo"] is True
        assert i["mechanic_note"] == "Rear pads at 2 mm."
        assert (i["list_price_aed"], i["discount_aed"]) == (400, 50)
    b = client.post(f"/api/calls/{r['call_id']}/start").get_json()["briefing"]
    assert "discounted from the list price of AED 400" in b
    assert tool(client, "send_photo_link", item_id=seen[0]["item_id"])["ok"]
    # A guessed id gets an error that tells the agent how to recover
    for name, extra in [("send_photo_link", {}), ("record_decision", {"decision": "approved"})]:
        e = tool(client, name, item_id=350, **extra)
        assert e["ok"] is False and "get_pending_approvals" in e["error"]


def test_no_discount_claimed_without_a_lower_list_price(client):
    for desc, price in [("Rear brake pads", 400), ("Rear brake pads", 450), ("Wiper blades", 60)]:
        client.post("/api/jobs/J1001/flag", json={"description": desc, "price_aed": price})
    items = tool(client, "get_pending_approvals", job_id="J1001")["pending"]
    assert len(items) == 3 and not any("discount_aed" in i for i in items)


def test_ready_flow_blocked_until_approved(client):
    r = client.post("/api/jobs/J1001/flag", json={"description": "Wiper blades", "price_aed": 60}).get_json()
    assert client.post("/api/jobs/J1001/ready").status_code == 400
    tool(client, "record_decision", item_id=r["item_id"], decision="declined")
    assert client.post("/api/jobs/J1001/ready").get_json()["ok"]


def test_handoff_and_resolve(client):
    t = tool(client, "handoff_to_staff", reason="discount_request",
             summary="Asked for 10% off brakes.", customer_id="C1")
    assert t["ticket_number"].startswith("T-")
    assert len(client.get("/api/state").get_json()["tickets"]) == 1
    client.post("/api/tickets/1/resolve")
    assert not client.get("/api/state").get_json()["tickets"]


def test_bad_input_does_not_crash(client):
    assert client.post("/api/tools/nope", json={}).status_code == 404
    r = client.post("/api/tools/get_job_status", json={})   # 200 so Napster passes the error on
    assert r.status_code == 200 and r.get_json()["ok"] is False
    r = client.post("/api/tools", json={"name": "get_quote", "arguments": '{"service": "AC regas"}'})
    assert r.get_json()["ok"]
    assert client.post("/api/jobs/J1001/flag", json={"description": "x", "price_aed": "abc"}).status_code == 400


def test_memory_notes_and_briefing(client):
    tool(client, "update_customer_notes", customer_id="C1", note="Wife Sara may collect the car.")
    tool(client, "log_call", summary="Asked about ETA.", outcome="status_given", customer_id="C1")
    b = client.get("/api/briefing/inbound?phone=0500000001").get_json()
    assert "Sara" in b["briefing"] and "Asked about ETA" in b["briefing"]


def test_avatar_session(client, monkeypatch):
    import app as app_module
    import napster
    monkeypatch.delenv("NAPSTER_API_KEY", raising=False)
    assert client.post("/api/avatar-session", json={}).status_code == 503

    sent = []

    def fake(direction, briefing):
        sent.append(napster.session_request(direction, briefing))
        return {"token": "t", "session_id": "s"}

    monkeypatch.setenv("NAPSTER_API_KEY", "fake-key")
    monkeypatch.setattr(napster, "create_session", fake)
    call = client.post("/api/jobs/J1001/flag", json={
        "description": "Rear brake pads", "price_aed": 350}).get_json()["call_id"]
    r = client.post("/api/avatar-session", json={"call_id": call})
    assert r.get_json()["token"] == "t" and "fake-key" not in r.get_data(as_text=True)
    assert "OUTBOUND" in sent[0]["initialSpeech"] and "Rear brake pads" in sent[0]["initialSpeech"]
    client.post("/api/avatar-session", json={"phone": "0500000001"})
    assert "Ahmed" in sent[1]["externalClientProfile"]["call_briefing"]
    assert client.post("/api/avatar-session", json={"call_id": 999}).status_code == 404

    monkeypatch.setattr(app_module, "MAX_SESSIONS_PER_HOUR", 2)
    assert client.post("/api/avatar-session", json={}).status_code == 429 and len(sent) == 2


def test_inbound_customer_can_decide_and_request_extra_work(client):
    item = client.post("/api/jobs/J1001/flag", json={
        "description": "Rear brake pads", "price_aed": 350}).get_json()["item_id"]
    b = client.get("/api/briefing/inbound?phone=0500000001").get_json()
    assert "customer_id C1" in b["briefing"] and "A 12345" in b["briefing"]
    seen = tool(client, "get_job_status", plate="A 12345")["items"][-1]
    assert seen["item_id"] == item and seen["status"] == "pending_approval"
    assert tool(client, "record_decision", item_id=item, decision="approved")["ok"]
    tool(client, "handoff_to_staff", reason="extra_work_request", customer_id="C1",
         summary="A 12345: customer asks for wheel alignment.")
    assert client.get("/api/state").get_json()["tickets"][0]["reason"] == "extra_work_request"


def test_reset(client):
    tool(client, "handoff_to_staff", reason="other", summary="x")
    client.post("/api/reset")
    assert not client.get("/api/state").get_json()["tickets"]

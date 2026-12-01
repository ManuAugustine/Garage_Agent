"""Flask app: the agent's tool endpoints, the dashboard API, and the web pages.

Run locally:   python app.py          (then open http://localhost:8000)
Production:    gunicorn app:app       (Render runs this; see README)
"""
import base64
import hmac
import inspect
import json
import os
import time
import urllib.error
import uuid
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

import db
import napster
import tools

BASE = Path(__file__).resolve().parent
FRONTEND = BASE.parent / "frontend"
UPLOADS = Path(os.environ.get("UPLOAD_DIR", str(BASE / "uploads")))
TOOL_SCHEMAS = json.loads((BASE.parent / "agent" / "tools.json").read_text())
TOOL_SECRET = os.environ.get("TOOL_SECRET")  # optional: protects /api/tools from strangers

UPLOADS.mkdir(parents=True, exist_ok=True)
db.init_db()

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024  # photos up to ~6 MB after base64


@app.after_request
def allow_cross_origin(resp):
    # Lets a page on another domain (e.g. a Napster-hosted test page) call the API.
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Tool-Secret"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


# ---------------------------------------------------------------- agent tools

def run_tool(name: str, args) -> tuple:
    fn = tools.TOOLS.get(name)
    if not fn:
        return {"ok": False, "error": f"Unknown tool '{name}'."}, 404
    if isinstance(args, str):           # some platforms send arguments as a JSON string
        try:
            args = json.loads(args or "{}")
        except json.JSONDecodeError:
            return {"ok": False, "error": "Arguments were not valid JSON."}, 400
    args = args or {}
    accepted = inspect.signature(fn).parameters
    clean = {k: v for k, v in args.items() if k in accepted}   # ignore unexpected keys
    try:
        return fn(**clean), 200
    except TypeError as e:              # a required argument is missing
        # 200, because Napster hides the body of any non-2xx reply from the agent
        return {"ok": False, "error": f"Bad arguments: {e}"}, 200
    except Exception:                   # never crash the call; tell the agent something went wrong
        app.logger.exception("Tool %s failed", name)
        return {"ok": False, "error": f"Internal error in {name}. Apologise and hand off to staff."}, 200


def check_secret():
    if TOOL_SECRET and request.headers.get("X-Tool-Secret") != TOOL_SECRET:
        abort(401)


@app.post("/api/tools/<name>")
def tool_by_path(name):
    """POST /api/tools/get_job_status  with body {"plate": "A 12345"}.
    Also accepts {"arguments": {...}} in case the platform wraps them."""
    check_secret()
    body = request.get_json(silent=True) or {}
    args = body.get("arguments", body.get("args", body)) if isinstance(body, dict) else body
    result, status = run_tool(name, args)
    return jsonify(result), status


@app.post("/api/tools")
def tool_by_body():
    """POST /api/tools  with body {"name": "get_job_status", "arguments": {...}}."""
    check_secret()
    body = request.get_json(silent=True) or {}
    result, status = run_tool(body.get("name", ""), body.get("arguments", {}))
    return jsonify(result), status


@app.get("/api/tool-schemas")
def tool_schemas():
    return jsonify(TOOL_SCHEMAS)


# ---------------------------------------------------------------- dashboard

@app.get("/api/state")
def state():
    return jsonify(tools.dashboard_state())


def save_photo(data_url: str | None) -> str | None:
    """Store a base64 data URL from the dashboard as a file; return its public path."""
    if not data_url:
        return None
    header, _, payload = data_url.partition(",")
    ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}.get(
        header.removeprefix("data:").split(";")[0])
    if not ext:
        abort(400, "Photo must be JPEG, PNG or WebP.")
    name = f"{uuid.uuid4().hex}.{ext}"
    (UPLOADS / name).write_bytes(base64.b64decode(payload))
    return f"/uploads/{name}"


@app.post("/api/jobs/<job_id>/flag")
def flag(job_id):
    body = request.get_json(force=True)
    try:
        price = float(body.get("price_aed"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Price must be a number."}), 400
    if not (body.get("description") or "").strip():
        return jsonify({"ok": False, "error": "Description is required."}), 400
    result = tools.flag_extra_work(job_id, body["description"].strip(), price,
                                   (body.get("mechanic_note") or "").strip(),
                                   save_photo(body.get("photo")))
    return jsonify(result), 200 if result["ok"] else 400


@app.post("/api/jobs/<job_id>/ready")
def ready(job_id):
    result = tools.mark_ready(job_id)
    return jsonify(result), 200 if result["ok"] else 400


@app.post("/api/jobs/<job_id>/collected")
def collected(job_id):
    result = tools.mark_collected(job_id)
    return jsonify(result), 200 if result["ok"] else 400


@app.post("/api/tickets/<int:ticket_id>/resolve")
def resolve(ticket_id):
    return jsonify(tools.resolve_ticket(ticket_id))


@app.post("/api/reset")
def reset():
    db.init_db(reset=True)
    return jsonify({"ok": True})


# ---------------------------------------------------------------- calls

@app.get("/api/calls/queued")
def queued_calls():
    return jsonify([c for c in tools.dashboard_state()["calls"] if c["status"] == "queued"])


@app.post("/api/calls/<int:call_id>/start")
def start_call(call_id):
    """The call page asks for this when it starts an outbound call: who, why, and what to say."""
    result = tools.outbound_briefing(call_id)
    return jsonify(result), 200 if result["ok"] else 404


@app.get("/api/briefing/inbound")
def inbound_briefing():
    return jsonify(tools.inbound_briefing(request.args.get("phone", "")))


# The page is public and every session costs credits, so cap how many can start per hour.
MAX_SESSIONS_PER_HOUR = int(os.environ.get("MAX_SESSIONS_PER_HOUR", 20))
session_starts: list[float] = []


ACCESS_CODE = os.environ.get("ACCESS_CODE", "").strip()   # empty: anyone can start a call


def access_allowed(body) -> bool:
    if not ACCESS_CODE:
        return True
    code = str(body.get("code") or "") if isinstance(body, dict) else ""
    return hmac.compare_digest(code.encode(), ACCESS_CODE.encode())


@app.post("/api/access-check")
def access_check():
    ok = access_allowed(request.get_json(silent=True))
    return jsonify({"ok": ok}), 200 if ok else 403


@app.post("/api/avatar-session")
def avatar_session():
    """Start a Napster session for one call and return its short-lived token."""
    if not access_allowed(request.get_json(silent=True)):
        return jsonify({"ok": False, "error": "An access code is needed to start a call."}), 403
    if not napster.configured():
        return jsonify({"ok": False, "error": "The voice agent is not set up on this server."}), 503
    body = request.get_json(silent=True) or {}
    if body.get("call_id"):
        direction, info = "outbound", tools.outbound_briefing(body["call_id"])
        if not info["ok"]:
            return jsonify(info), 404
    else:
        direction, info = "inbound", tools.inbound_briefing(str(body.get("phone") or ""))

    t = time.time()
    session_starts[:] = [s for s in session_starts if t - s < 3600]
    if len(session_starts) >= MAX_SESSIONS_PER_HOUR:
        return jsonify({"ok": False, "error": "Demo call limit reached. Please try again later."}), 429
    session_starts.append(t)
    try:
        return jsonify({"ok": True, **napster.create_session(direction, info["briefing"])})
    except urllib.error.HTTPError as e:
        app.logger.error("Napster refused the session: %s %s", e.code, e.read()[:500])
    except (OSError, KeyError, ValueError):
        app.logger.exception("Napster session failed")
    return jsonify({"ok": False, "error": "Napster could not start the call. Please try again."}), 502


# ---------------------------------------------------------------- photo page data

@app.get("/api/items/<int:item_id>")
def item(item_id):
    with db.session() as conn:
        r = conn.execute(
            """SELECT i.description, i.price_aed, i.mechanic_note, i.photo_url, i.status,
                      v.make, v.model, v.plate_display
               FROM job_items i JOIN jobs j ON j.id = i.job_id JOIN vehicles v ON v.plate = j.plate
               WHERE i.id = ?""", (item_id,)).fetchone()
    if not r:
        abort(404)
    return jsonify({**dict(r), "garage": tools.GARAGE_NAME})


# ---------------------------------------------------------------- files

@app.get("/uploads/<path:name>")
def uploads(name):
    return send_from_directory(UPLOADS, name)


@app.get("/")
def home():
    return send_from_directory(FRONTEND, "dashboard.html")


@app.get("/<path:name>")
def frontend(name):
    return send_from_directory(FRONTEND, name)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), debug=True)

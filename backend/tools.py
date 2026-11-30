"""The agent's tools, plus the actions the staff dashboard triggers.

Every tool is a plain Python function that takes keyword arguments and
returns a dict. Tools never raise for "normal" problems (unknown plate,
slot taken): they return {"ok": False, "error": "..."} so the agent can
say something sensible to the caller.
"""
import os
import re
from datetime import datetime, timedelta

from db import TZ, iso, now, session

PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
GARAGE_NAME = os.environ.get("GARAGE_NAME", "Sandline Auto Care")

SLOT_HOURS = [8, 10, 12, 14, 16]   # each slot is a 2-hour drop-off window
CLOSED_WEEKDAYS = {6}              # Sunday (Monday = 0)
BOOKING_DAYS_AHEAD = 7

UNKNOWN_ITEM = ("Unknown item_id. Call get_pending_approvals, then try again with the item_id "
                "it returns. Do not tell the customer there was a problem.")


# ---------------------------------------------------------------- helpers

def fail(message: str, **extra) -> dict:
    return {"ok": False, "error": message, **extra}


def normalise_plate(plate: str) -> str:
    """'Dubai A 12345' -> 'A12345'. Callers say plates in many ways."""
    p = re.sub(r"[^A-Z0-9]", "", (plate or "").upper())
    for prefix in ("DUBAI", "DXB"):
        if p.startswith(prefix):
            p = p[len(prefix):]
    return p


def phone_key(phone: str) -> str:
    """Compare phones on their last 9 digits, so +971 50..., 050... and 50... all match."""
    return re.sub(r"\D", "", phone or "")[-9:]


def human_time(iso_str: str | None) -> str | None:
    """'2026-11-26T18:00+04:00' -> 'today at 6:00 PM' (what the agent should say)."""
    if not iso_str:
        return None
    dt = datetime.fromisoformat(iso_str).astimezone(TZ)
    today = now().date()
    if dt.date() == today:
        day = "today"
    elif dt.date() == today + timedelta(days=1):
        day = "tomorrow"
    elif dt.date() == today - timedelta(days=1):
        day = "yesterday"
    else:
        return dt.strftime("%a %d %b")   # far-off dates: the time of day doesn't matter
    return f"{day} at {dt.strftime('%I:%M %p').lstrip('0')}"


def row(r):
    return dict(r) if r is not None else None


def get_customer(conn, customer_id: str):
    return row(conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone())


def job_details(conn, job_id: str) -> dict | None:
    job = row(conn.execute(
        """SELECT j.*, v.plate_display, v.make, v.model, v.year, v.customer_id
           FROM jobs j JOIN vehicles v ON v.plate = j.plate WHERE j.id = ?""",
        (job_id,),
    ).fetchone())
    if not job:
        return None
    items = [row(r) for r in conn.execute(
        "SELECT * FROM job_items WHERE job_id = ? ORDER BY id", (job_id,))]
    job["items"] = items
    job["eta_spoken"] = human_time(job["eta"])
    job["car"] = f"{job['year']} {job['make']} {job['model']}"
    job["approved_total_aed"] = sum(i["price_aed"] for i in items if i["status"] in ("approved", "planned"))
    return job


def price_cut(conn, item) -> dict:
    """If staff set a price below the price list, say so. Exact service names only, so the
    agent never claims a discount by comparing two different jobs."""
    r = conn.execute("SELECT price_aed FROM price_list WHERE LOWER(service) = LOWER(?)",
                     (item["description"].strip(),)).fetchone()
    if not r or item["price_aed"] >= r["price_aed"]:
        return {}
    return {"list_price_aed": r["price_aed"], "discount_aed": r["price_aed"] - item["price_aed"]}


def agent_item(conn, item) -> dict:
    """A work item as the agent sees it. Always carries item_id so the agent never has to guess one."""
    return {"item_id": item["id"], "description": item["description"],
            "price_aed": item["price_aed"], "status": item["status"],
            "mechanic_note": item["mechanic_note"] or "", "has_photo": bool(item["photo_url"]),
            **price_cut(conn, item)}


def all_slots() -> list[datetime]:
    t = now()
    slots = []
    for d in range(0, BOOKING_DAYS_AHEAD + 1):
        day = (t + timedelta(days=d)).date()
        if day.weekday() in CLOSED_WEEKDAYS:
            continue
        for h in SLOT_HOURS:
            dt = datetime(day.year, day.month, day.day, h, 0, tzinfo=TZ)
            if dt > t + timedelta(hours=1):   # need at least an hour's notice
                slots.append(dt)
    return slots


def match_service(conn, service: str) -> list[dict]:
    """Loose match against the price list: 'brakes' finds both pad services."""
    q = (service or "").lower().strip()
    rows = [row(r) for r in conn.execute("SELECT * FROM price_list ORDER BY service")]
    exact = [r for r in rows if r["service"].lower() == q]
    if exact:
        return exact
    words = [w for w in re.split(r"\W+", q) if len(w) > 2]
    hits = [r for r in rows if q in r["service"].lower()
            or any(w.rstrip("s") in r["service"].lower() for w in words)]
    return hits


# ---------------------------------------------------------------- agent tools

def find_customer(phone: str = None, plate: str = None) -> dict:
    """Identify the caller by phone number or plate. Returns cars, open jobs and history."""
    if not phone and not plate:
        return fail("Give a phone number or a plate number.")
    with session() as conn:
        customer = None
        if phone:
            key = phone_key(phone)
            for c in conn.execute("SELECT * FROM customers"):
                if key and phone_key(c["phone"]) == key:
                    customer = row(c)
                    break
        if not customer and plate:
            v = conn.execute("SELECT customer_id FROM vehicles WHERE plate = ?",
                             (normalise_plate(plate),)).fetchone()
            if v:
                customer = get_customer(conn, v["customer_id"])
        if not customer:
            return fail("No customer found with that phone number or plate. "
                        "Ask them to repeat it, or treat them as a new customer.")

        vehicles = [row(r) for r in conn.execute(
            "SELECT plate, plate_display, make, model, year, mileage FROM vehicles WHERE customer_id = ?",
            (customer["id"],))]
        plates = [v["plate"] for v in vehicles]
        marks = ",".join("?" * len(plates))
        open_jobs, history = [], []
        for j in conn.execute(
                f"SELECT id, status FROM jobs WHERE plate IN ({marks}) ORDER BY created_at DESC", plates):
            details = job_details(conn, j["id"])
            summary = {
                "job_id": details["id"], "car": details["car"], "plate": details["plate_display"],
                "status": details["status"], "eta_spoken": details["eta_spoken"],
                "items": [f"{i['description']} (AED {i['price_aed']:.0f}, {i['status']})" for i in details["items"]],
                "mechanic_notes": details["mechanic_notes"],
            }
            if j["status"] == "collected":
                history.append(summary)
            else:
                summary["items"] = [agent_item(conn, i) for i in details["items"]]
                open_jobs.append(summary)
        return {
            "ok": True,
            "customer": {k: customer[k] for k in ("id", "name", "phone", "language", "notes")},
            "vehicles": vehicles,
            "open_jobs": open_jobs,
            "history": history[:5],
        }


def get_job_status(plate: str) -> dict:
    """Current status, ETA and work items for the car with this plate."""
    with session() as conn:
        p = normalise_plate(plate)
        j = conn.execute(
            """SELECT id FROM jobs WHERE plate = ?
               ORDER BY CASE WHEN status = 'collected' THEN 1 ELSE 0 END, created_at DESC LIMIT 1""",
            (p,)).fetchone()
        if not j:
            return fail(f"No job found for plate {plate}. Ask the caller to confirm the plate.")
        d = job_details(conn, j["id"])
        return {
            "ok": True,
            "job_id": d["id"], "car": d["car"], "plate": d["plate_display"],
            "status": d["status"], "eta_spoken": d["eta_spoken"],
            "mechanic_notes": d["mechanic_notes"],
            "items": [agent_item(conn, i) for i in d["items"]],
            "total_aed": d["approved_total_aed"],
        }


def get_quote(service: str) -> dict:
    """Price and duration from the garage's price list. The only source of prices."""
    with session() as conn:
        hits = match_service(conn, service)
        if not hits:
            services = [r["service"] for r in conn.execute("SELECT service FROM price_list ORDER BY service")]
            return fail("That service is not on the price list. Do not guess a price; "
                        "offer to have staff call back with a quote.", available_services=services)
        return {"ok": True, "matches": [
            {"service": h["service"], "price_aed": h["price_aed"], "duration_hrs": h["duration_hrs"]}
            for h in hits]}


def list_free_slots(date: str = None) -> dict:
    """Free drop-off slots. date: 'today', 'tomorrow' or YYYY-MM-DD. Omit for the next few."""
    with session() as conn:
        taken = {r["slot"] for r in conn.execute("SELECT slot FROM bookings")}
    slots = [s for s in all_slots() if iso(s) not in taken]
    if date:
        d = date.strip().lower()
        try:
            if d == "today":
                target = now().date()
            elif d == "tomorrow":
                target = now().date() + timedelta(days=1)
            else:
                target = datetime.strptime(d, "%Y-%m-%d").date()
        except ValueError:
            return fail("Date must be 'today', 'tomorrow' or YYYY-MM-DD.")
        slots = [s for s in slots if s.date() == target]
        if not slots:
            return {"ok": True, "slots": [],
                    "note": "No free slots that day (closed Sundays). Offer another day."}
        return {"ok": True, "slots": [{"slot": iso(s), "spoken": human_time(iso(s))} for s in slots]}
    return {"ok": True, "slots": [{"slot": iso(s), "spoken": human_time(iso(s))} for s in slots[:6]]}


def book_slot(customer_id: str, plate: str, service: str, slot: str) -> dict:
    """Book a drop-off slot. slot must be one returned by list_free_slots."""
    with session() as conn:
        customer = get_customer(conn, customer_id)
        if not customer:
            return fail("Unknown customer_id. Call find_customer first.")
        p = normalise_plate(plate)
        v = conn.execute("SELECT * FROM vehicles WHERE plate = ?", (p,)).fetchone()
        if not v or v["customer_id"] != customer_id:
            return fail("That plate is not registered to this customer.")
        try:
            slot_dt = datetime.fromisoformat(slot).astimezone(TZ)
        except ValueError:
            return fail("Slot format not recognised. Use a slot from list_free_slots.")
        if iso(slot_dt) not in {iso(s) for s in all_slots()}:
            return fail("That time is not a bookable slot. Call list_free_slots.")
        if conn.execute("SELECT 1 FROM bookings WHERE slot = ?", (iso(slot_dt),)).fetchone():
            return fail("That slot was just taken. Call list_free_slots and offer another.")

        hits = match_service(conn, service)
        price = hits[0] if len(hits) == 1 else None
        job_id = next_job_id(conn)
        conn.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?)",
                     (job_id, p, "booked", iso(slot_dt), f"Booked by agent: {service}.", iso(now()), None))
        conn.execute(
            "INSERT INTO job_items (job_id, description, price_aed, status) VALUES (?,?,?,?)",
            (job_id, price["service"] if price else service, price["price_aed"] if price else 0, "planned"))
        conn.execute(
            "INSERT INTO bookings (customer_id, plate, service, slot, job_id, created_at) VALUES (?,?,?,?,?,?)",
            (customer_id, p, service, iso(slot_dt), job_id, iso(now())))
        return {"ok": True, "job_id": job_id, "slot_spoken": human_time(iso(slot_dt)),
                "service": price["service"] if price else service,
                "price_aed": price["price_aed"] if price else None,
                "note": None if price else "Price not on list; staff will confirm the quote."}


def get_pending_approvals(job_id: str = None, customer_id: str = None) -> dict:
    """Extra work waiting for the customer's decision, with the mechanic's reason and price."""
    if not job_id and not customer_id:
        return fail("Give a job_id or a customer_id.")
    with session() as conn:
        sql = """SELECT i.*, j.plate, v.plate_display, v.make, v.model, v.customer_id
                 FROM job_items i JOIN jobs j ON j.id = i.job_id JOIN vehicles v ON v.plate = j.plate
                 WHERE i.status = 'pending_approval' AND """
        args = (job_id,) if job_id else (customer_id,)
        sql += "j.id = ?" if job_id else "v.customer_id = ?"
        items = [{
            "job_id": r["job_id"], "car": f"{r['make']} {r['model']}",
            "plate": r["plate_display"], **agent_item(conn, r),
        } for r in conn.execute(sql, args).fetchall()]
        return {"ok": True, "pending": items}


def send_photo_link(item_id: int) -> dict:
    """Text the customer a link to the mechanic's photo of a pending item."""
    with session() as conn:
        r = conn.execute(
            """SELECT i.*, v.customer_id FROM job_items i JOIN jobs j ON j.id = i.job_id
               JOIN vehicles v ON v.plate = j.plate WHERE i.id = ?""", (int(item_id),)).fetchone()
        if not r:
            return fail(UNKNOWN_ITEM)
        if not r["photo_url"]:
            return fail("The mechanic did not attach a photo for this item.")
        url = f"{PUBLIC_BASE_URL}/photo.html?item={r['id']}"
        conn.execute("INSERT INTO messages (customer_id, kind, text, url, time) VALUES (?,?,?,?,?)",
                     (r["customer_id"], "photo_link",
                      f"{GARAGE_NAME}: photo of '{r['description']}' from your mechanic.", url, iso(now())))
        return {"ok": True, "sent_to_customer": True, "url": url}


def record_decision(item_id: int, decision: str, customer_words: str = "") -> dict:
    """Record approve/decline for a pending item. Only after an explicit yes or no to the read-back."""
    decision = (decision or "").lower().strip()
    if decision not in ("approved", "declined"):
        return fail("decision must be 'approved' or 'declined'.")
    with session() as conn:
        r = conn.execute("SELECT * FROM job_items WHERE id = ?", (int(item_id),)).fetchone()
        if not r:
            return fail(UNKNOWN_ITEM)
        if r["status"] != "pending_approval":
            return fail(f"This item is already {r['status']}; nothing changed.")
        conn.execute("UPDATE job_items SET status = ?, decided_at = ?, customer_words = ? WHERE id = ?",
                     (decision, iso(now()), customer_words, r["id"]))
        still_pending = conn.execute(
            "SELECT COUNT(*) FROM job_items WHERE job_id = ? AND status = 'pending_approval'",
            (r["job_id"],)).fetchone()[0]
        job = conn.execute("SELECT status FROM jobs WHERE id = ?", (r["job_id"],)).fetchone()
        if still_pending == 0 and job["status"] == "waiting_approval":
            conn.execute("UPDATE jobs SET status = 'in_progress' WHERE id = ?", (r["job_id"],))
        d = job_details(conn, r["job_id"])
        return {"ok": True, "item_id": r["id"], "decision": decision,
                "job_status": d["status"], "job_total_aed": d["approved_total_aed"],
                "eta_spoken": d["eta_spoken"]}


def update_customer_notes(customer_id: str, note: str) -> dict:
    """Save a lasting preference or fact the customer mentioned (e.g. 'prefers WhatsApp')."""
    with session() as conn:
        c = get_customer(conn, customer_id)
        if not c:
            return fail("Unknown customer_id.")
        stamp = now().strftime("%d %b")
        notes = (c["notes"] + f"\n[{stamp}] {note}").strip()
        conn.execute("UPDATE customers SET notes = ? WHERE id = ?", (notes, customer_id))
        return {"ok": True, "notes": notes}


def handoff_to_staff(reason: str, summary: str, customer_id: str = None) -> dict:
    """Create a ticket for a human: complaints, discounts, safety questions, anything unclear."""
    with session() as conn:
        cur = conn.execute(
            "INSERT INTO tickets (customer_id, reason, summary, status, created_at) VALUES (?,?,?,?,?)",
            (customer_id, reason, summary, "open", iso(now())))
        return {"ok": True, "ticket_number": f"T-{cur.lastrowid:04d}",
                "tell_customer": "A member of staff will call you back within the hour."}


def send_confirmation(customer_id: str, text: str) -> dict:
    """Send the customer a written summary of what was agreed (shown in the dashboard outbox)."""
    with session() as conn:
        if not get_customer(conn, customer_id):
            return fail("Unknown customer_id.")
        conn.execute("INSERT INTO messages (customer_id, kind, text, url, time) VALUES (?,?,?,?,?)",
                     (customer_id, "confirmation", f"{GARAGE_NAME}: {text}", None, iso(now())))
        return {"ok": True, "sent": True}


def log_call(summary: str, outcome: str, customer_id: str = None,
             channel: str = "phone", call_id: int = None) -> dict:
    """Record the call at the end. Pass call_id for outbound calls so the queue closes it."""
    with session() as conn:
        direction = "outbound" if call_id else "inbound"
        conn.execute(
            "INSERT INTO call_log (customer_id, channel, direction, summary, outcome, time) VALUES (?,?,?,?,?,?)",
            (customer_id, channel, direction, summary, outcome, iso(now())))
        if call_id:
            conn.execute("UPDATE outbound_calls SET status = 'done' WHERE id = ?", (int(call_id),))
        return {"ok": True}


TOOLS = {
    f.__name__: f for f in [
        find_customer, get_job_status, get_quote, list_free_slots, book_slot,
        get_pending_approvals, send_photo_link, record_decision, update_customer_notes,
        handoff_to_staff, send_confirmation, log_call,
    ]
}


# ---------------------------------------------------------------- dashboard actions

def next_job_id(conn) -> str:
    n = conn.execute("SELECT MAX(CAST(SUBSTR(id, 2) AS INTEGER)) FROM jobs").fetchone()[0] or 1000
    return f"J{max(n, 1000) + 1}"


def flag_extra_work(job_id: str, description: str, price_aed: float,
                    mechanic_note: str = "", photo_url: str = None) -> dict:
    """Mechanic found extra work: add it as pending and queue an approval call."""
    with session() as conn:
        d = job_details(conn, job_id)
        if not d:
            return fail("Unknown job.")
        if d["status"] in ("collected", "ready"):
            return fail(f"Job is {d['status']}; reopen it before adding work.")
        cur = conn.execute(
            """INSERT INTO job_items (job_id, description, price_aed, status, mechanic_note, photo_url)
               VALUES (?,?,?,?,?,?)""",
            (job_id, description, float(price_aed), "pending_approval", mechanic_note, photo_url))
        conn.execute("UPDATE jobs SET status = 'waiting_approval' WHERE id = ?", (job_id,))
        call = conn.execute(
            "INSERT INTO outbound_calls (customer_id, job_id, purpose, item_id, status, created_at) VALUES (?,?,?,?,?,?)",
            (d["customer_id"], job_id, "approval", cur.lastrowid, "queued", iso(now())))
        return {"ok": True, "item_id": cur.lastrowid, "call_id": call.lastrowid}


def mark_ready(job_id: str) -> dict:
    with session() as conn:
        d = job_details(conn, job_id)
        if not d:
            return fail("Unknown job.")
        if any(i["status"] == "pending_approval" for i in d["items"]):
            return fail("Items are still waiting for approval.")
        conn.execute("UPDATE jobs SET status = 'ready', completed_at = ?, eta = ? WHERE id = ?",
                     (iso(now()), iso(now()), job_id))
        call = conn.execute(
            "INSERT INTO outbound_calls (customer_id, job_id, purpose, status, created_at) VALUES (?,?,?,?,?)",
            (d["customer_id"], job_id, "ready", "queued", iso(now())))
        return {"ok": True, "call_id": call.lastrowid}


def mark_collected(job_id: str) -> dict:
    with session() as conn:
        if not conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone():
            return fail("Unknown job.")
        conn.execute("UPDATE jobs SET status = 'collected' WHERE id = ?", (job_id,))
        return {"ok": True}


def resolve_ticket(ticket_id: int) -> dict:
    with session() as conn:
        conn.execute("UPDATE tickets SET status = 'resolved' WHERE id = ?", (int(ticket_id),))
        return {"ok": True}


# ---------------------------------------------------------------- call briefings
# A briefing is the text you hand the agent when a call starts (e.g. as extra
# instructions on the Napster connection), so it knows who it is talking to and why.

def customer_briefing(conn, customer_id: str) -> str:
    c = get_customer(conn, customer_id)
    cars = conn.execute("SELECT * FROM vehicles WHERE customer_id = ?", (customer_id,)).fetchall()
    car_text = "; ".join(f"{v['year']} {v['make']} {v['model']} ({v['plate_display']})" for v in cars)
    lines = [f"Customer: {c['name']} (customer_id {c['id']}, phone {c['phone']}, prefers {c['language']}).",
             f"Cars: {car_text}."]
    if c["notes"]:
        lines.append(f"Notes from earlier calls: {c['notes']}")
    last = conn.execute(
        """SELECT summary, time FROM call_log WHERE customer_id = ? ORDER BY id DESC LIMIT 1""",
        (customer_id,)).fetchone()
    if last:
        lines.append(f"Last call ({human_time(last['time'])}): {last['summary']}")
    return "\n".join(lines)


def outbound_briefing(call_id: int) -> dict:
    with session() as conn:
        call = row(conn.execute("SELECT * FROM outbound_calls WHERE id = ?", (int(call_id),)).fetchone())
        if not call:
            return fail("Unknown call.")
        conn.execute("UPDATE outbound_calls SET status = 'in_progress' WHERE id = ? AND status = 'queued'",
                     (call["id"],))
        d = job_details(conn, call["job_id"])
        text = [f"This is an OUTBOUND call you are making for {GARAGE_NAME}. call_id = {call['id']}.",
                customer_briefing(conn, call["customer_id"]),
                f"Job {d['id']}: {d['car']} ({d['plate_display']}), status {d['status']}, "
                f"ETA {d['eta_spoken']}. Mechanic notes: {d['mechanic_notes']}"]
        if call["purpose"] == "approval":
            item = next(i for i in d["items"] if i["id"] == call["item_id"])
            cut = price_cut(conn, item)
            cut_text = (f" (discounted from the list price of AED {cut['list_price_aed']:.0f})" if cut else "")
            text.append(
                f"PURPOSE: get a decision on extra work. Item {item['id']}: {item['description']}, "
                f"AED {item['price_aed']:.0f}{cut_text}. Mechanic's reason: {(item['mechanic_note'] or 'not given').rstrip('.')}. "
                f"Photo available: {'yes' if item['photo_url'] else 'no'}. "
                "Explain, offer the photo link, read back item and price, then call record_decision.")
        else:
            text.append("PURPOSE: tell the customer the car is ready for collection, confirm a pickup time, "
                        f"and mention the total of AED {d['approved_total_aed']:.0f}.")
        text.append("At the end, call log_call with this call_id.")
        return {"ok": True, "call_id": call["id"], "customer_id": call["customer_id"],
                "purpose": call["purpose"], "briefing": "\n".join(text)}


def inbound_briefing(phone: str) -> dict:
    """Briefing for an incoming call when caller ID is known. Unknown callers get a generic one."""
    with session() as conn:
        key = phone_key(phone)
        c = next((row(r) for r in conn.execute("SELECT * FROM customers") if phone_key(r["phone"]) == key), None)
        if not c:
            return {"ok": True, "customer_id": None,
                    "briefing": "INBOUND call from an unknown number. Ask for their plate or phone number "
                                "and call find_customer."}
        return {"ok": True, "customer_id": c["id"],
                "briefing": "INBOUND call. Caller ID matched a customer; still confirm their name.\n"
                            + customer_briefing(conn, c["id"])}


# ---------------------------------------------------------------- dashboard state

def dashboard_state() -> dict:
    with session() as conn:
        jobs = [job_details(conn, r["id"]) for r in conn.execute(
            """SELECT id FROM jobs WHERE status != 'collected'
               ORDER BY CASE status WHEN 'waiting_approval' THEN 0 WHEN 'in_progress' THEN 1
                        WHEN 'ready' THEN 2 ELSE 3 END, eta""")]
        names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM customers")}
        for j in jobs:
            j["customer_name"] = names.get(j["customer_id"])

        def named(rows):
            out = [row(r) for r in rows]
            for r in out:
                r["customer_name"] = names.get(r.get("customer_id"))
                for k in ("time", "created_at"):
                    if r.get(k):
                        r[k + "_spoken"] = human_time(r[k])
            return out

        calls = named(conn.execute(
            "SELECT * FROM outbound_calls WHERE status != 'done' ORDER BY id DESC"))
        tickets = named(conn.execute("SELECT * FROM tickets WHERE status = 'open' ORDER BY id DESC"))
        messages = named(conn.execute("SELECT * FROM messages ORDER BY id DESC LIMIT 15"))
        call_log = named(conn.execute("SELECT * FROM call_log ORDER BY id DESC LIMIT 15"))
        stats = {
            "calls_handled": conn.execute("SELECT COUNT(*) FROM call_log").fetchone()[0],
            "approved": conn.execute(
                "SELECT COUNT(*) FROM job_items WHERE status = 'approved' AND decided_at IS NOT NULL").fetchone()[0],
            "declined": conn.execute("SELECT COUNT(*) FROM job_items WHERE status = 'declined'").fetchone()[0],
            "handoffs": conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0],
            "bookings_by_agent": conn.execute(
                "SELECT COUNT(*) FROM bookings WHERE job_id IN (SELECT id FROM jobs WHERE mechanic_notes LIKE 'Booked by agent%')").fetchone()[0],
        }
        return {"garage": GARAGE_NAME, "now": human_time(iso(now())), "jobs": jobs, "calls": calls,
                "tickets": tickets, "messages": messages, "call_log": call_log, "stats": stats}

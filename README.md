# Garage Support Agent

Lucia, a voice-first AI service advisor for a car workshop, built on the Napster API.
It answers "is my car ready?", gives quotes, books slots, and **calls customers to
approve extra work the mechanic found**, then updates the job card. Anything it
shouldn't handle (discounts, safety questions, complaints) becomes a ticket for staff.

Entry for the Napster API Ignite Hackathon (2026). Built with AI-assisted coding.

## How it works

```
Call console in the browser (voice + video)
              │
        Napster agent  ── voice, video avatar, memory; decides which tool to call
              │  HTTP tool call ⇄ JSON result
        Flask backend  ── 12 tool endpoints (backend/tools.py)
         │         │
   SQLite data   Staff dashboard (polls every 2 s; "Flag extra work" and
                 "Mark ready" queue outbound calls for the agent)
```

- The agent never touches data directly. Every action is a tool call, so every
  change appears on the dashboard.
- Each call starts with a **briefing**: who the customer is, their cars, notes from
  earlier calls, and why we're calling. That's how the agent remembers people.
- The call console uses Napster's Web SDK 2.0 (WebRTC). `POST /api/avatar-session`
  creates the session on the server, sends the briefing with it, and returns only a
  short-lived token. The API key never reaches the browser.
- Photos and confirmations the agent sends appear under "Customer's phone" on the
  console. No real text messages are sent.

## Run it locally

Needs Python 3.10+.

```bash
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open:
- http://localhost:8000 – staff dashboard
- http://localhost:8000/console.html – call console (start calls, run tools by hand)

Run the tests: `cd backend && python -m pytest -q`

The database (`backend/garage.db`) is created and seeded on first run.
**Reset demo** on the dashboard restores the seed data.

## Try the main flow without the agent

1. Dashboard → card **A 12345** → **Flag extra work**: "Rear brake pads", 400,
   "Rear pads at 2 mm; minimum safe is 3 mm.", attach any photo.
2. An approval call appears in the queue → **Open in call console** → **Start outbound**.
   The briefing is what the agent would be told.
3. Run `send_photo_link` with the item ID, then `record_decision` (approved),
   `send_confirmation`, and `log_call` with the call ID.
4. Watch the dashboard: the card turns from "waiting approval" to "in progress",
   the message appears in the outbox, and the call log and stats update.

## Tool API

`POST /api/tools/<tool_name>` with the arguments as a JSON body, e.g.

```bash
curl -X POST localhost:8000/api/tools/get_job_status \
  -H "Content-Type: application/json" -d '{"plate": "A 12345"}'
```

Also accepted: `{"arguments": {...}}` wrappers, arguments as a JSON string, and
`POST /api/tools` with `{"name": ..., "arguments": ...}`. Tools return
`{"ok": false, "error": "..."}` for normal problems (unknown plate, slot taken),
so the agent can explain them to the caller.

Tool definitions (name, description, JSON schema) are in `agent/tools.json` and
served at `/api/tool-schemas`.

| Tool | What it does |
| --- | --- |
| find_customer | Identify caller by phone or plate; cars, open jobs, history, notes |
| get_job_status | Status, ETA, items for a plate |
| get_quote | Price from the price list (the only source of prices) |
| list_free_slots / book_slot | Drop-off booking, no double booking |
| get_pending_approvals | Extra work waiting for a decision |
| send_photo_link | Texts the mechanic's photo link to the customer |
| record_decision | Approve or decline an item; updates the job |
| update_customer_notes | Saves lasting preferences (memory) |
| handoff_to_staff | Creates a ticket for a human |
| send_confirmation | Written summary to the customer |
| log_call | Records the call; closes outbound calls |

Other endpoints: `GET /api/state` (dashboard), `POST /api/jobs/<id>/flag|ready|collected`,
`POST /api/calls/<id>/start` (outbound briefing), `GET /api/briefing/inbound?phone=`,
`POST /api/reset`.

## Deploy on Render (free)

1. Push this repo to GitHub (check `.gitignore` keeps out keys and the database).
2. Render → New → Blueprint → pick the repo. It reads `render.yaml`.
3. Set `PUBLIC_BASE_URL` to your Render URL (used in photo links).
4. Set `NAPSTER_API_KEY`, and `NAPSTER_AGENT_ID` to your own agent's ID.
5. Optional: `MAX_SESSIONS_PER_HOUR` (default 20) limits how many calls can start.
6. Optional: `TOOL_SECRET`; tool calls must then send header `X-Tool-Secret`. The
   console's "Run a tool by hand" does not send it.

## Connect the Napster agent

1. Create an agent in the Napster Dashboard and choose a companion and voice.
2. Put `NAPSTER_API_KEY`, `NAPSTER_AGENT_ID` and `PUBLIC_BASE_URL` (your live https
   address) in a `.env` file in the project folder. Git ignores it.
3. From `backend/`, run `python register_tools.py` to preview, then
   `python register_tools.py --apply --instructions` to register the 12 tools, attach
   them, and set the instructions from `agent/system_prompt.md`.

Free Render instances sleep when idle and wipe local files on restart, so the
demo data resets. Open the URL a minute before recording.

## Project layout

```
agent/system_prompt.md   agent instructions
agent/tools.json         tool definitions
backend/app.py           Flask routes
backend/tools.py         tool logic, dashboard actions, call briefings
backend/napster.py       starts Napster sessions
backend/register_tools.py  registers the tools with Napster
backend/db.py            schema and seed data (fictional people and garage)
backend/test_app.py      end-to-end tests
frontend/                dashboard, call console, photo page
```

## Limitations

- A prototype: the workshop, people and data are fictional.
- Calls run in the browser, and staff start outbound calls from the queue.
- Text messages are simulated on screen.
- There are no staff logins, and data resets when the free host restarts.

## Next steps

- Phone calls over SIP, real SMS or WhatsApp, and automatic redialling
- Arabic conversations
- Staff logins and a permanent database

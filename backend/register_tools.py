"""Register the tools in agent/tools.json with Napster and attach them to the agent.

    python register_tools.py            preview: read from Napster, change nothing
    python register_tools.py --apply    create/update the tools and attach them
    python register_tools.py --apply --instructions
                                        also replace the agent's instructions with
                                        agent/system_prompt.md

Reads NAPSTER_API_KEY, PUBLIC_BASE_URL and (optional) NAPSTER_AGENT_ID, TOOL_SECRET
from the project's .env file or the environment. Safe to run again: tools that
already exist are updated, and tools attached by hand are kept.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "https://napster-api.napster.com"

# When the agent should use each tool. Napster adds these to its instructions.
PROMPTS = {
    "find_customer": "Use at the start of a call when you have the caller's phone or plate. Do NOT use if your briefing already names the customer.",
    "get_job_status": "Use when the caller asks if their car is ready or how work is going. First say 'Let me check that for you.' Do NOT use for prices of new services.",
    "get_quote": "Use when the caller asks the price of a service. First say 'One moment.' Do NOT use for extra work already waiting for approval.",
    "list_free_slots": "Use when the caller wants to book. Offer at most three slots.",
    "book_slot": "Only call after list_free_slots, and after the caller clearly confirms service, car and time. Do NOT use for a car already in the workshop.",
    "get_pending_approvals": "Use to get extra work awaiting a decision, or to check whether its price was discounted. Call silently. Needs a job_id or customer_id, so call find_customer first if you have neither.",
    "send_photo_link": "Only call after the customer asks for or accepts a photo. Use the exact item_id from a tool or your briefing, never a price.",
    "record_decision": "Only call after you read back the item and price and hear a clear yes or no. Use the exact item_id from a tool or your briefing, never a price. Do NOT call for 'maybe' or 'let me think'.",
    "update_customer_notes": "Use silently when the customer mentions a lasting preference.",
    "handoff_to_staff": "Use for complaints, extra work a customer requests on a car already in the workshop, new discount requests, safety questions, requests for a person, or anything your tools do not cover. Then give the ticket number. Do NOT use when the customer only asks whether the current price is already discounted.",
    "send_confirmation": "Use before ending the call if anything was approved, declined or booked.",
    "log_call": "Call silently, once, as the last step of every call.",
}


def load_env():
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def call(method, path, body=None):
    req = urllib.request.Request(
        API + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"X-Api-Key": os.environ["NAPSTER_API_KEY"],
                 "Content-Type": "application/json", "User-Agent": "tool-setup/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as e:
        sys.exit(f"Napster refused {method} {path}: {e.code} {e.read().decode(errors='replace')[:600]}")


def list_all(path):
    items, page, seen = [], 0, set()
    while True:
        batch = call("GET", f"{path}?pageIndex={page}&pageSize=50")
        if isinstance(batch, dict):        # some endpoints return pages, others a plain list
            batch = batch.get("items") or []
        new = [x for x in batch if x["id"] not in seen]
        if not new:
            return items
        items += new
        seen.update(x["id"] for x in new)
        page += 1


def definition(tool, base, secret):
    params = dict(tool["parameters"])
    params.setdefault("required", [])      # Napster expects the list even when it is empty
    body = {"data": {"name": tool["name"], "description": tool["description"], "parameters": params},
            "flow": "explicit", "url": f"{base}/api/tools/{tool['name']}",
            "receiveMessages": False, "prompt": PROMPTS[tool["name"]]}
    if secret:
        body["headers"] = {"X-Tool-Secret": secret}
    return body


def main():
    apply = "--apply" in sys.argv[1:]
    load_env()
    if not os.environ.get("NAPSTER_API_KEY"):
        sys.exit("NAPSTER_API_KEY is empty. Put it in the .env file in the project folder.")
    base = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    if not base.startswith("https://"):
        sys.exit("PUBLIC_BASE_URL in .env must be the live https:// address.")

    agents = list_all("/public/agents")
    wanted = os.environ.get("NAPSTER_AGENT_ID")
    matches = [a for a in agents if a["id"] == wanted] if wanted else agents
    if len(matches) != 1:
        for a in agents:
            print(" ", a["id"], a.get("name"))
        sys.exit(f"Expected one agent, found {len(matches)}. Set NAPSTER_AGENT_ID in .env.")
    agent = call("GET", f"/public/agents/{matches[0]['id']}")
    print(f"Agent: {agent.get('name')} ({agent['id']})")

    existing = {f["data"]["name"]: f for f in list_all("/public/functions")}
    tools = json.loads((ROOT / "agent" / "tools.json").read_text(encoding="utf-8"))
    for t in tools:        # check everything before changing anything
        old = existing.get(t["name"])
        if old and not (old.get("url") or "").endswith(f"/api/tools/{t['name']}"):
            sys.exit(f"A different tool called {t['name']} already exists. Not overwriting it.")

    ids = []
    for t in tools:
        old = existing.get(t["name"])
        body = definition(t, base, os.environ.get("TOOL_SECRET"))
        print(f"  {'update' if old else 'create'} {t['name']} -> {body['url']}")
        if apply:
            result = (call("PUT", f"/public/functions/{old['id']}", body) if old
                      else call("POST", "/public/functions", body))
            ids.append(result["id"])
    if not apply:
        print("Preview only; nothing changed. Run again with --apply.")
        return

    change = {"functions": list(dict.fromkeys((agent.get("functions") or []) + ids))}
    if "--instructions" in sys.argv[1:]:
        text = (ROOT / "agent" / "system_prompt.md").read_text(encoding="utf-8")
        prompt = text.split("\n---\n", 1)[1].strip()      # only the part below the line
        # send the other settings back too, so they are not reset
        change["providerSettings"] = {**(agent.get("providerSettings") or {}), "instructions": prompt}
    call("PATCH", f"/public/agents/{agent['id']}", change)
    after = call("GET", f"/public/agents/{agent['id']}")
    missing = set(ids) - set(after.get("functions") or [])
    if missing:
        sys.exit(f"{len(missing)} tools were not attached.")
    print(f"Done: {len(ids)} tools attached to {after.get('name')}.")


if __name__ == "__main__":
    main()

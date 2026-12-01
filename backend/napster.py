"""Starts a Napster voice/video session. The API key stays here on the server; the
browser only ever gets a short-lived token for one session."""
import json
import os
import urllib.request

API = "https://napster-api.napster.com"
# Not a secret: the ID does nothing without the API key.
AGENT_ID = os.environ.get("NAPSTER_AGENT_ID") or "4cc5fd18-34c2-4a91-ad67-eda91e7ec2a6"

OPENING = {
    "outbound": "You placed this call and the customer has just answered. Greet them by name, say you "
                "are Lucia from the garage, and say why you are calling. Do not ask for their plate or "
                "phone number; the briefing already identifies them.",
    "inbound": "The customer has just called the garage. Greet them warmly as Lucia. If the briefing "
               "names the customer, greet them by name, check you are speaking to them, and do not ask for "
               "a plate or phone number. Otherwise ask for their plate. Then ask how you can help.",
}


def configured() -> bool:
    return bool(os.environ.get("NAPSTER_API_KEY"))


def session_request(direction: str, briefing: str) -> dict:
    return {
        "channelType": "webrtc",
        "initialSpeech": f"{OPENING[direction]}\n\nBriefing for this call (do not read it out):\n{briefing}",
        "externalClientProfile": {"call_direction": direction, "call_briefing": briefing},
    }


def create_session(direction: str, briefing: str) -> dict:
    """Returns {"token", "session_id"}. Raises if Napster refuses."""
    req = urllib.request.Request(
        f"{API}/public/agents/{AGENT_ID}/connections", method="POST",
        data=json.dumps(session_request(direction, briefing)).encode(),
        headers={"X-Api-Key": os.environ["NAPSTER_API_KEY"], "Content-Type": "application/json",
                 "User-Agent": "garage-agent/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read())
    return {"token": data["token"], "session_id": data["connection"]["id"]}

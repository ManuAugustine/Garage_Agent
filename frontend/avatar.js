// Connects the Napster avatar to the call chosen in step 1 of the console.
// Our backend creates the session and returns a short-lived token; the API key is never here.

let avatar = null;
let avatarError = "";

function avatarState(text, live) {
  $("avatarStatus").textContent = text;
  $("connectAgent").disabled = live || !context.ready;
  $("endAgent").disabled = !live;
}

function callChosen() {            // console.js calls this when a briefing is loaded
  if (!avatar) avatarState("Ready. This uses Napster credits while connected.", false);
}

async function getToken() {
  const res = await fetch("/api/avatar-session", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ call_id: context.call_id, phone: context.phone, code: accessCode() }),
  });
  const data = await res.json().catch(() => ({}));
  if (!data.token) throw new Error(data.error || `Could not start the call (${res.status}).`);
  return data.token;
}

function closed() {
  avatar = null;
  $("avatarBox").hidden = true;
  avatarState(avatarError || "Call ended.", false);
}

$("connectAgent").onclick = async () => {
  if (!window.napsterCompanionApiSDK) {
    avatarState("The Napster SDK did not load. Check your connection and refresh.", false);
    return;
  }
  avatarError = "";
  avatarState("Checking access…", true);
  let allowed = false;
  try { allowed = await ensureAccess(); } catch (e) { console.error(e); }
  if (!allowed) {
    avatarState("A valid access code is needed to start a call.", false);
    return;
  }
  $("avatarBox").hidden = false;
  avatarState("Connecting… allow the microphone if asked.", true);
  try {
    avatar = await window.napsterCompanionApiSDK.init(getToken, {
      layout: { type: "inline", mountContainer: "#avatarBox" },
      style: { view: "rectangle", accentColor: "#b45309" },
      onAvatarReady: (ready) => { if (ready) avatarState("On the call with Lucia.", true); },
      onError: (e) => { avatarError = `Problem: ${e.message}`; $("avatarStatus").textContent = avatarError; },
      onDestroy: closed,
    });
  } catch (e) {
    avatarError = `Problem: ${e.message}`;
    closed();
  }
};

$("endAgent").onclick = () => { if (avatar) avatar.destroy(); };
window.addEventListener("pagehide", () => { if (avatar) avatar.destroy(); });

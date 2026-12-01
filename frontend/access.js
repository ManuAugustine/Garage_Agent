// A private link (…/#access=CODE) unlocks calls in this browser. The part after # is not
// sent to the server when the page loads, and it is removed from the address bar.
(function () {
  const m = location.hash.match(/^#access=(.+)$/);
  if (!m) return;
  try { localStorage.setItem("accessCode", decodeURIComponent(m[1])); } catch (e) { console.error(e); }
  history.replaceState(null, "", location.pathname + location.search);
})();

function accessCode() {
  try { return localStorage.getItem("accessCode") || ""; } catch (e) { return ""; }
}

async function accessOk(code) {
  const res = await fetch("/api/access-check", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }),
  });
  return res.ok;
}

// True if calls are allowed. Asks for the code when there is no valid one saved.
async function ensureAccess() {
  if (await accessOk(accessCode())) return true;
  const typed = (prompt("Enter the access code to start a call:") || "").trim();
  if (!typed || !(await accessOk(typed))) return false;
  try { localStorage.setItem("accessCode", typed); } catch (e) { console.error(e); }
  return true;
}

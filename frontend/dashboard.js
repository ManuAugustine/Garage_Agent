// Staff dashboard: polls /api/state every 2 seconds and redraws.
// A card that changed since the last poll gets an amber outline for 2 seconds,
// so in the demo you can see the agent's tool calls land.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const label = (s) => esc(String(s).replace(/_/g, " "));
const pill = (s) => `<span class="pill s-${esc(s)}">${label(s)}</span>`;
const aed = (n) => `AED ${Math.round(n).toLocaleString()}`;

let lastJobs = {};
let flagJobId = null;

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" }, ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.ok === false) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

function jobCard(j) {
  const items = j.items.map((i) => `
    <li><span>${esc(i.description)} <span class="hint">${aed(i.price_aed)}</span>
      ${i.customer_words ? `<br><span class="hint">“${esc(i.customer_words)}”</span>` : ""}
      ${i.photo_url ? ` <a href="${esc(i.photo_url)}" target="_blank">photo</a>` : ""}</span>
      ${pill(i.status)}</li>`).join("");
  const canFlag = ["booked", "in_progress", "waiting_approval"].includes(j.status);
  return `
    <div class="top">
      <div><div class="plate">${esc(j.plate_display)}</div>
        <div class="meta">${esc(j.car)} · ${esc(j.customer_name)} · ${esc(j.id)}</div></div>
      ${pill(j.status)}
    </div>
    <div>ETA: <b>${esc(j.eta_spoken || "–")}</b></div>
    <ul>${items}</ul>
    ${j.mechanic_notes ? `<div class="note">${esc(j.mechanic_notes)}</div>` : ""}
    <div class="actions">
      ${canFlag ? `<button data-act="flag" data-job="${esc(j.id)}">Flag extra work</button>` : ""}
      ${j.status === "in_progress" ? `<button data-act="ready" data-job="${esc(j.id)}">Mark ready</button>` : ""}
      ${j.status === "ready" ? `<button data-act="collected" data-job="${esc(j.id)}">Collected</button>` : ""}
    </div>`;
}

function renderList(el, rows, fn, emptyText) {
  el.innerHTML = rows.length ? rows.map((r) => `<li>${fn(r)}</li>`).join("")
                             : `<li class="empty">${emptyText}</li>`;
}

function render(s) {
  $("garage").textContent = `${s.garage} · Service desk`;
  $("now").textContent = s.now;
  const st = s.stats;
  $("stats").innerHTML = [
    [st.calls_handled, "calls handled"], [st.approved, "approved"], [st.declined, "declined"],
    [st.bookings_by_agent, "bookings"], [st.handoffs, "handoffs"],
  ].map(([n, t]) => `<span class="stat"><b>${n}</b>${t}</span>`).join("");

  // Jobs: redraw each card, highlight the ones that changed.
  const box = $("jobs");
  const next = {};
  box.innerHTML = "";
  for (const j of s.jobs) {
    const html = jobCard(j);
    next[j.id] = html;
    const card = document.createElement("div");
    card.className = "job";
    card.innerHTML = html;
    if (lastJobs[j.id] !== undefined && lastJobs[j.id] !== html) {
      card.classList.add("changed");
      setTimeout(() => card.classList.remove("changed"), 2000);
    }
    box.appendChild(card);
  }
  if (!s.jobs.length) box.innerHTML = `<p class="empty">No cars in the workshop.</p>`;
  lastJobs = next;

  renderList($("calls"), s.calls, (c) => `
    ${pill(c.status)} <b>${esc(c.purpose === "approval" ? "Approval call" : "Car ready call")}</b>
    to ${esc(c.customer_name)} · ${esc(c.job_id)}
    <br><a href="console.html?call=${c.id}">Open in call console</a>
    <span class="when"> · queued ${esc(c.created_at_spoken)}</span>`, "No calls waiting.");

  renderList($("tickets"), s.tickets, (t) => `
    ${pill(t.reason)} <b>${esc(t.customer_name || "Unknown caller")}</b> · T-${String(t.id).padStart(4, "0")}
    <br>${esc(t.summary)}
    <br><span class="when">${esc(t.created_at_spoken)}</span>
    <button data-act="resolve" data-ticket="${t.id}">Resolve</button>`, "Nothing waiting for staff.");

  renderList($("messages"), s.messages, (m) => `
    <b>To ${esc(m.customer_name)}</b> <span class="when">${esc(m.time_spoken)}</span>
    <br>${esc(m.text)} ${m.url ? `<a href="${esc(m.url)}" target="_blank">link</a>` : ""}`,
    "No messages yet.");

  renderList($("calllog"), s.call_log, (c) => `
    ${pill(c.outcome)} <b>${esc(c.customer_name || "Unknown caller")}</b>
    <span class="when">${esc(c.direction)} ${esc(c.channel)} · ${esc(c.time_spoken)}</span>
    <br>${esc(c.summary)}`, "No calls yet.");
}

async function refresh() {
  try { render(await api("/api/state")); } catch (e) { console.error(e); }
}

// ---- buttons
document.addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  const { act, job, ticket } = b.dataset;
  try {
    if (act === "flag") openFlag(job);
    if (act === "ready") await api(`/api/jobs/${job}/ready`, { method: "POST" });
    if (act === "collected") await api(`/api/jobs/${job}/collected`, { method: "POST" });
    if (act === "resolve") await api(`/api/tickets/${ticket}/resolve`, { method: "POST" });
    refresh();
  } catch (err) { alert(err.message); }
});

$("reset").onclick = async () => {
  if (!confirm("Reset all demo data?")) return;
  await api("/api/reset", { method: "POST" });
  lastJobs = {};
  refresh();
};

// ---- flag extra work dialog
function openFlag(jobId) {
  flagJobId = jobId;
  $("flagForm").reset();
  $("flagError").textContent = "";
  $("flagTitle").textContent = `Flag extra work · ${jobId}`;
  $("flagDialog").showModal();
}
$("flagCancel").onclick = () => $("flagDialog").close();

// Shrink photos to 1280 px so uploads stay small on slow connections.
function readPhoto(file) {
  return new Promise((resolve, reject) => {
    if (!file) return resolve(null);
    const img = new Image();
    img.onload = () => {
      const scale = Math.min(1, 1280 / Math.max(img.width, img.height));
      const c = document.createElement("canvas");
      c.width = Math.round(img.width * scale);
      c.height = Math.round(img.height * scale);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(img.src);
      resolve(c.toDataURL("image/jpeg", 0.85));
    };
    img.onerror = () => reject(new Error("Could not read that image."));
    img.src = URL.createObjectURL(file);
  });
}

$("flagForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("flagSubmit").disabled = true;
  try {
    const photo = await readPhoto($("photo").files[0]);
    await api(`/api/jobs/${flagJobId}/flag`, {
      method: "POST",
      body: JSON.stringify({
        description: $("desc").value, price_aed: $("price").value,
        mechanic_note: $("mnote").value, photo,
      }),
    });
    $("flagDialog").close();
    refresh();
  } catch (err) {
    $("flagError").textContent = err.message;
  } finally {
    $("flagSubmit").disabled = false;
  }
});

refresh();
setInterval(refresh, 2000);

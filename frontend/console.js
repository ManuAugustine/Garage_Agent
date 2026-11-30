// Call console: start a call (get its briefing) and run tools by hand.
// This is exactly what the Napster agent will do automatically, so you can
// test every flow before spending credits on voice calls.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let schemas = [];
const context = {};   // customer_id / call_id from the current call, used to pre-fill forms

async function getJSON(path, options) {
  const res = await fetch(path, options);
  return res.json();
}

// ---- 1. starting calls
async function loadQueue() {
  const state = await getJSON("/api/state");
  const sel = $("callSelect");
  const wanted = new URLSearchParams(location.search).get("call");
  sel.innerHTML = state.calls.length
    ? state.calls.map((c) => `<option value="${c.id}" ${String(c.id) === wanted ? "selected" : ""}>
        #${c.id} ${c.purpose === "approval" ? "Approval" : "Car ready"} · ${esc(c.customer_name)} · ${esc(c.job_id)} (${esc(c.status)})
      </option>`).join("")
    : `<option value="">No queued calls</option>`;
}

function showBriefing(b) {
  $("briefing").textContent = b.ok === false ? `Error: ${b.error}` : b.briefing;
  context.customer_id = b.customer_id || undefined;
  context.call_id = b.call_id || undefined;
  context.phone = b.call_id ? undefined : $("phone").value;
  context.ready = b.ok !== false;
  callChosen();                       // avatar.js: allow connecting
  buildForm();
}

$("startOutbound").onclick = async () => {
  const id = $("callSelect").value;
  if (!id) return;
  showBriefing(await getJSON(`/api/calls/${id}/start`, { method: "POST" }));
  loadQueue();
};

$("startInbound").onclick = async () => {
  showBriefing(await getJSON(`/api/briefing/inbound?phone=${encodeURIComponent($("phone").value)}`));
};

// ---- 2. running tools
function fieldFor(name, spec, required) {
  const id = `f_${name}`;
  const pre = context[name] ?? "";
  const lab = `<label for="${id}">${esc(name)}${required ? " *" : ""}
    ${spec.description ? `<span class="hint">· ${esc(spec.description)}</span>` : ""}</label>`;
  if (spec.enum) {
    return lab + `<select id="${id}" name="${esc(name)}"><option value=""></option>
      ${spec.enum.map((v) => `<option>${esc(v)}</option>`).join("")}</select>`;
  }
  return lab + `<input id="${id}" name="${esc(name)}" value="${esc(pre)}"
    ${spec.type === "integer" ? 'inputmode="numeric"' : ""}>`;
}

function buildForm() {
  const tool = schemas.find((t) => t.name === $("toolSelect").value);
  if (!tool) return;
  $("toolDesc").textContent = tool.description;
  const props = tool.parameters.properties || {};
  const req = tool.parameters.required || [];
  $("toolForm").innerHTML = Object.entries(props)
    .map(([n, spec]) => fieldFor(n, spec, req.includes(n))).join("");
}

async function runTool() {
  const tool = schemas.find((t) => t.name === $("toolSelect").value);
  const args = {};
  for (const [n, spec] of Object.entries(tool.parameters.properties || {})) {
    const v = $(`f_${n}`).value.trim();
    if (v !== "") args[n] = spec.type === "integer" ? Number(v) : v;
  }
  const result = await getJSON(`/api/tools/${tool.name}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(args),
  });
  $("result").textContent = JSON.stringify(result, null, 2);
  if (result.customer?.id) context.customer_id = result.customer.id;   // remember who we're talking to

  const h = $("history");
  if (h.querySelector(".empty")) h.innerHTML = "";
  h.insertAdjacentHTML("afterbegin", `<li><b>${esc(tool.name)}</b>
    <span class="when">${esc(JSON.stringify(args))}</span><br>
    ${result.ok ? "ok" : `<span class="error">${esc(result.error)}</span>`}</li>`);
}

$("toolSelect").onchange = buildForm;
$("runTool").onclick = runTool;

(async () => {
  schemas = await getJSON("/api/tool-schemas");
  $("toolSelect").innerHTML = schemas.map((t) => `<option>${esc(t.name)}</option>`).join("");
  buildForm();
  loadQueue();
})();

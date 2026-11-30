// "Customer's phone": shows messages the agent sends while this page is open.
// Checks every 2 seconds; a photo link is shown as the photo itself.

let lastMessageId = null;      // null until the first check, so old messages are not shown
let checking = false;

async function messageHtml(m) {
  const itemId = m.url && new URL(m.url, location.href).searchParams.get("item");
  let photo = "";
  if (m.kind === "photo_link" && itemId) {
    const res = await fetch(`/api/items/${encodeURIComponent(itemId)}`);
    if (res.ok) {
      const i = await res.json();
      photo = `
        ${i.photo_url ? `<img src="${esc(i.photo_url)}" alt="Mechanic's photo of ${esc(i.description)}">` : ""}
        <p><b>${esc(i.description)}</b></p>
        ${i.mechanic_note ? `<p>${esc(i.mechanic_note)}</p>` : ""}
        <p class="price">AED ${Math.round(i.price_aed).toLocaleString()}</p>
        <p><a href="${esc(m.url)}" target="_blank">Open the customer's page</a></p>`;
    }
  }
  return `<p>${esc(m.text)}</p>${photo}<p class="when">To ${esc(m.customer_name)} · ${esc(m.time_spoken)}</p>`;
}

async function checkPhone() {
  if (checking) return;
  checking = true;
  try {
    const { messages } = await getJSON("/api/state");
    const newest = messages.reduce((n, m) => Math.max(n, m.id), 0);
    if (lastMessageId === null) lastMessageId = newest;
    if (newest < lastMessageId) lastMessageId = 0;          // the demo was reset
    const fresh = messages.filter((m) => m.id > lastMessageId).sort((a, b) => a.id - b.id);
    for (const m of fresh) {
      const mine = !context.customer_id || m.customer_id === context.customer_id;
      if (mine) {
        const bubble = document.createElement("div");
        bubble.className = "bubble new";
        bubble.innerHTML = await messageHtml(m);
        $("phoneEmpty")?.remove();
        $("phoneFeed").prepend(bubble);
        $("phoneFeed").scrollTop = 0;
        setTimeout(() => bubble.classList.remove("new"), 4000);
      }
      lastMessageId = m.id;
    }
  } catch (e) {
    console.error(e);
  } finally {
    checking = false;
  }
}

checkPhone();
setInterval(checkPhone, 2000);

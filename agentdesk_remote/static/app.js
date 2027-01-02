const statusEl = document.getElementById("status");
const identityEl = document.getElementById("identity");
const identityNameEl = document.getElementById("identity-name");
const identityAvatarEl = document.getElementById("identity-avatar");
const logEl = document.getElementById("log");
const stage = document.getElementById("stage");
const overlay = document.getElementById("overlay");
let lastEsc = 0;
let lastAvatar = "";

function showIdentity(identity) {
  const name = identity && identity.name;
  if (!name) {
    identityEl.hidden = true;
    identityNameEl.textContent = "";
    identityAvatarEl.removeAttribute("src");
    lastAvatar = "";
    return;
  }
  identityEl.hidden = false;
  identityNameEl.textContent = name;
  const avatar = identity.avatar_png_base64 || "";
  if (avatar && avatar !== lastAvatar) {
    identityAvatarEl.src = "data:image/png;base64," + avatar;
    identityAvatarEl.hidden = false;
    lastAvatar = avatar;
  } else if (!avatar) {
    identityAvatarEl.hidden = true;
    identityAvatarEl.removeAttribute("src");
    lastAvatar = "";
  }
}

function addLog(text) {
  const item = document.createElement("li");
  item.textContent = text;
  logEl.prepend(item);
}

async function control(action) {
  const response = await fetch("control/" + action, {
    method: "POST",
    headers: { "X-Agentdesk-Viewer": "1" },
  });
  const body = await response.json().catch(() => ({}));
  addLog(action + (body.ok ? "" : " failed"));
  statusEl.textContent = body.state || action;
}

document.querySelectorAll("[data-act]").forEach((button) => {
  button.addEventListener("click", () => control(button.dataset.act));
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  const now = Date.now();
  if (now - lastEsc < 600) control("stop");
  lastEsc = now;
});

stage.addEventListener("pointerenter", () => {
  if (window.matchMedia("(pointer:fine)").matches) control("pause");
});

function draw(shapes) {
  const img = document.getElementById("feed");
  overlay.width = img.clientWidth;
  overlay.height = img.clientHeight;
  const ctx = overlay.getContext("2d");
  ctx.clearRect(0, 0, overlay.width, overlay.height);
  ctx.strokeStyle = "#ff7a1a";
  ctx.fillStyle = "#ff7a1a";
  ctx.lineWidth = 3;
  (shapes || []).forEach((shape) => {
    const x = (shape.x || 0) * overlay.width / 1280;
    const y = (shape.y || 0) * overlay.height / 800;
    if (shape.kind === "circle") {
      ctx.beginPath();
      ctx.arc(x, y, (shape.r || 24) * overlay.width / 1280, 0, Math.PI * 2);
      ctx.stroke();
    } else if (shape.kind === "arrow") {
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo((shape.x2 || 0) * overlay.width / 1280, (shape.y2 || 0) * overlay.height / 800);
      ctx.stroke();
    } else {
      ctx.strokeRect(x, y, (shape.w || 40) * overlay.width / 1280, (shape.h || 24) * overlay.height / 800);
    }
    if (shape.label) ctx.fillText(shape.label, x, y - 6);
  });
}

const events = new EventSource("observe");
events.onmessage = (event) => {
  const data = JSON.parse(event.data);
  if (data.type === "status") statusEl.textContent = data.state;
  if (data.type === "action") addLog(data.text);
  if (data.type === "identity") showIdentity(data.identity);
  if (data.type === "annotate") draw(data.shapes);
};
events.onerror = () => { statusEl.textContent = "stream retry"; };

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
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  const sx = overlay.width / 1280;
  const sy = overlay.height / 800;
  // White stroke over a ~2px black outer stroke, so marks read on light and dark pages.
  const passes = [
    { color: "#000000", width: 7 },
    { color: "#ffffff", width: 3 },
  ];
  (shapes || []).forEach((shape) => {
    const x = (shape.x || 0) * sx;
    const y = (shape.y || 0) * sy;
    passes.forEach((pass) => {
      ctx.strokeStyle = pass.color;
      ctx.lineWidth = pass.width;
      ctx.beginPath();
      if (shape.kind === "circle") {
        ctx.arc(x, y, (shape.r || 24) * sx, 0, Math.PI * 2);
      } else if (shape.kind === "arrow") {
        const x2 = (shape.x2 || 0) * sx;
        const y2 = (shape.y2 || 0) * sy;
        const angle = Math.atan2(y2 - y, x2 - x);
        const head = 14;
        ctx.moveTo(x, y);
        ctx.lineTo(x2, y2);
        ctx.moveTo(x2, y2);
        ctx.lineTo(x2 - head * Math.cos(angle - Math.PI / 6), y2 - head * Math.sin(angle - Math.PI / 6));
        ctx.moveTo(x2, y2);
        ctx.lineTo(x2 - head * Math.cos(angle + Math.PI / 6), y2 - head * Math.sin(angle + Math.PI / 6));
      } else {
        ctx.rect(x, y, (shape.w || 40) * sx, (shape.h || 24) * sy);
      }
      ctx.stroke();
      if (shape.label) {
        ctx.font = "600 14px -apple-system, BlinkMacSystemFont, sans-serif";
        ctx.lineWidth = pass.width - 1;
        ctx.strokeText(shape.label, x, y - 6);
        if (pass.color === "#ffffff") {
          ctx.fillStyle = "#ffffff";
          ctx.fillText(shape.label, x, y - 6);
        }
      }
    });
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

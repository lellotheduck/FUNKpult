"""Fernbedienung im Browser (C-1) – eine schlanke Web-Oberfläche auf Basis der Steuer-Schnittstelle (M20).

Aufruf: http://<Mac>:<Port>/ (Port wie die Schnittstelle, Standard 8737). Aus dem Netzwerk nur erreichbar, wenn
„Schnittstelle im Netzwerk“ eingeschaltet ist; auf dem Mac selbst immer unter http://127.0.0.1:8737/.

Anmeldung:
- mit Benutzern: Name + PIN (Rechte je Rolle, Sitzung wie in der Oberfläche)
- ohne Benutzer: mit einem Zugangs-Token (System → Zugänge)

Sicherheit: Die Seite enthält keine Zugangsdaten, alle Aktionen laufen über die Schnittstelle mit Token im Header.
Strikte Content-Security-Policy (nur eigene Skripte, keine fremden Quellen), Titel werden nur als Text eingesetzt.
Das Token liegt im sessionStorage des Tabs (weg, sobald der Tab geschlossen wird).
"""

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}

INDEX_HTML = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="dark">
<title>Funkpult Fernbedienung</title>
<link rel="stylesheet" href="/fern/app.css">
<script src="/fern/app.js" defer></script>
</head>
<body>
<header>
  <span class="logo">📻 Funkpult</span>
  <span id="who" class="dim"></span>
  <button id="btn-logout" class="small hidden" type="button">Abmelden</button>
</header>

<main id="view-login" class="hidden">
  <section class="card">
    <h1>Anmelden</h1>
    <p id="login-hint" class="dim"></p>
    <div id="login-user">
      <label>Name <input id="in-name" autocomplete="username" autocapitalize="none"></label>
      <label>PIN <input id="in-pin" type="password" inputmode="numeric" autocomplete="current-password"></label>
    </div>
    <div id="login-token" class="hidden">
      <label>Zugangs-Token <input id="in-token" type="password" autocomplete="off"></label>
    </div>
    <button id="btn-login" class="primary" type="button">Anmelden</button>
    <p id="login-err" class="err"></p>
  </section>
</main>

<main id="view-main" class="hidden">
  <section class="card now">
    <div class="row"><span id="state" class="badge">—</span><span id="mode" class="badge dim"></span>
      <span id="over" class="badge live hidden"></span></div>
    <div id="now" class="now-title">—</div>
    <div class="bar"><div id="bar-fill"></div></div>
    <div class="row dim small-text"><span id="pos">0:00</span><span id="rem"></span></div>
    <div id="next" class="dim">Als Nächstes: —</div>
  </section>

  <section class="controls">
    <button data-cmd="/player/play" type="button">▶ Start</button>
    <button data-cmd="/player/pause" type="button">⏸ Pause</button>
    <button data-cmd="/player/stop" type="button" class="danger">⏹ Stopp</button>
    <button data-cmd="/player/next" type="button">⏭ Weiter</button>
  </section>

  <p id="msg" class="msg"></p>

  <section class="card">
    <h2>Quellen</h2>
    <div id="sources" class="chips"></div>
  </section>

  <section class="card">
    <div class="row"><h2>Cart Wall</h2><select id="cart-page"></select>
      <button id="btn-cart-stop" class="small" type="button">Alle stoppen</button></div>
    <div id="cart" class="cart"></div>
  </section>

  <section class="card">
    <h2>Playlist</h2>
    <ol id="upcoming" class="upcoming"></ol>
  </section>
</main>
<footer class="dim small-text" id="foot"></footer>
</body>
</html>
"""

APP_CSS = """
:root { --bg:#14171c; --bg2:#1e232b; --bg3:#2a313b; --fg:#e8eaed; --dim:#8b949e; --accent:#4fc3f7;
        --ok:#66bb6a; --err:#ef5350; --warn:#ffb74d; --live:#e53935; }
* { box-sizing: border-box; }
html, body { margin: 0; background: var(--bg); color: var(--fg);
  font: 16px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
header { display: flex; align-items: center; gap: 12px; padding: 10px 16px; background: var(--bg2);
  position: sticky; top: 0; z-index: 2; }
header .logo { font-weight: 700; }
header #who { flex: 1; text-align: right; font-size: 14px; }
main { max-width: 760px; margin: 0 auto; padding: 12px 16px 24px; }
.card { background: var(--bg2); border-radius: 12px; padding: 14px 16px; margin: 12px 0; }
h1 { font-size: 22px; margin: 0 0 8px; } h2 { font-size: 16px; margin: 0 0 10px; color: var(--dim); }
label { display: block; margin: 10px 0; font-size: 14px; color: var(--dim); }
input, select { width: 100%; padding: 12px; font-size: 17px; border-radius: 8px; border: 1px solid var(--bg3);
  background: var(--bg); color: var(--fg); margin-top: 4px; }
select { width: auto; padding: 6px 10px; font-size: 15px; margin: 0; }
button { font: inherit; color: var(--fg); background: var(--bg3); border: 0; border-radius: 10px;
  padding: 14px 10px; cursor: pointer; touch-action: manipulation; }
button:active { filter: brightness(1.3); } button:disabled { opacity: .45; }
button.primary { background: var(--accent); color: #002433; font-weight: 700; width: 100%; margin-top: 8px; }
button.danger { background: #5b2323; } button.small { padding: 6px 12px; font-size: 14px; }
.hidden { display: none !important; }
.dim { color: var(--dim); } .err { color: var(--err); min-height: 1.4em; } .small-text { font-size: 13px; }
.row { display: flex; align-items: center; gap: 8px; justify-content: space-between; flex-wrap: wrap; }
.row h2 { margin: 0; flex: 1; }
.badge { font-size: 13px; padding: 3px 10px; border-radius: 99px; background: var(--bg3); }
.badge.playing { background: var(--ok); color: #062b07; } .badge.live { background: var(--live); color: #fff; }
.now-title { font-size: 22px; font-weight: 700; margin: 10px 0 8px; overflow-wrap: anywhere; }
.now-title.live { color: var(--live); }
.bar { height: 6px; background: var(--bg3); border-radius: 3px; overflow: hidden; margin: 4px 0; }
#bar-fill { height: 100%; width: 0; background: var(--accent); transition: width .9s linear; }
#next { margin-top: 8px; overflow-wrap: anywhere; }
.controls { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
.msg { min-height: 1.4em; color: var(--warn); margin: 8px 2px; font-size: 14px; }
.chips { display: flex; flex-wrap: wrap; gap: 8px; }
.chip { padding: 10px 14px; border-radius: 99px; background: var(--bg3); font-size: 15px; }
.chip.on { background: var(--ok); color: #062b07; } .chip.air { background: var(--live); color: #fff; }
.chip.off { color: var(--dim); }
.cart { display: grid; grid-template-columns: repeat(auto-fill, minmax(104px, 1fr)); gap: 8px; margin-top: 10px; }
.cart button { min-height: 64px; font-size: 14px; overflow-wrap: anywhere; position: relative; }
.cart button.playing { outline: 3px solid var(--live); }
.cart button .t { display: block; font-size: 12px; opacity: .85; margin-top: 2px; }
.upcoming { margin: 0; padding-left: 0; list-style: none; }
.upcoming li { padding: 7px 0; border-bottom: 1px solid var(--bg3); display: flex; gap: 10px;
  overflow-wrap: anywhere; }
.upcoming li .d { margin-left: auto; color: var(--dim); white-space: nowrap; }
.upcoming li.cur { color: var(--accent); font-weight: 700; }
.upcoming li.marker { color: #ce93d8; } .upcoming li.cont { padding-left: 10px; border-left: 3px solid #26a69a; }
footer { text-align: center; padding: 16px; }
@media (max-width: 420px) { .controls { grid-template-columns: repeat(2, 1fr); } }
"""

APP_JS = r"""
"use strict";
const API = "/api/v1";
const $ = (id) => document.getElementById(id);
let token = "", user = null, usersExist = false;
let revPlaylist = null, revCart = null, items = [], cartPages = [], cartPage = "", lastStatus = null;
let pollTimer = null, msgTimer = null;

try { token = sessionStorage.getItem("fp_token") || ""; user = JSON.parse(sessionStorage.getItem("fp_user") || "null"); }
catch (e) { token = ""; user = null; }

function store() {
  try {
    if (token) { sessionStorage.setItem("fp_token", token); sessionStorage.setItem("fp_user", JSON.stringify(user)); }
    else { sessionStorage.removeItem("fp_token"); sessionStorage.removeItem("fp_user"); }
  } catch (e) { /* privater Modus: nur für diesen Seitenaufruf */ }
}

async function api(method, path, body) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = "Bearer " + token;
  const r = await fetch(API + path, { method, headers, cache: "no-store",
    body: method === "GET" ? undefined : JSON.stringify(body || {}) });
  let data = {};
  try { data = await r.json(); } catch (e) { data = {}; }
  if (!r.ok) {
    const err = new Error(data.detail || data.error || ("Fehler " + r.status));
    err.status = r.status; err.code = data.error;
    throw err;
  }
  return data;
}

function fmt(sec) {
  if (sec == null || isNaN(sec)) return "";
  sec = Math.max(0, Math.round(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0");
}

function show(view) {
  $("view-login").classList.toggle("hidden", view !== "login");
  $("view-main").classList.toggle("hidden", view !== "main");
  $("btn-logout").classList.toggle("hidden", view !== "main");
}

function message(text, isErr) {
  const el = $("msg");
  el.textContent = text || "";
  el.style.color = isErr ? "var(--err)" : "";
  clearTimeout(msgTimer);
  if (text) msgTimer = setTimeout(() => { el.textContent = ""; }, 6000);
}

// ------------------------------------------------------------------ Anmeldung
async function initLogin(reason) {
  try {
    const h = await api("GET", "/health");
    usersExist = !!h.users_exist;
    $("foot").textContent = "Funkpult " + (h.version || "");
  } catch (e) {
    $("login-err").textContent = "Sendekern nicht erreichbar";
  }
  $("login-user").classList.toggle("hidden", !usersExist);
  $("login-token").classList.toggle("hidden", usersExist);
  $("login-hint").textContent = reason || (usersExist
    ? "Mit deinem Funkpult-Namen und deiner PIN."
    : "Es gibt noch keine Benutzer. Anmelden mit einem Zugangs-Token (Funkpult → System → Zugänge).");
  show("login");
  (usersExist ? $("in-name") : $("in-token")).focus();
}

async function login() {
  $("login-err").textContent = "";
  try {
    if (usersExist) {
      const r = await api("POST", "/auth/login", { name: $("in-name").value.trim(), pin: $("in-pin").value });
      token = r.token; user = r.user;
    } else {
      token = $("in-token").value.trim();
      user = null;
      await api("GET", "/status");         // Token prüfen
    }
    $("in-pin").value = ""; $("in-token").value = "";
    store();
    startMain();
  } catch (e) {
    token = ""; user = null; store();
    $("login-err").textContent = e.message;
  }
}

async function logout() {
  try { await api("POST", "/auth/logout"); } catch (e) { /* egal */ }
  token = ""; user = null; store();
  clearInterval(pollTimer);
  initLogin("Abgemeldet.");
}

// ------------------------------------------------------------------ Hauptansicht
function startMain() {
  $("who").textContent = user ? (user.name + " (" + (user.role_label || user.role) + ")") : "Zugangs-Token";
  revPlaylist = null; revCart = null;
  show("main");
  poll();
  clearInterval(pollTimer);
  pollTimer = setInterval(poll, 1000);
}

async function poll() {
  try {
    const st = await api("GET", "/status");
    lastStatus = st;
    renderStatus(st);
    if (st.rev && st.rev.playlist !== revPlaylist) {
      revPlaylist = st.rev.playlist;
      items = (await api("GET", "/playlist")).items || [];
    }
    if (st.rev && st.rev.cart !== revCart) {
      revCart = st.rev.cart;
      cartPages = (await api("GET", "/cart")).pages || [];
      renderCartPages();
    }
    renderUpcoming(st);
    renderCart(st);
  } catch (e) {
    if (e.status === 401) { clearInterval(pollTimer); token = ""; store(); initLogin(e.message); return; }
    message(e.message, true);
  }
}

async function command(path, body) {
  try {
    await api("POST", path, body);
    setTimeout(poll, 150);
  } catch (e) {
    if (e.status === 401) { clearInterval(pollTimer); token = ""; store(); initLogin(e.message); return; }
    message(e.message, true);
  }
}

function renderStatus(st) {
  const p = st.player || {}, pl = st.planner || {};
  const srcs = (pl.sources && pl.sources.sources) || [];
  const live = srcs.find((s) => s.on_air && !s.over && (s.kind === "input" || s.kind === "relay"));
  const over = srcs.filter((s) => s.over).map((s) => s.name);
  const now = $("now");
  if (live) { now.textContent = "🎙 LIVE: " + live.name; now.classList.add("live"); }
  else { now.textContent = (p.current && (p.current.display || p.current.title)) || "—"; now.classList.remove("live"); }
  const stateTxt = { playing: "Läuft", paused: "Pause", stopped: "Gestoppt" }[p.state] || p.state || "—";
  $("state").textContent = stateTxt;
  $("state").className = "badge" + (p.state === "playing" ? " playing" : "");
  $("mode").textContent = pl.mode === "manual" ? "Manuell" : "Automatik";
  $("over").textContent = over.length ? "🎙 " + over.join(", ") + " über der Musik" : "";
  $("over").classList.toggle("hidden", !over.length);
  const dur = p.duration || 0, pos = p.position || 0;
  $("bar-fill").style.width = (dur > 0 ? Math.min(100, 100 * pos / dur) : 0) + "%";
  $("pos").textContent = fmt(pos);
  $("rem").textContent = p.remaining != null ? "−" + fmt(p.remaining) : "";
  let nxt = (p.next && (p.next.display || p.next.title)) || nextFromPlaylist(st);
  if (pl.mode === "waiting" && pl.event) nxt = "⏰ " + pl.event + " (nach diesem Titel)";
  $("next").textContent = "Als Nächstes: " + (nxt || "—");
  if (pl.message && pl.message !== renderStatus.lastMsg) { renderStatus.lastMsg = pl.message; message(pl.message); }
  renderSources(srcs);
}

function renderSources(srcs) {
  const box = $("sources");
  const key = JSON.stringify(srcs.map((s) => [s.id, s.name, s.enabled, s.ready, s.on_air, s.over]));
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  box.replaceChildren();
  for (const s of srcs) {
    const b = document.createElement("button");
    b.type = "button";
    const liveKind = s.kind === "input" || s.kind === "relay";
    b.className = "chip" + (s.on_air ? (liveKind ? " air" : " on") : (liveKind && !s.enabled ? " off" : ""));
    b.textContent = (s.on_air ? "● " : "○ ") + s.name + (s.mode === "over" ? " ⤵" : "");
    if (liveKind) {
      b.title = s.enabled ? "Ausschalten" : "Einschalten";
      b.addEventListener("click", () => command("/sources/" + encodeURIComponent(s.id) + "/" + (s.enabled ? "off" : "on")));
    } else {
      b.disabled = true;
    }
    box.appendChild(b);
  }
}

function renderCartPages() {
  const sel = $("cart-page");
  sel.replaceChildren();
  for (const p of cartPages) {
    const o = document.createElement("option");
    o.value = p.id; o.textContent = p.name;
    sel.appendChild(o);
  }
  if (!cartPages.some((p) => p.id === cartPage)) cartPage = cartPages.length ? cartPages[0].id : "";
  sel.value = cartPage;
  $("cart").dataset.key = "";
}

function renderCart(st) {
  const page = cartPages.find((p) => p.id === cartPage);
  const playing = (st.planner && st.planner.cart && st.planner.cart.playing) || {};
  const box = $("cart");
  const buttons = page ? page.buttons.filter((b) => b.path) : [];
  const key = JSON.stringify([cartPage, buttons.map((b) => b.id + b.label), Object.keys(playing).sort()]);
  if (box.dataset.key !== key) {
    box.dataset.key = key;
    box.replaceChildren();
    for (const b of buttons) {
      const el = document.createElement("button");
      el.type = "button";
      el.dataset.id = b.id;
      el.textContent = b.label || b.path.split("/").pop();
      const t = document.createElement("span");
      t.className = "t";
      el.appendChild(t);
      if (/^#[0-9a-fA-F]{3,8}$/.test(b.color || "")) el.style.background = b.color;
      el.addEventListener("click", () => command("/cart/buttons/" + encodeURIComponent(b.id) + "/play"));
      box.appendChild(el);
    }
    if (!buttons.length) {
      const p = document.createElement("p");
      p.className = "dim";
      p.textContent = "Keine Tasten auf dieser Seite.";
      box.appendChild(p);
    }
  }
  for (const el of box.querySelectorAll("button")) {
    const rem = playing[el.dataset.id];
    const on = Object.prototype.hasOwnProperty.call(playing, el.dataset.id);
    el.classList.toggle("playing", on);
    el.querySelector(".t").textContent = on && rem != null ? "−" + fmt(rem) : "";
  }
}

function nextFromPlaylist(st) {
  // Folgetitel ist erst kurz vor Schluss vorgeladen – bis dahin aus der Playlist ablesen
  const cur = st.player && st.player.current ? st.player.current.item_id : null;
  const idx = items.findIndex((i) => i.id === cur);
  if (idx < 0) return "";
  const n = items.slice(idx + 1).find((i) => i.kind === "track");
  return n ? n.display || "" : "";
}

function renderUpcoming(st) {
  const ol = $("upcoming");
  const cur = st.player && st.player.current ? st.player.current.item_id : null;
  let idx = items.findIndex((i) => i.id === cur);
  if (idx < 0) idx = items.findIndex((i) => i.id === (st.planner && st.planner.last_item_id));
  const slice = items.slice(Math.max(0, idx), Math.max(0, idx) + 12);
  const key = JSON.stringify([cur, slice.map((i) => i.id + i.display + (i.container_id || ""))]);
  if (ol.dataset.key === key) return;
  ol.dataset.key = key;
  ol.replaceChildren();
  for (const it of slice) {
    const li = document.createElement("li");
    if (it.id === cur) li.classList.add("cur");
    if (it.kind === "marker") li.classList.add("marker");
    if (it.container_id) li.classList.add("cont");
    const name = document.createElement("span");
    name.textContent = (it.container_id && it.container_name ? "▣ " : "") + it.display;
    li.appendChild(name);
    const d = document.createElement("span");
    d.className = "d";
    d.textContent = it.duration_ms ? fmt(it.duration_ms / 1000) : "";
    li.appendChild(d);
    ol.appendChild(li);
  }
  if (!slice.length) {
    const li = document.createElement("li");
    li.className = "dim";
    li.textContent = "Playlist ist leer.";
    ol.appendChild(li);
  }
}

// ------------------------------------------------------------------ Start
document.addEventListener("DOMContentLoaded", () => {
  $("btn-login").addEventListener("click", login);
  for (const id of ["in-name", "in-pin", "in-token"]) {
    $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") login(); });
  }
  $("btn-logout").addEventListener("click", logout);
  for (const b of document.querySelectorAll("[data-cmd]")) {
    b.addEventListener("click", () => command(b.dataset.cmd));
  }
  $("btn-cart-stop").addEventListener("click", () => command("/cart/stop"));
  $("cart-page").addEventListener("change", (e) => { cartPage = e.target.value; $("cart").dataset.key = ""; });
  if (token) {
    api("GET", "/health").then((h) => { usersExist = !!h.users_exist; $("foot").textContent = "Funkpult " + (h.version || ""); });
    startMain();
  } else {
    initLogin();
  }
});
"""


def lan_ip() -> str:
    """Eigene Adresse im lokalen Netz (ohne Pakete zu senden: UDP-connect legt nur die Route fest)."""
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as so:
            so.connect(("192.168.255.255", 9))
            ip = so.getsockname()[0]
        return ip if ip and not ip.startswith("127.") else "127.0.0.1"
    except OSError:
        return "127.0.0.1"


def remote_url(port: int, network: bool) -> str:
    """Adresse der Fernbedienung – im Netz die LAN-Adresse, sonst nur auf diesem Mac."""
    return f"http://{lan_ip() if network else '127.0.0.1'}:{int(port)}/"

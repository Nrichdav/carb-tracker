/* Carb Tracker phone app. Plain JS, no build step, no third-party requests. */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const tzMin = () => -new Date().getTimezoneOffset();
const fmtTime = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const uuid = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2));
const store = {
  get(k, d = null) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* storage unavailable */ } },
  del(k) { try { localStorage.removeItem(k); } catch { /* ignore */ } },
};

const ICONS = {
  camera: '<path d="M4 8h3l1.6-2.4h6.8L17 8h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><circle cx="12" cy="13.2" r="3.6"/>',
  home: '<path d="M4 11l8-7 8 7v9H4z"/>',
  meals: '<path d="M5 4h14v16H5zM9 9h6M9 13h6"/>',
  heart: '<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M12 8v4.5M12 16h.01"/>',
  insulin: '<path d="M14 3l7 7-3 3-7-7zM11 6L4 13l-1 5 5-1 7-7"/>',
  drop: '<path d="M12 3c3.5 4.2 5.5 7 5.5 10a5.5 5.5 0 0 1-11 0C6.5 10 8.5 7.2 12 3z"/>',
  mood: '<circle cx="12" cy="12" r="9"/><path d="M8.5 14.5c1 1.4 2.2 2 3.5 2s2.5-.6 3.5-2M9 9.5h.01M15 9.5h.01"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1"/>',
  phone: '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"/>',
  id: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M8 12h8M12 8v8"/>',
  clock: '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2M9 3h6"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
};
const icon = (n) => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n]}</svg>`;

/* ------------------------------------------------------------------ API */

let token = store.get("ct_token");
const S = { view: "home", tab: "photo", today: store.get("ct_today"), draft: null, adding: false, timerEnd: null, busy: null, cgm: null, low: null, showMore: false };

async function api(method, path, body, form) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  const opts = { method, headers };
  if (form) opts.body = form;
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  const res = await fetch("/api" + path, opts);
  let data = null;
  try { data = await res.json(); } catch { /* no body */ }
  if (res.status === 401 && token) { signOut(false); }
  if (!res.ok) {
    const d = data && data.detail;
    const e = new Error(typeof d === "string" ? d : (d && d.message) || "Something went wrong");
    e.status = res.status; e.detail = d;
    throw e;
  }
  return data;
}

/* Writes go through a queue so nothing is lost when the home server is unreachable. */
const queue = () => store.get("ct_queue", []);
async function send(path, body) {
  try {
    await api("POST", path, body);
    return { queued: false };
  } catch (e) {
    if (e.status) throw e; // server answered with an error: don't retry blindly
    store.set("ct_queue", [...queue(), { path, body }]);
    return { queued: true };
  }
}
let flushing = false;
async function flush() {
  if (flushing || !token) return;
  flushing = true;
  try {
    let q = queue();
    while (q.length) {
      try { await api("POST", q[0].path, q[0].body); }
      catch (e) { if (!e.status) break; /* offline: stop */ }   // server-side rejection: drop it
      q = q.slice(1); store.set("ct_queue", q);
    }
  } finally { flushing = false; }
  if (S.view === "home") render();
}
addEventListener("online", flush);

/* ------------------------------------------------------------------ helpers */

function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), 3200);
}
function go(view, extra = {}) { Object.assign(S, extra, { view }); render(); scrollTo(0, 0); }
function mealTypeNow() {
  const h = new Date().getHours();
  return h < 4 ? "snack" : h < 11 ? "breakfast" : h < 16 ? "lunch" : h < 21 ? "dinner" : "snack";
}
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
const range = (d) => {
  const t = Math.round(d.total), lo = Math.round(d.low), hi = Math.round(d.high);
  return (d.exact || lo === hi) ? String(t) : `${lo}–${hi}`;
};

function openSheet(html, onMount) {
  const root = $("#sheet-root");
  root.innerHTML = `<div class="scrim"><div class="sheet" role="dialog" aria-modal="true">${html}</div></div>`;
  root.querySelector(".scrim").addEventListener("click", (e) => { if (e.target.classList.contains("scrim")) closeSheet(); });
  const first = root.querySelector("input,button,textarea");
  if (first) first.focus();
  if (onMount) onMount(root);
}
function closeSheet() { $("#sheet-root").innerHTML = ""; }

/* ------------------------------------------------------------------ views */

function render() {
  const app = $("#app");
  document.body.classList.toggle("simple", !!(S.today && S.today.settings && S.today.settings.simple_mode));
  if (!token) { app.innerHTML = viewLogin(); bindLogin(); return; }
  const views = { home: viewHome, capture: viewCapture, analyzing: viewAnalyzing, result: viewResult, help: viewHelp, checkin: viewCheckin, settings: viewSettings };
  app.innerHTML = (views[S.view] || viewHome)();
  const bind = { home: bindHome, capture: bindCapture, result: bindResult, help: bindHelp, checkin: bindCheckin, settings: bindSettings }[S.view];
  if (bind) bind();
}

function tabs() {
  const cur = { home: "home", capture: "meals", result: "meals", analyzing: "meals", checkin: "checkin", help: "help" }[S.view];
  const t = (id, label, ic, view) =>
    `<button data-go="${view}" ${cur === id ? 'aria-current="page"' : ""}>${icon(ic)}${label}</button>`;
  return `<nav class="tabs" aria-label="Main">${t("home", "Home", "home", "home")}${t("meals", "Meals", "meals", "capture")}${t("checkin", "Check-in", "heart", "checkin")}${t("help", "Help", "help", "help")}</nav>`;
}
function bindTabs() {
  document.querySelectorAll("[data-go]").forEach((b) => b.addEventListener("click", () => {
    if (b.dataset.go === "capture") S.adding = false, S.draft = null, S.tab = "photo", S.showMore = false;
    go(b.dataset.go);
  }));
}

/* ---- login */
function viewLogin() {
  return `<main class="screen" style="justify-content:center">
    <h1>Carb Tracker</h1><p class="muted">Sign in to your home server.</p>
    <form id="login" class="card" style="display:flex;flex-direction:column;gap:14px">
      <div><label class="field" for="n">Name</label><input id="n" type="text" autocomplete="username" autocapitalize="none" required></div>
      <div><label class="field" for="p">Password</label><input id="p" type="password" autocomplete="current-password" required></div>
      <p id="err" class="small" style="color:#9B1C1C" role="alert"></p>
      <button class="btn" type="submit">Sign in</button>
    </form></main>`;
}
function bindLogin() {
  $("#login").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const r = await api("POST", "/login", { name: $("#n").value.trim(), password: $("#p").value });
      if (r.role !== "user") { $("#err").textContent = "This app is for the main account. Caretakers use the dashboard."; return; }
      token = r.token; store.set("ct_token", token); store.set("ct_name", r.name);
      S.view = "home"; await refresh(); flush();
    } catch (err) { $("#err").textContent = err.status ? err.message : "Can't reach the server. Are you on the home network or VPN?"; }
  });
}
function signOut(callServer = true) {
  if (callServer && token) api("POST", "/logout").catch(() => {});
  token = null; ["ct_token", "ct_today"].forEach(store.del); S.today = null; render();
}

/* ---- home */
async function refresh() {
  try {
    S.today = await api("GET", `/today?tz=${tzMin()}`); store.set("ct_today", S.today); S.offline = false;
  } catch (e) { S.offline = !e.status; }
  render();
}

function viewHome() {
  const t = S.today, h = new Date().getHours();
  const greet = h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  const q = queue().length;
  const g = t && t.glucose;
  const stateText = { in_range: "In your range", low: "Below your range", high: "Above your range" };
  const trendText = { steady: " · steady", rising: " · rising", falling: " · falling", unknown: "" };
  const glu = g ? `<div class="card row between"><div>
      <p class="small muted">Glucose · ${g.age_min < 1 ? "just now" : g.age_min + " min ago"}</p>
      <p class="glu-num">${g.mgdl} <span class="glu-unit">mg/dL</span></p>
      <p class="small state-${g.state}">${stateText[g.state]}${trendText[g.trend] || ""}</p></div>${spark(t)}</div>`
    : `<div class="card"><p class="muted">No glucose reading yet today.</p><button class="btn secondary small" id="q-glu" style="margin-top:10px">Add a reading</button></div>`;
  const meals = (t && t.meals) || [];
  const list = meals.length ? meals.map((m) => `<div class="meal">${m.photo ? `<img class="thumb" alt="" src="/api/photos/${m.photo}?t=${encodeURIComponent(token)}">` : '<div class="thumb"></div>'}
      <div class="grow"><p>${esc(m.name)}</p><p class="small muted">${cap(m.meal_type || "meal")} · ${fmtTime(m.ts)}</p></div><b class="c">${Math.round(m.carbs)} g</b></div>`).join("")
    : `<p class="muted small" style="padding:8px 0">Nothing logged yet today. Whenever you're ready.</p>`;
  const notes = ((t && t.notes) || []).map((n) => `<div class="banner"><p>${esc(n.text)}</p><button data-note="${n.id}">Got it</button></div>`).join("");
  return `<main class="screen">
    <div class="row between"><div><h1>${greet}</h1><p class="muted">${new Date().toLocaleDateString([], { weekday: "long", month: "short", day: "numeric" })}</p></div>
      <button data-go="settings" aria-label="Settings" class="step" style="background:none">${icon("gear")}</button></div>
    ${S.offline ? '<div class="pill">Can’t reach the server. Showing saved info.</div>' : ""}
    ${q ? `<div class="pill ok">${q} entr${q === 1 ? "y" : "ies"} waiting to sync</div>` : ""}
    ${notes}${glu}
    <button class="btn big-log" data-go="capture">${icon("camera").replace('class="icon"', 'class="icon" style="width:34px;height:34px"')}<span>Log a meal<small>Take a photo of your food</small></span></button>
    <div class="tiles">
      <button class="tile" id="q-ins">${icon("insulin")}Insulin</button>
      <button class="tile" id="q-glu2">${icon("drop")}Glucose</button>
      <button class="tile" data-go="checkin">${icon("mood")}Mood</button></div>
    <section class="card"><div class="row between"><h2>Today</h2><p class="muted"><b style="color:var(--ink);font-size:17px">${Math.round((t && t.carbs_today) || 0)} g</b> carbs</p></div>
      <div style="margin-top:6px">${list}</div></section>
  </main>${tabs()}`;
}
function spark(t) {
  const pts = (t.spark || []).slice(-36);
  if (pts.length < 2) return "";
  const lo = t.settings.target_low, hi = t.settings.target_high, min = Math.min(40, ...pts.map((p) => p.v)), max = Math.max(260, ...pts.map((p) => p.v));
  const y = (v) => 46 - ((v - min) / (max - min)) * 44;
  const x = (i) => 2 + (i / (pts.length - 1)) * 80;
  return `<svg width="84" height="48" viewBox="0 0 84 48" role="img" aria-label="Glucose over the last few hours">
    <rect x="0" y="${y(hi)}" width="84" height="${y(lo) - y(hi)}" rx="4" fill="#DCEEEC"/>
    <polyline fill="none" stroke="#1B6B67" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" points="${pts.map((p, i) => `${x(i).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ")}"/></svg>`;
}
function bindHome() {
  bindTabs();
  $("#q-glu") && $("#q-glu").addEventListener("click", sheetGlucose);
  $("#q-glu2").addEventListener("click", sheetGlucose);
  $("#q-ins").addEventListener("click", sheetInsulin);
  document.querySelectorAll("[data-note]").forEach((b) => b.addEventListener("click", async () => {
    try { await api("POST", `/notes/${b.dataset.note}/read`); } catch { /* ignore */ }
    S.today.notes = S.today.notes.filter((n) => String(n.id) !== b.dataset.note); render();
  }));
}
function sheetGlucose() {
  openSheet(`<h2>Glucose reading</h2><div><label class="field" for="gv">mg/dL</label><input id="gv" type="number" inputmode="numeric" min="20" max="600"></div>
    <button class="btn" id="save">Save</button><button class="link" id="cancel">Cancel</button>`, (r) => {
    r.querySelector("#cancel").onclick = closeSheet;
    r.querySelector("#save").onclick = async () => {
      const v = parseInt(r.querySelector("#gv").value, 10);
      if (!(v >= 20 && v <= 600)) return toast("Enter a number between 20 and 600.");
      closeSheet(); const res = await send("/glucose", { mgdl: v, ts: Math.floor(Date.now() / 1000) });
      toast(res.queued ? "Saved. Will sync later." : "Saved."); refresh();
    };
  });
}
function sheetInsulin() {
  openSheet(`<h2>Insulin</h2><div><label class="field" for="iu">Units</label><input id="iu" type="number" inputmode="decimal" min="0.5" max="200" step="0.5"></div>
    <div><label class="field" for="ik">Type</label><select id="ik"><option value="rapid">Mealtime (rapid)</option><option value="long">Background (long-acting)</option><option value="other">Other</option></select></div>
    <button class="btn" id="save">Save</button><button class="link" id="cancel">Cancel</button>`, (r) => {
    r.querySelector("#cancel").onclick = closeSheet;
    r.querySelector("#save").onclick = async () => {
      const u = parseFloat(r.querySelector("#iu").value);
      if (!(u > 0 && u <= 200)) return toast("Enter the number of units.");
      closeSheet(); const res = await send("/insulin", { units: u, kind: r.querySelector("#ik").value, ts: Math.floor(Date.now() / 1000) });
      toast(res.queued ? "Saved. Will sync later." : "Saved."); refresh();
    };
  });
}

/* ---- capture */
function viewCapture() {
  const simple = S.today && S.today.settings && S.today.settings.simple_mode;
  const full = ["photo", "barcode", "search", "favorites"];
  const tabsList = S.adding ? ["search", "barcode"] : (simple && !S.showMore ? ["photo", "favorites"] : full);
  if (!tabsList.includes(S.tab)) S.tab = tabsList[0];
  const names = { photo: "Photo", barcode: "Barcode", search: "Search", favorites: "Favorites" };
  const moreLink = simple && !S.adding && !S.showMore ? `<button class="link" id="show-more">More ways to add food</button>` : "";
  let body = "";
  if (S.tab === "photo") body = `<div class="card" style="text-align:center;display:flex;flex-direction:column;gap:14px;padding:28px 18px">
      <p class="muted">Put a fork or your hand next to the plate. It helps estimate the portion size.</p>
      <label class="btn" style="cursor:pointer">${icon("camera")} Take a photo<input id="cam" type="file" accept="image/*" capture="environment" hidden></label>
      <label class="btn secondary" style="cursor:pointer">Choose from gallery<input id="gal" type="file" accept="image/*" hidden></label>
      <button class="link" id="manual">Skip the photo and enter it myself</button></div>`;
  if (S.tab === "search") body = `<div><label class="field" for="q">What did you eat?</label><input id="q" type="text" autocomplete="off" placeholder="Rice, apple, toast…"></div><div id="results"></div>`;
  if (S.tab === "barcode") body = `<div class="card" style="display:flex;flex-direction:column;gap:12px">
      <div id="scanbox"></div>
      <button class="btn secondary small" id="scan" ${"BarcodeDetector" in window && navigator.mediaDevices ? "" : "hidden"}>Scan with the camera</button>
      <div><label class="field" for="bc">Or type the number under the barcode</label><input id="bc" type="text" inputmode="numeric" placeholder="e.g. 012345678905"></div>
      <button class="btn small" id="bcgo">Look up</button></div>
      <div id="bcform"></div>`;
  if (S.tab === "favorites") body = `<div id="favs"><p class="muted">Loading…</p></div>`;
  return `<main class="screen">
    <div class="row">${S.adding ? `<button class="step" id="back" aria-label="Back" style="background:none">${icon("back")}</button>` : ""}<h1>${S.adding ? "Add something" : "Log a meal"}</h1></div>
    <div class="tabbar" role="tablist" style="grid-template-columns:repeat(${tabsList.length},minmax(0,1fr))">${tabsList.map((t) => `<button role="tab" data-tab="${t}" aria-selected="${S.tab === t}">${names[t]}</button>`).join("")}</div>
    ${body}${moreLink}</main>${tabs()}`;
}

async function shrink(file, max = 1280) {
  try {
    const bmp = await createImageBitmap(file);
    const scale = Math.min(1, max / Math.max(bmp.width, bmp.height));
    const c = document.createElement("canvas");
    c.width = Math.round(bmp.width * scale); c.height = Math.round(bmp.height * scale);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    return await new Promise((res) => c.toBlob((b) => res(b || file), "image/jpeg", 0.85));
  } catch { return file; }
}

function newDraft(items, extra = {}) {
  return { items, photo: null, preview: null, confidence: null, note: null, source: "manual", edited: false, meal_type: mealTypeNow(), favorite: false, ...extra };
}
const itemFromFood = (f) => f.kind === "product"
  ? { name: f.name, serving: f.serving_desc, grams: null, carbs: f.carbs_per_serving, carbs_low: f.carbs_per_serving, carbs_high: f.carbs_per_serving, source: "label" }
  : { name: f.name, serving: f.serving_desc, grams: f.serving_g, carbs: f.carbs_per_serving, carbs_low: +(f.carbs_per_serving * 0.85).toFixed(1), carbs_high: +(f.carbs_per_serving * 1.15).toFixed(1), source: "database" };

function pickItem(item, source) {
  if (S.adding && S.draft) { S.draft.items.push(item); S.draft.edited = true; S.adding = false; return go("result"); }
  S.draft = newDraft([item], { source }); go("result");
}

function bindCapture() {
  bindTabs();
  document.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => { stopScan(); S.tab = b.dataset.tab; render(); }));
  $("#back") && $("#back").addEventListener("click", () => { S.adding = false; go("result"); });
  $("#show-more") && $("#show-more").addEventListener("click", () => { S.showMore = true; render(); });
  if (S.tab === "photo") {
    const onFile = (e) => { const f = e.target.files[0]; if (f) analyze(f); };
    $("#cam").addEventListener("change", onFile); $("#gal").addEventListener("change", onFile);
    $("#manual").addEventListener("click", () => { S.draft = newDraft([], { source: "manual" }); S.adding = false; go("result"); });
  }
  if (S.tab === "search") {
    let timer; const input = $("#q"); input.focus();
    input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(async () => {
      const q = input.value.trim(); if (!q) { $("#results").innerHTML = ""; return; }
      try {
        const res = await api("GET", "/foods/search?q=" + encodeURIComponent(q));
        $("#results").innerHTML = res.length ? res.map((f, i) => `<button class="result" data-i="${i}"><span class="grow"><b>${esc(f.name)}</b><br><span class="small muted">${esc(f.serving_desc)}</span></span><b>${Math.round(f.carbs_per_serving)} g</b></button>`).join("")
          : `<p class="muted" style="padding:12px 0">No match. You can type the carbs yourself on the next screen.</p><button class="btn secondary small" id="none">Enter it myself</button>`;
        $("#results").querySelectorAll("[data-i]").forEach((b) => b.addEventListener("click", () => pickItem(itemFromFood(res[b.dataset.i]), "search")));
        const none = $("#none"); if (none) none.addEventListener("click", () => pickItem({ name: q, serving: null, grams: null, carbs: 0, carbs_low: 0, carbs_high: 0, source: "manual" }, "manual"));
      } catch { $("#results").innerHTML = '<p class="muted">Can’t search right now.</p>'; }
    }, 250); });
  }
  if (S.tab === "barcode") {
    $("#bcgo").addEventListener("click", () => lookupBarcode($("#bc").value.trim()));
    const scan = $("#scan"); if (scan) scan.addEventListener("click", startScan);
  }
  if (S.tab === "favorites") loadFavorites();
}

function favDraft(f) {
  const items = f.items.length ? f.items : [{ name: f.name, carbs: f.carbs, carbs_low: f.carbs, carbs_high: f.carbs, source: "manual" }];
  return newDraft(items, { source: "favorite", meal_type: mealTypeNow(), photo: f.photo || null });
}
async function loadFavorites() {
  try {
    const favs = await api("GET", "/favorites");
    $("#favs").innerHTML = favs.length ? favs.map((f, i) => `<div class="meal" data-fav="${i}">
        ${f.photo ? `<img class="thumb" alt="" src="/api/photos/${f.photo}?t=${encodeURIComponent(token)}">` : '<div class="thumb"></div>'}
        <button class="grow" data-review="${i}" style="text-align:left"><p>${esc(f.name)}</p><p class="small muted">${Math.round(f.carbs)} g carbs</p></button>
        <button class="btn secondary small" data-lognow="${i}" style="width:auto;padding:0 16px">Log now</button></div>`).join("")
      : '<p class="muted">Meals you mark as favorites show up here.</p>';
    document.querySelectorAll("#favs [data-review]").forEach((b) => b.addEventListener("click", () => { S.draft = favDraft(favs[b.dataset.review]); go("result"); }));
    document.querySelectorAll("#favs [data-lognow]").forEach((b) => b.addEventListener("click", async () => {
      const f = favs[b.dataset.lognow];
      const d = favDraft(f);
      const res = await send("/meals", {
        client_id: uuid(), ts: Math.floor(Date.now() / 1000), tz: tzMin(), meal_type: d.meal_type,
        name: f.name, items: d.items, carbs: f.carbs, carbs_low: f.carbs, carbs_high: f.carbs,
        confidence: null, source: "favorite", edited: false, photo: f.photo || null, favorite: false,
      });
      toast(res.queued ? `Logged ${f.name}. Will sync later.` : `Logged ${f.name}.`);
      S.draft = null; go("home"); refresh();
    }));
  } catch { $("#favs").innerHTML = '<p class="muted">Can’t load favorites right now.</p>'; }
}

/* barcode */
let scanStream = null, scanning = false;
function stopScan() { scanning = false; if (scanStream) scanStream.getTracks().forEach((t) => t.stop()); scanStream = null; }
async function startScan() {
  const box = $("#scanbox");
  try {
    scanStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
  } catch { return toast("Camera isn't available. Type the number instead."); }
  box.innerHTML = '<video class="scan" playsinline muted></video>';
  const video = box.firstChild; video.srcObject = scanStream; await video.play();
  const det = new BarcodeDetector({ formats: ["ean_13", "ean_8", "upc_a", "upc_e"] });
  scanning = true;
  (async function loop() {
    while (scanning) {
      try { const codes = await det.detect(video); if (codes.length) { stopScan(); return lookupBarcode(codes[0].rawValue); } } catch { /* keep trying */ }
      await new Promise((r) => setTimeout(r, 300));
    }
  })();
}
async function lookupBarcode(code) {
  if (!/^\d{6,14}$/.test(code)) return toast("That doesn't look like a barcode number.");
  try {
    const p = await api("GET", "/barcode/" + code);
    return pickItem({ name: p.name, serving: p.serving, grams: null, carbs: p.carbs, carbs_low: p.carbs, carbs_high: p.carbs, source: "label" }, "barcode");
  } catch (e) {
    if (e.status !== 404) return toast("Can't look that up right now.");
  }
  $("#bcform").innerHTML = `<div class="card" style="display:flex;flex-direction:column;gap:12px"><p><b>New product.</b> Read the nutrition label once and the app will remember it.</p>
    <div><label class="field" for="pn">Name</label><input id="pn" type="text"></div>
    <div><label class="field" for="pc">Total carbs per serving (g)</label><input id="pc" type="number" inputmode="decimal" min="0" step="0.5"></div>
    <div><label class="field" for="ps">Serving (optional)</label><input id="ps" type="text" placeholder="1 bar, 30 g"></div>
    <button class="btn small" id="psave">Save and use</button></div>`;
  $("#psave").addEventListener("click", async () => {
    const name = $("#pn").value.trim(), carbs = parseFloat($("#pc").value);
    if (!name || !(carbs >= 0)) return toast("Add a name and the carbs.");
    try { await api("PUT", "/barcode/" + code, { name, carbs, serving: $("#ps").value.trim() || null }); } catch { /* still usable this once */ }
    pickItem({ name, serving: $("#ps").value.trim() || null, grams: null, carbs, carbs_low: carbs, carbs_high: carbs, source: "label" }, "barcode");
  });
}

/* ---- photo analysis */
async function analyze(file) {
  S.busy = "Looking at your meal…"; go("analyzing");
  const blob = await shrink(file);
  const preview = URL.createObjectURL(blob);
  const form = new FormData(); form.append("photo", blob, "meal.jpg");
  try {
    const r = await api("POST", "/analyze", undefined, form);
    S.draft = newDraft(r.items, { photo: r.photo, preview, confidence: r.confidence, note: r.note, source: "photo" });
    if (!r.items.length) S.draft.note = "I couldn't see any food. Add what's on your plate.";
  } catch (e) {
    const photo = e.detail && e.detail.photo;
    S.draft = newDraft([], { photo: photo || null, preview, source: "manual",
      note: e.status ? "I couldn't read the photo. Add what's on your plate." : "Can't reach the server. You can still enter the meal yourself." });
  }
  go("result");
}
function viewAnalyzing() {
  return `<main class="screen" style="justify-content:center;text-align:center;gap:20px"><div class="spinner" role="progressbar" aria-label="Working"></div><h2>${esc(S.busy)}</h2><p class="muted small">This can take a few seconds.</p></main>`;
}

/* ---- result */
function totals(d) {
  const it = d.items;
  const total = it.reduce((a, i) => a + (+i.carbs || 0), 0);
  const low = it.reduce((a, i) => a + (+i.carbs_low || 0), 0);
  const high = it.reduce((a, i) => a + (+i.carbs_high || 0), 0);
  return { total, low, high, exact: it.every((i) => i.source === "label" || i.source === "manual") };
}
function viewResult() {
  const d = S.draft || newDraft([]);
  S.draft = d;
  const t = totals(d);
  const conf = { low: "Low confidence. Please double-check.", medium: "Medium confidence. Check the portions.", high: "High confidence." };
  const pill = d.source === "photo" && d.confidence
    ? `<div class="pill ${d.confidence === "high" ? "ok" : ""}" style="margin-top:10px">${conf[d.confidence]}</div>` : "";
  const note = d.note ? `<div class="pill" style="margin-top:10px">${esc(d.note)}</div>` : "";
  const items = d.items.map((i, n) => `<div class="item">
      <div class="grow"><p><b>${esc(i.name)}</b></p><p class="small muted">${esc([i.serving, i.grams ? "about " + i.grams + " g" : ""].filter(Boolean).join(" · ") || " ")}</p></div>
      <button class="step" data-dec="${n}" aria-label="Smaller portion of ${esc(i.name)}">−</button>
      <button class="step" data-inc="${n}" aria-label="Larger portion of ${esc(i.name)}">+</button>
      <input class="carb-in" type="number" inputmode="decimal" min="0" step="1" data-carb="${n}" value="${Math.round(i.carbs)}" aria-label="Carbs in grams for ${esc(i.name)}">
      <button class="step" data-del="${n}" aria-label="Remove ${esc(i.name)}" style="background:none;color:var(--muted)">×</button></div>`).join("");
  const types = ["breakfast", "lunch", "dinner", "snack"].map((m) => `<button class="chip" data-mt="${m}" aria-pressed="${d.meal_type === m}">${cap(m)}</button>`).join("");
  return `<main class="screen">
    <div class="row"><button class="step" data-back aria-label="Back" style="background:none">${icon("back")}</button><h1 style="font-size:22px">Check the estimate</h1></div>
    <div class="photo-box">${d.preview ? `<img alt="Your meal" src="${d.preview}">` : "No photo"}</div>
    <section class="card"><p class="small muted">Estimated carbs</p><p class="big-carbs">${d.items.length ? range(t) : "0"} <span class="glu-unit" style="font-size:18px">g</span></p>${pill}${note}</section>
    <section class="card" style="padding-top:6px;padding-bottom:6px">${items || '<p class="muted" style="padding:12px 0">Nothing added yet.</p>'}
      <button class="add-link" id="add">+ Add something${d.items.length ? " that’s missing" : ""}</button></section>
    <div class="chips" role="group" aria-label="Meal type">${types}</div>
    <label class="row small"><input type="checkbox" id="fav" ${d.favorite ? "checked" : ""} style="width:22px;height:22px;accent-color:var(--teal)"> Save as a favorite</label>
    <p class="small muted">This is an estimate. Check it against your usual method before you dose.</p>
    <button class="btn" id="save" ${d.items.length ? "" : "disabled"}>Save meal</button></main>${tabs()}`;
}
function scaleItem(i, f) {
  i.carbs = +(i.carbs * f).toFixed(1); i.carbs_low = +(i.carbs_low * f).toFixed(1); i.carbs_high = +(i.carbs_high * f).toFixed(1);
  if (i.grams) i.grams = Math.round(i.grams * f);
}
function bindResult() {
  bindTabs();
  const d = S.draft;
  document.querySelector("[data-back]").addEventListener("click", () => go("capture", { adding: false }));
  document.querySelectorAll("[data-inc]").forEach((b) => b.addEventListener("click", () => { scaleItem(d.items[b.dataset.inc], 1.25); d.edited = true; render(); }));
  document.querySelectorAll("[data-dec]").forEach((b) => b.addEventListener("click", () => { scaleItem(d.items[b.dataset.dec], 0.8); d.edited = true; render(); }));
  document.querySelectorAll("[data-del]").forEach((b) => b.addEventListener("click", () => { d.items.splice(+b.dataset.del, 1); d.edited = true; render(); }));
  document.querySelectorAll("[data-carb]").forEach((inp) => inp.addEventListener("change", () => {
    const v = Math.max(0, parseFloat(inp.value) || 0), i = d.items[inp.dataset.carb];
    i.carbs = i.carbs_low = i.carbs_high = v; i.source = "manual"; d.edited = true; render();
  }));
  document.querySelectorAll("[data-mt]").forEach((b) => b.addEventListener("click", () => { d.meal_type = b.dataset.mt; render(); }));
  $("#fav").addEventListener("change", (e) => { d.favorite = e.target.checked; });
  $("#add").addEventListener("click", () => go("capture", { adding: true, tab: "search" }));
  $("#save").addEventListener("click", saveMeal);
}
async function saveMeal() {
  const d = S.draft, t = totals(d);
  const body = {
    client_id: d.client_id || (d.client_id = uuid()), ts: Math.floor(Date.now() / 1000), tz: tzMin(), meal_type: d.meal_type,
    name: d.items.map((i) => i.name.split(",")[0]).join(", ").slice(0, 200) || "Meal",
    items: d.items, carbs: +t.total.toFixed(1), carbs_low: +t.low.toFixed(1), carbs_high: +t.high.toFixed(1),
    confidence: d.source === "photo" ? d.confidence : null, source: d.source, edited: d.edited, photo: d.photo, favorite: d.favorite,
  };
  try {
    const r = await send("/meals", body);
    toast(r.queued ? "Saved. Will sync when you’re connected." : "Meal saved.");
    S.draft = null; go("home"); refresh();
  } catch (e) { toast(e.message); }
}

/* ---- help */
/* Guided low-glucose steps (the 15-15 rule), one screen at a time so there's
   never more than one thing to decide. S.low = null | { stage, round }. */
function lowCard() {
  const w = S.low;
  if (!w) {
    return `<section class="low-card"><h2 style="font-size:19px;color:var(--blue)">I feel low</h2>
      <p class="small" style="color:#244E86">Tap this and follow the steps, one at a time. You’ve got this.</p>
      <button class="btn blue" id="low-begin">${icon("clock")} I feel low — start</button></section>`;
  }
  if (w.stage === "eat") {
    return `<section class="low-card"><h2 style="font-size:19px;color:var(--blue)">${w.round > 1 ? `Step ${w.round}: have 15 g more` : "Step 1: have 15 g of fast carbs"}</h2>
      <p class="small" style="color:#244E86;margin-top:4px">4 oz (half a cup) of juice, or 3–4 glucose tablets, or 1 tablespoon of honey or sugar.</p>
      <button class="btn blue" id="low-ate" style="margin-top:14px">I ate it — start the timer</button>
      <button class="link" id="low-better" style="color:#244E86">Actually, I’m feeling better now</button></section>`;
  }
  if (w.stage === "wait") {
    return `<section class="low-card"><h2 style="font-size:19px;color:var(--blue)">Step 2: wait 15 minutes</h2>
      <p class="small" style="color:#244E86">Sit down if you can. This counts down on its own.</p>
      <div id="timer" class="timer"></div></section>`;
  }
  return `<section class="low-card"><h2 style="font-size:19px;color:var(--blue)">Step 3: check your glucose</h2>
    <p class="small" style="color:#244E86;margin-top:4px">Is it back above ${((S.today && S.today.settings && S.today.settings.target_low) || 70)}?</p>
    <button class="btn blue" id="low-check-glu" style="margin-top:14px">${icon("drop")} Enter my reading</button>
    <div class="row" style="margin-top:12px;gap:10px"><button class="btn secondary" style="flex:1" id="low-stilllow">Still feels low</button><button class="btn" style="flex:1;background:var(--teal)" id="low-better2">Feeling better</button></div></section>`;
}
function viewHelp() {
  const s = (S.today && S.today.settings) || {};
  const call = s.contact_phone
    ? `<a class="help-row" href="tel:${esc(s.contact_phone)}">${icon("phone")}<span><b>Call ${esc(s.contact_name || "someone I trust")}</b><span class="small muted">${esc(s.contact_phone)}</span></span></a>`
    : `<button class="help-row" data-go="settings">${icon("phone")}<span><b>Add someone to call</b><span class="small muted">Set it up in Settings</span></span></button>`;
  return `<main class="screen"><h1>What do you need?</h1>
    ${lowCard()}
    ${call}
    <button class="help-row" id="medid">${icon("id")}<span><b>Medical ID card</b><span class="small muted">Shows Type 1 diabetes and contacts</span></span></button>
    <section class="crisis"><h2 style="color:var(--teal-ink)">Having a hard time?</h2><p class="small" style="margin:4px 0 10px;color:#1F5F5B">You don’t have to handle it alone. Talk to someone any time.</p>
      <div class="row"><a class="btn small" style="background:var(--teal-ink);width:auto;padding:0 18px" href="tel:988">Call 988</a><a class="btn small" style="background:var(--teal-ink);width:auto;padding:0 18px" href="sms:988">Text 988</a></div>
      <p class="small muted" style="margin-top:8px">988 is the US Suicide &amp; Crisis Lifeline. Outside the US, use your local crisis line.</p></section>
  </main>${tabs()}`;
}
let timerHandle;
function bindHelp() {
  bindTabs(); // also wires the "Add someone to call" row, which has data-go="settings"
  const endLow = () => { S.low = null; S.timerEnd = null; clearInterval(timerHandle); render(); };
  if (!S.low) {
    $("#low-begin").addEventListener("click", () => { S.low = { stage: "eat", round: 1 }; render(); });
  } else if (S.low.stage === "eat") {
    $("#low-ate").addEventListener("click", () => {
      S.low.stage = "wait"; S.timerEnd = Date.now() + 15 * 60 * 1000; render();
    });
    $("#low-better").addEventListener("click", endLow);
  } else if (S.low.stage === "wait") {
    const tick = () => {
      const el = $("#timer"); if (!el) return clearInterval(timerHandle);
      const left = Math.max(0, Math.round((S.timerEnd - Date.now()) / 1000));
      el.textContent = left ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "Time to recheck";
      if (!left) { clearInterval(timerHandle); S.low.stage = "recheck"; if (navigator.vibrate) navigator.vibrate([300, 150, 300]); render(); }
    };
    clearInterval(timerHandle); timerHandle = setInterval(tick, 500); tick();
  } else if (S.low.stage === "recheck") {
    $("#low-check-glu").addEventListener("click", sheetGlucose);
    $("#low-better2").addEventListener("click", endLow);
    $("#low-stilllow").addEventListener("click", () => { S.low = { stage: "eat", round: S.low.round + 1 }; render(); });
  }
  $("#medid").addEventListener("click", () => {
    const s = (S.today && S.today.settings) || {};
    openSheet(`<h2>Medical ID</h2><div class="card"><p><b>${esc(store.get("ct_name", ""))}</b></p><p>Has <b>Type 1 diabetes</b> and takes insulin.</p>
      <p class="small muted" style="margin-top:8px">If this person is confused, shaky or unresponsive, they may have low blood sugar. If awake and able to swallow, give fast sugar. If not, call emergency services.</p>
      ${s.contact_phone ? `<p style="margin-top:10px">Emergency contact: <b>${esc(s.contact_name || "")}</b> <a href="tel:${esc(s.contact_phone)}">${esc(s.contact_phone)}</a></p>` : '<p class="small muted" style="margin-top:10px">No emergency contact set yet.</p>'}</div>
      <button class="btn secondary" id="close">Close</button>`, (r) => { r.querySelector("#close").onclick = closeSheet; });
  });
}

/* ---- check-in */
const MOODS = [[1, "Rough", '<circle cx="12" cy="12" r="9"/><path d="M8.5 16.5c1-1.2 2.2-1.8 3.5-1.8s2.5.6 3.5 1.8M9 10h.01M15 10h.01"/>'],
  [2, "Low", '<circle cx="12" cy="12" r="9"/><path d="M9 16h6M9 10h.01M15 10h.01"/>'], [3, "Okay", '<circle cx="12" cy="12" r="9"/><path d="M9 15.5h6M9 10h.01M15 10h.01"/>'],
  [4, "Good", '<circle cx="12" cy="12" r="9"/><path d="M8.5 14c1 1.4 2.2 2 3.5 2s2.5-.6 3.5-2M9 10h.01M15 10h.01"/>'], [5, "Great", '<circle cx="12" cy="12" r="9"/><path d="M8 13.5c1 2.2 2.4 3.2 4 3.2s3-1 4-3.2zM9 9.5h.01M15 9.5h.01"/>']];
const TAGS = ["Stressed", "Tired", "Anxious", "Not hungry", "Overwhelmed", "Slept badly"];
function viewCheckin() {
  const c = S.checkin || (S.checkin = { level: null, tags: [] });
  return `<main class="screen"><div><h1>How are you feeling?</h1><p class="muted" style="margin-top:6px">Just a quick check-in. There are no wrong answers.</p></div>
    <div class="moods" role="group" aria-label="Mood">${MOODS.map(([n, l, p]) => `<button class="mood" data-m="${n}" aria-pressed="${c.level === n}"><svg viewBox="0 0 24 24" aria-hidden="true">${p}</svg>${l}</button>`).join("")}</div>
    <div><p style="font-weight:700;margin-bottom:10px">Anything going on? <span class="muted" style="font-weight:400">(optional)</span></p>
      <div class="chips">${TAGS.map((t) => `<button class="chip" data-t="${t}" aria-pressed="${c.tags.includes(t)}">${t}</button>`).join("")}</div></div>
    <div><label class="field" for="note">A note <span class="muted" style="font-weight:400">(optional)</span></label><textarea id="note" rows="3" placeholder="Write anything you want to remember"></textarea></div>
    <p class="small muted card" style="background:var(--soft);border:0">Your note stays private. Your caretakers only see the mood icon, unless you choose to share more in Settings.</p>
    <button class="btn" id="done" ${c.level ? "" : "disabled"}>Done</button><button class="link" id="skip">Not now</button></main>${tabs()}`;
}
function bindCheckin() {
  bindTabs();
  const c = S.checkin;
  document.querySelectorAll("[data-m]").forEach((b) => b.addEventListener("click", () => { c.note = $("#note").value; c.level = +b.dataset.m; render(); $("#note").value = c.note; }));
  document.querySelectorAll("[data-t]").forEach((b) => b.addEventListener("click", () => {
    c.note = $("#note").value; c.tags = c.tags.includes(b.dataset.t) ? c.tags.filter((x) => x !== b.dataset.t) : [...c.tags, b.dataset.t]; render(); $("#note").value = c.note;
  }));
  $("#skip").addEventListener("click", () => { S.checkin = null; go("home"); });
  $("#done").addEventListener("click", async () => {
    try {
      const r = await send("/mood", { level: c.level, tags: c.tags, note: $("#note").value.trim() || null, ts: Math.floor(Date.now() / 1000) });
      toast(r.queued ? "Saved. Will sync later." : "Thanks for checking in."); S.checkin = null; go("home");
    } catch (e) { toast(e.message); }
  });
}

/* ---- settings */
function viewSettings() {
  const s = (S.today && S.today.settings) || {};
  const sw = (k, label, hint) => `<label class="switch"><span><b>${label}</b><br><span class="small muted">${hint}</span></span><input type="checkbox" data-s="${k}" ${s[k] ? "checked" : ""}></label>`;
  return `<main class="screen"><div class="row"><button class="step" data-go="home" aria-label="Back" style="background:none">${icon("back")}</button><h1>Settings</h1></div>
    <section class="card"><h2>What caretakers can see</h2><p class="small muted" style="margin:4px 0 6px">You’re in control. Changes apply right away.</p>
      ${sw("share_meals", "Meals and carbs", "Photos, names and carb amounts")}${sw("share_glucose", "Glucose", "Readings, range and low alerts")}
      ${sw("share_insulin", "Insulin", "Units you log")}${sw("share_mood", "Mood icon", "Just the face, not the note")}${sw("share_mood_note", "Mood notes and tags", "What you write in check-ins")}</section>
    <section class="card" style="display:flex;flex-direction:column;gap:12px"><h2>Someone to call</h2>
      <div><label class="field" for="cn">Name</label><input id="cn" type="text" value="${esc(s.contact_name)}"></div>
      <div><label class="field" for="cp">Phone</label><input id="cp" type="tel" value="${esc(s.contact_phone)}"></div></section>
    <section class="card" style="display:flex;flex-direction:column;gap:12px"><h2>Target range (mg/dL)</h2>
      <div class="row"><div class="grow"><label class="field" for="tl">Low</label><input id="tl" type="number" value="${s.target_low ?? 70}"></div><div class="grow"><label class="field" for="th">High</label><input id="th" type="number" value="${s.target_high ?? 180}"></div></div>
      <p class="small muted">Set these with your care team.</p></section>
    <section class="card">${sw("simple_mode", "Simple mode", "Bigger buttons, fewer choices on screen")}</section>
    ${cgmCard()}
    <button class="btn" id="save">Save</button><button class="btn secondary" id="out">Sign out</button></main>`;
}
function cgmCard() {
  if (!S.cgm) return `<section class="card"><h2>Glucose monitor</h2><p class="small muted" style="margin-top:6px">Loading…</p></section>`;
  const { providers, status } = S.cgm;
  const options = providers.providers.map((p) => `<option value="${esc(p.id)}">${esc(p.label)}</option>`).join("");
  if (status.connected) {
    return `<section class="card" style="display:flex;flex-direction:column;gap:10px">
      <div class="row between"><h2>Glucose monitor</h2><span class="pill ${status.status === "error" ? "" : "ok"}">${status.status === "error" ? "Needs attention" : "Connected"}</span></div>
      <p class="small muted">${esc(status.label)} · signed in as ${esc(status.username)}</p>
      ${status.status === "error" ? `<p class="small" style="color:var(--amber-ink)">${esc(status.error || "Couldn't get a reading.")}</p>` : ""}
      ${status.last_reading_mgdl != null ? `<p class="small">Last reading: <b>${status.last_reading_mgdl} mg/dL</b></p>` : `<p class="small muted">No reading yet — checking every few minutes.</p>`}
      <button class="btn secondary small" id="cgm-disconnect">Disconnect</button></section>`;
  }
  return `<section class="card" style="display:flex;flex-direction:column;gap:12px">
    <h2>Glucose monitor</h2><p class="small muted">Connect his sensor for real-time readings. Pick the brand and sign in with the same login as that app — no technical setup.</p>
    <div><label class="field" for="cgm-provider">Monitor</label><select id="cgm-provider">${options}</select></div>
    <div><label class="field" for="cgm-user">Email</label><input id="cgm-user" type="text" autocomplete="username"></div>
    <div><label class="field" for="cgm-pass">Password</label><input id="cgm-pass" type="password" autocomplete="current-password"></div>
    <p class="small" style="color:#9B1C1C;min-height:1.3em" id="cgm-err"></p>
    <button class="btn secondary small" id="cgm-connect">Connect</button></section>`;
}
function bindSettings() {
  document.querySelector("[data-go]").addEventListener("click", () => go("home"));
  $("#out").addEventListener("click", () => signOut());
  const save = async (patch) => {
    try { const r = await api("PUT", "/settings", patch); S.today.settings = r; store.set("ct_today", S.today); toast("Saved."); } catch (e) { toast(e.message); }
  };
  document.querySelectorAll("[data-s]").forEach((c) => c.addEventListener("change", () => save({ [c.dataset.s]: c.checked })));
  $("#save").addEventListener("click", () => save({
    contact_name: $("#cn").value.trim(), contact_phone: $("#cp").value.trim(), target_low: +$("#tl").value, target_high: +$("#th").value,
  }));
  if (!S.cgm) {
    Promise.all([api("GET", "/cgm/providers"), api("GET", "/cgm/status")])
      .then(([providers, status]) => { S.cgm = { providers, status }; if (S.view === "settings") render(); })
      .catch(() => { S.cgm = { providers: { providers: [] }, status: { connected: false } }; if (S.view === "settings") render(); });
    return;
  }
  const dc = $("#cgm-disconnect");
  if (dc) dc.addEventListener("click", async () => { try { await api("POST", "/cgm/unpair"); S.cgm.status = { connected: false }; render(); toast("Disconnected."); } catch (e) { toast(e.message); } });
  const conn = $("#cgm-connect");
  if (conn) conn.addEventListener("click", async () => {
    const err = $("#cgm-err");
    err.textContent = ""; conn.disabled = true; conn.textContent = "Connecting…";
    try {
      const status = await api("POST", "/cgm/pair", { provider: $("#cgm-provider").value, username: $("#cgm-user").value.trim(), password: $("#cgm-pass").value });
      S.cgm.status = status; render(); toast("Connected.");
    } catch (e) { err.textContent = e.message; conn.disabled = false; conn.textContent = "Connect"; }
  });
}

/* ------------------------------------------------------------------ boot */
if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost")) {
  navigator.serviceWorker.register("/app/sw.js").catch(() => {});
}
render();
if (token) { refresh(); flush(); setInterval(() => { if (S.view === "home") refresh(); flush(); }, 60000); }

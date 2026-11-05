/* Carb Tracker caretaker dashboard. Plain JS, no build step, no third-party requests. */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const tzMin = () => -new Date().getTimezoneOffset();
const fmtTime = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const fmtDay = (ts) => new Date(ts * 1000).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
const cap = (s) => (s || "").charAt(0).toUpperCase() + (s || "").slice(1);
let token = null, name = null, timer = null;
try { token = localStorage.getItem("cd_token"); name = localStorage.getItem("cd_name"); } catch { /* storage blocked */ }

async function api(method, path, body) {
  const headers = { Authorization: "Bearer " + token };
  const opts = { method, headers };
  if (body !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  const res = await fetch("/api" + path, opts);
  let data = null; try { data = await res.json(); } catch { /* none */ }
  if (res.status === 401) { signOut(); throw new Error("signed out"); }
  if (!res.ok) throw new Error((data && typeof data.detail === "string" && data.detail) || "Something went wrong");
  return data;
}
function signOut() {
  token = null; try { localStorage.removeItem("cd_token"); localStorage.removeItem("cd_name"); } catch { /* ignore */ }
  clearInterval(timer); show();
}

/* ------------------------------------------------------------------ shell */
const ROUTES = { today: "Today", week: "This week", meals: "All meals", alerts: "Alerts", care: "Log for him", device: "Glucose monitor", settings: "Settings" };
const route = () => { const r = location.hash.slice(1); return ROUTES[r] ? r : "today"; };

function show() {
  const root = $("#root");
  if (!token) return login(root);
  const r = route();
  root.innerHTML = `<header class="top"><div class="brand"><i></i>Carb Tracker</div>
    <nav class="main" aria-label="Dashboard">${Object.entries(ROUTES).map(([k, v]) => `<a href="#${k}" ${k === r ? 'aria-current="page"' : ""}>${v}</a>`).join("")}</nav>
    <div class="who">Signed in as ${esc(name || "caretaker")} <button id="out">Sign out</button></div></header>
    <main id="main"><p class="muted">Loading…</p></main>`;
  $("#out").onclick = () => { api("POST", "/logout").catch(() => {}); signOut(); };
  clearInterval(timer);
  load(r);
  if (r === "today" || r === "alerts") timer = setInterval(() => load(r), 60000);
}
addEventListener("hashchange", show);

async function load(r) {
  const main = $("#main"); if (!main) return;
  try {
    if (r === "today") main.innerHTML = await pageToday();
    if (r === "week") main.innerHTML = await pageWeek();
    if (r === "meals") main.innerHTML = await pageMeals();
    if (r === "alerts") main.innerHTML = await pageAlerts();
    if (r === "device") main.innerHTML = await pageDevice();
    if (r === "care") main.innerHTML = await pageCare();
    if (r === "settings") main.innerHTML = await pageCaretakerSettings();
    bindPage(r);
  } catch (e) {
    if (e.message !== "signed out") main.innerHTML = `<div class="card"><p>Can’t reach the server right now.</p><p class="muted">${esc(e.message)}</p></div>`;
  }
}

function login(root) {
  root.innerHTML = `<div class="login"><h1>Carb Tracker</h1><p class="muted">Caretaker sign in</p>
    <form id="f"><div><label for="n">Name</label><input id="n" type="text" autocomplete="username" autocapitalize="none" required></div>
    <div><label for="p">Password</label><input id="p" type="password" autocomplete="current-password" required></div>
    <p class="err" id="err" role="alert"></p><button class="btn" type="submit" style="justify-content:center">Sign in</button></form></div>`;
  $("#f").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const res = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: $("#n").value.trim(), password: $("#p").value }) });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Couldn't sign in");
      if (d.role !== "caretaker") throw new Error("This page is for caretakers. The main account uses the phone app.");
      token = d.token; name = d.name;
      try { localStorage.setItem("cd_token", token); localStorage.setItem("cd_name", name); } catch { /* ignore */ }
      show();
    } catch (err) { $("#err").textContent = err.message; }
  };
}

/* ------------------------------------------------------------------ pieces */
const CHECK = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M7.5 12.5l3 3 6-7"/></svg>';
const WARN = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 7v6M12 16.5h.01"/></svg>';
const INFO = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 11v5M12 8h.01"/></svg>';
const DOWN = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v14M6 13l6 6 6-6"/></svg>';
const UP = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20V6M6 11l6-6 6 6"/></svg>';

function banner(s) {
  const ic = s.level === "ok" ? CHECK : s.level === "attention" ? WARN : INFO;
  return `<section class="status ${s.level}" aria-label="Status">${ic}<div><b>${esc(s.title)}</b><span>${esc(s.detail)}</span></div></section>`;
}
const photoUrl = (p) => `/api/photos/${p}?t=${encodeURIComponent(token)}`;
const range = (m) => (m.carbs_low != null && m.carbs_high != null && Math.round(m.carbs_low) !== Math.round(m.carbs_high))
  ? `${Math.round(m.carbs_low)}–${Math.round(m.carbs_high)}` : String(Math.round(m.carbs));
function mealRow(m) {
  const how = m.source === "photo" ? (m.edited ? "photo, edited" : "photo") : m.source === "barcode" ? "barcode" : m.source;
  const by = m.logged_by ? ` · logged by ${esc(m.logged_by)}` : "";
  return `<div class="meal">${m.photo ? `<img class="ph" alt="" src="${photoUrl(m.photo)}" loading="lazy">` : '<div class="ph"></div>'}
    <div style="flex:1;min-width:0"><p><b>${esc(m.name)}</b></p><p class="muted" style="font-size:14px">${cap(m.meal_type)} · ${fmtTime(m.ts)}</p>
    <p style="margin-top:6px"><b>${range(m)} g</b> carbs <span class="muted">· ${esc(how)}${by}</span></p></div></div>`;
}
function notShared(what) { return `<div class="private">${what} isn’t being shared with you right now. That’s ${esc("their")} choice and they can change it in the app.</div>`; }

/* Chart: glucose line, target band, meal markers, across the local day. */
function glucoseChart(d) {
  const W = 720, H = 292, L = 48, R = 12, T = 52, B = 40, pw = W - L - R, ph = H - T - B;
  const dayStart = new Date(); dayStart.setHours(0, 0, 0, 0); const t0 = dayStart.getTime() / 1000;
  const x = (ts) => L + Math.max(0, Math.min(1, (ts - t0) / 86400)) * pw;
  const ys = (d.series || []).map((p) => p.v);
  const ymin = Math.min(40, ...ys), ymax = Math.max(250, ...ys);
  const y = (v) => T + (1 - (v - ymin) / (ymax - ymin)) * ph;
  const { low, high } = d.targets;
  const path = (d.series || []).map((p, i) => `${i ? "L" : "M"}${x(p.ts).toFixed(1)} ${y(p.v).toFixed(1)}`).join(" ");
  const last = (d.series || []).slice(-1)[0];
  // Labels sit in two rows; a label close to the previous one moves to the other row so text never overlaps.
  let prevX = -999, row = 0;
  const meals = (d.meals || []).map((m) => {
    const mx = x(m.ts);
    row = mx - prevX < 130 ? 1 - row : 0; prevX = mx;
    const ly = T - 14 - row * 16;
    return `<line x1="${mx}" y1="${ly + 4}" x2="${mx}" y2="${H - B + 4}" stroke="#1E2B2F" stroke-width="1.5" stroke-dasharray="4 4"/>
    <rect x="${mx - 8}" y="${H - B + 4}" width="16" height="16" rx="3" fill="#1E2B2F"/>
    <text x="${Math.min(mx + 6, W - 100)}" y="${ly}" font-size="13" fill="#1E2B2F">${esc(cap(m.meal_type))} ${Math.round(m.carbs)} g</text>`;
  }).join("");
  const labels = [[0, "12 am"], [6, "6 am"], [12, "12 pm"], [18, "6 pm"], [24, "12 am"]].map(([h, t]) =>
    `<text x="${L + (h / 24) * pw}" y="${H - 6}" font-size="12" fill="#4A595E" text-anchor="${h === 0 ? "start" : h === 24 ? "end" : "middle"}">${t}</text>`).join("");
  const alt = last ? `Glucose over today. Latest reading ${last.v}. Target range ${low} to ${high}.` : "No glucose readings yet today.";
  return `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="${esc(alt)}" style="display:block;margin-top:12px;font-family:inherit">
    <rect x="${L}" y="${y(high)}" width="${pw}" height="${y(low) - y(high)}" fill="#DCEEEC"/>
    <g font-size="12" fill="#4A595E" text-anchor="end"><text x="${L - 8}" y="${y(high) + 4}">${high}</text><text x="${L - 8}" y="${y(low) + 4}">${low}</text></g>
    ${labels}${meals}${path ? `<path d="${path}" fill="none" stroke="#14504C" stroke-width="3" stroke-linejoin="round" stroke-linecap="round"/>` : ""}
    ${last ? `<circle cx="${x(last.ts)}" cy="${y(last.v)}" r="5" fill="#14504C"/><text x="${Math.min(x(last.ts) + 8, W - 60)}" y="${y(last.v) - 10}" font-size="13" font-weight="700" fill="#1E2B2F">${last.v} now</text>` : ""}</svg>`;
}

function alertRows(list, empty) {
  if (!list.length) return `<p class="muted">${empty}</p>`;
  return list.map((a) => {
    const low = a.kind === "low";
    const rec = a.recovered_ts ? ` · back in range after ${Math.max(1, Math.round((a.recovered_ts - a.ts) / 60))} min` : " · still ongoing";
    return `<div class="alert"><span class="dot ${a.kind}">${low ? DOWN : UP}</span><div><p><b>${low ? "Glucose went low" : "Glucose went high"} (${a.worst})</b></p>
      <p class="muted" style="font-size:14px">${fmtDay(a.ts)}, ${fmtTime(a.ts)}${rec}</p></div></div>`;
  }).join("");
}

/* ------------------------------------------------------------------ pages */
async function pageToday() {
  const d = await api("GET", `/dashboard/today?tz=${tzMin()}`);
  const who = esc(d.person), sh = d.shared, g = d.glucose;
  const stateText = { in_range: "In range", low: "Below range", high: "Above range" };
  const trendText = { steady: " · steady", rising: " · rising", falling: " · falling", unknown: "" };
  const sharing = Object.entries({ meals: sh.share_meals, glucose: sh.share_glucose, insulin: sh.share_insulin, "mood icon": sh.share_mood }).filter(([, v]) => v).map(([k]) => k);
  const cards = `<section class="cards" aria-label="Summary">
    <div class="card"><p class="muted">Glucose now</p>${g ? `<p class="big">${g.mgdl} <small>mg/dL</small></p><p class="state-${g.state}">${stateText[g.state]}${trendText[g.trend] || ""}</p>` : `<p class="big">–</p><p class="muted">${sh.share_glucose ? "No readings yet" : "Not shared"}</p>`}</div>
    <div class="card"><p class="muted">Carbs today</p>${d.carbs_today != null ? `<p class="big">${Math.round(d.carbs_today)} <small>g</small></p><p class="muted">${d.meals.length} meal${d.meals.length === 1 ? "" : "s"} logged</p>` : `<p class="big">–</p><p class="muted">Not shared</p>`}</div>
    <div class="card"><p class="muted">Time in range</p>${g && g.tir_24h != null ? `<p class="big">${g.tir_24h} <small>%</small></p><p class="muted">Last 24 hours</p>` : `<p class="big">–</p><p class="muted">${sh.share_glucose ? "Not enough readings" : "Not shared"}</p>`}</div>
    ${d.insulin_today != null ? `<div class="card"><p class="muted">Insulin today</p><p class="big">${d.insulin_today} <small>units</small></p></div>` : ""}</section>`;
  const chart = sh.share_glucose ? `<section class="card" aria-label="Glucose and meals"><div class="head"><h2>Glucose and meals</h2>
      <div class="legend"><span><i class="sw"></i>Target range ${d.targets.low}–${d.targets.high}</span><span>■ Meal</span></div></div>${glucoseChart(d)}</section>` : `<section class="card">${notShared("Glucose")}</section>`;
  const mealsCard = `<section class="card" aria-label="Meals today"><h2>Meals today</h2>${sh.share_meals ? (d.meals.length ? d.meals.slice().reverse().map(mealRow).join("") : '<p class="muted" style="padding:12px 0">Nothing logged yet today.</p>') : notShared("Meals")}</section>`;
  const mood = sh.share_mood ? `<section class="card"><h2>Mood check-in</h2>${d.mood ? `<p style="margin-top:4px">Feeling <b>${esc(d.mood.label.toLowerCase())}</b> at ${fmtTime(d.mood.ts)}</p>
    ${d.mood.tags.length ? `<p class="muted" style="font-size:14px">${esc(d.mood.tags.join(", "))}</p>` : ""}${d.mood.note ? `<p style="margin-top:6px">${esc(d.mood.note)}</p>` : `<p class="muted" style="font-size:14px">${who} chose not to share details.</p>`}` : '<p class="muted" style="margin-top:4px">No check-in yet today.</p>'}</section>` : "";
  const sent = d.notes_sent.length ? `<p class="muted" style="font-size:14px;margin-top:10px">Last note: “${esc(d.notes_sent[0].text)}” ${d.notes_sent[0].read ? "(seen)" : "(not seen yet)"}</p>` : "";
  return `<div class="head"><div><h1>${who}’s day</h1><p class="muted">${new Date().toLocaleDateString([], { weekday: "long", month: "short", day: "numeric" })} · Updated ${fmtTime(d.updated)}</p></div>
      <p class="muted" style="font-size:14px">Sharing: ${sharing.join(", ") || "nothing"}.</p></div>
    ${banner(d.status)}${cards}
    <div class="cols"><div class="wide">${chart}
      <section class="card noprint" aria-label="Send a note"><h2>Send ${who} a note</h2><p class="muted" style="margin-top:4px">It appears in the app as a gentle message.</p>
        <div class="chips">${["Thinking of you", "Want to grab lunch together?", "Great job today"].map((t) => `<button class="chip" data-q="${esc(t)}">${esc(t)}</button>`).join("")}</div>
        <div class="row"><label class="sr" for="msg">Message</label><input id="msg" type="text" maxlength="300" placeholder="Write a message"><button class="btn" id="send">Send</button></div>${sent}</section></div>
    <div class="side">${mealsCard}<section class="card"><h2>Recent alerts</h2><div style="margin-top:8px">${sh.share_glucose ? alertRows((d.alerts || []).slice(0, 3), "No lows or highs in the last 3 days.") : notShared("Glucose")}</div>
      <p style="margin-top:12px"><a href="#alerts"><b>See all alerts</b></a></p></section>${mood}</div></div>`;
}

async function pageWeek() {
  const d = await api("GET", `/dashboard/week?tz=${tzMin()}`);
  const who = esc(d.person), sh = d.shared;
  const logged = d.days.filter((x) => x.meals);
  const maxC = Math.max(220, ...d.days.map((x) => x.carbs || 0));
  const W = 720, H = 280, L = 48, T = 28, B = 40, ph = H - T - B, bw = 64, gap = (W - L - 12 - bw * 7) / 6;
  const y = (v) => T + (1 - v / maxC) * ph;
  const bars = d.days.map((x, i) => {
    const bx = L + i * (bw + gap), isToday = i === 6, label = new Date(x.ts * 1000).toLocaleDateString([], { weekday: "short" });
    const h = x.carbs ? Math.max(2, ph - (y(x.carbs) - T)) : 0;
    return `<rect x="${bx}" y="${H - B - h}" width="${bw}" height="${h}" rx="4" fill="${isToday ? "#fff" : "#1B6B67"}" ${isToday ? 'stroke="#1B6B67" stroke-width="2" stroke-dasharray="4 3"' : ""}/>
      ${x.meals ? `<text x="${bx + bw / 2}" y="${H - B - h - 6}" font-size="14" font-weight="700" fill="#1E2B2F" text-anchor="middle">${x.carbs}</text>` : ""}
      <text x="${bx + bw / 2}" y="${H - 14}" font-size="13" fill="#4A595E" text-anchor="middle">${isToday ? "Today" : label}</text>`;
  }).join("");
  const alt = "Daily carbs: " + d.days.map((x) => `${x.date} ${x.carbs ?? "not shared"}`).join(", ");
  const tirText = d.tir != null ? (d.prev_tir != null ? `Glucose was in range ${d.tir}% of the time, ${d.tir >= d.prev_tir ? "up from" : "down from"} ${d.prev_tir}% the week before.` : `Glucose was in range ${d.tir}% of the time.`) : "";
  const moodStrip = sh.share_mood ? `<section class="card"><h2>Mood check-ins</h2><p class="muted" style="font-size:14px;margin:4px 0 12px">Icons only. ${who} decides if more is shared.</p>
    <div class="moods">${d.days.map((x) => `<div><div>${x.mood ? esc(x.mood.label) : "–"}</div>${new Date(x.ts * 1000).toLocaleDateString([], { weekday: "short" })}</div>`).join("")}</div></section>` : "";
  return `<div class="head"><div><h1>${who}’s week</h1><p class="muted">${esc(d.start)} to ${esc(d.end)}</p></div>
      <div class="row noprint"><button class="btn secondary" id="csv">Download CSV</button><button class="btn" id="print">Print or save as PDF for the doctor</button></div></div>
    <section class="status ${d.lows >= 3 ? "attention" : "ok"}">${d.lows >= 3 ? WARN : CHECK}<div><b>${d.lows >= 3 ? "A few lows this week" : "A steady week"}</b><span>${esc(tirText)} ${d.lows ? d.lows + " low" + (d.lows > 1 ? "s" : "") + " this week." : "No lows this week."}</span></div></section>
    <section class="cards"><div class="card"><p class="muted">Daily carbs, average</p><p class="big">${d.avg_carbs ?? "–"} <small>${d.avg_carbs != null ? "g" : ""}</small></p></div>
      <div class="card"><p class="muted">Time in range</p><p class="big">${d.tir ?? "–"} <small>${d.tir != null ? "%" : ""}</small></p></div>
      <div class="card"><p class="muted">Lows (under ${d.targets.low})</p><p class="big">${sh.share_glucose ? d.lows : "–"}</p></div>
      <div class="card"><p class="muted">Meals logged</p><p class="big">${sh.share_meals ? d.meals_logged : "–"} <small>${sh.share_meals ? "this week" : ""}</small></p></div></section>
    <div class="cols"><section class="card wide" style="flex:999 1 620px"><h2>Carbs per day</h2>${sh.share_meals ? `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="${esc(alt)}" style="display:block;margin-top:12px;font-family:inherit">
        <line x1="${L}" y1="${H - B}" x2="${W - 12}" y2="${H - B}" stroke="#CFC9BB"/><g font-size="12" fill="#4A595E" text-anchor="end"><text x="${L - 8}" y="${H - B + 4}">0</text><text x="${L - 8}" y="${T + 4}">${maxC}</text></g>${bars}</svg>` : notShared("Meals")}</section>
      <div class="side"><section class="card"><h2>What stood out</h2><ul class="plain" style="margin-top:10px">${d.patterns.map((p) => `<li>${esc(p)}</li>`).join("")}</ul></section>${moodStrip}</div></div>
    <p class="muted" style="font-size:13px">Carb values are estimates from photos and labels. This summary supports, and does not replace, ${who}’s care team.</p>`;
}

async function pageMeals() {
  const d = await api("GET", "/dashboard/meals?days=14");
  if (!d.shared) return `<h1>All meals</h1>${notShared("Meals")}`;
  if (!d.meals.length) return `<h1>All meals</h1><div class="card"><p class="muted">No meals logged in the last 14 days.</p></div>`;
  const byDay = {};
  d.meals.forEach((m) => { (byDay[new Date(m.ts * 1000).toDateString()] ||= []).push(m); });
  return `<h1>All meals</h1><p class="muted">Last 14 days</p>` + Object.values(byDay).map((ms) => `<section><h2 style="margin:12px 0">${fmtDay(ms[0].ts)} <span class="muted" style="font-weight:400;font-size:16px">· ${Math.round(ms.reduce((a, m) => a + m.carbs, 0))} g total</span></h2>
    <div class="mealgrid">${ms.map((m) => `<div class="card">${m.photo ? `<img alt="" src="${photoUrl(m.photo)}" loading="lazy">` : '<div class="noimg"></div>'}<div class="body"><p><b>${esc(m.name)}</b></p>
      <p class="muted" style="font-size:14px">${cap(m.meal_type)} · ${fmtTime(m.ts)}</p><p style="margin-top:6px"><b>${range(m)} g</b> carbs${m.edited ? ' <span class="muted">· edited</span>' : ""}</p></div></div>`).join("")}</div></section>`).join("");
}

async function pageAlerts() {
  const d = await api("GET", `/dashboard/today?tz=${tzMin()}`);
  return `<h1>Alerts</h1><p class="muted">Lows and very high readings from the last 3 days.</p>
    <section class="card">${d.shared.share_glucose ? alertRows(d.alerts || [], "Nothing to report. No lows or highs in the last 3 days.") : notShared("Glucose")}</section>
    <p class="muted" style="font-size:14px">Push alerts for urgent readings are sent if the server has a notification topic set up (see the README).</p>`;
}

async function pageDevice() {
  const [providers, status] = await Promise.all([api("GET", "/cgm/providers"), api("GET", "/cgm/status")]);
  const options = providers.providers.map((p) => `<option value="${esc(p.id)}">${esc(p.label)}</option>`).join("");
  const connected = status.connected ? `<section class="card">
      <div class="row" style="align-items:center;justify-content:space-between">
        <div><h2>${esc(status.label)}</h2><p class="muted" style="margin-top:4px">Signed in as ${esc(status.username)}</p></div>
        <span class="pill ${status.status === "error" ? "err" : "ok"}">${status.status === "error" ? "Needs attention" : "Connected"}</span>
      </div>
      ${status.status === "error" ? `<p style="margin-top:14px;color:var(--amber-ink)">${esc(status.error || "Couldn't get a reading.")} Readings will keep retrying on their own; if this doesn't clear up, disconnect and reconnect below.</p>` : ""}
      ${status.last_reading_mgdl != null ? `<p style="margin-top:14px">Last reading: <b>${status.last_reading_mgdl} mg/dL</b>${status.last_reading_ts ? `, ${fmtTime(status.last_reading_ts)}` : ""}</p>` : `<p style="margin-top:14px" class="muted">No reading yet — checking every few minutes.</p>`}
      <button class="btn secondary" id="cgm-disconnect" style="margin-top:16px">Disconnect</button>
    </section>` : "";
  const form = `<section class="card">
      <h2>${status.connected ? "Connect a different monitor" : "Connect his glucose monitor"}</h2>
      <p class="muted" style="margin:6px 0 16px">Pick the brand, then sign in with the same email and password already used in that app. This reads his glucose only — it can't change anything on the sensor.</p>
      <form id="cgm-form" style="display:flex;flex-direction:column;gap:14px">
        <div class="field"><label for="cgm-provider">Monitor</label><select id="cgm-provider">${options}</select></div>
        <div class="field"><label for="cgm-user">Email</label><input id="cgm-user" type="email" autocomplete="username" required></div>
        <div class="field"><label for="cgm-pass">Password</label><input id="cgm-pass" type="password" autocomplete="current-password" required></div>
        <p class="err" id="cgm-err" role="alert"></p>
        <button class="btn" type="submit" id="cgm-submit" style="justify-content:center">Connect</button>
      </form>
      <p class="muted" style="font-size:13px;margin-top:14px">Have an Eversense implant? It doesn't offer a personal read-only connection like Dexcom or Libre do yet — see the README's Nightscout section for that one.</p>
    </section>`;
  return `<h1>Glucose monitor</h1><p class="muted">Real-time readings from his sensor, no technical setup.</p>${connected}${form}`;
}

function supplyRow(s) {
  const label = s.status === "overdue" ? `Overdue by ${-s.days_left} day${-s.days_left === 1 ? "" : "s"}`
    : s.status === "due_soon" ? (s.days_left <= 0 ? "Due today" : `Due in ${s.days_left} day${s.days_left === 1 ? "" : "s"}`)
    : `Due in ${s.days_left} days`;
  return `<div class="row between" style="padding:10px 0;border-bottom:1px solid #EEEAE0" data-supply="${s.id}">
    <div><p><b>${esc(s.label)}</b></p><p class="muted" style="font-size:14px">Every ${s.interval_days} days · <span class="${s.status !== "ok" ? "" : "muted"}" style="${s.status === "overdue" ? "color:#9B1C1C;font-weight:700" : s.status === "due_soon" ? "color:var(--amber-ink);font-weight:700" : ""}">${label}</span></p></div>
    <div class="row"><button class="btn secondary small" data-replaced="${s.id}">Replaced today</button><button class="btn secondary small" data-delsupply="${s.id}" aria-label="Remove">✕</button></div></div>`;
}

async function pageCare() {
  const [supplies, handoff] = await Promise.all([api("GET", "/supplies"), api("GET", "/handoff")]);
  return `<h1>Log for him</h1><p class="muted">If he can't log something himself, you can add it here. It's marked as logged by you.</p>
    <section class="card">
      <h2>Quick add</h2>
      <div class="row" style="margin-top:12px;flex-wrap:wrap;gap:10px">
        <div class="field"><label for="qm-name">Meal</label><input id="qm-name" type="text" placeholder="What he ate"></div>
        <div class="field" style="flex:0 1 120px"><label for="qm-carbs">Carbs (g)</label><input id="qm-carbs" type="text" inputmode="decimal" placeholder="0"></div>
        <button class="btn secondary" id="qm-add" style="align-self:flex-end">Add meal</button>
      </div>
      <div class="row" style="margin-top:16px;flex-wrap:wrap;gap:10px">
        <div class="field" style="flex:0 1 140px"><label for="qg-mgdl">Glucose (mg/dL)</label><input id="qg-mgdl" type="text" inputmode="numeric" placeholder="0"></div>
        <button class="btn secondary" id="qg-add" style="align-self:flex-end">Add reading</button>
      </div>
      <div class="row" style="margin-top:16px;flex-wrap:wrap;gap:10px">
        <div class="field" style="flex:0 1 140px"><label for="qi-units">Insulin (units)</label><input id="qi-units" type="text" inputmode="decimal" placeholder="0"></div>
        <button class="btn secondary" id="qi-add" style="align-self:flex-end">Add dose</button>
      </div>
      <p class="err" id="qc-err" role="alert" style="margin-top:10px"></p>
    </section>
    <section class="card">
      <div class="row between"><h2>Supplies</h2></div>
      <p class="muted" style="margin:6px 0 10px;font-size:14px">Sensors, pens, test strips — anything that runs out on a schedule.</p>
      <div id="supply-list">${supplies.supplies.length ? supplies.supplies.map(supplyRow).join("") : '<p class="muted">Nothing tracked yet.</p>'}</div>
      <div class="row" style="margin-top:14px;flex-wrap:wrap;gap:10px">
        <div class="field"><label for="sup-label">Item</label><input id="sup-label" type="text" placeholder="e.g. Libre sensor"></div>
        <div class="field" style="flex:0 1 140px"><label for="sup-days">Replace every (days)</label><input id="sup-days" type="text" inputmode="numeric" placeholder="14"></div>
        <button class="btn secondary" id="sup-add" style="align-self:flex-end">Add</button>
      </div>
    </section>
    <section class="card">
      <h2>Shift handoff</h2>
      <p class="muted" style="margin:6px 0 10px;font-size:14px">A log between caretakers — not shown to him.</p>
      <div id="handoff-list" style="display:flex;flex-direction:column;gap:10px">${handoff.entries.length ? handoff.entries.map((e) => `<div style="padding:8px 0;border-bottom:1px solid #EEEAE0"><p>${esc(e.text)}</p><p class="muted" style="font-size:13px;margin-top:4px">${esc(e.author)} · ${fmtDay(e.ts)}, ${fmtTime(e.ts)}</p></div>`).join("") : '<p class="muted">No entries yet.</p>'}</div>
      <div class="row" style="margin-top:14px"><input id="handoff-text" type="text" placeholder="e.g. Ran low around 3pm, gave juice, recovered fine." style="flex:1"><button class="btn secondary" id="handoff-add">Add</button></div>
    </section>`;
}

async function pageCaretakerSettings() {
  const s = await api("GET", "/settings");
  return `<h1>Settings</h1><p class="muted">What caretakers can configure without him.</p>
    <section class="card">
      <h2>Backup contact &amp; escalation</h2>
      <p class="muted" style="margin:6px 0 16px;font-size:14px">If a glucose alert stays unresolved this long, a follow-up push names this person as backup.</p>
      <div class="row" style="flex-wrap:wrap;gap:10px">
        <div class="field"><label for="c2n">Name</label><input id="c2n" type="text" value="${esc(s.contact2_name)}"></div>
        <div class="field"><label for="c2p">Phone</label><input id="c2p" type="tel" value="${esc(s.contact2_phone)}"></div>
        <div class="field" style="flex:0 1 160px"><label for="esc-min">Minutes before escalating</label><input id="esc-min" type="text" inputmode="numeric" value="${s.escalation_minutes}"></div>
      </div>
      <label class="switch" style="margin-top:14px"><span><b>Nudge if a meal isn't logged</b><br><span class="small muted">A gentle reminder push if nothing's logged well past his usual breakfast, lunch, or dinner time.</span></span><input type="checkbox" id="nudge" ${s.nudge_missed_meals ? "checked" : ""}></label>
      <p class="err" id="cs-err" role="alert" style="margin-top:10px"></p>
      <button class="btn" id="cs-save" style="margin-top:14px">Save</button>
    </section>
    <section class="card"><h2>Sharing &amp; targets</h2><p class="muted" style="margin-top:6px">Only he can change what's shared with caretakers, and his target range — that's set in his own app, under Settings.</p></section>`;
}

function bindPage(r) {
  if (r === "settings") {
    const err = $("#cs-err"), save = $("#cs-save");
    save.onclick = async () => {
      err.textContent = "";
      try {
        await api("PUT", "/settings/caretaker", {
          contact2_name: $("#c2n").value.trim(), contact2_phone: $("#c2p").value.trim(),
          escalation_minutes: +$("#esc-min").value || 15, nudge_missed_meals: $("#nudge").checked,
        });
        load("settings");
      } catch (e) { err.textContent = e.message; }
    };
  }
  if (r === "care") {
    const err = $("#qc-err");
    const reset = (ids) => ids.forEach((id) => { const el = $(id); if (el) el.value = ""; });
    $("#qm-add").onclick = async () => {
      err.textContent = "";
      const nameEl = $("#qm-name"), carbsEl = $("#qm-carbs");
      if (!nameEl.value.trim() || !carbsEl.value) { err.textContent = "Add a meal name and carb amount."; return; }
      try {
        await api("POST", "/meals", { client_id: "dash-" + Date.now() + "-" + Math.random().toString(16).slice(2), name: nameEl.value.trim(), carbs: +carbsEl.value, source: "manual" });
        reset(["#qm-name", "#qm-carbs"]); load("care");
      } catch (e) { err.textContent = e.message; }
    };
    $("#qg-add").onclick = async () => {
      err.textContent = "";
      const el = $("#qg-mgdl"); if (!el.value) { err.textContent = "Enter a glucose reading."; return; }
      try { await api("POST", "/glucose", { mgdl: +el.value }); reset(["#qg-mgdl"]); load("care"); } catch (e) { err.textContent = e.message; }
    };
    $("#qi-add").onclick = async () => {
      err.textContent = "";
      const el = $("#qi-units"); if (!el.value) { err.textContent = "Enter the units given."; return; }
      try { await api("POST", "/insulin", { units: +el.value }); reset(["#qi-units"]); load("care"); } catch (e) { err.textContent = e.message; }
    };
    $("#sup-add").onclick = async () => {
      err.textContent = "";
      const labelEl = $("#sup-label"), daysEl = $("#sup-days");
      if (!labelEl.value.trim() || !daysEl.value) { err.textContent = "Name the item and how often it's replaced."; return; }
      try { await api("POST", "/supplies", { label: labelEl.value.trim(), interval_days: +daysEl.value }); load("care"); } catch (e) { err.textContent = e.message; }
    };
    document.querySelectorAll("[data-replaced]").forEach((b) => b.onclick = async () => { await api("POST", `/supplies/${b.dataset.replaced}/replaced`); load("care"); });
    document.querySelectorAll("[data-delsupply]").forEach((b) => b.onclick = async () => { await api("DELETE", `/supplies/${b.dataset.delsupply}`); load("care"); });
    $("#handoff-add").onclick = async () => {
      const el = $("#handoff-text"); if (!el.value.trim()) return;
      try { await api("POST", "/handoff", { text: el.value.trim() }); load("care"); } catch (e) { alert(e.message); }
    };
  }
  if (r === "device") {
    const err = $("#cgm-err"), submit = $("#cgm-submit");
    $("#cgm-form").onsubmit = async (e) => {
      e.preventDefault();
      err.textContent = ""; submit.disabled = true; submit.textContent = "Connecting…";
      try {
        await api("POST", "/cgm/pair", { provider: $("#cgm-provider").value, username: $("#cgm-user").value.trim(), password: $("#cgm-pass").value });
        load("device");
      } catch (e2) { err.textContent = e2.message; submit.disabled = false; submit.textContent = "Connect"; }
    };
    const dc = $("#cgm-disconnect");
    if (dc) dc.onclick = async () => { if (confirm("Disconnect the glucose monitor?")) { await api("POST", "/cgm/unpair"); load("device"); } };
  }
  if (r === "today") {
    const msg = $("#msg");
    document.querySelectorAll("[data-q]").forEach((b) => (b.onclick = () => { msg.value = b.dataset.q; msg.focus(); }));
    $("#send").onclick = async () => {
      const text = msg.value.trim(); if (!text) return;
      try { await api("POST", "/notes", { text }); msg.value = ""; load("today"); } catch (e) { alert(e.message); }
    };
  }
  if (r === "week") {
    $("#print").onclick = () => print();
    $("#csv").onclick = async () => {
      const res = await fetch("/api/dashboard/export.csv?days=14", { headers: { Authorization: "Bearer " + token } });
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a"); a.href = url; a.download = "carb-tracker-export.csv"; a.click();
      URL.revokeObjectURL(url);
    };
  }
}

show();

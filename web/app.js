const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const NAMES = { hero: "HeRo", email: "Email", classroom: "Classroom", telegram: "Telegram" };
const LETTER = { hero: "H", email: "@", classroom: "C", telegram: "T" };
const toDate = (s) => new Date(s.replace(" ", "T"));
const DAY = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const hm = (d) => `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
const short = (s) => { const d = toDate(s); return `${DAY[d.getDay()]} ${d.getDate()} ${MON[d.getMonth()]}, ${hm(d)}`; };
const src = (s) => `<span class="src ${s}">${NAMES[s] || s}</span>`;
const srcButton = (s, attrs) => `<button class="src ${s}" ${attrs} title="Open the original">${NAMES[s] || s}</button>`;

const openUrl = (m) => m?.url && window.open(m.url, "_blank");  // the original, in the browser

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts, body: opts.body ? JSON.stringify(opts.body) : undefined });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

let overview = null;
let polling = null;
const seen = new Set(); // animate only what appears for the first time
const fresh = (key) => (seen.has(key) ? "" : (seen.add(key), "new"));

function syncBar() {
  const s = overview?.sync;
  if (!s?.running) return "";
  const pct = s.total ? Math.round((100 * s.done) / s.total) : 0;
  return `<div class="panel sync"><div class="spin"></div>
    <div style="white-space:nowrap">${s.total ? `<b>Reading ${Math.min(s.done + 1, s.total)} of ${s.total} messages</b>`
      : `<b>${esc(s.step || "Starting")}…</b>`}</div>
    <div class="track"><div class="fill" style="width:${pct}%"></div></div></div>`;
}

function syncButton() {
  const running = overview?.sync?.running;
  return `<button class="primary" id="sync" ${running ? "disabled" : ""}>${running ? "Reading…" : "Read new messages"}</button>`;
}

// ---------- pages ----------
async function deadlinesPage(view) {
  const list = await api("/api/deadlines");
  const now = toDate(overview.now);
  const groups = [["Today", []], ["This week", []], ["Later", []]];
  for (const d of list) {
    const days = Math.floor((toDate(d.due_at) - new Date(now.getFullYear(), now.getMonth(), now.getDate())) / 864e5);
    groups[days === 0 ? 0 : days < 7 ? 1 : 2][1].push(d);
  }
  const row = (d) => {
    const due = toDate(d.due_at);
    const sources = [...new Set(d.sources.map((s) => s.source))];
    return `<div class="dl ${fresh("d" + d.id)}">
      <div class="day"><small>${(due - now) / 864e5 < 6 ? DAY[due.getDay()] : MON[due.getMonth()]}</small><b>${due.getDate()}</b></div>
      <div><div class="task"><span class="code">${esc(d.name)}</span>${esc(d.task)}</div>
        <div class="when">${(due - now) / 864e5 < 6 ? "" : `${DAY[due.getDay()]}, `}${hm(due)}</div></div>
      <div><div class="srcs">${sources.map((s) => srcButton(s, `data-d="${d.id}" data-s="${s}"`)).join("")}</div></div></div>`;
  };
  view.innerHTML = `<div class="page">
    <header class="bar"><div><h1>Deadlines</h1></div>${syncButton()}</header>
    ${syncBar()}
    ${list.length ? groups.filter(([, ds]) => ds.length).map(([name, ds]) => `<h2>${name}</h2><div class="panel">${ds.map(row).join("")}</div>`).join("")
      : `<div class="panel empty"><b>No deadlines</b></div>`}
  </div>`;
  const byId = new Map(list.map((d) => [String(d.id), d]));
  view.querySelectorAll("button.src[data-d]").forEach((b) => (b.onclick = () =>
    openUrl(byId.get(b.dataset.d).sources.find((x) => x.source === b.dataset.s && x.url))));
}

let inboxFilter = "all";  // "all" | "due": only the messages that hold a deadline
const GREETING = /^(dear\s+[^,.!\n]{0,30}[,.!]|hello[^,.!\n]{0,20}[,.!]|hi\b[^,.!\n]{0,20}[,.!]|assalomu alaykum[^,.!\n]{0,30}[,.!])\s*/i;

function headline(m) {  // one line that says what a message is
  if (m.source === "email") { const s = m.text.match(/^Subject: ([^\n]+)/); if (s) return s[1].trim(); }
  if (m.source === "hero" && m.sender && m.sender !== "HeRo") return m.sender.replace(/\.(pdf|docx|pptx|txt|md)$/i, "");
  const body = m.text.replace(/^Subject: [^\n]*\n+/, "").trim().replace(GREETING, "");
  return (body.match(/^[^\n]*?[.!?](?=\s|$)/) || [body.split("\n")[0]])[0];
}

function daysAgo(s) {
  const d = toDate(s), now = toDate(overview.now);
  return Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()) - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 864e5);
}
const when = (s) => { const n = daysAgo(s), d = toDate(s); return n <= 0 ? hm(d) : n === 1 ? "Yesterday" : n < 7 ? DAY[d.getDay()] : `${d.getDate()} ${MON[d.getMonth()]}`; };
const dayGroup = (s) => { const n = daysAgo(s); return n <= 0 ? "Today" : n === 1 ? "Yesterday" : n < 7 ? "This week" : "Earlier"; };

async function inboxPage(view) {
  const all = await api("/api/inbox");
  const msgs = inboxFilter === "due" ? all.filter((m) => m.found.length) : all;
  const now = toDate(overview.now);
  const right = (m) => {
    if (m.found.length) return m.found.map((f) => `<span class="due ${toDate(f.due_at) < now ? "past" : ""} ${fresh("f" + m.id + f.code)}">${short(f.due_at)}</span>`).join("");
    if (m.status === "reading") return `<span class="reading"><span class="spin"></span>Reading</span>`;
    if (m.status === "failed") return `<span class="none">Could not read</span>`;
    return "";
  };
  const groups = [];
  for (const m of msgs) {
    const g = dayGroup(m.sent_at);
    if (!groups.length || groups[groups.length - 1][0] !== g) groups.push([g, []]);
    groups[groups.length - 1][1].push(m);
  }
  const item = (m) => `<div class="item ${m.found.length ? "" : "quiet"}" data-m="${m.id}" title="Open the original">
      <span class="ic" style="--c:var(--${m.source})">${LETTER[m.source] || "·"}</span>
      <div class="c"><div class="t">${esc(m.found.length ? [...new Set(m.found.map((f) => f.task))].join(", ") : headline(m))}</div><div class="m">${esc(m.channel)} · ${when(m.sent_at)}</div></div>
      <div class="r">${right(m)}</div></div>`;
  view.innerHTML = `<div class="page">
    <header class="bar"><div><h1>Inbox</h1></div><div class="row-btns">
      <div class="seg"><button data-f="all" class="${inboxFilter === "all" ? "on" : ""}">All</button><button data-f="due" class="${inboxFilter === "due" ? "on" : ""}">With deadlines</button></div>
      ${syncButton()}</div></header>
    ${syncBar()}
    ${msgs.length ? groups.map(([g, ms]) => `<h2>${g}</h2><div class="panel">${ms.map(item).join("")}</div>`).join("")
      : `<div class="panel empty"><b>${all.length ? "No deadlines in these messages" : "Nothing read yet"}</b></div>`}
  </div>`;
  const byId = new Map(all.map((m) => [String(m.id), m]));
  view.querySelectorAll(".item[data-m]").forEach((r) => (r.onclick = () => openUrl(byId.get(r.dataset.m))));
  view.querySelectorAll(".seg button").forEach((b) => (b.onclick = () => { inboxFilter = b.dataset.f; render(); }));
}

const IS_APP = !!window.webkit?.messageHandlers?.duly;
const LOCK = `<svg viewBox="0 0 24 24"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>`;
let tgStep = "";       // Telegram login: "" | "code" | "password" | "chats"

function stateLine(s, extra = "") {
  if (s.problem) return `<div class="state bad"><span class="dot bad"></span>${esc(s.problem)}</div>`;
  if (!s.connected) return `<div class="state"><span class="dot"></span>Not connected</div>`;
  return `<div class="state"><span class="dot ok"></span>Connected${s.account ? ` as ${esc(s.account)}` : ""}${extra}</div>`;
}

function card(id, letter, name, detail, state, body) {
  return `<div class="panel source" id="src-${id}">
    <div class="source-head"><div class="logo" style="--c:var(--${id})">${letter}</div>
      <div class="grow"><div class="name">${name}</div>${state}</div></div>
    ${body ? `<div class="source-body">${body}</div>` : ""}</div>`;
}

async function sourcesPage(view) {
  const by = Object.fromEntries(overview.sources.map((s) => [s.id, s]));
  const hero = by.hero, g = by.email, tg = by.telegram;
  const count = (n, what) => (n ? ` · ${n} ${what}${n > 1 ? "s" : ""} read` : "");

  const heroBody = !IS_APP
    ? `<p class="muted">Open <b>Duly.app</b> to log in to HeRo.</p>`
    : hero.connected && !hero.problem
      ? `<div class="row-btns"><button data-act="hero-login">Log in again</button><button class="quiet" data-act="hero-off">Disconnect</button></div>`
      : `<form class="fields" id="hero-form">
          <input name="login" placeholder="HeRo login (email)" autocomplete="username">
          <input name="password" type="password" placeholder="Password" autocomplete="current-password">
          <label class="check-line"><input type="checkbox" name="remember" checked> Remember on this Mac</label>
          <button class="primary">Log in to HeRo</button>
        </form>`;
  const heroExtra = (hero.expires ? ` · session ends ${short(hero.expires)}` : "") + count(overview.files_read, "file");

  const gBody = g.connected && !g.problem
    ? `<div class="row-btns"><button data-act="google-start">Sign in again</button><button class="quiet" data-act="google-off">Disconnect</button></div>`
    : !g.client
      ? `<ol class="steps-list">
          <li>In <a href="https://console.cloud.google.com/apis/credentials" target="_blank">Google Cloud Console</a>, create a project, turn on the <b>Gmail API</b> and <b>Google Classroom API</b>, and add yourself as a test user on the OAuth consent screen.</li>
          <li>Create an <b>OAuth client ID</b> of type <b>Desktop app</b> and download its JSON file.</li>
          <li><label class="file-btn">Choose the JSON file<input type="file" id="g-file" accept=".json,application/json" hidden></label></li></ol>`
      : `<button class="primary" data-act="google-start">Sign in with Google</button>`;
  const gExtra = (g.expires ? ` · sign-in ends ${short(g.expires)}` : "") + count(by.email.messages, "email");

  let tgBody;
  if (tg.connected && !tg.problem && tgStep !== "chats") {
    tgBody = `<div class="row-btns"><button data-act="tg-chats">Choose chats (${tg.chats})</button><button class="quiet" data-act="tg-off">Disconnect</button></div>`;
  } else if (tgStep === "chats") {
    tgBody = `<div id="tg-chats" class="chat-list"><div class="muted">Loading your groups and channels…</div></div>`;
  } else if (!tg.keys) {
    tgBody = `<form class="fields" id="tg-keys">
        <p class="hint" style="margin-top:0">Get your own <b>api_id</b> and <b>api_hash</b> at <a href="https://my.telegram.org/apps" target="_blank">my.telegram.org</a> › API development tools.</p>
        <input name="api_id" placeholder="api_id" inputmode="numeric"><input name="api_hash" placeholder="api_hash">
        <button class="primary">Save</button></form>`;
  } else if (tgStep === "code" || tgStep === "password") {
    tgBody = `<form class="fields" id="tg-login">
        ${tgStep === "code" ? `<input name="code" placeholder="Code Telegram sent you" inputmode="numeric" autocomplete="one-time-code">`
                            : `<input name="password" type="password" placeholder="Your Telegram cloud password">`}
        <button class="primary">Log in</button></form>`;
  } else {
    tgBody = `<form class="fields" id="tg-phone"><input name="phone" placeholder="Phone number, e.g. +998 90 123 45 67" autocomplete="tel">
        <button class="primary">Send code</button></form>`;
  }
  const tgExtra = (tg.chats ? ` · reading ${tg.chats} chat${tg.chats > 1 ? "s" : ""}` : "") + count(tg.messages, "message");

  view.innerHTML = `<div class="page">
    <header class="bar"><div><h1>Sources</h1></div>${syncButton()}</header>
    ${syncBar()}
    ${overview.demo ? `<div class="panel note demo">The lists show <b>demo data</b> until you connect a source; it is removed then.</div>` : ""}
    <div class="sources">
      ${card("hero", "H", "HeRo LMS", "Files professors put on lectures and labs, and announcements", stateLine(hero, heroExtra), heroBody)}
      ${card("email", "G", "Gmail and Google Classroom", "Your university mail, Classroom assignments and posts", stateLine(g, gExtra), gBody)}
      ${card("telegram", "T", "Telegram", "Only the groups and channels you choose", stateLine(tg, tgExtra), tgBody)}
    </div>
  </div>`;

  const on = (sel, fn) => { const el = view.querySelector(sel); if (el) el.onsubmit = async (e) => { e.preventDefault(); await act(fn, el); }; };
  async function act(fn, el) {
    const btn = el?.querySelector?.("button.primary") || el;
    try { if (btn) btn.disabled = true; await fn(el); } catch (err) { alert(err.message); } finally { if (btn) btn.disabled = false; }
    await render();
  }
  on("#hero-form", async (f) => {
    const d = Object.fromEntries(new FormData(f));
    if (!d.login || !d.password) throw new Error("Type your HeRo login and password");
    window.webkit.messageHandlers.duly.postMessage({ action: "heroLogin", login: d.login, password: d.password, remember: !!d.remember });
  });
  on("#tg-keys", async (f) => { await api("/api/telegram/keys", { method: "POST", body: Object.fromEntries(new FormData(f)) }); });
  on("#tg-phone", async (f) => { await api("/api/telegram/code", { method: "POST", body: Object.fromEntries(new FormData(f)) }); tgStep = "code"; });
  on("#tg-login", async (f) => {
    const r = await api("/api/telegram/login", { method: "POST", body: Object.fromEntries(new FormData(f)) });
    tgStep = r.needs_password ? "password" : "chats";
  });
  const file = view.querySelector("#g-file");
  if (file) file.onchange = () => act(async () => {
    await api("/api/google/client", { method: "POST", body: { text: await file.files[0].text() } });
  });
  view.querySelectorAll("[data-act]").forEach((b) => (b.onclick = () => act(async () => {
    const a = b.dataset.act;
    if (a === "hero-login") window.webkit.messageHandlers.duly.postMessage({ action: "heroLogin" });
    if (a === "hero-off" && confirm("Disconnect HeRo? Duly forgets the session.")) await api("/api/hero", { method: "DELETE" });
    if (a === "google-start") { const { url } = await api("/api/google/start"); window.open(url, "_blank"); watchSources(); }
    if (a === "google-off" && confirm("Disconnect Google?")) await api("/api/google", { method: "DELETE" });
    if (a === "tg-chats") tgStep = "chats";
    if (a === "tg-off" && confirm("Log Duly out of Telegram?")) { await api("/api/telegram", { method: "DELETE" }); tgStep = ""; }
  }, b)));
  if (tgStep === "chats") loadChats(view);
}

async function loadChats(view) {
  const box = view.querySelector("#tg-chats");
  try {
    const list = await api("/api/telegram/chats");
    box.innerHTML = `<div class="chat-scroll">${list.map((c) => `<label class="chat"><input type="checkbox" value="${c.id}" ${c.chosen ? "checked" : ""}>
        <span class="grow">${esc(c.title)}</span><span class="muted">${c.kind}</span></label>`).join("") || `<div class="muted">No groups or channels.</div>`}</div>
      <div class="row-btns"><button class="primary" id="tg-save">Read these chats</button><button class="quiet" id="tg-cancel">Cancel</button></div>`;
    box.querySelector("#tg-save").onclick = async () => {
      const ids = [...box.querySelectorAll("input:checked")].map((i) => +i.value);
      await api("/api/telegram/chats", { method: "PUT", body: { ids } });
      tgStep = ""; render();
    };
    box.querySelector("#tg-cancel").onclick = () => { tgStep = ""; render(); };
  } catch (err) { box.innerHTML = `<div class="state bad">${esc(err.message)}</div>`; }
}

function watchSources() {  // after "Sign in with Google": show the result when the browser comes back
  let n = 0;
  const t = setInterval(async () => {
    const o = await api("/api/overview");
    if (o.sources.find((s) => s.id === "email").connected || ++n > 100) { clearInterval(t); render(); }
  }, 3000);
}

let botWatch = null;
function watchBot() {  // after "Open @bot": show the link when the student presses Start in Telegram
  if (botWatch) return;
  let n = 0;
  botWatch = setInterval(async () => {
    const o = await api("/api/overview");
    if (o.bot.linked || !o.bot.connected || ++n > 150) { clearInterval(botWatch); botWatch = null; render(); }
  }, 2000);
}

function botPanel(bot) {
  const problem = bot.problem ? `<div class="state bad"><span class="dot bad"></span>${esc(bot.problem)}</div>` : "";
  if (!bot.connected || /token/i.test(bot.problem || ""))
    return `${problem}<form class="fields" id="bot-form">
        <input name="token" type="password" placeholder="Bot token from @BotFather" autocomplete="off" spellcheck="false">
        <button class="primary">Connect</button></form>`;
  if (!bot.linked)
    return `${problem}<div class="row-btns"><a class="button primary" href="${esc(bot.link)}" target="_blank" id="bot-open">Open @${esc(bot.username)}</a>
        <button class="quiet" data-act="bot-off">Disconnect</button></div>`;
  return `${problem}<div class="row-btns spread">${problem ? "" : `<div class="state"><span class="dot ok"></span>@${esc(bot.username)} · ${esc(bot.chat_name)}</div>`}
      <button class="quiet" data-act="bot-off">Disconnect</button></div>`;
}

async function remindersPage(view) {
  const list = await api("/api/reminders");
  view.innerHTML = `<div class="page">
    <header class="bar"><div><h1>Reminders</h1></div></header>
    <div class="prefs">
      <div class="panel"><div class="label">When</div><div class="chips"><span class="chip">3 days before</span><span class="chip">1 day before</span><span class="chip">3 hours before</span></div></div>
      <div class="panel bot"><div class="label">Telegram</div>${botPanel(overview.bot)}</div>
    </div>
    <h2>Sent</h2>
    ${list.length ? `<div class="bubbles">${list.map((r) => `<div class="bubble ${fresh("r" + r.id)}">
        <div class="from"><span class="mark"><svg viewBox="0 0 24 24"><path d="M3.2 12.5 9 18.3 20.8 6.5" stroke-width="4.4"/></svg></span>Duly</div>
        <div class="body">${esc(r.text)}</div><div class="sent">${hm(toDate(r.sent_at))} · ${esc(r.channels)}</div></div>`).join("")}</div>`
      : `<div class="panel empty"><b>No reminders yet</b></div>`}
  </div>`;

  const form = view.querySelector("#bot-form");
  if (form) form.onsubmit = async (e) => {
    e.preventDefault();
    const btn = form.querySelector("button");
    btn.disabled = true;
    try { await api("/api/bot", { method: "POST", body: Object.fromEntries(new FormData(form)) }); }
    catch (err) { alert(err.message); }
    finally { btn.disabled = false; }
    render();
  };
  const open = view.querySelector("#bot-open");
  if (open) open.onclick = () => watchBot();
  if (overview.bot.connected && !overview.bot.linked) watchBot();
  const off = view.querySelector('[data-act="bot-off"]');
  if (off) off.onclick = async () => {
    if (!confirm("Disconnect the Telegram bot? Reminders stay in the app.")) return;
    await api("/api/bot", { method: "DELETE" });
    render();
  };
}

// ---------- router ----------
const PAGES = { "": ["deadlines", deadlinesPage], inbox: ["inbox", inboxPage], sources: ["sources", sourcesPage], reminders: ["reminders", remindersPage] };

async function render() {
  const [name, page] = PAGES[location.hash.replace(/^#\/?/, "")] || PAGES[""];
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("on", a.dataset.page === name));
  overview = await api("/api/overview");
  const box = document.createElement("div");
  await page(box);
  $("#view").replaceChildren(...box.childNodes);
  const btn = $("#sync");
  if (btn) btn.onclick = async () => { await api("/api/sync", { method: "POST" }); watch(); render(); };
  if (overview.sync.running) watch();
}

function watch() {
  if (polling) return;
  polling = setInterval(async () => {
    const o = await api("/api/overview");
    await render();
    if (!o.sync.running) { clearInterval(polling); polling = null; await render(); }
  }, 1000);
}

window.addEventListener("hashchange", render);
render();

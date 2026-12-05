/* ==========================================================
   The Daily — app logic.

   Everything you do (read, saved, thumbs) is stored on THIS device
   in the browser's "localStorage". Nothing is sent anywhere.
   ========================================================== */

"use strict";

// ---------- Saved state on this device ----------
const STORE_KEY = "daily-paper-v1";
const state = loadState();

function loadState() {
  try {
    const s = JSON.parse(localStorage.getItem(STORE_KEY)) || {};
    return { read: s.read || {}, saved: s.saved || {}, votes: s.votes || {} };
  } catch (e) {
    return { read: {}, saved: {}, votes: {} };
  }
}
function saveState() {
  localStorage.setItem(STORE_KEY, JSON.stringify(state));
}

// ---------- Tiny helpers ----------

/** Build an HTML element. Text is always inserted safely (never as raw HTML). */
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

/** "Today" as YYYY-MM-DD in Eastern time (the paper's time zone). */
function todayET() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(new Date());
}

/** "3h ago", "25m ago", or "Dec 3". */
function timeLabel(iso) {
  if (!iso) return "";
  const then = new Date(iso);
  const mins = Math.round((Date.now() - then) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  if (mins < 24 * 60) return `${Math.round(mins / 60)}h ago`;
  return then.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

async function getJSON(path) {
  const res = await fetch(path, { cache: "no-cache" });
  if (!res.ok) throw new Error(`${path}: ${res.status}`);
  return res.json();
}

// ---------- Tabs ----------
const content = document.getElementById("content");
let currentTab = "news";
let currentItems = [];   // items on the screen, for the progress bar

const TABS = {
  news: renderNews,
  interesting: renderInteresting,
  know: renderKnow,
  opps: renderOpps,
  saved: renderSaved,
  sources: renderSources,
};

document.querySelectorAll(".tabbar button").forEach((btn) =>
  btn.addEventListener("click", () => showTab(btn.dataset.tab))
);

function showTab(tab) {
  stopLive();
  currentTab = tab;
  document.querySelectorAll(".tabbar button").forEach((b) =>
    b.classList.toggle("active", b.dataset.tab === tab)
  );
  location.hash = tab;
  window.scrollTo(0, 0);
  currentItems = [];
  updateProgress();
  TABS[tab]();
}

// ---------- Progress bar ----------
function updateProgress() {
  const fill = document.getElementById("progress-fill");
  const text = document.getElementById("progress-text");
  const total = currentItems.length;
  const done = currentItems.filter((i) => state.read[i.id]).length;
  fill.style.width = total ? `${(done / total) * 100}%` : "0";
  text.textContent = total ? `${done} of ${total} read` : "";
  const end = document.getElementById("caught-up-count");
  if (end) end.textContent = `You read ${done} of ${total} today.`;
}

// ---------- Read / Save ----------
function markRead(item, tab) {
  if (!state.read[item.id]) {
    state.read[item.id] = {
      at: new Date().toISOString(), day: todayET(), tab,
      title: item.title, url: item.links[0].url, outlet: item.links[0].outlet,
    };
    saveState();
  }
  document.querySelectorAll(`[data-id="${item.id}"]`).forEach((n) => n.classList.add("is-read"));
  updateProgress();
}

function toggleRead(item, tab, button) {
  if (state.read[item.id]) {
    delete state.read[item.id];
    saveState();
    document.querySelectorAll(`[data-id="${item.id}"]`).forEach((n) => n.classList.remove("is-read"));
    updateProgress();
  } else {
    markRead(item, tab);
  }
  button.classList.toggle("on", !!state.read[item.id]);
  button.textContent = state.read[item.id] ? "✓ Read" : "Mark read";
}

function toggleSave(item, tab, button) {
  if (state.saved[item.id]) delete state.saved[item.id];
  else state.saved[item.id] = { ...item, tab, savedAt: new Date().toISOString() };
  saveState();
  button.classList.toggle("on", !!state.saved[item.id]);
  button.textContent = state.saved[item.id] ? "★ Saved" : "☆ Save";
}

// ---------- One article card ----------
function articleCard(item, tab) {
  const lead = item.links[0];
  const others = item.links.slice(1);
  const open = () => markRead(item, tab);

  const readBtn = el("button", { class: state.read[item.id] ? "on" : "" },
    state.read[item.id] ? "✓ Read" : "Mark read");
  readBtn.addEventListener("click", () => toggleRead(item, tab, readBtn));

  const saveBtn = el("button", { class: state.saved[item.id] ? "on" : "" },
    state.saved[item.id] ? "★ Saved" : "☆ Save");
  saveBtn.addEventListener("click", () => toggleSave(item, tab, saveBtn));

  return el("article", { class: "item" + (state.read[item.id] ? " is-read" : ""), "data-id": item.id },
    item.new ? el("span", { class: "badge" }, "New since this morning") : null,
    el("h3", {}, el("a", { href: lead.url, target: "_blank", rel: "noopener", onclick: open }, item.title)),
    el("div", { class: "meta" },
      el("span", { class: "outlet" }, lead.outlet),
      item.time ? ` · ${timeLabel(item.time)}` : "",
      item.outlets > 1 ? ` · ${item.outlets} outlets covering` : ""
    ),
    item.desc ? el("p", { class: "desc" }, item.desc) : null,
    others.length
      ? el("div", { class: "compare" }, "Compare: ",
          others.map((o) => el("a", { href: o.url, target: "_blank", rel: "noopener", onclick: open }, o.outlet)))
      : null,
    el("div", { class: "actions" }, saveBtn, readBtn)
  );
}

// ---------- Thumbs up / down ----------
// Stored on this device with the channel/outlet, so later we can see which
// sources you like and drop the ones you don't.
function vote(item, value, upBtn, downBtn) {
  const current = state.votes[item.id] && state.votes[item.id].v;
  if (current === value) delete state.votes[item.id];          // tap again to undo
  else state.votes[item.id] = { v: value, source: item.links[0].outlet, title: item.title,
                                type: item.type || "article", at: new Date().toISOString() };
  saveState();
  const now = state.votes[item.id] && state.votes[item.id].v;
  upBtn.classList.toggle("on", now === 1);
  downBtn.classList.toggle("on", now === -1);
  const box = document.getElementById("ratings");
  if (box) box.replaceWith(ratingsSummary());   // keep "Your ratings" up to date
}

function thumbButtons(item) {
  const v = state.votes[item.id] && state.votes[item.id].v;
  const up = el("button", { class: v === 1 ? "on" : "", "aria-label": "Thumbs up" }, "👍");
  const down = el("button", { class: v === -1 ? "on" : "", "aria-label": "Thumbs down" }, "👎");
  up.addEventListener("click", () => vote(item, 1, up, down));
  down.addEventListener("click", () => vote(item, -1, up, down));
  return [up, down];
}

/** 754 seconds -> "12:34" */
function lengthLabel(sec) {
  if (!sec) return "";
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  const mm = h ? String(m).padStart(2, "0") : m;
  return (h ? h + ":" : "") + mm + ":" + String(s).padStart(2, "0");
}

function videoCard(item, tab) {
  const link = item.links[0];
  const open = () => markRead(item, tab);
  const saveBtn = el("button", { class: state.saved[item.id] ? "on" : "" },
    state.saved[item.id] ? "★ Saved" : "☆ Save");
  saveBtn.addEventListener("click", () => toggleSave(item, tab, saveBtn));
  const readBtn = el("button", { class: state.read[item.id] ? "on" : "" },
    state.read[item.id] ? "✓ Watched" : "Mark watched");
  readBtn.addEventListener("click", () => {
    toggleRead(item, tab, readBtn);
    readBtn.textContent = state.read[item.id] ? "✓ Watched" : "Mark watched";
  });

  return el("article", { class: "item video" + (state.read[item.id] ? " is-read" : ""), "data-id": item.id },
    el("a", { class: "thumb", href: link.url, target: "_blank", rel: "noopener", onclick: open },
      el("img", { src: item.thumb, alt: "", loading: "lazy", width: 320, height: 180 }),
      item.duration ? el("span", { class: "duration" }, lengthLabel(item.duration)) : null,
      el("span", { class: "play" }, "▶")
    ),
    el("h3", {}, el("a", { href: link.url, target: "_blank", rel: "noopener", onclick: open }, item.title)),
    el("div", { class: "meta" },
      el("span", { class: "outlet" }, link.outlet),
      item.duration ? ` · ${lengthLabel(item.duration)}` : "",
      item.time ? ` · ${timeLabel(item.time)}` : ""),
    el("div", { class: "actions" }, saveBtn, readBtn, ...(tab === "interesting" ? thumbButtons(item) : []))
  );
}

/** Pick the right card for any item (used by Saved too). */
function card(item, tab) {
  return item.type === "video" ? videoCard(item, tab) : articleCard(item, tab);
}

// ---------- Tab 2: Interesting ----------
async function renderInteresting() {
  content.replaceChildren(el("p", { class: "notice" }, "Loading…"));
  let data;
  try { data = await getJSON("data/interesting.json"); }
  catch (e) {
    content.replaceChildren(el("p", { class: "notice" }, "Today's Interesting picks arrive with the 6 AM edition."));
    return;
  }
  if (currentTab !== "interesting") return;
  const nodes = [el("h2", { class: "section-title" }, "Interesting")];
  if (data.edition !== todayET()) {
    nodes.push(el("p", { class: "notice" }, "These are the most recent picks. New ones arrive after 6 AM."));
  }
  for (const item of data.items) nodes.push(card(item, "interesting"));
  nodes.push(caughtUp("New videos and articles arrive tomorrow at 6 AM."));
  nodes.push(ratingsSummary());
  content.replaceChildren(...nodes);
  currentItems = data.items;
  updateProgress();
}

/** "Your ratings": 👍/👎 totals per channel/outlet, to decide what to keep. */
function ratingsSummary() {
  const by = {};
  for (const v of Object.values(state.votes)) {
    const r = (by[v.source] = by[v.source] || { up: 0, down: 0 });
    v.v === 1 ? r.up++ : r.down++;
  }
  const rows = Object.entries(by).sort((a, b) => (b[1].up - b[1].down) - (a[1].up - a[1].down));
  if (!rows.length) return el("p", { class: "footer-link", id: "ratings" }, "Use 👍 / 👎 to rate items; your ratings by channel will appear here.");
  return el("div", { id: "ratings" },
    el("h2", { class: "section-title" }, "Your ratings by source"),
    el("table", { class: "health" }, rows.map(([src, r]) =>
      el("tr", {}, el("td", {}, src), el("td", {}, `👍 ${r.up}`), el("td", {}, `👎 ${r.down}`)))));
}

function caughtUp(nextText) {
  return el("div", { class: "caught-up" },
    el("div", { class: "big" }, "☕"),
    el("h2", {}, "You're caught up"),
    el("p", { id: "caught-up-count" }),
    el("p", {}, nextText)
  );
}

// ---------- Tab 1: News ----------
async function renderNews() {
  content.replaceChildren(el("p", { class: "notice" }, "Loading today's edition…"));
  let paper;
  try {
    paper = await getJSON("data/news.json");
  } catch (e) {
    content.replaceChildren(el("p", { class: "notice" },
      "Couldn't load the news. If you're offline, reconnect and reopen the app."));
    return;
  }
  if (currentTab !== "news") return;

  const nodes = [];
  if (paper.edition !== todayET()) {
    nodes.push(el("p", { class: "notice" },
      "This is the most recent edition. Today's arrives shortly after 6 AM Eastern."));
  }
  if (paper.updated && paper.updated !== paper.generated) {
    nodes.push(el("p", { class: "notice" },
      `Updated ${new Date(paper.updated).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })} with major new stories.`));
  }

  const items = [];
  for (const section of paper.sections) {
    nodes.push(el("h2", { class: "section-title" }, section.title));
    if (!section.items.length) {
      nodes.push(el("p", { class: "section-empty" }, "Nothing new here today."));
    }
    for (const item of section.items) {
      nodes.push(articleCard(item, "news"));
      items.push(item);
    }
  }
  nodes.push(caughtUp("The next edition arrives tomorrow at 6 AM. Big breaking stories get added during the day."));
  nodes.push(el("a", { class: "footer-link", href: "#sources", onclick: (e) => { e.preventDefault(); showTab("sources"); } },
    "Sources & which feeds are working →"));

  content.replaceChildren(...nodes);
  currentItems = items;
  updateProgress();
}

// ---------- Tab 3: Should Know ----------

/** $2,650.40 (or $4.512 for cheap things like copper). */
function money(v, scale = v) {
  return "$" + v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: scale < 10 ? 3 : 2 });
}
/** "▲ 0.47%" / "▼ 1.20%" — the arrow carries direction, so it never relies on color. */
function pct(v) {
  return `${v > 0 ? "▲" : v < 0 ? "▼" : "■"} ${Math.abs(v).toFixed(2)}%`;
}
function shortDate(iso) {
  return new Date(iso + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

/**
 * 30-day price line. One series, so no legend (the tile's title names it).
 * Muted line, today's point in the accent color. Touch or hover anywhere on it
 * to see that day's date and price.
 */
function sparkline(series, name) {
  const W = 320, H = 70, PAD = 6;
  const vals = series.map((p) => p[1]);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const x = (i) => PAD + (i * (W - 2 * PAD)) / (series.length - 1);
  const y = (v) => H - PAD - ((v - lo) / (hi - lo || 1)) * (H - 2 * PAD);
  const NS = "http://www.w3.org/2000/svg";
  const svgEl = (tag, attrs) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    return n;
  };
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "spark", role: "img",
    "aria-label": `${name} price, last ${series.length} trading days, from ${money(vals[0])} to ${money(vals[vals.length - 1])}` });
  svg.append(svgEl("polyline", { points: series.map((p, i) => `${x(i)},${y(p[1])}`).join(" "), class: "spark-line" }));
  const last = series.length - 1;
  svg.append(svgEl("circle", { cx: x(last), cy: y(vals[last]), r: 4, class: "spark-now" }));
  // Hover / touch layer
  const guide = svgEl("line", { y1: 0, y2: H, class: "spark-guide", visibility: "hidden" });
  const dot = svgEl("circle", { r: 4, class: "spark-hover", visibility: "hidden" });
  svg.append(guide, dot);
  const tip = el("div", { class: "spark-tip", hidden: true });
  const wrap = el("div", { class: "spark-wrap" }, svg, tip);
  const show = (evt) => {
    const box = svg.getBoundingClientRect();
    const px = ((evt.clientX - box.left) / box.width) * W;
    const i = Math.max(0, Math.min(last, Math.round(((px - PAD) / (W - 2 * PAD)) * last)));
    guide.setAttribute("x1", x(i)); guide.setAttribute("x2", x(i)); guide.setAttribute("visibility", "visible");
    dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(vals[i])); dot.setAttribute("visibility", "visible");
    tip.textContent = `${shortDate(series[i][0])} · ${money(vals[i])}`;
    tip.hidden = false;
    tip.style.left = `${Math.min(Math.max((x(i) / W) * 100, 15), 85)}%`;
  };
  const hide = () => { guide.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); tip.hidden = true; };
  svg.addEventListener("pointermove", show);
  svg.addEventListener("pointerdown", show);
  svg.addEventListener("pointerleave", hide);
  return wrap;
}

// ---------- Live prices ----------
// gold-api.com is free, needs no key, and allows web pages to read it directly,
// so prices are fetched live when you open Should Know and every minute after.
// Changes are measured against the morning prices the robot records each day.
const LIVE_URL = (sym) => `https://api.gold-api.com/price/${sym}`;
const live = {};            // symbol -> { price, at }
let liveTimer = null;

/** Numbers for one metal, using the live price if we have one. */
function metalView(m) {
  const hist = (m.history || []).slice();
  const today = todayET();
  const lv = live[m.symbol];
  let price, isLive = false, at = null;
  if (lv) { price = lv.price; isLive = true; at = lv.at; }
  else if (m.price) { price = m.price.price; }
  else return null;
  // Series for the chart: past mornings + today's (live) price as the last point.
  const series = hist.filter((h) => h[0] !== today).concat([[today, price]]).slice(-30);
  const before = hist.filter((h) => h[0] < today);
  const yesterday = before.length ? before[before.length - 1] : null;
  const weekAgoDate = new Date(Date.now() - 7 * 864e5).toLocaleDateString("en-CA", { timeZone: "America/New_York" });
  const weekRows = before.filter((h) => h[0] <= weekAgoDate);
  const weekAgo = weekRows.length ? weekRows[weekRows.length - 1] : null;
  const change = (old) => old ? { abs: price - old[1], pct: (price / old[1] - 1) * 100 } : null;
  return { price, isLive, at, series, day: change(yesterday), week: change(weekAgo) };
}

/** Big price tile: label, value, change since yesterday and this week, chart, and a table view. */
function priceTile(m) {
  const v = metalView(m);
  if (!v) return el("p", { class: "notice", id: `tile-${m.id}` }, `${m.name} price unavailable right now.`);
  const days = v.series.length;
  const status = v.isLive
    ? `● Live · updated ${new Date(v.at).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })} · gold-api.com`
    : `Morning price (couldn't get a live price) · gold-api.com`;
  return el("div", { class: "tile", id: `tile-${m.id}` },
    el("div", { class: "tile-label" }, `${m.name} · ${m.unit}`),
    el("div", { class: "tile-value" }, money(v.price)),
    el("div", { class: "tile-delta" },
      el("span", {}, v.day ? `${pct(v.day.pct)} (${v.day.abs >= 0 ? "+" : "−"}${money(Math.abs(v.day.abs), v.price)}) since yesterday morning`
                           : "Daily change starts tomorrow"),
      el("span", {}, v.week ? `${pct(v.week.pct)} this week` : "")),
    days >= 3 ? sparkline(v.series, m.name)
      : el("div", { class: "tile-foot" }, "The 30-day chart fills in as each morning's price is recorded."),
    el("div", { class: `tile-foot${v.isLive ? " live" : ""}` }, status),
    days >= 2 ? el("details", { class: "tile-table" }, el("summary", {}, "Show the numbers"),
      el("table", { class: "health" }, v.series.slice().reverse().map(([d, p]) =>
        el("tr", {}, el("td", {}, shortDate(d)), el("td", {}, money(p)))))) : null
  );
}

function otherMetalsTable(metals) {
  return el("table", { class: "quotes", id: "other-metals" }, metals.map((m) => {
    const v = metalView(m);
    return el("tr", {}, el("td", {}, m.name, el("span", { class: "unit" }, ` ${m.unit}`)),
      el("td", { class: "num" }, v ? money(v.price) : "—"),
      el("td", { class: "num" }, v && v.day ? pct(v.day.pct) : "—"));
  }));
}

/** Fetch live prices, then redraw just the price tiles and the metals table. */
async function refreshLive(d) {
  await Promise.all(d.metals.map(async (m) => {
    try {
      const r = await fetch(LIVE_URL(m.symbol), { cache: "no-store" });
      if (!r.ok) return;
      const j = await r.json();
      if (typeof j.price === "number") live[m.symbol] = { price: j.price, at: Date.now() };
    } catch (e) { /* offline: keep the morning price */ }
  }));
  if (currentTab !== "know") return;
  for (const m of d.metals) {
    const old = document.getElementById(`tile-${m.id}`);
    if (old) old.replaceWith(priceTile(m));
  }
  const table = document.getElementById("other-metals");
  if (table) table.replaceWith(otherMetalsTable(d.metals.filter((m) => !["gold", "silver"].includes(m.id))));
}

function startLive(d) {
  stopLive();
  refreshLive(d);
  liveTimer = setInterval(() => {
    if (currentTab === "know" && document.visibilityState === "visible") refreshLive(d);
  }, 60000);
}
function stopLive() { if (liveTimer) clearInterval(liveTimer); liveTimer = null; }

async function renderKnow() {
  content.replaceChildren(el("p", { class: "notice" }, "Loading…"));
  let d;
  try { d = await getJSON("data/know.json"); }
  catch (e) { content.replaceChildren(el("p", { class: "notice" }, "Should Know arrives with the 6 AM edition.")); return; }
  if (currentTab !== "know") return;

  const items = [];
  const nodes = [];
  const addItems = (list, opts = {}) => {
    if (!list || !list.length) { nodes.push(el("p", { class: "section-empty" }, "No new headlines today.")); return; }
    for (const it of list) {
      const c = articleCard(it, "know");
      if (opts.topic && it.topic) c.prepend(el("div", { class: "topic" }, it.topic));
      nodes.push(c); items.push(it);
    }
  };

  if (d.edition !== todayET()) nodes.push(el("p", { class: "notice" }, "This is the most recent edition. Today's arrives after 6 AM."));

  // Part A
  nodes.push(el("h2", { class: "section-title" }, "Good to know"));
  addItems(d.general, { topic: true });

  // Part B
  nodes.push(el("h2", { class: "section-title big" }, "Money & Markets"));
  nodes.push(el("p", { class: "disclaimer" },
    "ⓘ Information only — not financial advice. Nothing here suggests buying or selling anything."));

  const metal = (id) => d.metals.find((m) => m.id === id);
  for (const id of ["gold", "silver"]) {
    const m = metal(id);
    if (!m) continue;
    nodes.push(el("h2", { class: "section-title" }, m.name));
    nodes.push(priceTile(m));
    addItems(m.headlines);
  }

  nodes.push(el("h2", { class: "section-title" }, "Other metals & minerals"));
  const others = d.metals.filter((m) => !["gold", "silver"].includes(m.id));
  if (others.length) nodes.push(otherMetalsTable(others));
  addItems(d.other_metals_headlines);

  nodes.push(el("h2", { class: "section-title" }, "Economy & the Fed"));
  if (d.economy_numbers.length) nodes.push(el("div", { class: "kpis" }, d.economy_numbers.map((n) =>
    el("div", { class: "kpi" },
      el("div", { class: "tile-label" }, n.name),
      el("div", { class: "kpi-value" }, `${typeof n.value === "number" ? n.value.toFixed(1) : n.value}${n.suffix}`),
      el("div", { class: "tile-foot" }, `as of ${new Date(n.asof + "T12:00:00").toLocaleDateString("en-US", { month: "short", year: "numeric" })}`)))));
  addItems(d.economy_headlines);

  nodes.push(el("h2", { class: "section-title" }, "Upcoming calendar"));
  nodes.push(el("ul", { class: "cal" }, d.calendar.map((c) =>
    el("li", {},
      el("div", { class: "cal-date" }, c.date === todayET() ? "Today" : c.date
        ? new Date(c.date + "T12:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" })
        : "—"),
      el("div", {}, el("a", { href: c.url, target: "_blank", rel: "noopener" }, c.label),
        el("div", { class: "tile-foot" }, c.note))))));

  nodes.push(el("h2", { class: "section-title" }, "Broader markets"));
  nodes.push(el("p", { class: "section-empty" }, "Brief context only."));
  if (d.indices.length) nodes.push(el("table", { class: "quotes" }, d.indices.map((ix) =>
    el("tr", {}, el("td", {}, ix.name),
      el("td", { class: "num" }, ix.is_yield ? `${ix.price.toFixed(2)}%`
        : ix.price.toLocaleString("en-US", { maximumFractionDigits: 0 })),
      el("td", { class: "num" }, ix.is_yield ? `${ix.day > 0 ? "▲" : ix.day < 0 ? "▼" : "■"} ${Math.abs(ix.day).toFixed(2)} pts` : pct(ix.day_pct))))));
  addItems(d.markets_headlines);

  nodes.push(caughtUp("Prices update live while you're here. New headlines tomorrow at 6 AM."));
  content.replaceChildren(...nodes);
  currentItems = items;
  updateProgress();
  startLive(d);
}

// ---------- Tab 4: Opportunities ----------

/** "Deadline Jan 15 · 11 days left" — shown only when the source states a deadline. */
function deadlineBadge(iso) {
  const days = Math.round((new Date(iso + "T12:00:00") - new Date(todayET() + "T12:00:00")) / 864e5);
  const when = new Date(iso + "T12:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
  const left = days === 0 ? "today!" : days === 1 ? "tomorrow" : `${days} days left`;
  return el("span", { class: "deadline" + (days <= 7 ? " soon" : "") }, `⏰ Deadline ${when} · ${left}`);
}

async function renderOpps() {
  content.replaceChildren(el("p", { class: "notice" }, "Loading…"));
  let d;
  try { d = await getJSON("data/opps.json"); }
  catch (e) { content.replaceChildren(el("p", { class: "notice" }, "Opportunities arrive with the 6 AM edition.")); return; }
  if (currentTab !== "opps") return;

  const nodes = [], items = [];
  if (d.edition !== todayET()) nodes.push(el("p", { class: "notice" }, "This is the most recent list. Today's arrives after 6 AM."));
  nodes.push(el("p", { class: "disclaimer" },
    "Deadlines are shown when the source states one — always confirm details on the official page."));
  for (const sec of d.sections) {
    nodes.push(el("h2", { class: "section-title" }, sec.title));
    if (!sec.items.length) { nodes.push(el("p", { class: "section-empty" }, "Nothing new here right now.")); continue; }
    for (const it of sec.items) {
      const c = articleCard(it, "opps");
      const tags = [];
      if (it.new_week) tags.push(el("span", { class: "badge" }, "New this week"));
      if (it.deadline) tags.push(deadlineBadge(it.deadline));
      if (tags.length) c.prepend(el("div", { class: "tags" }, tags));
      nodes.push(c); items.push(it);
    }
  }
  nodes.push(caughtUp("The list refreshes every morning at 6 AM."));
  nodes.push(el("h2", { class: "section-title" }, "Check these directly"));
  nodes.push(el("p", { class: "section-empty" },
    "These don't offer a free feed the robot can read, so here are one-tap links."));
  nodes.push(el("ul", { class: "cal" }, d.quick_links.map((q) =>
    el("li", {}, el("a", { href: q.url, target: "_blank", rel: "noopener" }, q.title + " ↗")))));
  content.replaceChildren(...nodes);
  currentItems = items;
  updateProgress();
}

// ---------- Tabs not built yet ----------
function renderComingSoon(name, what) {
  content.replaceChildren(
    el("h2", { class: "section-title" }, name),
    el("p", { class: "notice" }, `${what} This tab is coming in the next build step.`)
  );
}

// ---------- Saved & Recap ----------
function renderSaved(view = "saved") {
  const seg = el("div", { class: "seg" },
    el("button", { class: view === "saved" ? "on" : "", onclick: () => renderSaved("saved") }, "Saved"),
    el("button", { class: view === "recap" ? "on" : "", onclick: () => renderSaved("recap") }, "Today's recap")
  );
  const nodes = [seg];

  if (view === "saved") {
    const saved = Object.values(state.saved).sort((a, b) => b.savedAt.localeCompare(a.savedAt));
    if (!saved.length) nodes.push(el("p", { class: "notice" }, "Nothing saved yet. Tap ☆ Save on any item."));
    for (const item of saved) nodes.push(card(item, item.tab));
  } else {
    const today = todayET();
    const read = Object.values(state.read).filter((r) => r.day === today)
      .sort((a, b) => a.at.localeCompare(b.at));
    nodes.push(el("p", { class: "notice" },
      read.length ? `You read ${read.length} item${read.length === 1 ? "" : "s"} today.`
                  : "You haven't read anything yet today."));
    for (const r of read) {
      nodes.push(el("article", { class: "item" },
        el("h3", {}, el("a", { href: r.url, target: "_blank", rel: "noopener" }, r.title)),
        el("div", { class: "meta" },
          el("span", { class: "outlet" }, r.outlet), ` · read at `,
          new Date(r.at).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }))
      ));
    }
  }
  content.replaceChildren(...nodes);
}

// ---------- Sources health report ----------
async function renderSources() {
  content.replaceChildren(el("p", { class: "notice" }, "Loading…"));
  let report;
  try { report = await getJSON("data/sources.json"); }
  catch (e) { content.replaceChildren(el("p", { class: "notice" }, "No source report yet.")); return; }

  const ok = report.feeds.filter((f) => f.ok).length;
  const rows = report.feeds.map((f) =>
    el("tr", {},
      el("td", { class: f.ok ? "ok" : "fail" }, f.ok ? "✓" : "✗"),
      el("td", {},
        el("div", {}, el("strong", {}, f.name), ` — ${f.tab && f.tab !== "News" ? f.tab + " · " : ""}${f.section}`),
        el("div", { class: "err" }, f.ok ? `${f.items} items${f.note ? " · " + f.note : ""}${f.error ? " · " + f.error : ""}` : f.error))
    ));
  content.replaceChildren(
    el("h2", { class: "section-title" }, "Sources"),
    el("p", { class: "notice" },
      `${ok} of ${report.feeds.length} feeds worked at the last morning run (${new Date(report.checked).toLocaleString("en-US")}). ` +
      "Edit sources.yaml on GitHub to add or remove feeds."),
    el("table", { class: "health" }, rows)
  );
}

// ---------- Light / dark toggle ----------
const themeBtn = document.getElementById("theme-btn");
const savedTheme = localStorage.getItem("daily-paper-theme");
if (savedTheme) document.documentElement.dataset.theme = savedTheme;
themeBtn.addEventListener("click", () => {
  const isDark = document.documentElement.dataset.theme
    ? document.documentElement.dataset.theme === "dark"
    : matchMedia("(prefers-color-scheme: dark)").matches;
  const next = isDark ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  localStorage.setItem("daily-paper-theme", next);
});

// ---------- Start ----------
document.getElementById("dateline").textContent = new Date().toLocaleDateString("en-US",
  { weekday: "long", month: "long", day: "numeric", year: "numeric" });

const startTab = location.hash.slice(1);
showTab(TABS[startTab] ? startTab : "news");

// Follow links like "#sources" (and the phone's back button).
window.addEventListener("hashchange", () => {
  const tab = location.hash.slice(1);
  if (TABS[tab] && tab !== currentTab) showTab(tab);
});

// When you come back to the app later, refresh the current tab.
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && currentTab === "news") renderNews();
  if (document.visibilityState === "visible" && currentTab === "know") renderKnow();
});

// Offline support (lets it open even with no signal).
if ("serviceWorker" in navigator) {
  // When a new version of the app is installed, reload once to show it.
  const hadController = !!navigator.serviceWorker.controller;
  let reloaded = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (hadController && !reloaded) { reloaded = true; location.reload(); }
  });
  navigator.serviceWorker.register("sw.js", { updateViaCache: "none" })
    .then((reg) => reg.update()).catch(() => {});
}

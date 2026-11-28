/* hopper's web UI: reads /api/..., asks through POST /api/hoppers/NAME/requests.
   No framework, no build: each page is a function from data to HTML, redrawn when the
   data changes (and only then, so scrolling and selections survive a refresh). */
"use strict";

const main = document.getElementById("main");
const dialog = document.getElementById("dialog");
const state = {
  route: null, last: "", timer: null, readOnly: true, title: "hopper", hoppers: [],
  picked: new Set(), filter: null, wholeLog: false, edges: {}, data: null,
};

// -- small things ---------------------------------------------------------------------------

const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const enc = encodeURIComponent;
const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + "s")}`;

function when(iso) {
  if (!iso) return "";
  const t = new Date(iso);
  if (isNaN(t)) return esc(iso);
  const s = (Date.now() - t.getTime()) / 1000;
  let text;
  if (s < 45) text = "just now";
  else if (s < 3600) text = `${Math.round(s / 60)} min ago`;
  else if (s < 86400) text = `${Math.round(s / 3600)} h ago`;
  else if (s < 7 * 86400) text = t.toLocaleDateString(undefined, { weekday: "short" }) + " " +
    t.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  else text = t.toLocaleDateString();
  return `<time datetime="${esc(iso)}" title="${esc(t.toLocaleString())}">${text}</time>`;
}

// How long since iso, for something still going: "12 min", "2 h 5 min".
function since(iso) {
  const t = new Date(iso).getTime();
  if (!iso || isNaN(t)) return "";
  const m = Math.floor(Math.max(0, Date.now() - t) / 60000);
  if (m < 1) return "under a minute";
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  if (h < 48) return m % 60 ? `${h} h ${m % 60} min` : `${h} h`;
  return `${Math.floor(h / 24)} days`;
}

// The page's title in the browser's tab: what it shows, then the group.
function titled(what) {
  document.title = what ? `${what} · ${state.title}` : state.title;
}

// Copy text where the clipboard API isn't offered (a plain http:// page on the LAN).
async function copy(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.cssText = "position:fixed;top:0;left:0;opacity:0";
      document.body.append(area);
      area.select();
      const ok = document.execCommand("copy");
      area.remove();
      if (!ok) throw new Error("the browser refused");
    }
    toast(`Copied ${text}`);
  } catch (e) {
    toast(`Couldn't copy (${e.message}): ${text}`, false);
  }
}

function size(n) {
  if (n == null) return "";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${n < 10 && i ? n.toFixed(1) : Math.round(n)} ${units[i]}`;
}

function counts(c) {
  const order = ["processed", "duplicate", "unprocessed", "cleared", "consumed", "trashed", "lost",
    "retried"];
  const keys = Object.keys(c || {}).sort((a, b) => {
    const ia = order.indexOf(a), ib = order.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
  });
  return keys.map((k) => `${c[k]} ${k}`).join(", ") || "no files";
}

const short = (path) => {
  const parts = String(path || "").split("/").filter(Boolean);
  if (parts.length >= 3 && parts[0].startsWith("volume")) return parts.slice(1).join("/");
  return parts.slice(-2).join("/") || path;
};

function toast(message, ok = true) {
  const el = document.createElement("div");
  el.className = "toast" + (ok ? "" : " bad");
  el.textContent = message;
  document.getElementById("toasts").append(el);
  setTimeout(() => el.remove(), ok ? 6000 : 12000);
}

// -- talking to the server -----------------------------------------------------------------

async function get(url) {
  const r = await fetch(url, { headers: { Accept: "application/json" } });
  const data = await r.json().catch(() => ({ error: r.statusText }));
  if (!r.ok) { const e = new Error(data.error || r.statusText); e.status = r.status; throw e; }
  return data;
}

async function ask(hopper, body, patience = 90) {
  const r = await fetch(`/api/hoppers/${enc(hopper)}/requests`, {
    method: "POST", body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", "X-Hopper": "web" },
  });
  let data = await r.json().catch(() => ({ error: r.statusText }));
  if (!r.ok && r.status !== 202) throw new Error(data.error || r.statusText);
  for (let i = 0; data.pending && i < patience; i++) {
    await sleep(1000);
    data = await get(`/api/hoppers/${enc(hopper)}/requests/${enc(data.id)}`);
  }
  if (data.pending) data = { ok: false, message: `${hopper} hasn't answered: is it running? ` +
    "The request stays queued until it does." };
  return data;
}

async function act(hopper, body, quietOk = false) {
  try {
    const answer = await ask(hopper, body);
    if (!quietOk || !answer.ok) toast(answer.message, answer.ok);
    refresh(true);
    return answer;
  } catch (e) {
    toast(e.message, false);
    return null;
  }
}

// -- routes ----------------------------------------------------------------------------------

function parse() {
  const [path, qs] = location.hash.replace(/^#/, "").split("?");
  const q = new URLSearchParams(qs || "");
  const p = (path || "/").split("/").filter(Boolean).map(decodeURIComponent);
  if (!p.length) return { page: "board" };
  if (p[0] === "activity") return { page: "activity", hopper: q.get("hopper") || "" };
  if (p[0] === "hoppers") return { page: "hoppers" };
  if (p[0] === "unprocessed") return { page: "unprocessed", hopper: q.get("hopper") || "" };
  if (p[0] === "h" && p[1] && p[2] === "j" && p[3]) return { page: "job", hopper: p[1], job: p[3] };
  if (p[0] === "h" && p[1]) return { page: "hopper", hopper: p[1] };
  return { page: "missing" };
}

const pages = {
  board: { load: () => get("/api/board"), view: boardView, every: 4000, after: drawWires },
  hoppers: { load: () => get("/api/board"), view: hoppersView, every: 5000 },
  unprocessed: {
    load: (r) => get(`/api/unprocessed${r.hopper ? "?hopper=" + enc(r.hopper) : ""}`),
    view: unprocessedView, every: 15000,
  },
  activity: {
    load: (r) => get(`/api/activity?limit=150${r.hopper ? "&hopper=" + enc(r.hopper) : ""}`),
    view: activityView, every: 6000,
  },
  hopper: { load: (r) => get(`/api/hoppers/${enc(r.hopper)}`), view: hopperView, every: 4000 },
  job: { load: loadJob, view: jobView, every: 2500 },
  missing: { load: async () => null, view: () => { titled("Nothing here");
    return `<h1>Nothing here</h1><p><a href="#/">The board</a></p>`; } },
};

async function loadJob(r) {
  const base = `/api/hoppers/${enc(r.hopper)}/jobs/${enc(r.job)}`;
  const data = await get(base);
  data.log = await get(`${base}/log?tail=${state.wholeLog ? 100000 : 300}`).catch(() => null);
  return data;
}

async function refresh(soon = false) {
  clearTimeout(state.timer);
  if (soon) { state.timer = setTimeout(() => refresh(), 400); return; }
  const route = state.route;
  const page = pages[route.page];
  let html;
  const summary = get("/api/summary").catch(() => null);
  try {
    const data = await page.load(route);
    header(await summary);
    if (route !== state.route) return;                     // moved on meanwhile
    state.data = data;
    html = page.view(data, route);
  } catch (e) {
    header(await summary);
    if (route !== state.route) return;
    titled("Can't read that");
    html = `<div class="head"><h1>Can't read that</h1></div><p>${esc(e.message)}</p>` +
      `<p><a href="#/">The board</a></p>`;
  }
  if (html !== state.last) {
    main.innerHTML = html;
    state.last = html;
  }
  if (page.after) page.after();
  const every = typeof page.every === "function" ? page.every(state.data) : page.every;
  if (every) state.timer = setTimeout(() => refresh(), document.hidden ? every * 4 : every);
}

// The bar along the top, on every page: the group's title, the count on the Unprocessed tab,
// the version (and where the group's folder is, on hover).
function header(s) {
  if (!s) return;
  state.title = s.title || "hopper";
  state.readOnly = s.read_only;
  state.hoppers = s.hoppers || [];
  document.getElementById("title").textContent = state.title;
  const where = document.getElementById("where");
  where.textContent = `hopper ${s.version}` + (s.read_only ? ", read-only" : "");
  where.title = s.root;
  const n = s.unprocessed?.files || 0;
  const count = document.getElementById("unprocessed-count");
  count.textContent = n;
  count.hidden = !n;
  count.title = n ? `${plural(n, "file")} waiting for you` : "";
}

// Which tab a page belongs to: a hopper's page and its jobs are under Hoppers.
const TAB = { board: "board", hoppers: "hoppers", hopper: "hoppers", job: "hoppers",
  activity: "activity", unprocessed: "unprocessed" };

function crumbs(...parts) {
  const trail = [`<a href="#/hoppers">Hoppers</a>`, ...parts.slice(0, -1).map(([text, href]) =>
    `<a href="${href}">${esc(text)}</a>`), esc(parts[parts.length - 1][0])];
  return `<nav class="crumbs" aria-label="Where you are">${trail.join(` <span aria-hidden="true">›</span> `)}</nav>`;
}

function go() {
  const before = state.route;
  state.route = parse();
  if (!before || before.page !== state.route.page || before.hopper !== state.route.hopper ||
      before.job !== state.route.job) {
    state.picked.clear();
    state.filter = null;
    state.wholeLog = false;
    state.last = "";
    window.scrollTo(0, 0);
  }
  for (const a of document.querySelectorAll("[data-nav]"))
    a.toggleAttribute("aria-current", a.dataset.nav === TAB[state.route.page]);
  refresh();
}

window.addEventListener("hashchange", go);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
window.addEventListener("resize", () => { if (state.route?.page === "board") drawWires(); });

// -- the board -------------------------------------------------------------------------------

function statusOf(h) {
  if (h.newer) return ["down", "newer than this web UI"];
  if (h.error) return ["down", "can't read it"];
  if (!h.heartbeat?.up) return ["down", h.heartbeat?.at ? "not running" : "never started"];
  return [h.status.replace(" ", "-"), h.status];
}

function summaryOf(b) {
  const names = Object.keys(b.hoppers);
  const up = names.filter((n) => b.hoppers[n].heartbeat?.up).length;
  const busy = names.filter((n) => b.hoppers[n].active_job).length;
  const left = names.reduce((s, n) => s + (b.hoppers[n].leftovers?.files || 0), 0);
  const summary = names.length === 0 ? "No hoppers yet" : [
    up === names.length ? `${plural(names.length, "hopper")}, all running` :
      `${up} of ${plural(names.length, "hopper")} running`,
    busy ? `${busy} busy` : "",
    left ? `${left} unprocessed` : "",
  ].filter(Boolean).join(", ");
}

function boardView(b) {
  titled("");
  const summary = summaryOf(b);
  state.edges = {};
  const lanes = b.lanes.map((lane) => laneView(lane, b.hoppers)).join("");
  return `
    <div class="head"><h1>Board</h1><p class="sub">${esc(summary)}</p></div>
    ${problemsView(b.problems)}
    ${lanes ? `<div class="lanes">${lanes}</div>` : `<div class="panel"><p class="empty">
      No hoppers found in <span class="path">${esc(b.root)}</span>. The web UI finds each
      hopper by its data folder: <span class="path">${esc(b.root)}/&lt;name&gt;/data/hopper.db</span>.
      Mount the group's folder there and start a hopper.</p></div>`}
    <section class="panel" style="margin-top:28px"><h2>Lately</h2>${activityList(b.recent || [])}
      <p style="margin-top:8px"><a href="#/activity">Everything that happened</a></p></section>`;
}

function problemsView(problems) {
  if (!problems?.length) return "";
  return `<ul class="problems">${problems.map((p) => `<li>${esc(p.message)}</li>`).join("")}</ul>`;
}

function laneView(lane, hoppers) {
  // An edge that skips a column (a hopper filing into a folder further on, beside a
  // series) runs along the bottom of the lane; its source goes last in its column.
  const depth = Object.fromEntries(lane.nodes.map((n) => [n.id, n.depth]));
  const long = (e) => depth[e.to] - depth[e.from] > 1;
  const skips = new Set(lane.edges.filter(long).map((e) => e.from));
  state.edges[lane.id] = lane.edges.map((e) => ({ ...e, bus: long(e) }));
  const order = arrange(lane.nodes, lane.edges, skips);
  const cells = lane.nodes.map((n) => {
    const place = `style="grid-column:${n.depth + 1};grid-row:${order[n.id] + 1}"`;
    if (n.type === "folder") {
      const role = { source: "arrives here", handoff: "between hoppers", library: "output" }[n.role];
      return `<div class="folder role-${n.role}" data-node="${esc(n.id)}" ${place}
        title="${esc(n.path)}"><span class="path">${esc(n.label)}</span>
        <span class="role">${role}</span></div>`;
    }
    return hopperNode(hoppers[n.name] || { name: n.name, error: "missing" }, n, place);
  }).join("");
  return `<section class="lane" data-lane="${esc(lane.id)}">
    <h2 class="lane-name">${esc(lane.name)}</h2>
    <div class="lane-scroll"><div class="lane-grid${skips.size ? " has-bus" : ""}">${cells}
      <svg class="wires" aria-hidden="true"></svg></div></div></section>`;
}

// Each node's row in its column: next to what it's wired to, so wires cross as little as
// they can (the average row of its neighbours in the column before, or for the first column
// the one after), and a hopper with a wire running along the bottom last.
function arrange(nodes, edges, skips) {
  const cols = {};
  for (const n of nodes) (cols[n.depth] = cols[n.depth] || []).push(n);
  const row = {};
  const name = (n) => n.name || n.path;
  const near = (n, links) => {
    const rs = links.filter((id) => row[id] !== undefined).map((id) => row[id]);
    return rs.length ? rs.reduce((a, b) => a + b, 0) / rs.length : 0;
  };
  const before = (n) => edges.filter((e) => e.to === n.id).map((e) => e.from);
  const after = (n) => edges.filter((e) => e.from === n.id).map((e) => e.to);
  const place = (col, links) => {
    col.sort((a, b) => skips.has(a.id) - skips.has(b.id) || near(a, links(a)) - near(b, links(b)) ||
      name(a).localeCompare(name(b)));
    col.forEach((n, i) => { row[n.id] = i; });
  };
  const depths = Object.keys(cols).map(Number).sort((a, b) => a - b);
  for (const d of depths) place(cols[d], before);
  if (depths.length > 1) place(cols[depths[0]], after);
  for (const d of depths.slice(1)) place(cols[d], before);
  return row;
}

function hopperNode(h, n, place) {
  const [cls, word] = statusOf(h);
  const job = h.active_job;
  const last = h.last_job;
  const lines = [];                                        // each one HTML, escaped here
  if (job) lines.push(esc(`${job.name}: ${job.state}`) +
    (job.started_at ? esc(` for ${since(job.started_at)}`) : "") +
    (job.progress ? esc(`, ${job.progress}`) : ""));
  else if (h.detail) lines.push(esc(h.detail));
  if (h.waiting && !job) lines.push(esc(`${plural(h.waiting, "file")} waiting`));
  if (last) lines.push(esc(last.ok === false ? `Last: ${last.name} failed` :
    `Last: ${last.name}, ${counts(last.counts)}`) + (last.finished_at ? `, ${when(last.finished_at)}` : ""));
  const unprocessed = h.leftovers?.files ? `<span class="chaff" role="link" tabindex="0"
    data-go="#/unprocessed?hopper=${enc(h.name)}" title="in ${esc(h.folders?.unprocessed)}: show them">
    ${h.leftovers.files} unprocessed</span>` : "";
  return `<a class="hopper st-${esc(cls)}" href="#/h/${enc(h.name)}" data-node="${esc(n.id)}" ${place}>
    <span class="mouth" aria-hidden="true"></span>
    <span class="body">
      <span class="name">${esc(h.name)}</span>
      <span class="state"><i class="beat ${h.heartbeat?.up ? "up" : "down"}"></i>${esc(word)}</span>
      ${lines.map((l) => `<span class="detail">${l}</span>`).join("")}
      ${unprocessed}
    </span></a>`;
}

function drawWires() {
  for (const lane of main.querySelectorAll(".lane")) {
    const grid = lane.querySelector(".lane-grid");
    const svg = lane.querySelector(".wires");
    const edges = state.edges[lane.dataset.lane] || [];
    const box = grid.getBoundingClientRect();
    svg.setAttribute("width", box.width);
    svg.setAttribute("height", box.height);
    svg.setAttribute("viewBox", `0 0 ${box.width} ${box.height}`);
    const node = (id) => grid.querySelector(`[data-node="${CSS.escape(id)}"]`);
    const paths = edges.map((e) => {
      const a = node(e.from), b = node(e.to);
      if (!a || !b) return "";
      const ra = (a.querySelector(".body") || a).getBoundingClientRect();   // out of a box
      const rb = (b.querySelector(".mouth") || b).getBoundingClientRect();  // into a funnel
      const x1 = ra.right - box.left, y1 = ra.top + ra.height / 2 - box.top;
      const x2 = rb.left - box.left - 3, y2 = rb.top + rb.height / 2 - box.top;
      const bend = Math.max(24, (x2 - x1) / 2);
      const running = (el) => el.classList.contains("st-running");
      const flowing = e.kind === "in" && running(b) || e.kind === "out" && running(a);
      let d = `M${x1},${y1} C${x1 + bend},${y1} ${x2 - bend},${y2} ${x2},${y2}`;
      if (e.bus) {                                 // round the bottom of the lane
        const r = 16, yb = box.height - 10;
        d = `M${x1},${y1} Q${x1 + r},${y1} ${x1 + r},${y1 + r} L${x1 + r},${yb - r}
          Q${x1 + r},${yb} ${x1 + 2 * r},${yb} L${x2 - 2 * r},${yb}
          Q${x2 - r},${yb} ${x2 - r},${yb - r} L${x2 - r},${y2 + r} Q${x2 - r},${y2} ${x2},${y2}`;
      }
      return `<path class="${e.kind === "inside" ? "inside" : ""}${flowing ? " flowing" : ""}"
        d="${d}" marker-end="url(#tip)"/>`;
    }).join("");
    svg.innerHTML = `<defs><marker id="tip" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7"
      markerHeight="7" orient="auto"><path d="M0,0 L8,4 L0,8z"/></marker></defs>${paths}`;
  }
}

// -- activity --------------------------------------------------------------------------------

function activityList(events, who = true) {
  if (!events.length) return `<p class="empty">Nothing has happened yet.</p>`;
  return `<ul class="events${who ? "" : " own"}">${events.map((e) => `<li>
    ${when(e.at)}
    ${who ? `<span class="who"><a href="#/h/${enc(e.hopper)}">${esc(e.hopper)}</a>${e.job ?
      ` · <a href="#/h/${enc(e.hopper)}/j/${enc(e.job)}">${esc(e.job)}</a>` : ""}</span>` : ""}
    <span class="what"><b>${esc(e.event)}</b>${e.detail ? ": " + esc(e.detail) : ""}</span>
  </li>`).join("")}</ul>`;
}

function activityView(d, r) {
  titled("Activity");
  const names = [...new Set(d.events.map((e) => e.hopper))].sort();
  if (r.hopper && !names.includes(r.hopper)) names.push(r.hopper);
  return `<div class="head"><h1>Activity</h1>
    <label class="sub">Show <select id="who">
      <option value="">every hopper</option>
      ${names.map((n) => `<option ${n === r.hopper ? "selected" : ""}>${esc(n)}</option>`).join("")}
    </select></label></div>
    <section class="panel">${activityList(d.events)}</section>`;
}

document.addEventListener("change", (ev) => {
  if (ev.target.id === "who") location.hash = "#/activity" + (ev.target.value ? "?hopper=" + enc(ev.target.value) : "");
});

// -- the hoppers ------------------------------------------------------------------------------

function hoppersView(b) {
  titled("Hoppers");
  const names = Object.keys(b.hoppers).sort();
  const rows = names.map((name) => {
    const h = b.hoppers[name];
    const [cls, word] = statusOf(h);
    const job = h.active_job, last = h.last_job;
    const doing = job ? `<a href="#/h/${enc(name)}/j/${enc(job.name)}">${esc(job.name)}</a>
        ${esc(job.state)}${job.started_at ? esc(` for ${since(job.started_at)}`) : ""}
        ${job.progress ? `<span class="was">${esc(job.progress)}</span>` : ""}` :
      esc(h.detail || "");
    const lastText = last ? `<a href="#/h/${enc(name)}/j/${enc(last.name)}">${esc(last.name)}</a>
        ${last.finished_at ? when(last.finished_at) : ""}
        <span class="was">${esc(last.ok === false ? "failed" : counts(last.counts))}</span>` : "";
    const left = h.leftovers?.files || 0;
    return `<tr>
      <td><a class="strong" href="#/h/${enc(name)}">${esc(name)}</a></td>
      <td><span class="state st-${esc(cls)}"><i class="beat ${h.heartbeat?.up ? "up" : "down"}"></i>${esc(word)}</span></td>
      <td>${doing}</td>
      <td class="num">${h.error ? "" : h.waiting || ""}</td>
      <td>${lastText}</td>
      <td class="num">${left ? `<a href="#/unprocessed?hopper=${enc(name)}">${left}</a>` : ""}</td>
      <td class="path">${h.folders ? `${esc(short(h.folders.input))} <span class="muted">→</span>
        ${esc(short(h.folders.output))}` : ""}</td></tr>`;
  }).join("");
  return `
    <div class="head"><h1>Hoppers</h1><p class="sub">${esc(summaryOf(b))}</p></div>
    ${problemsView(b.problems)}
    <section class="panel">${names.length ? `<div class="table-wrap"><table class="hoppers">
      <thead><tr><th>Hopper</th><th>Status</th><th>Doing</th><th class="num">Waiting</th>
        <th>Last job</th><th class="num">Unprocessed</th><th>Reads from → files into</th></tr></thead>
      <tbody>${rows}</tbody></table></div>` :
      `<p class="empty">No hoppers yet: none has a data folder in
        <span class="path">${esc(b.root)}</span>.</p>`}</section>`;
}

// -- unprocessed: every file waiting for you --------------------------------------------------

function unprocessedView(d, r) {
  titled("Unprocessed");
  const shown = d.hoppers.filter((h) => h.jobs.length || h.error);
  const files = d.hoppers.reduce((s, h) => s + (h.leftovers?.files || 0), 0);
  const jobs = d.hoppers.reduce((s, h) => s + (h.leftovers?.jobs || 0), 0);
  const names = [...new Set([...state.hoppers, ...d.hoppers.map((h) => h.name)])].sort();
  const pick = `<label class="sub">Show <select id="unprocessed-who">
      <option value="">every hopper</option>
      ${names.map((n) => `<option ${n === r.hopper ? "selected" : ""}>${esc(n)}</option>`).join("")}
    </select></label>`;
  const copyButton = (path, label = "Copy path") => path ?
    `<button class="btn quiet small" data-copy="${esc(path)}" title="${esc(path)}">${label}</button>` : "";
  const fileRow = (f, made) => `<tr>
      <td class="path">${esc(made ? "_extras/" + f.path : f.path)}
        ${f.reverted ? `<span class="was">reverted from ${esc(f.reverted_from || "the library")}</span>` : ""}</td>
      <td>${esc(f.reason || "")}${made ? `<span class="was">made by the module, not placed</span>` : ""}</td>
      <td class="num">${copyButton(f.location)}</td></tr>`;
  const sections = shown.map((h) => `<section class="panel unprocessed">
      <h2><a href="#/h/${enc(h.name)}">${esc(h.name)}</a>
        ${h.leftovers ? `<span class="muted count-note">${plural(h.leftovers.files, "file")}</span>` : ""}</h2>
      ${h.error ? `<p class="empty">Can't read it: ${esc(h.error)}</p>` : ""}
      ${h.jobs.map((j) => `<div class="job-left">
        <h3><a href="#/h/${enc(h.name)}/j/${enc(j.name)}">${esc(j.name)}</a>
          <span class="muted">${j.finished_at ? when(j.finished_at) : ""}</span>
          ${copyButton(j.folder, "Copy folder path")}</h3>
        <div class="table-wrap"><table><thead><tr><th>File, as it arrived</th><th>Why it was left</th>
          <th></th></tr></thead><tbody>
          ${j.files.map((f) => fileRow(f, false)).join("")}${(j.extras || []).map((x) => fileRow(x, true)).join("")}
        </tbody></table></div></div>`).join("")}
    </section>`).join("");
  return `
    <div class="head"><h1>Unprocessed</h1>
      <p class="sub">${files ? `${plural(files, "file")} from ${plural(jobs, "job")}, waiting for you` :
        "Nothing waiting for you"}</p>${pick}</div>
    ${sections || `<section class="panel"><p class="empty">${r.hopper ? `Nothing unprocessed from ${esc(r.hopper)}` :
      "Nothing unprocessed"}: every job placed all it took, or you've sorted what it left.
      Files you move out of the unprocessed folder by hand drop off this list within a few minutes.</p></section>`}`;
}

document.addEventListener("change", (ev) => {
  if (ev.target.id === "unprocessed-who")
    location.hash = "#/unprocessed" + (ev.target.value ? "?hopper=" + enc(ev.target.value) : "");
});

// -- a hopper --------------------------------------------------------------------------------

function jobsTable(jobs, hopper, dry) {
  if (!jobs.length) return `<p class="empty">${dry ? "No dry runs yet. A dry run shows what " +
    "the process would do with a folder, and places nothing." : "No jobs yet."}</p>`;
  return `<div class="table-wrap"><table><thead><tr><th>${dry ? "Dry run" : "Job"}</th>
    <th>State</th><th>Finished</th><th>What happened</th></tr></thead><tbody>
    ${jobs.map((j) => `<tr>
      <td><a href="#/h/${enc(hopper)}/j/${enc(j.name)}">${esc(j.name)}</a></td>
      <td><span class="tag s-${esc(j.state)}">${esc(j.state)}</span></td>
      <td>${j.finished_at ? when(j.finished_at) : ""}</td>
      <td>${j.finished ? esc(counts(j.counts)) : esc([j.started_at ? `for ${since(j.started_at)}` : "",
        j.progress].filter(Boolean).join(", "))}${j.ok === false && j.reason ?
        `<span class="was">${esc(j.reason)}</span>` : ""}</td></tr>`).join("")}
    </tbody></table></div>`;
}

function hopperView(d, r) {
  const h = d.status;
  state.readOnly = d.read_only;
  titled(h.name);
  const [, word] = statusOf(h);
  const ro = d.read_only;
  const job = h.active_job;
  const proc = (h.process || ["."]).join(" ");
  const actions = ro ? "" : `<div class="actions">
    <button class="btn go" data-do="start" ${job || !h.waiting ? "disabled" : ""}
      title="Start a job with what's waiting, without waiting for the folder to be quiet">Start now</button>
    ${h.paused ? `<button class="btn" data-do="resume">Resume</button>` :
      `<button class="btn" data-do="pause">Pause</button>`}
    ${job ? `<button class="btn danger" data-do="stop" data-job="${esc(job.name)}">Stop ${esc(job.name)}</button>` : ""}
    <button class="btn quiet" data-do="dry">Dry run…</button>
    <button class="btn quiet" data-do="reset">Reset…</button></div>`;
  const links = [
    d.upstream.length ? `fed by ${d.upstream.map((n) => `<a href="#/h/${enc(n)}">${esc(n)}</a>`).join(", ")}` : "",
    d.downstream.length ? `feeds ${d.downstream.map((n) => `<a href="#/h/${enc(n)}">${esc(n)}</a>`).join(", ")}` : "",
  ].filter(Boolean).join(", ");
  const waiting = d.waiting.files;
  const left = d.unprocessed.jobs;
  return `
    ${crumbs([h.name])}
    <div class="head"><h1>${esc(h.name)}</h1>
      <p class="sub"><i class="beat ${h.heartbeat.up ? "up" : "down"}" style="display:inline-block"></i>
        ${esc(word)}${h.detail ? ": " + esc(h.detail) : ""}${links ? `; ${links}` : ""}</p></div>
    ${actions}
    <div class="cols" style="margin-top:20px">
      <div class="stack">
        ${job ? `<section class="panel"><h2>Running</h2>
          <p><a href="#/h/${enc(h.name)}/j/${enc(job.name)}">${esc(job.name)}</a>
          <span class="tag s-${esc(job.state)}">${esc(job.state)}</span></p>
          <p class="muted">${job.started_at ? `for ${esc(since(job.started_at))}` : ""}${
            job.progress ? esc(`, ${job.progress}`) : ""}</p></section>` : ""}
        <section class="panel"><h2>Waiting</h2>${waiting.length ? `<ul class="list">
          ${waiting.slice(0, 40).map((f) => `<li><span class="path">${esc(f.path)}</span>
            <span class="muted">${size(f.size)}</span></li>`).join("")}
          ${waiting.length > 40 ? `<li class="muted">and ${waiting.length - 40} more</li>` : ""}</ul>` :
          `<p class="empty">Nothing waiting. New files in <span class="path">${esc(short(h.folders.input))}</span>
           go into the next job once the folder has been quiet for a while.</p>`}</section>
        <section class="panel"><h2>Unprocessed</h2>${left.length ? left.map((j) => `
          <div style="margin-bottom:12px"><p><a href="#/h/${enc(h.name)}/j/${enc(j.name)}">${esc(j.name)}</a>
            <span class="muted">${plural(j.files.length, "file")} in</span>
            <span class="path">${esc(short(j.folder))}</span></p>
            <ul class="list" style="margin-top:4px">${j.files.slice(0, 6).map((f) => `<li>
              <span class="path">${esc(f.path)}</span><span class="was">${esc(f.reason)}</span></li>`).join("")}
              ${j.files.length > 6 ? `<li class="muted">and ${j.files.length - 6} more</li>` : ""}</ul></div>`).join("") +
          `<p><a href="#/unprocessed?hopper=${enc(h.name)}">All of them, with their paths</a></p>` :
          `<p class="empty">Nothing unprocessed: every job placed all it took, or you've sorted what it left.</p>`}</section>
        <section class="panel"><h2>Set up with</h2><dl class="kv">
          <dt>Input</dt><dd class="path">${esc(h.folders.input)}</dd>
          <dt>Output</dt><dd class="path">${esc(h.folders.output)}</dd>
          <dt>Unprocessed</dt><dd class="path">${esc(h.folders.unprocessed)}</dd>
          <dt>Process</dt><dd><code>${esc(proc)}</code></dd>
          <dt>Postprocess</dt><dd><code>${esc((h.postprocess || ["*"]).join(" "))}</code></dd>
          <dt>Version</dt><dd>${esc(h.version || "")}</dd></dl></section>
      </div>
      <div class="stack">
        <section class="panel"><h2>Jobs</h2>${jobsTable(d.jobs.jobs, h.name, false)}</section>
        <section class="panel"><h2>Dry runs</h2>${jobsTable(d.dry_runs.jobs, h.name, true)}</section>
      </div>
    </div>`;
}

// -- a job -----------------------------------------------------------------------------------

const REVERTABLE = { file: ["processed", "consumed"], extra: ["processed"] };
const NOWHERE = { consumed: "made into something else", trashed: "thrown away by cleanup",
  cleared: "taken out by hand", retried: "sent through again", lost: "nowhere: no copy was left" };

function jobView(d, r) {
  const j = d.job;
  state.readOnly = d.read_only;
  titled(j.name);
  const active = !j.finished;
  const ro = d.read_only;
  const dry = j.kind === "dry";
  const all = [...j.files.map((f) => ({ ...f, kind: "file" })),
               ...j.extras.map((x) => ({ ...x, kind: "extra" }))];
  const tally = {};
  for (const f of all) {
    const k = f.kind === "extra" ? "extra " + f.outcome : (f.outcome || "in the job");
    tally[k] = (tally[k] || 0) + 1;
  }
  const outcomeOf = (k) => k.replace(/^extra /, "");
  const bar = all.length ? `<div class="yield" role="img" aria-label="${esc(counts(tally))}">
    ${Object.entries(tally).map(([k, n]) => `<span class="o-${esc(outcomeOf(k))}"
      style="width:${(100 * n) / all.length}%" title="${n} ${esc(k)}"></span>`).join("")}</div>
    <div class="legend">${Object.entries(tally).map(([k, n]) => `<button data-filter="${esc(k)}"
      aria-pressed="${state.filter === k}" class="o-${esc(outcomeOf(k))}"><i></i>${n} ${esc(k)}</button>`).join("")}</div>` : "";
  const canRevert = !ro && !dry && j.finished;
  const revertable = all.filter((f) => REVERTABLE[f.kind].includes(f.outcome));
  const leftovers = j.files.filter((f) => f.outcome === "unprocessed").length;
  const actions = ro ? "" : `<div class="actions">
    ${active ? `<button class="btn danger" data-do="stop" data-job="${esc(j.name)}">Stop</button>` : ""}
    ${canRevert && revertable.length ? `<button class="btn" data-do="revert-all">Revert job…</button>` : ""}
    ${!dry && j.finished && leftovers ? `<button class="btn" data-do="retry">Retry ${leftovers} unprocessed</button>` : ""}
    ${!dry && j.finished ? `<button class="btn quiet" data-do="post">Run postprocess again</button>` : ""}</div>`;
  const command = [j.process_script, ...(j.process_args || [])].filter(Boolean).join(" ");
  const facts = `<dl class="kv">
    <dt>Ran</dt><dd><code>${esc(command || "nothing")}</code>${j.attempt > 1 ? ` (attempt ${j.attempt})` : ""}</dd>
    ${dry ? `<dt>Over</dt><dd class="path">${esc(j.source)}</dd>` : ""}
    <dt>Started</dt><dd>${when(j.started_at || j.created_at)}</dd>
    ${j.finished_at ? `<dt>Finished</dt><dd>${when(j.finished_at)}</dd>` :
      `<dt>Progress</dt><dd>${esc(j.progress || j.state)}</dd>`}
    ${j.exit_code != null ? `<dt>Exit code</dt><dd>${j.exit_code}</dd>` : ""}
    ${j.reason ? `<dt>Why</dt><dd>${esc(j.reason)}</dd>` : ""}</dl>`;
  const rows = dry ? reportTable(d.report) : changesTable(all, d, canRevert);
  const pickedFiles = [...state.picked];
  const picker = canRevert && pickedFiles.length ? `<div class="picked">
    <span>${plural(pickedFiles.length, "file")} picked</span>
    <button class="btn" data-do="revert-picked">Revert ${pickedFiles.length === 1 ? "it" : "them"}…</button>
    <button class="btn quiet" data-do="unpick">Clear</button></div>` : "";
  const posts = j.post_runs.length ? `<section class="panel"><h2>Postprocess</h2><table><tbody>
    ${j.post_runs.map((p) => `<tr><td><code>${esc(p.script)}</code></td>
      <td>${p.exit_code === 0 ? "done" : p.exit_code == null ? esc(p.reason || "running") :
        `<span class="tag s-failed">exit ${p.exit_code}</span>`}</td>
      <td>${esc(p.reason || "")}</td>
      <td>${when(p.finished_at || p.started_at)}</td></tr>`).join("")}</tbody></table></section>` : "";
  const log = d.log;
  return `
    ${crumbs([d.hopper.name, `#/h/${enc(d.hopper.name)}`], [j.name])}
    <div class="head"><h1>${esc(j.name)}</h1>
      <span class="tag s-${esc(j.state)}">${esc(j.state)}</span>
      <p class="sub">${esc(j.finished ? counts(j.counts) : plural(all.length, "file"))}</p></div>
    ${actions}
    <div class="stack" style="margin-top:20px">
      <section class="panel">${facts}</section>
      <section class="panel"><h2>${dry ? "What it would do" : active ? "What it took" : "What it did"}</h2>${bar}${rows}${picker}</section>
      ${posts}
      <section class="panel"><h2>Log</h2>${log && log.lines.length ? `<pre class="log">${
        log.lines.map((l) => l.startsWith("== ") ? `<span class="hop">${esc(l)}</span>` : esc(l)).join("\n")}</pre>
        <p style="margin-top:8px"><button class="btn quiet" data-do="whole-log">${state.wholeLog ?
          "Show the end only" : "Show the whole log"}</button>
        <span class="muted path">${esc(log.path)}</span></p>` : `<p class="empty">Nothing logged.</p>`}</section>
      <section class="panel"><h2>History</h2>${activityList(d.history, false)}</section>
    </div>`;
}

function where(f, d) {
  if (f.outcome === "processed" || f.outcome === "duplicate")
    return { text: f.final_path, title: f.location, folder: short(d.hopper.output) };
  if (f.outcome === "unprocessed" && f.final_path)
    return { text: f.final_path, title: f.location, folder: short(d.hopper.unprocessed) };
  if (f.outcome === "reverting") return { text: f.final_path, folder: "moving to " + short(d.hopper.unprocessed) };
  return null;
}

function trailLinks(t) {
  if (!t) return "";
  const from = (t.from || []).map((s) => `<a href="#/h/${enc(s.hopper)}/j/${enc(s.job)}"
    title="placed by ${esc(s.hopper)} as ${esc(s.final_path)}">from ${esc(s.job)}</a>`);
  const to = (t.to || []).map((s) => `<a href="#/h/${enc(s.hopper)}/j/${enc(s.job)}"
    title="${esc(s.outcome)}: ${esc(s.final_path || "")}">taken by ${esc(s.job)}</a>`);
  return [...from, ...to].join("");
}

function changesTable(all, d, canRevert) {
  const shown = all.filter((f) => !state.filter ||
    (f.kind === "extra" ? "extra " + f.outcome : f.outcome || "in the job") === state.filter);
  if (!all.length) return `<p class="empty">This job had no files.</p>`;
  const trail = d.trail || { files: {}, extras: {} };
  return `<div class="table-wrap"><table><thead><tr>${canRevert ? "<th></th>" : ""}
    <th>Outcome</th><th>Arrived as</th><th>Now</th><th>Why</th><th></th></tr></thead><tbody>
    ${shown.map((f) => {
      const key = `${f.kind}:${f.path}`;
      const can = canRevert && REVERTABLE[f.kind].includes(f.outcome);
      const w = where(f, d);
      const t = f.kind === "file" ? trail.files[f.path] : trail.extras[f.path];
      return `<tr class="${state.picked.has(key) ? "sel" : ""}">
        ${canRevert ? `<td class="pick">${can ? `<input type="checkbox" data-pick="${esc(key)}"
          aria-label="pick ${esc(f.path)}" ${state.picked.has(key) ? "checked" : ""}>` : ""}</td>` : ""}
        <td><span class="tag o-${esc(f.outcome)}">${esc(f.kind === "extra" ? "made, " + f.outcome : f.outcome || "in the job")}</span></td>
        <td class="path">${f.kind === "extra" ? `<span class="muted">made by the module</span>` : esc(f.path)}
          ${f.size != null ? `<span class="was">${size(f.size)}</span>` : ""}</td>
        <td class="path" ${w?.title ? `title="${esc(w.title)}"` : ""}>${w ? `${esc(w.text)}
          <span class="was">in ${esc(w.folder)}</span>` : `<span class="muted">${esc(NOWHERE[f.outcome] || (f.outcome ? "nowhere" : "in the job folder"))}</span>`}</td>
        <td>${esc(f.reason || "")}${f.removed ? `<span class="was">original deleted ${when(f.removed)}</span>` : ""}</td>
        <td class="trail">${trailLinks(t)}<a href="#" data-follow="${esc(f.path)}" data-kind="${f.kind}">follow</a></td>
      </tr>`;
    }).join("")}</tbody></table></div>`;
}

function reportTable(report) {
  const rows = report?.rows || [];
  if (!rows.length) return `<p class="empty">No report yet.</p>`;
  return `<div class="table-wrap"><table><thead><tr><th>Would be</th><th>From</th><th>To</th>
    <th>Note</th></tr></thead><tbody>${rows.map((r) => `<tr>
      <td><span class="tag o-${esc(r.status === "process" ? "processed" : r.status)}">${esc(r.status)}</span></td>
      <td class="path">${esc(r.from)}</td><td class="path">${esc(r.to)}</td>
      <td>${esc(r.note)}</td></tr>`).join("")}</tbody></table></div>`;
}

pages.job.every = (d) => (d && d.job && !d.job.finished ? 2000 : 15000);

// -- dialogs ----------------------------------------------------------------------------------

function openDialog(html) {
  dialog.innerHTML = html;
  if (!dialog.open) dialog.showModal();
  const first = dialog.querySelector("[autofocus], input, button.go, button");
  if (first) first.focus();
}

function closeDialog() { if (dialog.open) dialog.close(); }

dialog.addEventListener("click", (ev) => {
  if (ev.target === dialog || ev.target.closest("[data-close]")) closeDialog();
});

function confirmDialog(title, text, label, danger = false) {
  return new Promise((resolve) => {
    openDialog(`<h2>${esc(title)}</h2><p>${text}</p><footer>
      <button class="btn quiet" data-close>Cancel</button>
      <button class="btn ${danger ? "danger" : "go"}" id="ok">${esc(label)}</button></footer>`);
    dialog.querySelector("#ok").onclick = () => { closeDialog(); resolve(true); };
    dialog.onclose = () => resolve(false);
  });
}

async function revertDialog(all) {
  const r = state.route;
  const body = { action: "revert", job: r.job, check: true };
  if (!all) {
    body.files = [...state.picked].filter((k) => k.startsWith("file:")).map((k) => k.slice(5));
    body.extras = [...state.picked].filter((k) => k.startsWith("extra:")).map((k) => k.slice(6));
  }
  openDialog(`<h2>Revert ${esc(r.job)}</h2><p class="muted">Checking what's still where the job put it…</p>`);
  let plan;
  try { plan = await ask(r.hopper, body, 10); } catch (e) { closeDialog(); toast(e.message, false); return; }
  const steps = plan.plan || [];
  const go = steps.filter((s) => s.action === "revert");
  const stuck = steps.filter((s) => s.action === "stuck");
  const skip = steps.filter((s) => s.action === "skip");
  const how = { moved: "", fresh: " (a fresh copy of the original: the module had changed its copy)",
    changed: " (the module's changed copy: the original has gone)" };
  const list = (items, fmt) => `<ul class="list">${items.map(fmt).join("")}</ul>`;
  openDialog(`<h2>Revert ${esc(r.job)}</h2>
    <p>${go.length ? `${plural(go.length, "file")} will leave the output folder and wait, as they arrived,
      in <span class="path">${esc(short(state.data.hopper.unprocessed))}/${esc((go[0].to || "").split("/")[0])}</span>.
      Nothing else changes: the input folder isn't touched, and <em>Retry</em> sends them through again.` :
      esc(plan.message)}</p>
    <div class="plan">
      ${go.length ? `<h3>Will be reverted</h3>${list(go, (s) => `<li><span class="path">${esc(s.library || s.path)}</span>
        <span class="was">→ ${esc(s.to)}${how[s.how] || ""}</span></li>`)}` : ""}
      ${stuck.length ? `<h3>Can't be</h3>${list(stuck, (s) => `<li><span class="path">${esc(s.library || s.path)}</span>
        <span class="was">${esc(s.why)}</span></li>`)}` : ""}
      ${skip.length ? `<h3>Nothing to revert</h3>${list(skip, (s) => `<li><span class="path">${esc(s.path)}</span>
        <span class="was">${esc(s.why)}</span></li>`)}` : ""}
    </div>
    <footer><button class="btn quiet" data-close>Cancel</button>
      ${go.length ? `<button class="btn go" id="ok">Revert ${plural(go.length, "file")}</button>` : ""}</footer>`);
  const ok = dialog.querySelector("#ok");
  if (!ok) return;
  ok.onclick = async () => {
    ok.disabled = true;
    ok.textContent = "Reverting…";
    const files = all ? {} : { files: body.files, extras: body.extras };
    const answer = await act(r.hopper, { action: "revert", job: r.job, ...files });
    closeDialog();
    if (answer?.ok) state.picked.clear();
  };
}

function dryRunDialog(h) {
  openDialog(`<h2>Dry run</h2><p>Runs the process over a folder in a job folder of its own and
    reports what each file would become. Nothing is placed, and the folder is only read.</p>
    <form id="dry" style="margin-top:12px">
      <label><span>What runs, as in HOPPER_PROCESS (empty: as set up)</span>
        <input type="text" name="process" placeholder="${esc((h.process || ["."]).join(" "))}"></label>
      <label><span>Over which folder (empty: the input folder)</span>
        <input type="text" name="source" placeholder="${esc(h.folders.input)}"></label>
      <label><span>At most this many files (whole releases)</span>
        <input type="number" name="limit" min="1" placeholder="all"></label>
      <footer><button type="button" class="btn quiet" data-close>Cancel</button>
        <button class="btn go">Start the dry run</button></footer></form>`);
  dialog.querySelector("#dry").onsubmit = async (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    const body = { action: "dry_run" };
    if (f.get("process").trim()) body.process = f.get("process").trim();
    if (f.get("source").trim()) body.source = f.get("source").trim();
    if (f.get("limit")) body.limit = parseInt(f.get("limit"), 10);
    closeDialog();
    const answer = await act(h.name, body);
    if (answer?.ok && answer.job) location.hash = `#/h/${enc(h.name)}/j/${enc(answer.job)}`;
  };
}

function resetDialog(h) {
  openDialog(`<h2>Reset ${esc(h.name)}</h2><form id="reset">
    <label class="choice"><input type="radio" name="mode" value="now" checked>
      <b>Everything there now counts as seen</b>
      <span></span><span class="muted">What's in ${esc(short(h.folders.input))} now won't be processed,
      including what's waiting. Only new arrivals will.</span></label>
    <label class="choice"><input type="radio" name="mode" value="all">
      <b>Everything there is new</b>
      <span></span><span class="muted">The hopper forgets what it has seen, and processes everything in
      ${esc(short(h.folders.input))} once the folder is quiet, again if it was before.</span></label>
    <footer><button type="button" class="btn quiet" data-close>Cancel</button>
      <button class="btn danger">Reset</button></footer></form>`);
  dialog.querySelector("#reset").onsubmit = (ev) => {
    ev.preventDefault();
    const mode = new FormData(ev.target).get("mode");
    closeDialog();
    act(h.name, { action: "reset", mode });
  };
}

async function followDialog(path, kind) {
  const r = state.route;
  openDialog(`<h2>Following ${esc(path.split("/").pop())}</h2><p class="muted">Looking through the group…</p>`);
  let d;
  try {
    d = await get(`/api/hoppers/${enc(r.hopper)}/follow?job=${enc(r.job)}&path=${enc(path)}&kind=${enc(kind)}`);
  } catch (e) { closeDialog(); toast(e.message, false); return; }
  const steps = d.steps.map((s, i) => `<li style="padding:8px 0;border-bottom:1px solid var(--line)">
    <p><b>${esc(s.hopper)}</b>, <a href="#/h/${enc(s.hopper)}/j/${enc(s.job)}" data-close>${esc(s.job)}</a>
      <span class="tag o-${esc(s.outcome)}">${esc(s.outcome || "")}</span></p>
    <p class="path">${s.kind === "extra" ? "made by the module" : esc(s.path)}
      ${s.final_path ? ` → ${esc(s.final_path)}` : ""}</p>
    ${s.reason ? `<p class="muted">${esc(s.reason)}</p>` : ""}
    ${i === 0 && s.kind === "file" ? `<p class="muted">arrived in <span class="path">${esc(s.folders.input)}</span></p>` : ""}
  </li>`).join("");
  openDialog(`<h2>Following ${esc(path.split("/").pop())}</h2>
    <p class="muted">Each hopper it went through, matched by where it was placed and its inode.</p>
    <ol class="list plan" style="padding-left:0;list-style:none">${steps}</ol>
    <footer><button class="btn quiet" data-close>Close</button></footer>`);
}

// -- clicks -----------------------------------------------------------------------------------

document.addEventListener("click", (ev) => {
  const go = ev.target.closest("[data-go]");                // inside a hopper's box (a link)
  if (go) { ev.preventDefault(); location.hash = go.dataset.go; return; }
  const c = ev.target.closest("[data-copy]");
  if (c) { ev.preventDefault(); copy(c.dataset.copy); }
});

document.addEventListener("keydown", (ev) => {
  const go = ev.target.closest?.("[data-go]");
  if (go && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); location.hash = go.dataset.go; }
});

document.addEventListener("click", async (ev) => {
  const t = ev.target.closest("[data-do], [data-filter], [data-follow]");
  if (!t) return;
  const r = state.route;
  if (t.dataset.filter !== undefined) {
    state.filter = state.filter === t.dataset.filter ? null : t.dataset.filter;
    state.last = "";
    main.innerHTML = state.last = pages.job.view(state.data, r);
    return;
  }
  if (t.dataset.follow !== undefined) {
    ev.preventDefault();
    followDialog(t.dataset.follow, t.dataset.kind);
    return;
  }
  const h = state.data?.status;
  switch (t.dataset.do) {
    case "start": act(r.hopper, { action: "start" }); break;
    case "pause": act(r.hopper, { action: "pause" }); break;
    case "resume": act(r.hopper, { action: "resume" }); break;
    case "stop":
      if (await confirmDialog(`Stop ${t.dataset.job}?`, "Its script is stopped and nothing it did " +
          "is placed: every file goes to the unprocessed folder, as it arrived.", "Stop it", true))
        act(r.hopper, { action: "stop", job: t.dataset.job });
      break;
    case "dry": dryRunDialog(h); break;
    case "reset": resetDialog(h); break;
    case "revert-all": revertDialog(true); break;
    case "revert-picked": revertDialog(false); break;
    case "unpick": state.picked.clear(); rerender(); break;
    case "retry":
      if (await confirmDialog(`Retry ${r.job}'s unprocessed files?`, "Each goes through again: from its " +
          "original if that's still in the input folder, else its raw copy is put back where it " +
          "arrived (never over a file that has taken its name since).", "Retry"))
        act(r.hopper, { action: "retry", job: r.job });
      break;
    case "post":
      if (await confirmDialog(`Run ${r.job}'s postprocess again?`, "Every step runs again, " +
          "including <b>delete</b> and <b>cleanup</b> if the hopper has them.", "Run it"))
        act(r.hopper, { action: "post", job: r.job });
      break;
    case "whole-log": state.wholeLog = !state.wholeLog; refresh(); break;
  }
});

document.addEventListener("change", (ev) => {
  const key = ev.target.dataset?.pick;
  if (!key) return;
  if (ev.target.checked) state.picked.add(key); else state.picked.delete(key);
  rerender();
});

function rerender() {
  const page = pages[state.route.page];
  if (!state.data) return;
  const html = page.view(state.data, state.route);
  if (html !== state.last) { main.innerHTML = html; state.last = html; }
  if (page.after) page.after();
}

go();

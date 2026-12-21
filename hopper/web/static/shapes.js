/* The board's shapes, for hopper's web UI: the same hoppers, folders and lines as
   hopper-yard's board (its HopperNode, FolderNode and DrainEdge), drawn here as SVG
   from a lane of the group, by a fixed rule: nothing is placed by hand.

   hopper-yard draws a stack from the outside (its compose file, the plan); this draws
   the group from the inside (what each hopper's database says), so it adds what only
   the hoppers know: what each one is doing, as loops on the shapes, and a tally under
   each folder's name.

     a hopper     a funnel (its input folder) narrowing into a shaft (its output), a
                  side pipe off it (what it sets aside), one piece of steel or grain;
                  its processor a sleeve on the shaft with its name, green, or red
                  when its inputs become something new (its hopper.toml's consumes);
                  none for hopper's own move, copy and none; its steps as bands where
                  they act: delete a red ring on the bell, cleanup a red ring on the
                  side pipe, the rest at the outlet end (notify white); paused, a white
                  lid over the funnel's mouth
     a folder     a bowl that grows a pipe out of each side a line joins: a source is
                  a bowl with a pipe out (a spigot on top), a sink one with a pipe in,
                  a hand-off a straight pipe; striped when it's hopper's own folder
                  between hoppers (in a hidden folder)
     lines        the files' main way thick steel; what's set aside thin amber, from
                  the side pipe down and forward into the unprocessed folder, which sits
                  in the column of the folder the hopper fills

   The loops say what's happening, not how much: a flask fills while files arrive and
   settle, drains while a hopper stages its job from it, a hand-off pipe fills along
   the flow or empties out of its far end, a sleeve streams while its processor runs, an
   output fills from the moment a job starts placing until a few seconds after it's done
   (placing is often quicker than the page looks). A still board is an idle group.

   Laid out left to right ("along" a lane, and "across" it); top to bottom is the same
   drawing turned (transposed), the text and the liquid kept upright, so a source is an
   upturned flask pouring down. Kept in step with hopper-yard's nodes by hand. */
"use strict";

const Board = (() => {
  const PIPE = 18, SIDE = 6, SIDE_X = 112, FUNNEL = 34, LEN = 160, BOWL = 30, REACH = 55;
  const SLEEVE = "#3a8a4f", CONSUMES = "#c53030";       // red: what goes in doesn't come out
  const STEPS = { cleanup: "#c53030", delete: "#c53030", notify: "#f4f6f8", jellyfin: "#805ad5",
    webhook: "#2c7a7b" };          // jellyfin and webhook: postprocessors of their own, by name
  const HOLD = 8;                  // seconds an output keeps filling after its job is done
  // Between columns (along) and rows (across); where the first sits, leaving room for
  // the names (above the shapes across, beside them down); room after the last.
  const SPACING = { h: { along: 210, across: 145 }, v: { along: 180, across: 230 } };
  const FIRST = { h: { along: 100, across: 92 }, v: { along: 78, across: 200 } };
  const LAST = { h: { along: 90, across: 60 }, v: { along: 70, across: 70 } };

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  // A folder's short name, as the group names its lanes' folders (group._label).
  const label = (path) => {
    const parts = path.split("/").filter(Boolean);
    if (parts.length >= 3 && parts[0].startsWith("volume")) return parts.slice(1).join("/");
    return parts.length > 2 ? parts.slice(-2).join("/") : path;
  };
  const word = (step) => step.name || "";                // a step, as view.postprocess gives it

  // A hue from a step's name, for steps without a colour of their own (FNV-1a).
  function fromName(name) {
    let hash = 2166136261;
    for (const ch of name) { hash ^= ch.codePointAt(0); hash = Math.imul(hash, 16777619); }
    let hue = (hash >>> 0) % 360;
    if (hue >= 185 && hue <= 235) hue += 70;           // not the shaft's steel blue
    if (hue >= 40 && hue <= 60) hue += 30;             // nor the grain's yellow
    return `hsl(${hue % 360} 42% 40%)`;
  }
  const stepColour = (step) => STEPS[word(step)] || fromName(word(step));

  // The gradients and patterns every lane uses: put once on the page.
  function defs() {
    const stops = (list) => list.map(([o, c]) => `<stop offset="${o}" stop-color="${c}"/>`).join("");
    const STEEL = [["0%", "#2f4a63"], ["20%", "#8eaac4"], ["45%", "#58799b"], ["100%", "#2a4157"]];
    const GRAIN = [["0%", "#8a6106"], ["20%", "#f7d778"], ["45%", "#e3ae2b"], ["100%", "#7a5604"]];
    const shine = `<stop offset="0%" stop-color="#000" stop-opacity=".35"/><stop offset="20%" stop-color="#fff" stop-opacity=".45"/>`
      + `<stop offset="45%" stop-color="#fff" stop-opacity=".05"/><stop offset="100%" stop-color="#000" stop-opacity=".45"/>`;
    return `<svg class="board-defs" width="0" height="0" aria-hidden="true"><defs>
      <linearGradient id="b-pipe" x1="0" y1="0" x2="0" y2="1">${stops([["0%", "#9aabbb"], ["22%", "#fff"], ["55%", "#e3e9ef"], ["100%", "#94a5b6"]])}</linearGradient>
      <linearGradient id="b-pipe-hidden" x1="0" y1="0" x2="0" y2="1">${stops([["0%", "#8aa3bd"], ["22%", "#f4f8fc"], ["55%", "#d3e0ee"], ["100%", "#86a0ba"]])}</linearGradient>
      <radialGradient id="b-bulb" cx=".36" cy=".32" r=".75">${stops([["0%", "#fff"], ["45%", "#dde4eb"], ["100%", "#8697a9"]])}</radialGradient>
      <linearGradient id="b-metal" x1="0" y1="0" x2="0" y2="1">${stops([["0%", "#6a7a8a"], ["35%", "#a9b6c3"], ["100%", "#46535f"]])}</linearGradient>
      <linearGradient id="b-steel" x1="0" y1="0" x2="0" y2="1">${stops(STEEL)}</linearGradient>
      <linearGradient id="b-steel-side" x1="0" y1="0" x2="1" y2="0">${stops(STEEL)}</linearGradient>
      <linearGradient id="b-grain" x1="0" y1="0" x2="0" y2="1">${stops(GRAIN)}</linearGradient>
      <linearGradient id="b-grain-side" x1="0" y1="0" x2="1" y2="0">${stops(GRAIN)}</linearGradient>
      <radialGradient id="b-mouth" cx=".7" cy=".5" r=".8">${stops([["0%", "#13202c"], ["70%", "#2c4258"], ["100%", "#5b7b9b"]])}</radialGradient>
      <radialGradient id="b-lid" cx=".3" cy=".4" r=".9">${stops([["0%", "#fff"], ["55%", "#eef2f5"], ["100%", "#b4c0cc"]])}</radialGradient>
      <linearGradient id="b-shine" x1="0" y1="0" x2="0" y2="1">${shine}</linearGradient>
      <linearGradient id="b-shine-across" x1="0" y1="0" x2="1" y2="0">${shine}</linearGradient>
      <pattern id="b-stripes" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="3" height="7" fill="#4f6f8f" fill-opacity=".32"/></pattern>
      <pattern id="b-flow" width="12" height="12" patternUnits="userSpaceOnUse" patternTransform="rotate(-35)"><rect width="5" height="12" fill="#fff" fill-opacity=".38"/></pattern>
      <marker id="b-tip" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L10 5L0 10z" fill="#4f6f8f"/></marker>
      <marker id="b-tip-aside" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10z" fill="#b7791f"/></marker>
    </defs></svg>`;
  }

  // What the shaft shows of a hopper's processor (view.process): nothing for hopper's own,
  // else a sleeve with its name, red when it consumes its inputs.
  function sleeveOf(h) {
    const p = h.process;
    if (!p || p.kind === "hopper") return null;
    return { name: p.name || "processor", colour: p.consumes === true ? CONSUMES : SLEEVE };
  }
  const stepsOf = (h) => (Array.isArray(h.postprocess) ? h.postprocess : []);

  // A hopper in its own frame: the funnel's mouth at (0, 0), the shaft along +a.
  function hopperShape(h, act, clip) {
    const steps = stepsOf(h);
    const sleeve = sleeveOf(h);
    const onShaft = steps.filter((s) => !["delete", "cleanup"].includes(word(s)));
    const top = -PIPE / 2;
    let s = `<rect class="b-hopper-side" x="${SIDE_X}" y="${PIPE / 2 - 1}" width="${SIDE}" height="${FUNNEL - PIPE / 2 + 1}"/>`;
    s += `<rect class="b-hopper-pipe" x="50" y="${top}" width="${LEN - 50}" height="${PIPE}"/>`;
    if (sleeve) {
      s += `<rect x="55" y="${top - 1.5}" width="52" height="${PIPE + 3}" rx="1.5" fill="${sleeve.colour}"/>`;
      s += `<rect class="b-edge" x="55" y="${top - 1.5}" width="52" height="${PIPE + 3}" rx="1.5" fill="url(#b-shine)"/>`;
    }
    if (act === "work") {                               // the processor running: streaks along it
      const [from, to] = sleeve ? [55, 107] : [54, 120];
      s += `<clipPath id="${clip}"><rect x="${from}" y="${top - 1.5}" width="${to - from}" height="${PIPE + 3}"/></clipPath>`;
      s += `<g clip-path="url(#${clip})"><rect class="b-flow" x="${from - 24}" y="${top - 2}" width="${to - from + 24}" height="${PIPE + 4}" fill="url(#b-flow)"/></g>`;
    }
    onShaft.slice(0, 5).forEach((step, i) => {
      const x = 124 + i * 5.5;
      s += `<rect class="b-edge" x="${x}" y="${top - 2}" width="3" height="${PIPE + 4}" rx="1" fill="${stepColour(step)}"/>`;
      s += `<rect x="${x}" y="${top - 2}" width="3" height="${PIPE + 4}" rx="1" fill="url(#b-shine)"/>`;
    });
    if (steps.some((st) => word(st) === "cleanup")) {
      const y = PIPE / 2 + (FUNNEL - PIPE / 2) * 0.55;
      s += `<rect class="b-edge" x="${SIDE_X - 1.5}" y="${y}" width="${SIDE + 3}" height="3" rx="1" fill="${STEPS.cleanup}"/>`;
      s += `<rect x="${SIDE_X - 1.5}" y="${y}" width="${SIDE + 3}" height="3" rx="1" fill="url(#b-shine-across)"/>`;
    }
    s += `<polygon class="b-hopper-funnel" points="1,${-FUNNEL} 52,${top} 52,${-top} 1,${FUNNEL}"/>`;
    if (steps.some((st) => word(st) === "delete")) {
      const half = (a) => FUNNEL - (FUNNEL - PIPE / 2) * (a - 1) / 51;
      const pts = `15,${-half(15) - 1.5} 19,${-half(19) - 1.5} 19,${half(19) + 1.5} 15,${half(15) + 1.5}`;
      s += `<polygon class="b-edge" points="${pts}" fill="${STEPS.delete}"/><polygon points="${pts}" fill="url(#b-shine)"/>`;
    }
    // the mouth, dark and open; paused, a white lid on it
    s += h.paused
      ? `<ellipse class="b-hopper-mouth lid" cx="2.5" cy="0" rx="5" ry="${FUNNEL + 1}" fill="url(#b-lid)"/>`
      : `<ellipse class="b-hopper-mouth" cx="2.5" cy="0" rx="4.5" ry="${FUNNEL}" fill="url(#b-mouth)"/>`;
    return s;
  }

  // A folder in its own frame, centred at (0, 0): ends = [in joined, out joined].
  function folderShape(node, ends) {
    const [L, R] = ends;
    const fill = node.hidden ? "url(#b-pipe-hidden)" : "url(#b-pipe)";
    let s = "";
    for (const [on, x0, x1, mouth] of [[L, -REACH, 0, -REACH], [R, 0, REACH, REACH]]) {
      if (!on) continue;
      s += `<rect x="${x0}" y="-9" width="${x1 - x0}" height="18" fill="${fill}"/>`;
      if (node.hidden) s += `<rect x="${x0}" y="-9" width="${x1 - x0}" height="18" fill="url(#b-stripes)"/>`;
      s += `<path class="b-outline" d="M${x0} -9H${x1}M${x0} 9H${x1}M${mouth} -9V9"/>`;
    }
    if (!(L && R)) {
      s += `<circle class="b-bowl" cx="0" cy="0" r="${BOWL}" fill="url(#b-bulb)"/>`;
      if (node.hidden) s += `<circle cx="0" cy="0" r="${BOWL}" fill="url(#b-stripes)"/>`;
    }
    return s;
  }

  function spigot(x, y) {           // on screen: always on top, pouring down
    return `<g class="b-spigot" transform="translate(${x - 6} ${y + 1}) scale(1.35)">
      <rect x="-17" y="-9" width="19" height="5" rx="1" fill="url(#b-metal)"/>
      <rect x="-3" y="-9" width="6" height="12" rx="1" fill="url(#b-metal)"/>
      <rect x="-11" y="-14" width="2" height="5" fill="#46535f"/>
      <rect x="-15" y="-16" width="10" height="3" rx="1.5" fill="#46535f"/></g>`;
  }

  function rounded(points) {
    const pts = points.filter((p, i) => i === 0 || p[0] !== points[i - 1][0] || p[1] !== points[i - 1][1]);
    let d = `M${pts[0][0]} ${pts[0][1]}`;
    for (let i = 1; i < pts.length - 1; i++) {
      const [px, py] = pts[i - 1], [x, y] = pts[i], [nx, ny] = pts[i + 1];
      const a = Math.hypot(x - px, y - py) || 1, b = Math.hypot(nx - x, ny - y) || 1;
      const r = Math.min(7, a / 2, b / 2);
      d += ` L${x + (px - x) / a * r} ${y + (py - y) / a * r} Q${x} ${y} ${x + (nx - x) / b * r} ${y + (ny - y) / b * r}`;
    }
    const [lx, ly] = pts[pts.length - 1];
    return `${d} L${lx} ${ly}`;
  }

  // How many seconds ago a time a hopper wrote was, by the hopper's own clock (its
  // heartbeat says what time it is there), so the browser's clock doesn't matter.
  function secondsAgo(h, iso) {
    const then = Date.parse(iso || "");
    const beat = h.heartbeat;
    if (isNaN(then) || !beat?.at) return Infinity;
    return beat.at + (beat.age_seconds || 0) - then / 1000;
  }

  // Whether a hopper's output fills: from the moment its job starts placing
  // (publishing: compare, then the moves) through its postprocess steps, and for HOLD
  // seconds after a job that placed files is done. Placing is often over before the
  // page looks again, and without the hold the output would never be seen to fill.
  function placing(h) {
    const job = h.active_job;
    if (job?.state === "publishing") return true;
    const placed = (j) => (j?.counts?.processed || 0) > 0;
    if (job?.state === "post") return placed(job);
    if (job) return false;                              // the next job has begun
    return placed(h.last_job) && secondsAgo(h, h.last_job.finished_at) <= HOLD;
  }

  // What each hopper is doing, as a loop on a shape: keyed by node id.
  function activities(lane, hoppers) {
    const act = {};
    const edges = lane.edges;
    const inputOf = (hid) => edges.find((e) => e.kind === "in" && e.to === hid)?.from;
    const outputsOf = (hid) => edges.filter((e) => e.kind === "out" && e.from === hid).map((e) => e.to);   // a splitter's: several
    for (const n of lane.nodes.filter((n) => n.type === "hopper")) {
      const h = hoppers[n.name];
      if (!h || h.error || !h.heartbeat?.up) continue;
      const job = h.active_job;
      const input = inputOf(n.id);
      if (input && h.status === "settling" && !act[input]) act[input] = "arrive";
      if (!job) continue;
      if (job.state === "staging" && input) act[input] = "drain";
      if (job.state === "running") act[n.id] = "work";
    }
    for (const n of lane.nodes.filter((n) => n.type === "hopper")) {
      const h = hoppers[n.name];
      if (!h || h.error || !h.heartbeat?.up) continue;
      if (placing(h)) for (const id of outputsOf(n.id)) act[id] = "place";
    }
    return act;
  }

  // The line under a folder's name: what's waiting in it, what's left in it, and the
  // last change a job made to it ([text, tone]).
  function tally(path, hoppers) {
    const all = Object.values(hoppers).filter((h) => !h.error && h.folders);
    const watching = all.filter((h) => h.folders.input === path);
    const filling = all.filter((h) => h.folders.output === path);
    const setting = all.filter((h) => h.folders.unprocessed === path);
    const parts = [];
    const waiting = watching.reduce((n, h) => n + (h.waiting || 0), 0);
    if (waiting) parts.push([`${waiting} ${watching.some((h) => h.status === "settling") ? "settling" : "waiting"}`, ""]);
    const left = setting.reduce((n, h) => n + (h.leftovers?.files || 0), 0);
    if (setting.length) parts.push([`${left} left`, ""]);
    const changes = [];
    for (const h of filling) {
      const j = h.last_job, n = j?.counts?.processed || 0;
      if (n) changes.push([j.finished_at || "", `+${n} · ${j.name}`, "up"]);
    }
    for (const h of setting) {
      const j = h.last_job, n = j?.counts?.unprocessed || 0;
      if (n) changes.push([j.finished_at || "", `+${n} · ${j.name}`, "up"]);
    }
    for (const h of watching) {
      const j = h.last_job;
      if (!j || !stepsOf(h).some((s) => word(s) === "delete")) continue;
      const n = Object.values(j.counts || {}).reduce((a, b) => a + b, 0);
      if (n) changes.push([j.finished_at || "", `−${n} · ${j.name}`, "down"]);
    }
    changes.sort((a, b) => (a[0] < b[0] ? 1 : -1));
    if (changes.length) parts.push([changes[0][1], changes[0][2]]);
    return parts;
  }

  function stateLine(h) {
    if (h?.newer) return ["newer than this web UI", "bad"];
    if (h?.older) return ["restart it to upgrade", "bad"];
    if (!h || h.error) return ["can't read it", "bad"];
    if (!h.heartbeat?.up) return [h.heartbeat?.at ? "not running" : "never started", "bad"];
    const job = h.active_job;
    if (job) return [`${job.name}: ${job.state}${job.progress ? `, ${job.progress}` : ""}`, "busy"];
    if (h.status === "settling") return [`settling, ${h.waiting} waiting`, ""];
    if (["error", "unavailable", "locked", "no script"].includes(h.status)) return [h.status, "bad"];
    return [h.status, ""];
  }

  // One lane as an SVG: its rows (from the page's arrange()), the unprocessed folders
  // on rows below, the lines, the shapes, the words.
  function lane(laneData, hoppers, rowOf, { vertical = false, index = 0 } = {}) {
    const V = vertical;
    const sp = SPACING[V ? "v" : "h"], first = FIRST[V ? "v" : "h"], last = LAST[V ? "v" : "h"];
    const map = (a, c) => (V ? [c, a] : [a, c]);
    const nodes = laneData.nodes;
    const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
    const mainRows = Math.max(0, ...nodes.map((n) => rowOf[n.id])) + 1;

    // Unprocessed folders: in the column of the folder the hopper fills, on rows below.
    const aside = [];                                   // { id, path, depth, row, setters }
    const asideEdges = [];
    for (const n of nodes.filter((n) => n.type === "hopper")) {
      const path = hoppers[n.name]?.folders?.unprocessed;
      if (!path) continue;
      const inLane = nodes.find((m) => m.type === "folder" && m.path === path);
      let target = inLane?.id;
      if (!target) {
        let a = aside.find((x) => x.path === path);
        if (!a) { a = { id: "aside:" + path, path, depth: 0, setters: [], type: "folder", aside: true,
          label: label(path) }; aside.push(a); }
        a.depth = Math.max(a.depth, n.depth + 1);
        a.setters.push(n.name);
        target = a.id;
      }
      asideEdges.push({ from: n.id, to: target });
    }
    const used = {};
    for (const a of aside) { a.row = mainRows + (used[a.depth] || 0); used[a.depth] = (used[a.depth] || 0) + 1; }
    for (const a of aside) byId[a.id] = a;
    const rows = mainRows + Math.max(0, ...Object.values(used));
    const columns = Math.max(0, ...[...nodes, ...aside].map((n) => n.depth)) + 1;

    const centre = (n) => [first.along + n.depth * sp.along,
      first.across + (n.aside ? n.row : rowOf[n.id]) * sp.across];
    const pos = (n) => { const [a, c] = centre(n); return n.type === "hopper" ? [a - LEN / 2, c] : [a, c]; };
    const joinedIn = (id) => laneData.edges.some((e) => e.to === id) || asideEdges.some((e) => e.to === id);
    const joinedOut = (id) => laneData.edges.some((e) => e.from === id);
    const ends = (id) => [joinedIn(id), joinedOut(id)];
    const port = (n, side) => {
      const [a, c] = pos(n);
      if (n.type === "hopper") return side === "out" ? [a + LEN, c] : [a, c];
      const [L, R] = ends(n.id);
      return side === "out" ? [a + (R ? REACH : BOWL), c] : [a - (L ? REACH : BOWL), c];
    };
    const act = activities(laneData, hoppers);

    let frame = "", over = "";
    // the main lines: watched, filled, and a folder inside another (after a splitter)
    const busAt = first.across + (mainRows - 0.5) * sp.across + 6;
    for (const e of laneData.edges) {
      const f = byId[e.from], t = byId[e.to];
      if (!f || !t || e.kind === "aside") continue;     // from the side pipe: drawn below
      const [sa, sc] = port(f, "out"), [ta, tc] = port(t, "in");
      let d;
      if (t.depth - f.depth > 1) d = rounded([[sa, sc], [sa + 16, sc], [sa + 16, busAt], [ta - 16, busAt], [ta - 16, tc], [ta - 2, tc]]);
      else if (Math.abs(sc - tc) < 1) d = `M${sa + 3} ${sc}H${ta - 2}`;
      else { const m = (sa + ta) / 2; d = rounded([[sa + 3, sc], [m, sc], [m, tc], [ta - 2, tc]]); }
      frame += `<path class="b-line${e.kind === "inside" ? " inside" : ""}" d="${d}" marker-end="url(#b-tip)"/>`;
    }
    // what's set aside: down from the side pipe, then forward into the folder
    for (const e of asideEdges) {
      const h = byId[e.from], f = byId[e.to];
      const [ha, hc] = pos(h);
      const [fa, fc] = port(f, "in");
      const sa = ha + SIDE_X + SIDE / 2, sc = hc + FUNNEL;
      const below = nodes.some((n) => n !== h && n.depth === h.depth && rowOf[n.id] > rowOf[h.id]);
      const pts = fc < sc + 12                          // level with it: a hopper's input, so round and up into it
        ? [[sa, sc + 3], [sa, sc + 12], [fa - 22, sc + 12], [fa - 22, fc], [fa - 2, fc]]
        : below
        ? [[sa, sc + 3], [sa, sc + 12], [ha + LEN + 14, sc + 12], [ha + LEN + 14, fc], [fa - 2, fc]]
        : [[sa, sc + 3], [sa, fc], [fa - 2, fc]];
      frame += `<path class="b-line aside" d="${rounded(pts)}" marker-end="url(#b-tip-aside)"/>`;
    }

    for (const n of [...nodes, ...aside]) {
      const [a, c] = pos(n);
      const [x, y] = map(a, c);
      if (n.type === "hopper") {
        const h = hoppers[n.name] || { name: n.name, error: "missing" };
        const [line, tone] = stateLine(h);
        const bad = tone === "bad" ? " has-problem" : "";
        frame += `<a href="#/h/${encodeURIComponent(n.name)}" class="b-hopper${bad}"><g transform="translate(${a} ${c})">`
          + `${hopperShape(h, act[n.id], `b-clip-${index}-${n.name}`)}</g></a>`;
        const sleeve = sleeveOf(h);
        if (sleeve) {
          const [mx, my] = map(a + 81, c);
          over += `<text class="b-sleeve" x="${mx}" y="${my}"${V ? ` transform="rotate(90 ${mx} ${my})"` : ""}>${esc(sleeve.name)}</text>`;
        }
        const [nx, ny, anchor] = V ? [x - FUNNEL - 8, y + 14, "end"] : [x + 40, y - FUNNEL - 22, "middle"];
        over += `<a href="#/h/${encodeURIComponent(n.name)}"><text class="b-name" x="${nx}" y="${ny}" text-anchor="${anchor}">${esc(n.name)}</text>`
          + `<text class="b-state ${tone}" x="${nx}" y="${ny + 14}" text-anchor="${anchor}">${esc(line)}</text></a>`;
        continue;
      }
      const [L, R] = ends(n.id);
      const both = L && R;
      const shape = `<g transform="translate(${a} ${c})">${folderShape(n, [L, R])}</g>`;
      const firstSetter = n.setters?.[0];
      frame += firstSetter
        ? `<a href="#/unprocessed?hopper=${encodeURIComponent(firstSetter)}" class="b-folder">${shape}</a>`
        : `<g class="b-folder">${shape}</g>`;
      // the liquid, upright on the screen so it falls with gravity
      const doing = act[n.id];
      if (doing) {
        if (both) {
          const cls = doing === "drain" ? `ebb-${V ? "v" : "h"}` : `grow-${V ? "v" : "h"}`;
          const r = V ? `x="${x - 8}" y="${y - REACH}" width="16" height="${2 * REACH}"` : `x="${x - REACH}" y="${y - 8}" width="${2 * REACH}" height="16"`;
          over += `<rect class="b-fluid ${cls}" ${r}/>`;
        } else {
          const id = `b-bowl-${index}-${n.id.replace(/[^a-z0-9]/gi, "-")}`;
          let stem = "", box = [x - BOWL, y - BOWL, 2 * BOWL, 2 * BOWL];
          if (V && R) { stem = `<rect x="${x - 8}" y="${y}" width="16" height="${REACH}"/>`; box = [x - BOWL, y - BOWL, 2 * BOWL, BOWL + REACH]; }
          if (V && L) { stem = `<rect x="${x - 8}" y="${y - REACH}" width="16" height="${REACH}"/>`; box = [x - BOWL, y - REACH, 2 * BOWL, BOWL + REACH]; }
          if (!V && R) { stem = `<rect x="${x}" y="${y - 8}" width="${REACH}" height="16"/>`; box = [x - BOWL, y - BOWL, BOWL + REACH, 2 * BOWL]; }
          if (!V && L) { stem = `<rect x="${x - REACH}" y="${y - 8}" width="${REACH}" height="16"/>`; box = [x - REACH, y - BOWL, BOWL + REACH, 2 * BOWL]; }
          over += `<clipPath id="${id}"><circle cx="${x}" cy="${y}" r="${BOWL - 1}"/>${stem}</clipPath>`;
          over += `<g clip-path="url(#${id})"><rect class="b-fluid ${doing}" x="${box[0]}" y="${box[1]}" width="${box[2]}" height="${box[3]}"/></g>`;
        }
      }
      const source = n.role === "source" && !n.hidden;
      if (source) over += spigot(x, y - BOWL);
      // the name, and the tally under it
      const reach = both ? 9 : BOWL;
      const lines = [[n.label, "b-folder-name"], ...tally(n.path, hoppers).map(([t, tone]) => [t, `b-tally ${tone}`])];
      let nx, ny, anchor = "middle";
      if (V && n.aside) { nx = x; ny = y + reach + 16; }
      else if (V) { nx = x - reach - 8; ny = y - (lines.length - 1) * 7 + 4; anchor = "end"; }
      else { nx = x; ny = y - reach - (source ? 26 : 6) - (lines.length - 1) * 13; }
      over += `<text x="${nx}" y="${ny}" text-anchor="${anchor}">`
        + lines.map(([t, cls], i) => `<tspan class="${cls}" x="${nx}" dy="${i ? 13 : 0}">${esc(t)}</tspan>`).join("")
        + `<title>${esc(n.path)}</title></text>`;
    }

    const along = first.along + (columns - 1) * sp.along + last.along;
    const across = first.across + (rows - 1) * sp.across + last.across;
    const [w, h] = map(along, across);
    return `<svg class="b-lane" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="${esc(laneData.name)}">`
      + `<g${V ? ' transform="matrix(0 1 1 0 0 0)"' : ""}>${frame}</g>${over}</svg>`;
  }

  // Whether the board should look again soon: a job under way, or an output still
  // filling, changes from one look to the next.
  function busy(hoppers) {
    return Object.values(hoppers || {}).some((h) => h && !h.error && (h.active_job || placing(h)));
  }

  return { defs, lane, stateLine, busy };
})();

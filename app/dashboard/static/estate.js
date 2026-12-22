/* Estate panel on the dashboard: what Discovery found at the caller's site. The only writes are placing an item and
   confirming a safety item. Every string from the API (source, building code,
   names, vendor types, ids, error codes) is untrusted: it only goes into the page through textContent / createTextNode, never as markup.
   Source codes in URLs go through encodeURIComponent. Fetch is the page's own (auth.js wraps it). Nothing is stored in the browser. */
(() => {
  "use strict";
  const PAGE = 200, MAX_DEPTH = 8;
  const $ = id => document.getElementById(id);
  const STATE_TEXT = {never_run: "Discovery has not run yet", retrying: "Last discovery failed, retrying", failed: "Last discovery failed",
    unverified: "Last discovery could not be verified as complete", ok: "Discovery ok"};
  const GAP_TEXT = {orphan_parent_missing: "Parent not found", parent_cycle: "Loop in the hierarchy", discovery_incomplete: "Listing incomplete",
    no_data: "No data points listed", unmapped_points: "Points not mapped"};
  const ERRORS = {401: "You are signed out. Sign in again.", 403: "You do not have permission to see this.", 404: "Not found.",
    422: "The request was not accepted.", 503: "The service or database is unavailable. Try again shortly."};

  function el(tag, text, cls) { const e = document.createElement(tag); if (text != null) e.textContent = String(text); if (cls) e.className = cls; return e; }
  function badge(text, cls) { return el("span", text, "estate-badge " + (cls || "")); }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
  function when(iso) { return iso ? new Date(iso).toLocaleString(undefined, {timeZoneName: "short"}) : "never"; }

  async function api(path, options) {
    let r;
    try { r = await fetch(path, options); } catch (e) { throw new Error("Cannot reach the server."); }
    if (!r.ok) {
      let said;
      try { said = (await r.json()).detail.message; } catch (e) { /* no message in the answer */ }
      throw new Error(typeof said === "string" ? said : ERRORS[r.status] || "The request failed.");
    }
    try { return await r.json(); } catch (e) { throw new Error("The server answer could not be read."); }
  }

  function renderHealth(s) {
    const ok = s.healthy === true && s.discovery && s.discovery.status === "ok";
    const st = s.discovery && s.discovery.status;
    return el("p", ok ? "Healthy: the last discovery completed." : "Not healthy: " + (STATE_TEXT[st] || "unknown state") + (st === "ok" ? " (the result is incomplete)." : "."), "estate-banner " + (ok ? "good" : "bad"));
  }

  function renderCounts(s) {
    const c = s.counts;
    if (!c) return el("p", s.discovery && s.discovery.status === "never_run" ? "Insufficient data: Discovery has not run yet." : "No counts available.", "estate-muted");
    const dl = el("dl", null, "estate-dl");
    const row = (k, v) => { dl.appendChild(el("dt", k)); dl.appendChild(el("dd", v == null ? "unknown" : v)); };
    row("Buildings", c.building); row("Floors", c.floor); row("Zones", c.zone); row("Equipment", c.equipment); row("Point items", c.point); row("Not yet classified", c.other);
    return dl;
  }

  function renderGaps(s) {
    const c = s.counts; if (!c) return null;
    const items = [["No data points listed", c.lists_no_points, "warn"], ["Points not mapped", c.unmapped_points, "warn"],
      ["Needs review", c.needs_review, "warn"], ["Missing now", c.missing, "bad"]].filter(g => g[1]);
    if (!items.length) return null;
    const p = el("p", null, "estate-gaps");
    for (const [label, n, cls] of items) p.appendChild(badge(label + ": " + n, cls));
    return p;
  }

  function depth(n, loaded) { let d = 0, p = n.parent_external_id; while (p && loaded.has(p) && d < MAX_DEPTH) { d++; p = loaded.get(p).parent_external_id; } return d; }

  function renderNode(n, loaded) {
    const li = el("li"); li.style.paddingLeft = (depth(n, loaded) * 12) + "px";
    li.appendChild(badge(n.kind));
    if (n.status === "missing") li.appendChild(badge("Missing now", "bad"));
    if (n.kind_source === "needs_review") li.appendChild(badge("Needs review", "warn"));
    if (n.lists_no_points) li.appendChild(badge("No data points listed", "warn"));
    for (const g of n.gaps || []) if (g !== "no_data") li.appendChild(badge(GAP_TEXT[g] || g, "bad"));
    if (n.safety === true) {
      li.appendChild(badge("Safety item", "bad"));
      if (n.proposal_state === "auto_approved") li.appendChild(badge("Auto-confirmed, not checked by a person", "warn"));
    }
    li.appendChild(document.createTextNode(n.name || n.external_id));
    return li;
  }

  function renderSource(s, canList) {
    const art = el("article", null, "estate-source");
    art.appendChild(el("h4", s.source + (s.building_code ? " (building " + s.building_code + ")" : "")));
    art.appendChild(renderHealth(s));
    if (s.discovery && s.discovery.last_good_run_at) art.appendChild(el("p", "Last good discovery: " + when(s.discovery.last_good_run_at), "estate-muted"));
    if (s.run && s.run.test_data) art.appendChild(el("p", "Test data, not a customer site.", "estate-muted"));
    if (s.multi_building) art.appendChild(el("p", "This source covers more than one building.", "estate-muted"));
    art.appendChild(renderCounts(s));
    const gaps = renderGaps(s); if (gaps) art.appendChild(gaps);
    if (!s.run) return art;
    if (!canList) { art.appendChild(el("p", "Your role cannot open the item list.", "estate-muted")); return art; }
    const source = s.source, loaded = new Map(), list = el("ul", null, "estate-list"), more = el("div"), msg = el("p", null, "estate-muted");
    let offset = 0;
    msg.role = "status";
    async function loadMore() {
      try {
        const d = await api("/api/v1/estate/" + encodeURIComponent(source) + "/nodes?limit=" + PAGE + "&offset=" + offset);
        clear(msg);
        for (const n of d.items) loaded.set(n.external_id, n);
        for (const n of d.items) list.appendChild(renderNode(n, loaded));
        if (!d.total) list.appendChild(el("li", "No items found."));
        offset += d.items.length; clear(more);
        if (offset < d.total) {
          const b = el("button", "Load more (" + (d.total - offset) + " left)", "estate-btn"); b.type = "button";
          b.onclick = () => { b.disabled = true; loadMore(); }; more.appendChild(b);
        }
      } catch (e) { msg.textContent = e.message; clear(more); }
    }
    const open = el("button", "Show items", "estate-btn"); open.type = "button";
    open.setAttribute("aria-label", "Show items of " + source);
    open.onclick = () => { open.hidden = true; loadMore(); };
    art.appendChild(open); art.appendChild(msg); art.appendChild(list); art.appendChild(more);
    return art;
  }

  /* ---- The merged tree of one building. ctx: {open (sections the user opened), data, canManage, save}. */
  const REASON_TEXT = {no_floor: "No floor above it", no_building: "No building above it", no_system: "No system",
    unmatched_floor: "Floor without a number: it cannot be matched across sources", duplicate_number: "Same number used twice in one source"};

  function many(n, word) { return n + " " + word + (n === 1 ? "" : "s"); }

  function section(ctx, path, title, startOpen) {
    const d = el("details", null, "estate-node"), key = JSON.stringify(path);
    d.open = ctx.open.has(key) ? ctx.open.get(key) : !!startOpen;
    d.ontoggle = () => ctx.open.set(key, d.open);
    d.appendChild(el("summary", title));
    return d;
  }

  function placeTitle(kind, group) {
    const assigned = group.number != null && group.items.every(i => i.number_assigned);
    const number = group.number == null ? kind + " without a number" : kind + " " + group.number + (assigned ? " (number given by Anzma)" : "");
    return number + (group.names.length ? ": " + group.names.join(" / ") : "");
  }

  function choice(label, options) {
    const wrap = el("label", label, "estate-field"), select = el("select");
    for (const [i, text] of ["Keep current", ...options].entries()) { const o = el("option", text); o.value = String(i - 1); select.appendChild(o); }
    wrap.appendChild(select);
    return [wrap, select];
  }

  /* Floors and rooms an item may be put under: the first listed (not missing) node of each. A room goes on a floor only. */
  function parents(data, role) {
    const out = [];
    for (const b of data.buildings) for (const f of b.floors) {
      const floor = (data.buildings.length > 1 ? placeTitle("Building", b) + " > " : "") + placeTitle("Floor", f);
      const add = (items, text) => { const i = items.find(x => x.status !== "missing"); if (i) out.push({text, item: i}); };
      add(f.items, floor);
      if (role === "device") for (const r of f.rooms) add(r.items, floor + " > " + r.name);
    }
    return out;
  }

  function placeForm(ctx, item, role) {
    const form = el("form", null, "estate-form"), targets = parents(ctx.data, role), systems = ctx.data.systems.map(x => x.name);
    const [where, whereSelect] = choice(role === "room" ? "Floor" : "Floor or room", targets.map(t => t.text));
    form.appendChild(where);
    if (!targets.length) form.appendChild(el("p", "No floor or room to pick: the source or connector has to list one.", "estate-muted"));
    let systemSelect = null;
    if (role === "device") {
      const [wrap, select] = choice("System", systems); systemSelect = select; form.appendChild(wrap);
      if (!systems.length) form.appendChild(el("p", "No system is listed in this building yet.", "estate-muted"));
    }
    const submit = el("button", "Save", "estate-btn"), msg = el("p", null, "estate-muted"); submit.type = "submit"; msg.role = "status";
    form.appendChild(submit); form.appendChild(msg);
    form.onsubmit = event => {
      event.preventDefault();
      const body = {external_id: item.external_id}, target = targets[Number(whereSelect.value)];
      if (target) { body.parent_source = target.item.source_code; body.parent_external_id = target.item.external_id; }
      if (systemSelect && systems[Number(systemSelect.value)] !== undefined) body.system = systems[Number(systemSelect.value)];
      if (Object.keys(body).length === 1) { msg.textContent = "Pick a new value first."; return; }
      ctx.save(item.source_code, "placements", body, submit, msg);
    };
    return form;
  }

  function itemRow(ctx, item, role, reason) {
    const li = el("li"), name = item.name || item.external_id;
    if (reason) li.appendChild(badge(REASON_TEXT[reason] || reason, "warn"));
    if (item.status === "missing") li.appendChild(badge("Missing now", "bad"));
    if (item.safety === true) {
      li.appendChild(badge("Safety item", "bad"));
      li.appendChild(item.safety_confirmed ? badge("Checked by a person") : badge("Not checked by a person", "warn"));
    }
    li.appendChild(el("span", name));
    li.appendChild(el("span", " (" + [role, item.vendor, "from " + item.source_code].filter(Boolean).join(", ") + ")", "estate-muted"));
    if (!ctx.canManage) return li;
    const actions = el("div", null, "estate-actions"), msg = el("p", null, "estate-muted"); msg.role = "status";
    if (role === "room" || role === "device") {
      const b = el("button", "Place", "estate-btn"); b.type = "button";
      b.setAttribute("aria-label", "Place " + name + " from " + item.source_code);
      let form = null;
      b.onclick = () => {
        if (form) { form.remove(); form = null; return; }
        form = placeForm(ctx, item, role); li.appendChild(form); form.querySelector("select").focus();
      };
      actions.appendChild(b);
    }
    if (item.safety === true && !item.safety_confirmed) {
      const b = el("button", "Confirm safety check", "estate-btn"); b.type = "button";
      b.setAttribute("aria-label", "Confirm safety check of " + name + " from " + item.source_code);
      b.onclick = () => ctx.save(item.source_code, "safety-confirmations", {external_id: item.external_id}, b, msg);
      actions.appendChild(b);
    }
    if (actions.firstChild) { li.appendChild(actions); li.appendChild(msg); }
    return li;
  }

  function itemList(ctx, items, role) {
    const ul = el("ul", null, "estate-list");
    for (const i of items) ul.appendChild(itemRow(ctx, i, i.role || role, i.reason));
    return ul;
  }

  function systemSections(ctx, parent, path, systems) {
    for (const s of systems) {
      const d = section(ctx, [...path, "system", s.name], s.name + ": " + many(s.devices.filter(x => x.status !== "missing").length, "device"));
      d.appendChild(itemList(ctx, s.devices, "device")); parent.appendChild(d);
    }
  }

  function renderSite(ctx) {
    const data = ctx.data, box = el("div");
    if (data.test_data) box.appendChild(el("p", "Test data, not a customer site.", "estate-banner bad"));
    if (data.truncated) box.appendChild(el("p", "Only the first sources of this building are merged.", "estate-banner bad"));
    for (const s of data.sources) {
      const problem = s.run_id == null ? "no discovery result" : [s.healthy === true ? "" : "not healthy", s.complete === true ? "" : "listing incomplete"].filter(Boolean).join(", ");
      box.appendChild(el("p", "Source " + s.source_code + ": " + (s.run_id == null ? "" : "listed " + when(s.created_at) + (problem ? ", " : "")) +
        problem + (s.test_data ? " (test data)" : ""), problem ? "estate-banner bad" : "estate-muted"));
    }
    if (!data.buildings.length) box.appendChild(el("p", "No building or floor listed by these sources.", "estate-muted"));
    for (const [bi, b] of data.buildings.entries()) {
      const bd = section(ctx, ["b", b.number, bi], placeTitle("Building", b), true);
      const flagged = b.items.filter(i => i.safety === true || i.status === "missing");
      if (flagged.length) bd.appendChild(itemList(ctx, flagged, "building"));
      if (!b.floors.length) bd.appendChild(el("p", "No floors listed.", "estate-muted"));
      for (const f of b.floors) {
        const path = ["f", b.number, f.number, f.items.map(i => [i.source_code, i.external_id])];
        const per = Object.entries(f.devices_per_system).map(([name, n]) => name + " " + n).join(", ");
        const fd = section(ctx, path, placeTitle("Floor", f) + " - " + many(f.room_count, "room") + ", " + many(f.device_count, "device") + (per ? " (" + per + ")" : ""));
        const marked = f.items.filter(i => i.safety === true || i.status === "missing");
        if (marked.length) fd.appendChild(itemList(ctx, marked, "floor"));
        for (const r of f.rooms) {
          const rd = section(ctx, [...path, "room", r.name], "Room " + r.name);
          const roomMarked = r.items.filter(i => ctx.canManage || i.safety === true || i.status === "missing");
          if (roomMarked.length) rd.appendChild(itemList(ctx, roomMarked, "room"));
          systemSections(ctx, rd, [...path, "room", r.name], r.systems);
          fd.appendChild(rd);
        }
        systemSections(ctx, fd, path, f.systems);
        bd.appendChild(fd);
      }
      box.appendChild(bd);
    }
    box.appendChild(el("h5", "Systems found"));
    if (!data.systems.length) box.appendChild(el("p", "No system listed by these sources.", "estate-muted"));
    else {
      const ul = el("ul", null, "estate-list");
      for (const s of data.systems) ul.appendChild(el("li", s.name + ": " + many(s.device_count, "device") + (s.vendors.length ? " (" + s.vendors.join(", ") + ")" : "")));
      box.appendChild(ul);
    }
    box.appendChild(el("h5", "Needs placing (" + data.needs_placing.length + ")"));
    box.appendChild(data.needs_placing.length ? itemList(ctx, data.needs_placing) : el("p", "Nothing needs placing.", "estate-muted"));
    if (data.unlabelled.length) {
      const d = section(ctx, ["unlabelled"], "Unlabelled (" + data.unlabelled.length + ")");
      d.appendChild(itemList(ctx, data.unlabelled, "unlabelled")); box.appendChild(d);
    }
    return box;
  }

  function renderBuilding(code, canManage) {
    const art = el("article", null, "estate-source"), msg = el("p", null, "estate-muted"), tree = el("div");
    const open = el("button", "Show building tree", "estate-btn"); open.type = "button";
    open.setAttribute("aria-label", "Show building tree of " + code);
    msg.role = "status"; msg.tabIndex = -1;
    const ctx = {open: new Map(), canManage};
    async function load() {
      msg.textContent = "Loading…";
      try {
        const data = await api("/api/v1/estate/tree?building=" + encodeURIComponent(code));
        clear(tree);
        msg.textContent = "";
        if (data.state === "no_sources") msg.textContent = "No data sources to show for this building.";
        else { ctx.data = data; tree.appendChild(renderSite(ctx)); }
        open.hidden = true;
        return true;
      } catch (e) { clear(tree); msg.textContent = e.message; open.hidden = false; return false; }
    }
    ctx.save = async (source, action, body, button, note) => {
      button.disabled = true; note.textContent = "Saving…";
      try {
        await api("/api/v1/discovery/" + encodeURIComponent(source) + "/" + action,
          {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
      } catch (e) { note.textContent = e.message; button.disabled = false; return; }
      if (await load()) msg.textContent = "Saved.";
      else msg.textContent = "Saved, but the tree could not be reloaded. " + msg.textContent;
      msg.focus();
    };
    open.onclick = () => { open.hidden = true; load(); };
    art.appendChild(el("h4", "Building " + code)); art.appendChild(open); art.appendChild(msg); art.appendChild(tree);
    return art;
  }

  async function init() {
    const status = $("estateStatus"), body = $("estateBody");
    try {
      let canList = true, canManage = false;   // the server enforces; this only avoids offering a button that would be refused
      try {
        const permissions = (await api("/auth/me")).effective.permissions || [];
        canList = permissions.includes("equipment.view"); canManage = permissions.includes("sources.manage");
      } catch (x) { /* unknown: keep the list button, offer no changes */ }
      const e = await api("/api/v1/estate");
      clear(body);
      if (e.state === "no_sources" || !(e.sources || []).length) { status.textContent = "No data sources to show yet."; return; }
      status.textContent = "";
      body.appendChild(el("p", "Readings are not linked yet: this panel shows what Discovery found, not live values.", "estate-muted"));
      if (e.truncated) body.appendChild(el("p", "Only the first sources are shown.", "estate-muted"));
      if (canList) for (const code of new Set(e.sources.map(s => s.building_code).filter(Boolean))) body.appendChild(renderBuilding(code, canManage));
      for (const s of e.sources) body.appendChild(renderSource(s, canList));
    } catch (err) { clear(body); status.textContent = err.message; }
  }
  init();
})();

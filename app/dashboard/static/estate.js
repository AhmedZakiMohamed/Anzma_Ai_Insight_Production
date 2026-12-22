/* Estate panel on the dashboard: what Discovery found at the caller's site, read-only. Every string from the API (source, building code,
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

  async function api(path) {
    let r;
    try { r = await fetch(path); } catch (e) { throw new Error("Cannot reach the server."); }
    if (!r.ok) throw new Error(ERRORS[r.status] || "The request failed.");
    try { return await r.json(); } catch (e) { throw new Error("The server answer could not be read."); }
  }

  function renderHealth(s) {
    const ok = s.healthy === true && s.discovery && s.discovery.status === "ok";
    const st = s.discovery && s.discovery.status;
    return el("p", ok ? "Healthy: the last discovery completed." : "Not healthy: " + (STATE_TEXT[st] || "unknown state") + (st === "ok" ? " (the result is incomplete or classification is degraded)." : "."), "estate-banner " + (ok ? "good" : "bad"));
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

  async function init() {
    const status = $("estateStatus"), body = $("estateBody");
    try {
      let canList = true;   // the server enforces; this only avoids offering a button that would be refused
      try { canList = ((await api("/auth/me")).effective.permissions || []).includes("equipment.view"); } catch (x) { /* unknown: keep the button */ }
      const e = await api("/api/v1/estate");
      clear(body);
      if (e.state === "no_sources" || !(e.sources || []).length) { status.textContent = "No data sources to show yet."; return; }
      status.textContent = "";
      body.appendChild(el("p", "Readings are not linked yet: this panel shows what Discovery found, not live values.", "estate-muted"));
      if (e.truncated) body.appendChild(el("p", "Only the first sources are shown.", "estate-muted"));
      for (const s of e.sources) body.appendChild(renderSource(s, canList));
    } catch (err) { clear(body); status.textContent = err.message; }
  }
  init();
})();

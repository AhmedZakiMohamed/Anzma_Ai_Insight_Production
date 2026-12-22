/* Discovery page. Every string from the API (names, vendor types, reasons, codes) is untrusted: it only ever goes into the page
   through textContent / createTextNode, never as markup. Source codes in URLs go through encodeURIComponent. */
(() => {
  "use strict";
  const DISCOVER_TIMEOUT_MS = 11 * 60 * 1000;   // the server stops a walk after 10 minutes
  const PAGE = 200, MAX_DEPTH = 8;
  const $ = id => document.getElementById(id);
  const STATE_TEXT = {never_run: "Discovery has not run yet", retrying: "Last discovery failed, retrying", failed: "Last discovery failed",
    unverified: "Last discovery could not be verified as complete", ok: "Discovery ok"};
  const GAP_TEXT = {orphan_parent_missing: "Parent not found", parent_cycle: "Loop in the hierarchy", discovery_incomplete: "Listing incomplete",
    no_data: "Asset, no data", unmapped_points: "Points not mapped"};
  const ERRORS = {401: "You are signed out. Sign in again.", 403: "You do not have permission for this.", 404: "Not found.",
    409: "This changed meanwhile. Refresh and try again.", 422: "The request was not accepted.", 503: "The service or database is unavailable. Try again shortly."};
  let perms = [], source = "", loaded = new Map(), treeOffset = 0, reviewOffset = 0, gapOffset = 0;

  function el(tag, text, cls) { const e = document.createElement(tag); if (text != null) e.textContent = String(text); if (cls) e.className = cls; return e; }
  function badge(text, cls) { return el("span", text, "badge " + (cls || "")); }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
  function when(iso) { return iso ? new Date(iso).toLocaleString(undefined, {timeZoneName: "short"}) : "never"; }
  function say(text, cls) { const m = $("message"); clear(m); if (text) { const b = el("p", text, "banner " + (cls || "warn")); m.appendChild(b); } }

  async function api(path, options, timeoutMs) {
    let r, timer;
    const opts = {...(options || {})};
    if (timeoutMs) { const ac = new AbortController(); opts.signal = ac.signal; timer = setTimeout(() => ac.abort(), timeoutMs); }
    try { r = await fetch(path, opts); }
    catch (e) { throw new Error(e && e.name === "AbortError" ? "Discovery is still running or timed out. Check the discovery state and refresh." : "Cannot reach the server."); }
    finally { clearTimeout(timer); }
    let data = null;
    try { data = await r.json(); } catch (e) { /* no body */ }
    if (!r.ok) {
      const d = data && data.detail, msg = d && typeof d === "object" && d.message ? d.message : ERRORS[r.status] || "The request failed.";
      const err = new Error(msg); err.status = r.status; err.code = d && d.code; throw err;
    }
    return data;
  }
  const base = () => "/api/v1/discovery/" + encodeURIComponent(source);
  const can = p => perms.includes(p);

  function moreButton(host, label, fn) {
    clear(host);
    const b = el("button", label, "alt"); b.type = "button"; b.onclick = () => { b.disabled = true; fn().catch(fail); }; host.appendChild(b);
  }
  function fail(e) { say(e.message, "bad"); }

  function renderState(d, run, healthy, counts) {
    const box = $("state"); clear(box); $("state-card").hidden = false;
    const s = d.status;
    const ok = healthy === true && s === "ok";
    box.appendChild(el("p", ok ? "Healthy: the last discovery completed." :
      "Not healthy: " + (STATE_TEXT[s] || "unknown state") + (s === "ok" ? " (the result is incomplete)." : "."), "banner " + (ok ? "good" : "bad")));
    const dl = el("dl", null, "dl");
    const row = (k, v) => { dl.appendChild(el("dt", k)); dl.appendChild(el("dd", v)); };
    row("State", STATE_TEXT[s] || s);
    row("Last error code", d.last_error_code || "none");
    row("Last good discovery", when(d.last_good_run_at));
    row("Last attempt", when(d.last_attempt_at));
    if (d.next_attempt_at) row("Next attempt", when(d.next_attempt_at));
    if (d.attempts) row("Failed attempts in a row", d.attempts);
    if (run && run.test_data) row("Data", "Test data, not a customer site");
    if (run) { row("Items found", run.node_count); row("Run complete", run.complete ? "yes" : "no, incomplete"); row("Missing now", run.missing_count); }
    if (counts && counts.needs_review != null) row("Awaiting review", counts.needs_review);
    box.appendChild(dl);
  }

  function renderGaps(items, total, append) {
    const ul = $("gaps"); if (!append) clear(ul);
    if (!total) ul.appendChild(el("li", "No gaps found in the latest discovery."));
    for (const g of items) {
      const li = el("li"); li.appendChild(badge(GAP_TEXT[g.reason] || g.reason, g.reason === "no_data" ? "warn" : "bad"));
      li.appendChild(document.createTextNode(g.name || g.external_id)); ul.appendChild(li);
    }
  }

  async function loadGaps() {
    const g = await api(base() + "/gaps?limit=" + PAGE + "&offset=" + gapOffset);
    renderState(g.discovery, g.run, g.healthy, g.counts);
    $("gaps-card").hidden = false;
    if (!g.run) { $("gaps").replaceChildren(el("li", "Discovery has not run yet. There is no estate to show.")); return null; }
    renderGaps(g.items, g.total, gapOffset > 0);
    gapOffset += g.items.length;
    if (gapOffset < g.total) moreButton($("gaps-more"), "Load more gaps (" + (g.total - gapOffset) + " left)", loadGaps); else clear($("gaps-more"));
    return g;
  }

  function renderReview(items, append) {
    const ul = $("review"); if (!append) clear(ul);
    for (const p of items) {
      const li = el("li"); const known = loaded.get(p.external_id), name = (known && known.name) || p.external_id;
      li.appendChild(badge("Needs review", "warn"));
      if (p.safety) li.appendChild(badge("Safety item", "bad"));
      li.appendChild(badge("Proposed: " + p.kind));
      li.appendChild(document.createTextNode(name + " [id: " + p.external_id + "] (confidence " + Math.round(p.confidence * 100) + "%). " + (p.reason || "")));
      const bar = el("div", null, "bar");
      for (const d of ["approve", "reject"]) {
        const b = el("button", d === "approve" ? "Approve" : "Reject", d === "approve" ? "" : "alt"); b.type = "button";
        b.disabled = !can("sources.manage"); b.title = b.disabled ? "Requires permission to manage sources" : "";
        b.setAttribute("aria-label", b.textContent + " " + name);
        b.onclick = () => decide(p.proposal_id, d, b);
        bar.appendChild(b);
      }
      li.appendChild(bar); ul.appendChild(li);
    }
  }

  async function loadReview() {
    const r = await api(base() + "/proposals?state=needs_review&limit=" + PAGE + "&offset=" + reviewOffset);
    $("review-card").hidden = false;
    if (!r.total) $("review").replaceChildren(el("li", "Nothing needs review."));
    else renderReview(r.items, reviewOffset > 0);
    reviewOffset += r.items.length;
    if (reviewOffset < r.total) moreButton($("review-more"), "Load more (" + (r.total - reviewOffset) + " left)", loadReview); else clear($("review-more"));
  }

  async function decide(id, decision, button) {
    button.disabled = true;
    try {
      await api(base() + "/proposals/" + encodeURIComponent(id) + "/decision",
        {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({decision})});
      say(decision === "approve" ? "Approved." : "Rejected.", "good");
      await reload(true);
    } catch (e) { fail(e); button.disabled = false; }
  }

  function depth(n) { let d = 0, p = n.parent_external_id; while (p && loaded.has(p) && d < MAX_DEPTH) { d++; p = loaded.get(p).parent_external_id; } return d; }

  async function loadTree() {
    const view = $("view").value;
    const t = await api(base() + "/tree?view=" + encodeURIComponent(view) + "&limit=" + PAGE + "&offset=" + treeOffset);
    const ul = $("tree"); $("tree-card").hidden = false;
    if (treeOffset === 0) clear(ul);
    for (const n of t.items) loaded.set(n.external_id, n);
    for (const n of t.items) {
      const li = el("li"); li.style.paddingLeft = (depth(n) * 18) + "px";
      li.appendChild(badge(n.kind));
      for (const r of n.gap_reasons || []) li.appendChild(badge(GAP_TEXT[r] || r, r === "no_data" ? "warn" : "bad"));
      if (n.status === "missing") li.appendChild(badge("Missing now", "bad"));
      if (n.proposal && n.proposal.state === "needs_review") li.appendChild(badge("Needs review", "warn"));
      if (n.proposal && n.proposal.safety) li.appendChild(badge("Safety item", "bad"));
      li.appendChild(document.createTextNode(n.name || n.external_id));
      ul.appendChild(li);
    }
    if (!t.total) ul.appendChild(el("li", "No items in this view."));
    treeOffset += t.items.length;
    if (treeOffset < t.total) moreButton($("tree-more"), "Load more (" + (t.total - treeOffset) + " left)", loadTree); else clear($("tree-more"));
  }

  async function reload(keepMessage) {
    if (!source) return;
    if (!keepMessage) say("");
    for (const id of ["state-card", "review-card", "gaps-card", "tree-card"]) $(id).hidden = true;
    loaded = new Map(); treeOffset = reviewOffset = gapOffset = 0;
    try {
      const g = await loadGaps();
      if (!g) return;
      await loadTree();       // before the review list: it names items from the tree
      await loadReview();
    } catch (e) { fail(e); }
  }

  async function discover() {
    const b = $("discover"); b.disabled = true; b.textContent = "Discovering…"; say("Discovery is running. This can take a while.", "warn");
    try { await api(base() + "/discover-now", {method: "POST"}, DISCOVER_TIMEOUT_MS); say("Discovery finished.", "good"); }
    catch (e) { fail(e); }
    b.textContent = "Discover now"; b.disabled = !can("sources.manage");
    await reload(true);
  }

  async function init() {
    $("refresh").onclick = () => reload(false);
    $("discover").onclick = discover;
    $("view").onchange = () => { treeOffset = 0; loaded = new Map(); loadTree().catch(fail); };
    $("source").onchange = () => { source = $("source").value; reload(false); };
    try { const me = await api("/auth/me"); perms = (me.effective && me.effective.permissions) || []; } catch (e) { perms = []; }
    $("discover").disabled = !can("sources.manage");
    $("discover-hint").textContent = can("sources.manage") ? "" : "Discover now and review decisions need permission to manage sources.";
    try {
      const list = (await api("/api/v1/connectors")).items || [];
      if (!list.length) { say("No sources are connected yet. Connect a system first."); return; }
      for (const s of list) { const o = el("option", s.source_code); o.value = s.source_code; $("source").appendChild(o); }
      source = list[0].source_code; await reload(false);
    } catch (e) { fail(e); }
  }
  init();
})();

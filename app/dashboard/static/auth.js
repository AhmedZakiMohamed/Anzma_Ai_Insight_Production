/* Browser authentication for managed customer accounts and legacy operator sessions. */
(function () {
  "use strict";
  const rawFetch = window.fetch.bind(window);
  let resolveReady;
  const ready = new Promise(resolve => { resolveReady = resolve; });
  window.__anzmaAuthReady = ready;
  window.__anzmaApiToken = null;
  let authMode = "deployment_token";

  function cookieValue(name) {
    const prefix = `${name}=`;
    const item = document.cookie.split(";").map(value => value.trim()).find(value => value.startsWith(prefix));
    return item ? decodeURIComponent(item.slice(prefix.length)) : "";
  }

  function showLogin() {
    return new Promise(resolve => {
      const mount = () => {
        let overlay = document.getElementById("anzma-auth-overlay");
        if (!overlay) {
          overlay = document.createElement("div");
          overlay.id = "anzma-auth-overlay";
          Object.assign(overlay.style, {position:"fixed",inset:"0",zIndex:"99999",background:"#1119",display:"grid",placeItems:"center"});
          document.body.appendChild(overlay);
        }
        const managed = authMode === "managed";
        overlay.innerHTML = managed
          ? '<form style="background:white;color:#17202a;padding:24px;border-radius:12px;max-width:360px;width:calc(100% - 40px);box-shadow:0 12px 48px #0005;font:14px system-ui"><h2 style="margin:0 0 8px">Sign in</h2><p>Use your Anzma account.</p><label style="display:block">Email<input name="email" type="email" autocomplete="username" required style="display:block;width:100%;box-sizing:border-box;padding:10px;margin-top:6px"></label><label style="display:block;margin-top:12px">Password<input name="password" type="password" autocomplete="current-password" required style="display:block;width:100%;box-sizing:border-box;padding:10px;margin-top:6px"></label><p data-error role="alert" style="color:#a00;min-height:1.2em"></p><button style="padding:10px 16px">Sign in</button></form>'
          : '<form style="background:white;color:#17202a;padding:24px;border-radius:12px;max-width:360px;width:calc(100% - 40px);box-shadow:0 12px 48px #0005;font:14px system-ui"><h2 style="margin:0 0 8px">Sign in</h2><p>Enter the Core API bearer token provided by your operator.</p><label style="display:block">API token<input name="token" type="password" autocomplete="current-password" required style="display:block;width:100%;box-sizing:border-box;padding:10px;margin-top:6px"></label><p data-error role="alert" style="color:#a00;min-height:1.2em"></p><button style="padding:10px 16px">Continue</button></form>';
        const form = overlay.querySelector("form");
        overlay.style.display = "grid";
        form.querySelector("input").focus();
        form.onsubmit = async event => {
          event.preventDefault();
          const errorBox = form.querySelector("[data-error]");
          const button = form.querySelector("button");
          button.disabled = true;
          try {
            let response;
            if (managed) {
              response = await rawFetch("/auth/login", {method:"POST",headers:{"Content-Type":"application/json"},
                body:JSON.stringify({email:form.querySelector('[name="email"]').value,password:form.querySelector('[name="password"]').value})});
            } else {
              const token = form.querySelector('[name="token"]').value.trim();
              response = await rawFetch("/auth/session", {method:"POST",headers:{Authorization:`Bearer ${token}`}});
              if (response.ok) window.__anzmaApiToken = token;
            }
            if (response.status === 401) throw new Error(managed ? "Email or password is incorrect." : "The token was rejected. Check it with your operator.");
            if (!response.ok) throw new Error(`Authentication failed (HTTP ${response.status}).`);
            form.reset();
            overlay.style.display = "none";
            resolve(true);
          } catch (error) {
            errorBox.textContent = error.message || "Could not sign in.";
          } finally { button.disabled = false; }
        };
      };
      if (document.body) mount(); else document.addEventListener("DOMContentLoaded", mount, {once:true});
    });
  }

  (async () => {
    try {
      const modeResponse = await rawFetch("/auth/mode");
      if (modeResponse.ok) authMode = (await modeResponse.json()).mode || authMode;
      const probe = authMode === "managed" ? await rawFetch("/auth/me") : await rawFetch("/dashboard/overview?hours=1");
      if (probe.status === 401) await showLogin();
    } catch (_) {
      /* Let the page render its ordinary API-unavailable state during startup failures. */
    }
    resolveReady(true);
  })();

  window.fetch = async function (input, init) {
    const requestUrl = typeof input === "string" ? input : (input instanceof Request ? input.url : input.toString());
    const url = new URL(requestUrl, window.location.href);
    const options = {...(init || {})};
    if (url.origin === window.location.origin) {
      await ready;
      options.credentials = options.credentials || "same-origin";
      if (authMode === "managed" && ["POST","PUT","PATCH","DELETE"].includes((options.method || (input instanceof Request ? input.method : "GET")).toUpperCase())) {
        const headers = new Headers(input instanceof Request ? input.headers : undefined);
        new Headers(options.headers || {}).forEach((value, key) => headers.set(key, value));
        const csrf = cookieValue("anzma_csrf");
        if (csrf) headers.set("X-Anzma-CSRF", csrf);
        options.headers = headers;
      }
    }
    let response = await rawFetch(input, options);
    if (url.origin === window.location.origin && response.status === 401 &&
        !["/auth/session", "/auth/login", "/auth/logout", "/auth/mode", "/health", "/ready"].includes(url.pathname) &&
        !url.pathname.startsWith("/api/v1/ingest/")) {
      await showLogin();
      response = await rawFetch(input, options);
    }
    return response;
  };
})();

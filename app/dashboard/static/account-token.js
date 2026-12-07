(() => {
  const reset = window.location.pathname === "/reset-password";
  const status = document.getElementById("status");
  const form = document.getElementById("account-token-form");
  const token = new URLSearchParams(window.location.hash.slice(1)).get("token");
  // The fragment is never sent to the server. Remove it from browser history before any network request.
  window.history.replaceState(null, document.title, window.location.pathname + window.location.search);
  document.getElementById("title").textContent = reset ? "Reset your password" : "Accept your invitation";

  if (!token) {
    status.textContent = "This link is missing or has already been used. Ask your administrator for a new link.";
    form.hidden = true;
    return;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const password = document.getElementById("password").value;
    const confirmation = document.getElementById("confirm-password").value;
    if (password !== confirmation) {
      status.textContent = "The passwords do not match.";
      return;
    }
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    status.textContent = "Saving your password…";
    try {
      const response = await fetch(reset ? "/auth/reset-password" : "/auth/accept-invite", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token, password })
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result?.detail?.message || "This link is invalid or expired.");
      status.textContent = "Password saved. You can now sign in.";
      form.hidden = true;
    } catch (error) {
      status.textContent = error.message;
      button.disabled = false;
    }
  });
})();

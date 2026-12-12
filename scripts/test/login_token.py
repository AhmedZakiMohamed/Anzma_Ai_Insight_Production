"""Sign in against the disposable stack's API and print the session token (the anzma_session cookie value).

Usage: login_token.py BASE_URL EMAIL   (password from env ANZMA_ADMIN_PASSWORD). Prints only the token, nothing else.
Used by scripts/test/in_container.sh with a user created by scripts/create_first_admin.py in the stack's own database.
"""
import json
import os
import sys
import urllib.error
import urllib.request

base, email = sys.argv[1].rstrip("/"), sys.argv[2]
request = urllib.request.Request(
    base + "/auth/login", method="POST", headers={"Content-Type": "application/json"},
    data=json.dumps({"email": email, "password": os.environ["ANZMA_ADMIN_PASSWORD"]}).encode())
try:
    with urllib.request.urlopen(request, timeout=20) as response:
        cookies = response.headers.get_all("Set-Cookie") or []
except urllib.error.HTTPError as exc:
    print(f"login failed: HTTP {exc.code} {exc.read()[:200]!r}", file=sys.stderr)
    sys.exit(1)
for cookie in cookies:
    if cookie.startswith("anzma_session="):
        print(cookie.split(";", 1)[0].split("=", 1)[1])
        sys.exit(0)
print("login returned no anzma_session cookie", file=sys.stderr)
sys.exit(1)

"""HTTP Digest (RFC 7616, algorithm=SHA-256, qop=auth) for the EBO EWS transport.

Python port of the lab-proven ``ews_digest.ps1``. EBO challenges with ``algorithm=SHA-256``; this module accepts nothing else:
no MD5, no ``-sess`` variants, no ``auth-int``, no Basic, no ``userhash=true``. Anything unsupported raises ``DigestError``
(no fallback to another scheme, and no credentials are sent when the challenge is refused).

Secrets: the password, the Authorization header, realm, nonce, cnonce and opaque are held in memory only. They never appear in
log text, ``repr`` or exception messages (every message here is a fixed text).

``Sha256DigestAuth`` is a ``requests`` auth callable (``session.auth``). It needs no import of ``requests`` itself.
It is pinned to one origin: it never attaches an Authorization header to, and never answers a challenge from, any other origin.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import threading
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

__all__ = ["DigestError", "Sha256DigestAuth", "split_challenges", "parse_challenges", "select_challenge", "validate_challenge",
           "build_header", "new_cnonce", "sha256_hex", "origin_of"]


class DigestError(RuntimeError):
    """The server's Digest challenge cannot be answered under the SHA-256 / qop=auth rule. Messages are fixed texts."""


_SCHEMES = re.compile(r"^\s*(?:Digest|Basic|Negotiate|NTLM|Bearer)(?:\s|,|$)", re.IGNORECASE)
_DIGEST = re.compile(r"^\s*Digest\s+(?P<rest>.*)$", re.IGNORECASE | re.DOTALL)
_PARAM = re.compile(r'(?P<k>[A-Za-z0-9_\-*]+)\s*=\s*(?:"(?P<q>(?:[^"\\]|\\.)*)"|(?P<t>[^\s,"]+))')
_UNESCAPE = re.compile(r"\\(.)", re.DOTALL)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def new_cnonce() -> str:
    """128 random bits from the OS CSPRNG, hex encoded."""
    return secrets.token_hex(16)


def split_challenges(value: str | None) -> list[str]:
    """Split ONE WWW-Authenticate value into separate challenges. Quote-aware: a comma inside "..." never splits; a comma followed by a
    scheme name (Digest, Basic, Negotiate, NTLM, Bearer) starts a new challenge."""
    if not value or not value.strip():
        return []
    parts: list[str] = []
    buf: list[str] = []
    in_quotes = False
    i, n = 0, len(value)
    while i < n:
        c = value[i]
        if in_quotes and c == "\\" and i + 1 < n:
            buf.append(c)
            buf.append(value[i + 1])
            i += 2
            continue
        if c == '"':
            in_quotes = not in_quotes
        elif c == "," and not in_quotes and _SCHEMES.match(value[i + 1:]):
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(c)
        i += 1
    parts.append("".join(buf))
    return parts


def parse_challenges(header_values: str | Sequence[str] | None) -> list[dict[str, str]]:
    """One dict (lower-case keys, first occurrence wins) per Digest challenge found in the given WWW-Authenticate header value(s)."""
    if header_values is None:
        return []
    values = [header_values] if isinstance(header_values, str) else list(header_values)
    out: list[dict[str, str]] = []
    for value in values:
        for part in split_challenges(value):
            m = _DIGEST.match(part)
            if not m:
                continue
            params: dict[str, str] = {}
            for pm in _PARAM.finditer(m.group("rest")):
                key = pm.group("k").lower()
                if pm.group("q") is not None:
                    val = _UNESCAPE.sub(r"\1", pm.group("q"))
                else:
                    val = pm.group("t")
                params.setdefault(key, val)
            out.append(params)
    return out


def select_challenge(challenges: Sequence[Mapping[str, str]]) -> Mapping[str, str] | None:
    """The first challenge offering algorithm=SHA-256 (case-insensitive), else None. A challenge without ``algorithm`` means MD5 (RFC) and is not chosen."""
    for ch in challenges:
        if ch.get("algorithm", "").strip().lower() == "sha-256":
            return ch
    return None


def validate_challenge(ch: Mapping[str, str] | None) -> None:
    """Raise DigestError unless the challenge is usable with SHA-256 + qop=auth."""
    if ch is None:
        raise DigestError("digest: no usable challenge")
    if ch.get("algorithm", "").strip().lower() != "sha-256":
        raise DigestError("digest: algorithm is not SHA-256; no fallback to another algorithm or scheme")
    if not ch.get("nonce"):
        raise DigestError("digest: challenge has no nonce")
    if "realm" not in ch:
        raise DigestError("digest: challenge has no realm")
    if "auth" not in [q.strip().lower() for q in ch.get("qop", "").split(",")]:
        raise DigestError("digest: server does not offer qop=auth; auth-int and no-qop are not supported")
    if ch.get("userhash", "").strip().lower() == "true":
        raise DigestError("digest: userhash=true is not supported")
    if any(_CONTROL.search(ch.get(k, "")) for k in ("realm", "nonce", "opaque")):
        raise DigestError("digest: challenge contains control characters")


def _quote(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def build_header(username: str, password: str, method: str, uri: str, challenge: Mapping[str, str],
                 *, cnonce: str | None = None, nc: int = 1) -> str:
    """The Authorization header value (RFC 7616, SHA-256, qop=auth). For memory use only: never log or store it."""
    validate_challenge(challenge)
    if _CONTROL.search(username) or _CONTROL.search(uri):
        raise DigestError("digest: username or uri contains control characters")
    cnonce = cnonce or new_cnonce()
    ncv = f"{nc:08x}"
    realm, nonce = challenge["realm"], challenge["nonce"]
    ha1 = sha256_hex(f"{username}:{realm}:{password}")
    ha2 = sha256_hex(f"{method}:{uri}")
    response = sha256_hex(f"{ha1}:{nonce}:{ncv}:{cnonce}:auth:{ha2}")
    header = (f'Digest username="{_quote(username)}", realm="{_quote(realm)}", nonce="{_quote(nonce)}", uri="{_quote(uri)}", '
              f'algorithm=SHA-256, qop=auth, nc={ncv}, cnonce="{cnonce}", response="{response}"')
    if challenge.get("opaque"):
        header += f', opaque="{_quote(challenge["opaque"])}"'
    return header


def _request_uri(url: str) -> str:
    parts = urlsplit(url)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def origin_of(url: str | None) -> tuple[str, str, int] | None:
    """(scheme, lower-case host, port) of an http(s) URL, or None when it has no usable origin."""
    try:
        parts = urlsplit(str(url or ""))
        scheme, host = parts.scheme.lower(), (parts.hostname or "").lower()
        if scheme not in ("http", "https") or not host:
            return None
        return scheme, host, parts.port or (443 if scheme == "https" else 80)
    except ValueError:
        return None


_SENT_NC = re.compile(r"\bnc=([0-9a-f]{8})\b")
_SENT_NONCE = re.compile(r'\bnonce="((?:[^"\\]|\\.)*)"')
_MAX_NONCES = 16        # nonce counters kept; the oldest are forgotten (a server does not return to a nonce it has retired)


class Sha256DigestAuth:
    """``requests`` auth for one EBO account, pinned to ``origin`` (a URL; scheme, host and port are compared).

    * First request goes out without credentials; the 401 challenge is answered once with a Digest header. The accepted nonce is then
      reused with an incrementing nonce count (nc).
    * Every (nonce, nc) pair is issued exactly once, under a lock, whatever the thread interleaving.
    * ``_accepted`` becomes true only on a 2xx response to an Authorization header this object generated (it tags the prepared request it
      wrote the header on; caller-supplied headers are never tagged, and 3xx/4xx/5xx never count).
    * A 401 after our credentials were sent is retried at most ONCE, and only when ``_accepted`` is already true AND either (a) the server
      says ``stale=true`` (RFC 7616), or (b) the request reused a nonce (nc > 1) and the server now offers a DIFFERENT valid challenge
      (a nonce that expired without ``stale``). Any other 401 (a fresh nonce rejected, the same nonce again, credentials never accepted,
      stale=true from an account never accepted) is returned untouched: a rejected login is never retried, because repeated bad logins lock EBO accounts.
    * A challenge this class cannot answer (not SHA-256, no qop=auth, ...) raises DigestError BEFORE any credential is sent.
    * Without ``origin`` the pin is not enforced (kept for callers that predate it); the EBO client always sets it."""

    def __init__(self, username: str, password: str, origin: str | None = None):
        self._username = username
        self._password = password
        self._origin = origin_of(origin) if origin is not None else None
        if origin is not None and self._origin is None:
            raise DigestError("digest: the pinned origin is not a valid http(s) URL")
        self._lock = threading.Lock()
        self._challenge: Mapping[str, str] | None = None
        self._counts: dict[str, int] = {}
        self._accepted = False

    def __repr__(self) -> str:
        return "Sha256DigestAuth(...)"

    def __getstate__(self) -> Any:
        raise TypeError("Sha256DigestAuth holds credentials and cannot be serialised")

    # -- origin pin -------------------------------------------------------------
    def _check_origin(self, url: str | None) -> None:
        if self._origin is not None and origin_of(url) != self._origin:
            raise DigestError("digest: refused, the request or challenge is not from the configured EBO origin")

    # -- nonce counters (call with the lock held) --------------------------------
    def _next_nc(self, nonce: str) -> int:
        n = self._counts.pop(nonce, 0) + 1            # re-inserted below: most recently used last
        self._counts[nonce] = n
        while len(self._counts) > _MAX_NONCES:
            del self._counts[next(iter(self._counts))]
        return n

    # -- requests protocol ------------------------------------------------------
    def __call__(self, r):  # noqa: ANN001
        self._check_origin(r.url)
        with self._lock:
            if self._challenge is not None:
                nc = self._next_nc(self._challenge["nonce"])
                header = self._header(r.method, r.url, self._challenge, nc)
                r.headers["Authorization"] = header
                r._anzma_digest_header = header           # marks THIS header as ours; a caller-supplied Authorization never carries the mark
        r.register_hook("response", self._on_response)
        return r

    def _header(self, method: str | None, url: str | None, challenge: Mapping[str, str], nc: int) -> str:
        return build_header(self._username, self._password, (method or "GET").upper(), _request_uri(url or ""), challenge, nc=nc)

    def _on_response(self, r, **kwargs):  # noqa: ANN001
        sent = r.request.headers.get("Authorization")
        own = sent is not None and sent == getattr(r.request, "_anzma_digest_header", None)   # the header on the wire is exactly the one we built
        if r.status_code != 401:
            if own and 200 <= r.status_code < 300:
                self._accepted = True                  # ONLY place (with the retry below): a 2xx to a header we generated proves the credentials
            return r
        self._check_origin(r.url)
        self._check_origin(r.request.url)
        if sent is not None and not own:
            return r                                   # someone else's Authorization: never answered with our credentials
        challenges = parse_challenges(_www_authenticate(r))
        if not challenges:                             # not a Digest server at all: nothing to answer, and nothing to fall back to
            if sent is not None:
                return r
            raise DigestError("digest: the server did not offer a Digest challenge; no fallback to another scheme")
        chosen = select_challenge(challenges)
        if chosen is None:
            raise DigestError("digest: the server did not offer algorithm=SHA-256; no fallback to MD5, Basic or another scheme")
        validate_challenge(chosen)
        if sent is not None and not self._may_refresh(sent, chosen):
            return r                                   # credentials rejected: never retried (repeated bad logins lock EBO accounts)
        if not _replayable(r.request.body):
            return r
        with self._lock:
            self._challenge = dict(chosen)
            header = self._header(r.request.method, r.request.url, self._challenge, self._next_nc(chosen["nonce"]))
        from requests.cookies import extract_cookies_to_jar
        r.content                                      # drain, so the connection is reusable
        r.close()
        retry = r.request.copy()
        extract_cookies_to_jar(retry._cookies, r.request, r.raw)
        retry.prepare_cookies(retry._cookies)
        retry.headers["Authorization"] = header
        retry._anzma_digest_header = header
        answer = r.connection.send(retry, **kwargs)    # this response does not pass through the hooks again: at most ONE retry
        if 200 <= answer.status_code < 300:
            self._accepted = True
        answer.history.append(r)
        answer.request = retry
        return answer

    def _may_refresh(self, sent: str, chosen: Mapping[str, str]) -> bool:
        """A 401 followed OUR Authorization header: may it be answered once more with ``chosen``?
        Never unless this account was accepted before (a 2xx to one of our headers): credentials not yet proven valid get no second attempt,
        whatever the server claims. Then: ``stale=true``, or a reused nonce (nc > 1) answered with a different valid challenge."""
        if not self._accepted:
            return False
        if chosen.get("stale", "").strip().lower() == "true":
            return True
        m_nc, m_nonce = _SENT_NC.search(sent), _SENT_NONCE.search(sent)
        if not (m_nc and m_nonce):
            return False
        used_nonce = _UNESCAPE.sub(r"\1", m_nonce.group(1))
        return int(m_nc.group(1), 16) > 1 and chosen["nonce"] != used_nonce


def _www_authenticate(r) -> list[str]:  # noqa: ANN001
    """Every WWW-Authenticate header line (a server may send one challenge per line)."""
    raw = getattr(getattr(r, "raw", None), "headers", None)
    getlist = getattr(raw, "getlist", None)
    if getlist is not None:
        values = list(getlist("WWW-Authenticate"))
        if values:
            return values
    joined = r.headers.get("WWW-Authenticate")
    return [joined] if joined else []


def _replayable(body: Any) -> bool:
    return body is None or isinstance(body, (bytes, str))

"""HTTP Digest SHA-256 (RFC 7616, qop=auth) for the EBO EWS client. Nothing here touches a real EBO server: the integration tests talk only to a
throw-away fake server bound to 127.0.0.1 on an ephemeral port."""
from __future__ import annotations

import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from connectors.ebo_ews import digest as dg
from connectors.ebo_ews.digest import DigestError, Sha256DigestAuth

RFC = {"realm": "http-auth@example.org", "nonce": "7ypf/xlj9XXwfDPEoM4URrv/xwf94BcCAzFZH4GiTo0v", "qop": "auth, auth-int",
       "algorithm": "SHA-256", "opaque": "FQhe/qaU925kfnzjCev0ciny7QMkPqMAFRtzCUYo5tdS"}
RFC_CNONCE = "f2/wE4q74E6zIJEtWaHKaf5wv/H5QzzpXusqGemxURZJ"
RFC_RESPONSE = "753927fa0e85d155564e2e272a28d1802ca10daf4496794697cf8db5856cb6c1"
GOOD = {"realm": "EBO", "nonce": "abc123", "qop": "auth", "algorithm": "SHA-256"}


# ----------------------------------------------------------------------------- pure functions
def test_rfc7616_sha256_public_test_vector():
    h = dg.build_header("Mufasa", "Circle of Life", "GET", "/dir/index.html", RFC, cnonce=RFC_CNONCE, nc=1)
    assert f'response="{RFC_RESPONSE}"' in h
    assert 'algorithm=SHA-256' in h and 'qop=auth' in h and 'nc=00000001' in h and f'cnonce="{RFC_CNONCE}"' in h
    assert 'opaque="FQhe/qaU925kfnzjCev0ciny7QMkPqMAFRtzCUYo5tdS"' in h and 'username="Mufasa"' in h


def test_response_changes_with_nc_method_uri_and_password():
    base = dg.build_header("u", "p", "POST", "/x", GOOD, cnonce="c", nc=1)
    for other in (dg.build_header("u", "p", "POST", "/x", GOOD, cnonce="c", nc=2),
                  dg.build_header("u", "p", "GET", "/x", GOOD, cnonce="c", nc=1),
                  dg.build_header("u", "p", "POST", "/y", GOOD, cnonce="c", nc=1),
                  dg.build_header("u", "q", "POST", "/x", GOOD, cnonce="c", nc=1)):
        assert other.split('response="')[1] != base.split('response="')[1]
    assert "nc=00000002" in dg.build_header("u", "p", "POST", "/x", GOOD, cnonce="c", nc=2)


def test_quoted_strings_are_escaped_and_opaque_is_optional():
    h = dg.build_header('a"b\\c', "p", "GET", "/", GOOD, cnonce="c")
    assert 'username="a\\"b\\\\c"' in h and "opaque" not in h


def test_cnonce_is_random_hex_128_bits():
    a, b = dg.new_cnonce(), dg.new_cnonce()
    assert a != b and len(a) == 32 and int(a, 16) >= 0


def test_challenge_parsing_quotes_commas_and_multiple_challenges():
    value = ('Basic realm="x", Digest realm="a,b \\"q\\" c", qop="auth,auth-int", algorithm=MD5, nonce="n1", '
             'Digest realm="EBO", qop="auth", algorithm=SHA-256, nonce="n2,with,commas", stale=TRUE, opaque="o"')
    ch = dg.parse_challenges(value)
    assert len(ch) == 2
    assert ch[0]["realm"] == 'a,b "q" c' and ch[0]["algorithm"] == "MD5" and ch[0]["qop"] == "auth,auth-int"
    assert ch[1]["nonce"] == "n2,with,commas" and ch[1]["stale"] == "TRUE" and ch[1]["algorithm"] == "SHA-256"
    assert dg.select_challenge(ch) is ch[1]
    assert dg.parse_challenges(['Digest realm="a", nonce="1", algorithm=SHA-256', 'Basic realm="b"'])[0]["realm"] == "a"
    assert dg.parse_challenges(None) == [] and dg.parse_challenges("Basic realm=x") == [] and dg.split_challenges("  ") == []


def test_first_duplicate_parameter_wins_and_keys_are_lowercased():
    assert dg.parse_challenges('Digest NONCE="1", nonce="2", Realm="r"')[0] == {"nonce": "1", "realm": "r"}


def test_only_sha256_is_selected_md5_and_missing_algorithm_are_not():
    assert dg.select_challenge(dg.parse_challenges('Digest realm="r", nonce="n", qop="auth"')) is None      # no algorithm = MD5 by RFC
    assert dg.select_challenge(dg.parse_challenges('Digest realm="r", nonce="n", algorithm=MD5')) is None
    assert dg.select_challenge(dg.parse_challenges('Digest realm="r", nonce="n", algorithm="sha-256"')) is not None


@pytest.mark.parametrize("change,fragment", [
    ({"algorithm": "MD5"}, "SHA-256"), ({"algorithm": "SHA-256-sess"}, "SHA-256"), ({"algorithm": "SHA-512-256"}, "SHA-256"),
    ({"nonce": ""}, "nonce"), ({"nonce": None}, "nonce"), ({"realm": None}, "realm"),
    ({"qop": "auth-int"}, "qop=auth"), ({"qop": None}, "qop=auth"), ({"qop": ""}, "qop=auth"),
    ({"userhash": "true"}, "userhash"), ({"nonce": "a\r\nX-Evil: 1"}, "control"),
])
def test_unsupported_or_invalid_challenges_are_refused(change, fragment):
    ch = {**GOOD, **change}
    ch = {k: v for k, v in ch.items() if v is not None}
    with pytest.raises(DigestError, match=fragment):
        dg.validate_challenge(ch)
    with pytest.raises(DigestError):
        dg.build_header("u", "p", "GET", "/", ch)


def test_no_challenge_is_refused_and_qop_list_with_auth_is_accepted():
    with pytest.raises(DigestError):
        dg.validate_challenge(None)
    dg.validate_challenge({**GOOD, "qop": "auth-int, AUTH"})


def test_errors_and_repr_never_contain_secrets(caplog):
    caplog.set_level(logging.DEBUG)
    auth = Sha256DigestAuth("alice", "hunter2")
    assert "hunter2" not in repr(auth) and "alice" not in repr(auth)
    with pytest.raises(TypeError):
        import pickle
        pickle.dumps(auth)
    with pytest.raises(DigestError) as e:
        dg.build_header("alice", "hunter2", "GET", "/", {**GOOD, "algorithm": "MD5", "nonce": "SECRETNONCE", "realm": "SECRETREALM"})
    for secret in ("hunter2", "SECRETNONCE", "SECRETREALM", "alice"):
        assert secret not in str(e.value)
    assert "hunter2" not in caplog.text


# ----------------------------------------------------------------------------- loopback fake server (RFC 7616 verifier)
ThreadingHTTPServer.daemon_threads = True


class FakeEbo:
    """Verifies SHA-256 digests with its own independent computation. ``script`` lets a test change the challenge per request number."""

    def __init__(self, *, user="svc", password="pw", challenge=None, stale_after=None, always_stale=False, wrong_realm=False):
        self.user, self.password = user, password
        self.challenge = challenge or {"realm": "EBO", "qop": "auth", "algorithm": "SHA-256"}
        self.stale_after = stale_after          # request count after which the current nonce expires (answered with stale=true)
        self.always_stale = always_stale
        self.nonce_no = 1
        self.log: list[tuple[str, str, bool, bytes]] = []   # method, path, authorised, body
        self.seen_nc: list[str] = []
        self.accepted = 0
        self.stale_flag = True          # False: an expired nonce is announced WITHOUT stale=true (a plain 401 with a new challenge)
        self.rotate = False             # True: every rejected authorised attempt is answered with a NEW nonce
        self.reject_after = None        # accepted-count after which every authorised attempt is rejected (credentials "revoked")
        self._mx = threading.Lock()
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                self.handle_any()

            def do_GET(self):
                self.handle_any()

            def handle_any(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                with outer._mx:
                    ok = outer.check(self.command, self.path, self.headers.get("Authorization"))
                    outer.log.append((self.command, self.path, ok, body))
                    if ok == "ok":
                        out, status = b"<ok/>", 200
                        outer.accepted += 1
                    else:
                        out, status = b"", 401
                        if outer.rotate and ok in ("bad", "stale"):
                            outer.nonce_no += 1
                    www = outer.www(stale=(ok == "stale")) if status == 401 else ""
                self.send_response(status)
                if status == 401:
                    self.send_header("WWW-Authenticate", www)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def nonce(self):
        return f"nonce-{self.nonce_no}"

    def www(self, stale=False):
        ch = ", ".join(f'{k}="{v}"' for k, v in self.challenge.items())
        return f'Digest {ch}, nonce="{self.nonce()}"' + (", stale=true" if stale and self.stale_flag else "")

    def check(self, method, path, header):
        if not header:
            return "none"
        p = {m.group("k"): (m.group("q") if m.group("q") is not None else m.group("t")) for m in dg._PARAM.finditer(header[7:])}
        if p.get("algorithm") != "SHA-256" or p.get("qop") != "auth" or p.get("uri") != path or p.get("username") != self.user:
            return "bad"
        if p["nonce"] != self.nonce():
            return "stale"
        if self.reject_after is not None and self.accepted >= self.reject_after:
            return "bad"
        if self.always_stale or (self.stale_after is not None and self.accepted >= self.stale_after):
            self.nonce_no += 1
            self.stale_after = None
            return "stale"
        import hashlib
        h = lambda s: hashlib.sha256(s.encode()).hexdigest()  # noqa: E731
        ha1 = h(f'{self.user}:{self.challenge["realm"]}:{self.password}')
        expect = h(f'{ha1}:{p["nonce"]}:{p["nc"]}:{p["cnonce"]}:auth:{h(f"{method}:{path}")}')
        if expect != p["response"] or p["nc"] in self.seen_nc_for(p["nonce"]):
            return "bad"
        self.seen_nc.append(f'{p["nonce"]}/{p["nc"]}')
        return "ok"

    def seen_nc_for(self, nonce):
        return [x.split("/")[1] for x in self.seen_nc if x.split("/")[0] == nonce]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def ebo():
    servers = []

    def make(**kw):
        servers.append(FakeEbo(**kw))
        return servers[-1]
    yield make
    for s in servers:
        s.close()


def session(auth):
    requests = pytest.importorskip("requests")
    s = requests.Session()
    s.auth, s.trust_env = auth, False
    return s


def test_handshake_then_nonce_reuse_with_incrementing_nc(ebo):
    srv = ebo()
    s = session(Sha256DigestAuth("svc", "pw"))
    r1 = s.post(srv.url + "/EcoStruxure/DataExchange?x=1", data=b"<soap>1</soap>")
    r2 = s.post(srv.url + "/EcoStruxure/DataExchange?x=1", data=b"<soap>2</soap>")
    assert r1.status_code == r2.status_code == 200
    assert [(a, b) for _m, _p, a, b in srv.log] == [("none", b"<soap>1</soap>"), ("ok", b"<soap>1</soap>"), ("ok", b"<soap>2</soap>")]   # body replayed intact
    assert srv.seen_nc == ["nonce-1/00000001", "nonce-1/00000002"]


def test_stale_true_gets_exactly_one_fresh_nonce_retry(ebo):
    srv = ebo(stale_after=1)
    s = session(Sha256DigestAuth("svc", "pw"))
    assert s.post(srv.url + "/p", data=b"a").status_code == 200
    r = s.post(srv.url + "/p", data=b"b")                    # nonce-1 expired: stale=true -> fresh nonce -> accepted
    assert r.status_code == 200
    assert srv.seen_nc == ["nonce-1/00000001", "nonce-2/00000001"]
    assert [b for *_x, b in srv.log].count(b"b") == 2        # sent twice: stale attempt + retry


def test_repeated_stale_is_not_retried_forever(ebo):
    srv = ebo(always_stale=True)
    s = session(Sha256DigestAuth("svc", "pw"))
    r = s.post(srv.url + "/p", data=b"a")
    assert r.status_code == 401
    assert len(srv.log) == 2                                  # challenge + ONE authenticated attempt, then stop


def test_wrong_password_is_sent_once_and_never_retried(ebo):
    srv = ebo()
    s = session(Sha256DigestAuth("svc", "WRONG"))
    assert s.post(srv.url + "/p", data=b"a").status_code == 401
    assert [a for _m, _p, a, _b in srv.log] == ["none", "bad"]


def test_md5_only_server_is_refused_and_no_credentials_are_sent(ebo):
    srv = ebo(challenge={"realm": "EBO", "qop": "auth", "algorithm": "MD5"})
    s = session(Sha256DigestAuth("svc", "pw"))
    with pytest.raises(DigestError, match="SHA-256"):
        s.post(srv.url + "/p", data=b"a")
    assert [a for _m, _p, a, _b in srv.log] == ["none"]       # the password never left the process


def test_qop_auth_int_only_server_is_refused(ebo):
    srv = ebo(challenge={"realm": "EBO", "qop": "auth-int", "algorithm": "SHA-256"})
    with pytest.raises(DigestError, match="qop=auth"):
        session(Sha256DigestAuth("svc", "pw")).post(srv.url + "/p", data=b"a")
    assert len(srv.log) == 1


def test_basic_only_server_is_not_answered(ebo):
    requests = pytest.importorskip("requests")
    srv = ebo()
    srv.www = lambda stale=False: 'Basic realm="EBO"'
    with pytest.raises(DigestError, match="Digest"):
        session(Sha256DigestAuth("svc", "pw")).post(srv.url + "/p", data=b"a")
    assert len(srv.log) == 1 and requests


# ----------------------------------------------------------------------------- the EBO client uses it
def test_zeep_client_session_uses_the_strict_digest_auth(tmp_path):
    pytest.importorskip("zeep")
    from connectors.ebo_ews.client import ZeepEwsClient
    from connectors.ebo_ews.config import EboConfig
    from tests.unit.test_ebo_saved_wsdl import WSDL
    f = tmp_path / "s.wsdl"
    f.write_text(WSDL.format(imp=""))
    c = ZeepEwsClient(EboConfig(base_url="https://ebo.example.test", user="u", password="p"), wsdl_file=f)
    client, _service = c._zeep_service()
    sess = client.transport.session
    assert isinstance(sess.auth, Sha256DigestAuth) and sess.verify is True and sess.trust_env is False


def _client_error(exc_type, message_part, monkeypatch, raised):
    from connectors.ebo_ews import client as cl
    from connectors.ebo_ews.config import EboConfig
    c = cl.ZeepEwsClient(EboConfig(base_url="https://ebo.example.test", user="u", password="p"),
                         invoker=lambda op, payload: (_ for _ in ()).throw(raised))
    with pytest.raises(exc_type) as e:
        c.get_web_service_information()
    assert message_part in str(e.value)
    return c


def test_client_maps_digest_refusal_to_a_fixed_transport_error_without_tripping(monkeypatch):
    from connectors.ebo_ews import client as cl
    c = _client_error(cl.EwsTransportError, "SHA-256", monkeypatch, DigestError("digest: algorithm is not SHA-256; no fallback"))
    assert not c.tripped


def test_client_authentication_failure_trips_the_breaker(monkeypatch):
    from connectors.ebo_ews import client as cl
    c = _client_error(cl.AuthenticationFailed, "401", monkeypatch, cl.HttpStatusError(401))
    assert c.tripped
    with pytest.raises(cl.AuthenticationFailed):
        c.get_web_service_information()


def test_end_to_end_soap_post_through_the_real_connector_session_against_loopback(ebo, tmp_path):
    """The connector's own session settings (auth, no env proxies, redirects refused) against the fake server: a POST with a body,
    challenge, authenticated retry, and a second call on the reused nonce."""
    pytest.importorskip("zeep")
    from connectors.ebo_ews.client import ZeepEwsClient
    from connectors.ebo_ews.config import EboConfig
    from tests.unit.test_ebo_saved_wsdl import WSDL
    srv = ebo()
    f = tmp_path / "s.wsdl"
    f.write_text(WSDL.format(imp=""))
    c = ZeepEwsClient(EboConfig(base_url=srv.url, user="svc", password="pw"), wsdl_file=f)
    client, _ = c._zeep_service()
    sess = client.transport.session
    assert sess.post(srv.url + "/EcoStruxure/DataExchange", data=b"<s/>").status_code == 200
    assert sess.post(srv.url + "/EcoStruxure/DataExchange", data=b"<s/>").status_code == 200
    assert [t["digest_leg"] for t in c.take_trace()] == [False, True, True]


# ----------------------------------------------------------------------------- P0: nonce expiry without stale=true
def test_reused_nonce_expired_without_stale_gets_exactly_one_refresh(ebo):
    srv = ebo(stale_after=1)
    srv.stale_flag = False
    s = session(Sha256DigestAuth("svc", "pw", origin=srv.url))
    assert s.post(srv.url + "/p", data=b"a").status_code == 200            # nonce-1, nc=1 (account now known-good)
    assert s.post(srv.url + "/p", data=b"b").status_code == 200            # nonce-1 nc=2 rejected, new valid challenge, retried once
    assert srv.seen_nc == ["nonce-1/00000001", "nonce-2/00000001"]
    assert [a for _m, _p, a, b in srv.log if b == b"b"] == ["stale", "ok"]


def test_the_refresh_is_attempted_once_even_if_the_new_nonce_is_rejected_too(ebo):
    srv = ebo()
    srv.rotate, srv.stale_flag = True, False
    s = session(Sha256DigestAuth("svc", "pw", origin=srv.url))
    assert s.post(srv.url + "/p", data=b"a").status_code == 200
    srv.reject_after = 1                                                    # credentials revoked: every later attempt fails with a new nonce
    r = s.post(srv.url + "/p", data=b"b")
    assert r.status_code == 401
    assert [a for _m, _p, a, b in srv.log if b == b"b"] == ["bad", "bad"]   # the original attempt and ONE retry, never a third


def test_a_fresh_nonce_401_is_never_retried_without_stale(ebo):
    srv = ebo(password="other")                                             # wrong password
    srv.rotate, srv.stale_flag = True, False
    s = session(Sha256DigestAuth("svc", "pw", origin=srv.url))
    assert s.post(srv.url + "/p", data=b"a").status_code == 401
    assert [a for _m, _p, a, _b in srv.log] == ["none", "bad"]
    assert s.post(srv.url + "/p", data=b"a").status_code == 401              # next call sends nc=2; the new nonce is NOT trusted: never accepted
    assert [a for _m, _p, a, _b in srv.log] == ["none", "bad", "stale"]      # exactly one more attempt (old nonce, rotated away), no refresh retry


def test_a_new_challenge_is_not_followed_when_it_is_not_sha256(ebo):
    srv = ebo(stale_after=1)
    srv.stale_flag = False
    s = session(Sha256DigestAuth("svc", "pw", origin=srv.url))
    s.post(srv.url + "/p", data=b"a")
    srv.challenge = {"realm": "EBO", "qop": "auth", "algorithm": "MD5"}
    with pytest.raises(DigestError, match="SHA-256"):
        s.post(srv.url + "/p", data=b"b")


# ----------------------------------------------------------------------------- P1: origin pinning
def test_no_header_is_ever_sent_to_another_origin(ebo):
    a, b = ebo(), ebo()
    auth = Sha256DigestAuth("svc", "pw", origin=a.url)
    s = session(auth)
    assert s.post(a.url + "/p", data=b"x").status_code == 200               # pinned origin works and now holds a challenge
    with pytest.raises(DigestError, match="origin"):
        s.post(b.url + "/p", data=b"x")                                     # same host, other port = other origin
    assert b.log == []                                                      # nothing reached the other server at all


def test_origin_comparison_is_by_scheme_host_and_port():
    assert dg.origin_of("https://EBO.example:443/x") == dg.origin_of("https://ebo.example/y")
    assert dg.origin_of("https://ebo.example") != dg.origin_of("http://ebo.example")
    assert dg.origin_of("https://ebo.example") != dg.origin_of("https://ebo.example:8443")
    assert dg.origin_of("ftp://x") is None and dg.origin_of("") is None and dg.origin_of(None) is None
    with pytest.raises(DigestError):
        Sha256DigestAuth("u", "p", origin="not a url")


def test_a_challenge_from_another_origin_is_rejected_before_anything_is_computed():
    requests = pytest.importorskip("requests")
    auth = Sha256DigestAuth("svc", "pw", origin="https://ebo.example.test")
    req = requests.Request("POST", "https://ebo.example.test/x", data=b"x").prepare()
    resp = requests.Response()
    resp.status_code, resp.request, resp.url = 401, req, "https://evil.example.test/x"   # e.g. an unexpected hop
    resp.headers["WWW-Authenticate"] = 'Digest realm="r", nonce="n", qop="auth", algorithm=SHA-256'
    with pytest.raises(DigestError, match="origin"):
        auth._on_response(resp)
    assert "Authorization" not in req.headers


def test_the_connector_session_is_pinned_to_the_configured_origin(tmp_path):
    pytest.importorskip("zeep")
    from connectors.ebo_ews.client import ZeepEwsClient
    from connectors.ebo_ews.config import EboConfig
    from tests.unit.test_ebo_saved_wsdl import WSDL
    f = tmp_path / "s.wsdl"
    f.write_text(WSDL.format(imp=""))
    c = ZeepEwsClient(EboConfig(base_url="https://ebo.example.test", user="u", password="p"), wsdl_file=f)
    client, _ = c._zeep_service()
    with pytest.raises(DigestError, match="origin"):                         # rejected while the request is prepared: no DNS, no connection
        client.transport.session.get("https://elsewhere.example.test/x")


# ----------------------------------------------------------------------------- P0: concurrency
def _run_threads(n, target):
    errors, threads = [], [threading.Thread(target=lambda i=i: _guard(target, i, errors)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not any(t.is_alive() for t in threads)
    assert not errors, errors


def _guard(fn, i, errors):
    try:
        fn(i)
    except BaseException as exc:  # noqa: BLE001
        errors.append(repr(exc)[:200])


def test_concurrent_requests_never_reuse_a_nonce_and_count_pair(ebo):
    srv = ebo()
    auth = Sha256DigestAuth("svc", "pw", origin=srv.url)
    codes = []

    def work(i):
        s = session(auth)                                                    # one Session per thread, ONE shared auth object
        for _ in range(6):
            codes.append(s.post(srv.url + "/p", data=b"x").status_code)

    _run_threads(12, work)
    assert codes.count(200) == 72
    assert len(srv.seen_nc) == len(set(srv.seen_nc)) == 72                   # the server rejects any repeated pair; none was ever repeated


def test_concurrent_first_requests_sharing_one_server_nonce_get_distinct_counts(ebo):
    srv = ebo()                                                              # this server hands the SAME nonce to every unauthenticated request
    auth = Sha256DigestAuth("svc", "pw", origin=srv.url)
    _run_threads(16, lambda i: session(auth).post(srv.url + "/p", data=b"x"))
    assert srv.accepted == 16 and len(set(srv.seen_nc)) == 16


def test_nonce_refresh_under_concurrency_keeps_every_pair_unique_and_loses_nothing_when_serialised(ebo):
    """Unserialised (the auth object alone): the safety invariant holds, no (nonce, nc) pair is ever repeated, and the refresh happens.
    A request that was already in flight on the expired nonce at nc=1 is, by design, not retried (a fresh-nonce 401); the connector's
    client serialises exchanges per client, which is the second half of this test: with that lock every request is accepted."""
    srv = ebo(stale_after=10)
    srv.stale_flag = False
    auth = Sha256DigestAuth("svc", "pw", origin=srv.url)

    def work(i):
        s = session(auth)
        for _ in range(5):
            s.post(srv.url + "/p", data=b"x")

    _run_threads(8, work)
    assert len(srv.seen_nc) == len(set(srv.seen_nc)) and any(x.startswith("nonce-2/") for x in srv.seen_nc)

    srv2 = ebo(stale_after=10)
    srv2.stale_flag = False
    auth2, client_lock, codes = Sha256DigestAuth("svc", "pw", origin=srv2.url), threading.RLock(), []

    def serialised(i):
        s = session(auth2)
        for _ in range(5):
            with client_lock:                                                # what ZeepEwsClient._send does
                codes.append(s.post(srv2.url + "/p", data=b"x").status_code)

    _run_threads(8, serialised)
    assert codes.count(200) == 40 and len(set(srv2.seen_nc)) == len(srv2.seen_nc)
    assert any(x.startswith("nonce-2/") for x in srv2.seen_nc)


def test_one_client_never_runs_two_ews_exchanges_at_once():
    from connectors.ebo_ews import client as cl
    from connectors.ebo_ews.config import EboConfig
    import time
    state = {"now": 0, "max": 0}
    guard = threading.Lock()

    def invoker(op, payload):
        with guard:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.05)
        with guard:
            state["now"] -= 1
        return {}

    c = cl.ZeepEwsClient(EboConfig(base_url="https://ebo.example.test", user="u", password="p"), invoker=invoker)
    _run_threads(8, lambda i: c.get_web_service_information())
    assert state["max"] == 1


# ----------------------------------------------------------------------------- retry-safety: when is an account "accepted", and who may retry
ORIGIN = "https://ebo.example.test"
URL = ORIGIN + "/EcoStruxure/DataExchange"
SHA = 'Digest realm="EBO", nonce="{n}", qop="auth", algorithm=SHA-256'


def _prepared(auth, foreign=None, with_challenge=True):
    """A request prepared through ``auth`` (so it carries OUR header when a challenge is known), or one that carries only a foreign header."""
    requests = pytest.importorskip("requests")
    if with_challenge:
        auth._challenge, auth._counts = dict(GOOD, nonce="n1"), {}
    req = requests.Request("POST", URL, data=b"x", headers={"Authorization": foreign} if foreign else {}).prepare()
    return auth(req) if not foreign else req


def _response(req, status, www=None):
    requests = pytest.importorskip("requests")
    r = requests.Response()
    r.status_code, r.request, r.url = status, req, URL
    if www:
        r.headers["WWW-Authenticate"] = www
    return r


def test_accepted_is_false_until_a_2xx_answers_our_own_header():
    auth = Sha256DigestAuth("svc", "pw", origin=ORIGIN)
    assert auth._accepted is False
    req = _prepared(auth)
    assert req.headers["Authorization"].startswith("Digest ") and getattr(req, "_anzma_digest_header", None) == req.headers["Authorization"]
    auth._on_response(_response(req, 200))
    assert auth._accepted is True


@pytest.mark.parametrize("status", [200, 204, 302, 403, 404, 500, 502, 503])
def test_a_foreign_authorization_header_never_proves_the_account(status):
    auth = Sha256DigestAuth("svc", "pw", origin=ORIGIN)
    req = _prepared(auth, foreign="Bearer caller-token", with_challenge=False)
    auth._on_response(_response(req, status))
    assert auth._accepted is False
    forged = _prepared(auth, foreign="Digest username=\"x\", realm=\"r\"", with_challenge=False)   # looks like Digest, still not ours
    auth._on_response(_response(forged, status))
    assert auth._accepted is False


@pytest.mark.parametrize("status", [301, 302, 307, 400, 403, 404, 429, 500, 502, 503])
def test_our_own_header_followed_by_3xx_4xx_or_5xx_does_not_prove_the_account(status):
    auth = Sha256DigestAuth("svc", "pw", origin=ORIGIN)
    auth._on_response(_response(_prepared(auth), status))
    assert auth._accepted is False


def test_a_changed_header_is_no_longer_ours():
    auth = Sha256DigestAuth("svc", "pw", origin=ORIGIN)
    req = _prepared(auth)
    req.headers["Authorization"] = req.headers["Authorization"] + " "     # altered after we wrote it
    auth._on_response(_response(req, 200))
    assert auth._accepted is False


def test_a_foreign_authorization_header_is_never_answered_with_our_credentials():
    auth = Sha256DigestAuth("svc", "pw", origin=ORIGIN)
    req = _prepared(auth, foreign="Bearer caller-token", with_challenge=False)
    r = _response(req, 401, SHA.format(n="n9"))
    assert auth._on_response(r) is r and auth._challenge is None and req.headers["Authorization"] == "Bearer caller-token"


@pytest.mark.parametrize("accepted", [False, True])
@pytest.mark.parametrize("case,www_nonce,stale,nc", [
    ("stale", "n2", True, 1), ("stale-reused", "n2", True, 3), ("expired-reused-nonce", "n2", False, 3),
    ("fresh-nonce-rejected", "n2", False, 1), ("same-nonce-again", "n1", False, 3)])
def test_retry_decision_matrix(accepted, case, www_nonce, stale, nc):
    """Both retry paths (stale=true and reused-nonce refresh) need an accepted account; nothing else changes the outcome."""
    auth = Sha256DigestAuth("svc", "pw", origin=ORIGIN)
    auth._accepted = accepted
    sent = dg.build_header("svc", "pw", "POST", "/x", dict(GOOD, nonce="n1"), cnonce="c", nc=nc)
    chosen = dict(GOOD, nonce=www_nonce, **({"stale": "true"} if stale else {}))
    expected = accepted and case in ("stale", "stale-reused", "expired-reused-nonce")
    assert auth._may_refresh(sent, chosen) is expected


def test_stale_true_for_an_account_never_accepted_is_not_retried(ebo):
    srv = ebo(always_stale=True)                                              # every authorised attempt is answered "stale=true"
    auth = Sha256DigestAuth("svc", "pw", origin=srv.url)
    s = session(auth)
    s.post(srv.url + "/p", data=b"a")                                         # unauthenticated 401, then ONE credential send
    assert [a for _m, _p, a, _b in srv.log] == ["none", "stale"]
    r = s.post(srv.url + "/p", data=b"a")                                     # next request carries our header (nc=2): stale=true again
    assert r.status_code == 401 and auth._accepted is False
    assert [a for _m, _p, a, _b in srv.log] == ["none", "stale", "stale"]     # no retry: one credential send per request, never two


def test_stale_true_after_an_accepted_login_is_retried_exactly_once(ebo):
    srv = ebo(stale_after=1)
    auth = Sha256DigestAuth("svc", "pw", origin=srv.url)
    s = session(auth)
    assert s.post(srv.url + "/p", data=b"a").status_code == 200 and auth._accepted is True
    assert s.post(srv.url + "/p", data=b"b").status_code == 200
    assert [a for _m, _p, a, b in srv.log if b == b"b"] == ["stale", "ok"]


def test_reused_nonce_without_a_proven_account_gets_no_second_attempt(ebo):
    srv = ebo(password="other")                                               # wrong password; the server rotates nonces, no stale flag
    srv.rotate, srv.stale_flag = True, False
    auth = Sha256DigestAuth("svc", "pw", origin=srv.url)
    s = session(auth)
    s.post(srv.url + "/p", data=b"a")
    s.post(srv.url + "/p", data=b"a")                                         # nc=2 on a rotated nonce: the old rule would have retried
    assert auth._accepted is False
    assert [a for _m, _p, a, _b in srv.log] == ["none", "bad", "stale"]


def test_retry_that_succeeds_proves_the_account_and_a_failed_one_does_not(ebo):
    srv = ebo()
    auth = Sha256DigestAuth("svc", "pw", origin=srv.url)
    session(auth).post(srv.url + "/p", data=b"a")                             # first leg: the credential send IS the retry path here
    assert auth._accepted is True
    bad = ebo(password="other")
    auth2 = Sha256DigestAuth("svc", "pw", origin=bad.url)
    session(auth2).post(bad.url + "/p", data=b"a")
    assert auth2._accepted is False


# ----------------------------------------------------------------------------- a rejected login trips the breaker whatever the 401 body is
REAL_WSDL = __import__("pathlib").Path(__file__).resolve().parents[2] / "local_out" / "ebo_p5000.wsdl"
BODIES = {"empty": (b"", "text/plain"), "html": (b"<html><body>Unauthorized</body></html>\n", "text/html"),
          "xml": (b"<error>Unauthorized</error>", "text/xml"), "soap-fault": (
              b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><s:Fault><s:Code><s:Value>s:Sender</s:Value></s:Code>'
              b'<s:Reason><s:Text xml:lang="en">no</s:Text></s:Reason></s:Fault></s:Body></s:Envelope>', "application/soap+xml")}


@pytest.fixture
def rejecting():
    """Loopback server that rejects EVERY request with a valid SHA-256 challenge, a chosen status and body. Records (carried Authorization?)."""
    servers = []

    def make(body, ctype, status=401):
        hits = []

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                hits.append(self.headers.get("Authorization") is not None)
                self.send_response(status)
                self.send_header("WWW-Authenticate", 'Digest realm="EBO", qop="auth", algorithm=SHA-256, nonce="n%d"' % len(hits))
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST

        class Quiet(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):       # the client may close first once it has seen the 401: not an error here
                pass

        httpd = Quiet(("127.0.0.1", 0), H)
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{httpd.server_port}", hits
    yield make
    for h in servers:
        h.shutdown()
        h.server_close()


def _session_of(url, tmp_path):
    pytest.importorskip("zeep")
    from connectors.ebo_ews.client import ZeepEwsClient
    from connectors.ebo_ews.config import EboConfig
    from tests.unit.test_ebo_saved_wsdl import WSDL
    f = tmp_path / "s.wsdl"
    f.write_text(WSDL.format(imp=""))
    client, _ = ZeepEwsClient(EboConfig(base_url=url, user="svc", password="pw"), wsdl_file=f)._zeep_service()
    return client.transport.session


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("kind", sorted(BODIES))
def test_a_surviving_401_or_403_is_reported_as_a_status_whatever_the_body(rejecting, tmp_path, kind, status):
    from connectors.ebo_ews.client import HttpStatusError
    url, hits = rejecting(*BODIES[kind], status=status)
    with pytest.raises(HttpStatusError) as e:
        _session_of(url, tmp_path).post(url + "/EcoStruxure/DataExchange", data=b"<s/>")
    assert e.value.status == status


def test_other_error_statuses_are_not_turned_into_auth_failures(rejecting, tmp_path):
    for status in (404, 500, 502, 503):
        url, _ = rejecting(b"x", "text/plain", status=status)
        assert _session_of(url, tmp_path).post(url + "/p", data=b"<s/>").status_code == status


def test_an_answered_challenge_is_not_mistaken_for_a_rejection(ebo, tmp_path):
    srv = ebo()                                                                # 401 challenge, then 200: the hook must only ever see the 200
    assert _session_of(srv.url, tmp_path).post(srv.url + "/p", data=b"<s/>").status_code == 200


@pytest.mark.skipif(not REAL_WSDL.exists(), reason="the saved lab WSDL is a local file (local_out/), not in the repository")
@pytest.mark.parametrize("kind", sorted(BODIES))
def test_real_client_trips_the_breaker_and_never_sends_credentials_again(rejecting, kind):
    """The full ZeepEwsClient path with the saved WSDL: a bad login with an HTML/XML/SOAP/empty 401 body trips the breaker on the FIRST call;
    later calls do not touch the network at all."""
    from connectors.ebo_ews.client import AuthenticationFailed, ZeepEwsClient
    from connectors.ebo_ews.config import EboConfig
    url, hits = rejecting(*BODIES[kind])
    c = ZeepEwsClient(EboConfig(base_url=url, user="svc", password="pw"), wsdl_file=REAL_WSDL)
    for _ in range(3):
        with pytest.raises(AuthenticationFailed):
            c.get_web_service_information()
    assert c.tripped is True
    assert hits == [False, True]                                              # one challenge + exactly ONE credential send, for all three calls

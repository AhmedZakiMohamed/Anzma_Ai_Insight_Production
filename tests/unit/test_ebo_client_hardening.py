"""The live WSDL (and its imports) may only come from the configured EBO host; TLS-off warnings stay inside that client's own calls."""
from __future__ import annotations

import logging
import warnings

import pytest

from connectors.ebo_ews.client import HttpStatusError, ZeepEwsClient, refuse_redirect, same_origin
from connectors.ebo_ews.config import EboConfig

BASE = "https://ebo.example.test"


@pytest.mark.parametrize("url", [BASE + "/evo/ews?wsdl", BASE + ":443/x.xsd", "HTTPS://EBO.example.test/a"])
def test_same_origin_accepts_the_configured_host(url):
    assert same_origin(url, BASE)


@pytest.mark.parametrize("url", ["https://other.example.test/x.xsd", "http://ebo.example.test/x.xsd", BASE + ":8443/x",
                                 "https://ebo.example.test.evil.test/x", "file:///etc/passwd", "ftp://ebo.example.test/x", ""])
def test_same_origin_refuses_everything_else(url):
    assert not same_origin(url, BASE)


def _insecure_invoker(op, payload):
    warnings.warn("Unverified HTTPS request is being made to host 'x'.", Warning)
    return {}


def _call(cfg):
    client = ZeepEwsClient(cfg, invoker=_insecure_invoker)
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        client.get_items(["a"])
    return client, seen


def test_tls_off_suppresses_the_warning_only_inside_that_clients_call(caplog):
    cfg = EboConfig(base_url=BASE, user="u", password="p", verify_tls=False)
    with caplog.at_level(logging.WARNING):
        client, seen = _call(cfg)
        client.get_items(["a"])
    assert not seen
    assert len([r for r in caplog.records if "TLS verification is off" in r.getMessage()]) == 1   # logged once per instance
    with warnings.catch_warnings(record=True) as after:      # nothing was disabled process-wide
        warnings.simplefilter("always")
        warnings.warn("Unverified HTTPS request is being made to host 'x'.", Warning)
    assert after


def test_tls_on_does_not_suppress_the_warning():
    _client, seen = _call(EboConfig(base_url=BASE, user="u", password="p", verify_tls=True))
    assert seen


class _Resp:
    def __init__(self, status_code, headers=None):
        self.status_code, self.headers = status_code, headers or {}


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_a_redirect_is_refused_without_echoing_the_location(status):
    with pytest.raises(HttpStatusError) as err:
        refuse_redirect(_Resp(status, {"Location": "https://evil.example.test/steal"}))
    assert err.value.status == status and "evil" not in str(err.value)


@pytest.mark.parametrize("status", [200, 204, 401, 404, 500])
def test_non_redirect_responses_pass_the_hook(status):
    assert refuse_redirect(_Resp(status)) is None

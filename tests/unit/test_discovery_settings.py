"""Config settings of the Discovery runtime link (step 2b.7): defaults and every validation rule. No file or network access."""
import pytest

from app.boxes.config.errors import InvalidSetting
from app.boxes.config.impl.settings import load_discovery_settings

URL, TOKEN, MAP, TIMEOUT = ("ANZMA_DISCOVERY_RUNTIME_URL", "ANZMA_DISCOVERY_TOKEN_FILE", "ANZMA_DISCOVERY_SOURCE_MAP",
                            "ANZMA_DISCOVERY_TIMEOUT_SECONDS")
SECRET_PATH = "/run/secret-canary/token"


def ok(**env):
    return load_discovery_settings({TOKEN: SECRET_PATH, **env})


def test_defaults_mean_not_configured():
    s = load_discovery_settings({})
    assert (s.runtime_url, s.token_file, s.source_map, s.timeout_seconds) == ("", "", (), 700)


def test_a_full_configuration_is_parsed_and_the_path_is_not_in_repr():
    s = ok(**{URL: "http://127.0.0.1:18113/", MAP: "site-a=ref-a/anzma.bacnet-ip, site-b=ref-b/x.y", TIMEOUT: "660"})
    assert s.runtime_url == "http://127.0.0.1:18113" and s.timeout_seconds == 660
    assert s.source_map == (("site-a", "ref-a", "anzma.bacnet-ip"), ("site-b", "ref-b", "x.y"))
    assert "secret-canary" not in repr(s)


@pytest.mark.parametrize("url", ["http://localhost:1", "http://[::1]:1", "https://runtime.example:8443", "https://10.0.0.5"])
def test_accepted_urls(url):
    assert ok(**{URL: url}).runtime_url == url


@pytest.mark.parametrize("url", ["http://runtime.example", "http://10.0.0.5:1", "ftp://127.0.0.1", "http://", "http://u:p@127.0.0.1",
                                 "http://127.0.0.1/x", "http://127.0.0.1?a=1", "http://127.0.0.1#f", "http://127.0.0.1:99999"])
def test_bad_urls_are_refused_naming_only_the_variable(url):
    with pytest.raises(InvalidSetting) as e:
        ok(**{URL: url})
    assert URL in str(e.value) and url not in str(e.value) and "secret-canary" not in str(e.value)


@pytest.mark.parametrize("value", ["659", "3701", "abc", "", "60"])
def test_timeout_below_the_walk_limit_plus_60_or_out_of_range_is_refused(value):
    with pytest.raises(InvalidSetting) as e:
        ok(**{URL: "http://127.0.0.1", TIMEOUT: value})
    assert TIMEOUT in str(e.value)


@pytest.mark.parametrize("value", ["a=b", "a=b/", "=b/c", "a=B/c", "a=b/c,a=d/e", "a=b/c,d=b/e", "a b=c/d", ",", "a=b/c,"])
def test_malformed_or_duplicate_source_map_is_refused(value):
    with pytest.raises(InvalidSetting) as e:
        ok(**{URL: "http://127.0.0.1", MAP: value})
    assert MAP in str(e.value) and "secret-canary" not in str(e.value)


def test_more_than_200_map_entries_are_refused():
    big = ",".join(f"s{i}=i{i}/c.d" for i in range(201))
    with pytest.raises(InvalidSetting):
        ok(**{URL: "http://127.0.0.1", MAP: big})


def test_url_without_token_file_and_token_or_map_without_url_are_refused():
    with pytest.raises(InvalidSetting) as e:
        load_discovery_settings({URL: "http://127.0.0.1"})
    assert TOKEN in str(e.value)
    for env in ({TOKEN: SECRET_PATH}, {MAP: "a=b/c.d"}):
        with pytest.raises(InvalidSetting) as e:
            load_discovery_settings(env)
        assert URL in str(e.value) and "secret-canary" not in str(e.value)

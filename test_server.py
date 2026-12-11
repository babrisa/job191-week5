"""Offline tests for the Data Explorer MCP server.

A tiny fake dataset is injected into the cache, and httpx.get is monkeypatched to
simulate timeouts, HTTP errors, and bad JSON, so these tests never touch the network.
"""
import httpx
import pytest

import server

FAKE = [
    {
        "name": {"common": "Germany", "official": "Federal Republic of Germany"},
        "cca2": "DE", "cca3": "DEU", "capital": ["Berlin"],
        "region": "Europe", "subregion": "Western Europe",
        "currencies": {"EUR": {"name": "Euro", "symbol": "€"}},
        "languages": {"deu": "German"}, "borders": ["AUT"],
    },
    {
        "name": {"common": "Austria", "official": "Republic of Austria"},
        "cca2": "AT", "cca3": "AUT", "capital": ["Vienna"],
        "region": "Europe", "subregion": "Central Europe",
        "currencies": {"EUR": {"name": "Euro", "symbol": "€"}},
        "languages": {"bar": "Austro-Bavarian German", "deu": "German"},
        "borders": ["DEU"],
    },
    {
        "name": {"common": "Guinea", "official": "Republic of Guinea"},
        "cca2": "GN", "cca3": "GIN", "capital": ["Conakry"], "region": "Africa",
        "currencies": {}, "languages": {}, "borders": [],
    },
    {
        "name": {"common": "Guinea-Bissau", "official": "Republic of Guinea-Bissau"},
        "cca2": "GW", "cca3": "GNB", "region": "Africa",
    },
]


@pytest.fixture(autouse=True)
def fake_data(monkeypatch):
    monkeypatch.setattr(server, "_countries", FAKE)


def _fail_with(monkeypatch, exc_or_resp):
    monkeypatch.setattr(server, "_countries", None)

    def fake_get(*a, **k):
        if isinstance(exc_or_resp, Exception):
            raise exc_or_resp
        return exc_or_resp

    monkeypatch.setattr(server.httpx, "get", fake_get)


# --- get_country_details: success ---------------------------------------------

def test_details_by_name_returns_full_shape():
    d = server.get_country_details("germany")
    assert d["name"] == "Germany"
    assert d["currencies"] == [{"code": "EUR", "name": "Euro", "symbol": "€"}]
    assert d["languages"] == ["German"]
    assert d["borders"] == [{"cca3": "AUT", "name": "Austria"}]
    assert d["flag_url"].endswith("/data/deu.svg")


def test_details_by_iso_code():
    assert server.get_country_details("AT")["name"] == "Austria"
    assert server.get_country_details("dEu")["name"] == "Germany"


def test_details_exact_name_beats_substring():
    # "Guinea" is a substring of "Guinea-Bissau" but is an exact match itself.
    assert server.get_country_details("Guinea")["cca3"] == "GIN"


def test_details_missing_fields_are_empty_not_crash():
    d = server.get_country_details("Guinea-Bissau")
    assert d["currencies"] == [] and d["languages"] == [] and d["borders"] == []


# --- get_country_details: failures -------------------------------------------

def test_details_ambiguous_returns_candidates():
    d = server.get_country_details("republic of")
    assert d["error_type"] == "ambiguous"
    assert {"Germany", "Austria", "Guinea"} <= set(d["candidates"])


def test_details_not_found():
    assert server.get_country_details("Atlantis")["error_type"] == "not_found"


@pytest.mark.parametrize("bad", ["", "   ", None, 42, "x" * 101])
def test_details_invalid_input(bad):
    assert server.get_country_details(bad)["error_type"] == "invalid_input"


# --- search_countries ----------------------------------------------------------

def test_search_matches_and_limits():
    r = server.search_countries("guinea", limit=1)
    assert r == [{"name": "Guinea", "capital": "Conakry", "region": "Africa",
                  "subregion": None}]


def test_search_no_match_is_empty_list():
    assert server.search_countries("zzz") == []


@pytest.mark.parametrize("q,limit", [("", 5), ("  ", 5), (None, 5), ("ger", 0),
                                     ("ger", 51), ("ger", "3"), ("ger", True)])
def test_search_invalid_input(q, limit):
    r = server.search_countries(q, limit)
    assert len(r) == 1 and r[0]["error_type"] == "invalid_input"


# --- upstream failures (both tools) -----------------------------------------------

REQ = httpx.Request("GET", server.DATA_URL)


@pytest.mark.parametrize(
    "failure,error_type",
    [
        (httpx.ReadTimeout("slow", request=REQ), "timeout"),
        (httpx.ConnectError("no route", request=REQ), "network_error"),
        (httpx.Response(503, request=REQ), "http_error"),
        (httpx.Response(200, content=b"<html>not json", request=REQ), "bad_data"),
        (httpx.Response(200, json={"not": "a list"}, request=REQ), "bad_data"),
    ],
)
def test_upstream_failures_are_structured(monkeypatch, failure, error_type):
    _fail_with(monkeypatch, failure)
    assert server.get_country_details("Germany")["error_type"] == error_type
    assert server.search_countries("ger")[0]["error_type"] == error_type
    assert server._countries is None  # failures are not cached


def test_recovers_after_failure(monkeypatch):
    _fail_with(monkeypatch, httpx.ReadTimeout("slow", request=REQ))
    assert server.get_country_details("Germany")["error_type"] == "timeout"
    monkeypatch.setattr(server.httpx, "get",
                        lambda *a, **k: httpx.Response(200, json=FAKE, request=REQ))
    assert server.get_country_details("Germany")["name"] == "Germany"

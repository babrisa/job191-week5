"""Data Explorer — MCP server for Week 5.

Wraps the open `mledoze/countries` dataset (the data REST Countries was built on) and
exposes it to an agent as two MCP tools over STDIO:

    search_countries(query, limit=5)  -> list of {name, capital, region, subregion}
    get_country_details(name)         -> {name, official_name, cca3, currencies,
                                          languages, borders, flag_url}

The dataset is one JSON file on GitHub. It is fetched over HTTPS on the first call and
cached in memory, so HTTP errors and timeouts are real failure modes. Neither tool ever
raises: every failure comes back as a structured `{"error": ..., "error_type": ...}`
object the model can read and act on.

Setup:
    pip install -r requirements.txt
Run (STDIO) — register this command in your MCP client:
    python server.py

Environment overrides (handy for testing failure modes):
    DATA_EXPLORER_URL      dataset URL        (default: the GitHub raw URL below)
    DATA_EXPLORER_TIMEOUT  seconds, float     (default: 15)
"""
import os

import httpx
from mcp.server.fastmcp import FastMCP

DATA_URL = os.environ.get(
    "DATA_EXPLORER_URL",
    "https://raw.githubusercontent.com/mledoze/countries/master/countries.json",
)
# Each country has a 3-letter `cca3` code; its flag lives at this URL.
FLAG_URL = "https://raw.githubusercontent.com/mledoze/countries/master/data/{cca3}.svg"
TIMEOUT = float(os.environ.get("DATA_EXPLORER_TIMEOUT", "15"))
MAX_QUERY_LEN = 100
MAX_LIMIT = 50

mcp = FastMCP("data-explorer")

_countries: list[dict] | None = None  # in-memory cache of the dataset


class DataUnavailable(Exception):
    """The dataset could not be fetched or parsed. `error_type` says why."""

    def __init__(self, error_type: str, message: str):
        super().__init__(message)
        self.error_type = error_type
        self.message = message


def _error(error_type: str, message: str, **extra) -> dict:
    """The single error shape both tools return."""
    return {"error": message, "error_type": error_type, **extra}


def load_countries() -> list[dict]:
    """Download the dataset once and cache it. Raises DataUnavailable on any failure.

    Failures are never cached, so the next call retries the download.
    """
    global _countries
    if _countries is not None:
        return _countries
    try:
        resp = httpx.get(DATA_URL, timeout=TIMEOUT, follow_redirects=True)
        resp.raise_for_status()
        data = resp.json()
    except httpx.TimeoutException:
        raise DataUnavailable(
            "timeout", f"the country dataset did not respond within {TIMEOUT:g}s; try again"
        )
    except httpx.HTTPStatusError as exc:
        raise DataUnavailable(
            "http_error", f"the country dataset returned HTTP {exc.response.status_code}"
        )
    except httpx.HTTPError as exc:
        raise DataUnavailable("network_error", f"could not reach the country dataset: {exc}")
    except ValueError:
        raise DataUnavailable("bad_data", "the country dataset was not valid JSON")
    if not isinstance(data, list) or not data:
        raise DataUnavailable("bad_data", "the country dataset had an unexpected shape")
    _countries = data
    return _countries


def _clean_text(value, field: str) -> tuple[str | None, dict | None]:
    """Validate a free-text argument. Returns (cleaned, None) or (None, error)."""
    if not isinstance(value, str):
        return None, _error("invalid_input", f"{field} must be a string")
    cleaned = value.strip()
    if not cleaned:
        return None, _error("invalid_input", f"{field} must not be empty")
    if len(cleaned) > MAX_QUERY_LEN:
        return None, _error(
            "invalid_input", f"{field} must be at most {MAX_QUERY_LEN} characters"
        )
    return cleaned, None


def _names(c: dict) -> tuple[str, str]:
    name = c.get("name") or {}
    return name.get("common", ""), name.get("official", "")


@mcp.tool()
def search_countries(query: str, limit: int = 5) -> list[dict]:
    """Search countries by name (common or official, case-insensitive substring).

    Returns a list of {name, capital, region, subregion}, at most `limit` items
    (1-50, default 5). An empty list means nothing matched. On bad input or when the
    dataset is unavailable, returns a one-item list [{error, error_type}].
    """
    q, err = _clean_text(query, "query")
    if err:
        return [err]
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        return [_error("invalid_input", f"limit must be an integer from 1 to {MAX_LIMIT}")]
    try:
        countries = load_countries()
    except DataUnavailable as exc:
        return [_error(exc.error_type, exc.message)]

    q = q.lower()
    results = []
    for c in countries:
        common, official = _names(c)
        if q in common.lower() or q in official.lower():
            results.append(
                {
                    "name": common,
                    "capital": (c.get("capital") or [None])[0],
                    "region": c.get("region"),
                    "subregion": c.get("subregion"),
                }
            )
            if len(results) == limit:
                break
    # No matches is not an error: return an empty list.
    return results


def _find_country(countries: list[dict], name: str) -> tuple[dict | None, list[str]]:
    """Resolve `name` to one country. Returns (country, []) or (None, candidates).

    Order: exact common/official name, then exact cca2/cca3 code, then a unique
    substring match. Several substring matches -> (None, candidate names).
    """
    q = name.lower()
    for c in countries:
        common, official = _names(c)
        if q in (common.lower(), official.lower()):
            return c, []
    for c in countries:
        if q in (str(c.get("cca2", "")).lower(), str(c.get("cca3", "")).lower()):
            return c, []
    partial = [c for c in countries if any(q in n.lower() for n in _names(c))]
    if len(partial) == 1:
        return partial[0], []
    return None, [_names(c)[0] for c in partial[:10]]


@mcp.tool()
def get_country_details(name: str) -> dict:
    """Get details for one country by name or ISO code (e.g. "Germany", "DE", "DEU").

    Returns {name, official_name, cca3, currencies, languages, borders, flag_url}:
      currencies: list of {code, name, symbol}
      languages:  list of language names
      borders:    list of {cca3, name} for neighbouring countries ([] for islands)
      flag_url:   URL of the country's SVG flag
    If the name is ambiguous, returns {error, error_type: "ambiguous", candidates};
    if nothing matches, {error, error_type: "not_found"}. Never raises.
    """
    q, err = _clean_text(name, "name")
    if err:
        return err
    try:
        countries = load_countries()
    except DataUnavailable as exc:
        return _error(exc.error_type, exc.message)

    country, candidates = _find_country(countries, q)
    if country is None:
        if candidates:
            return _error(
                "ambiguous",
                f"'{q}' matches {len(candidates)} countries; call again with one of the "
                "candidate names",
                candidates=candidates,
            )
        return _error(
            "not_found",
            f"no country matches '{q}'; try search_countries to find the right name",
        )

    by_code = {c.get("cca3"): _names(c)[0] for c in countries}
    common, official = _names(country)
    cca3 = country.get("cca3")
    return {
        "name": common,
        "official_name": official,
        "cca3": cca3,
        "currencies": [
            {"code": code, "name": info.get("name"), "symbol": info.get("symbol")}
            for code, info in (country.get("currencies") or {}).items()
        ],
        "languages": sorted((country.get("languages") or {}).values()),
        "borders": [
            {"cca3": b, "name": by_code.get(b, b)} for b in (country.get("borders") or [])
        ],
        "flag_url": FLAG_URL.format(cca3=cca3.lower()) if cca3 else None,
    }


if __name__ == "__main__":
    mcp.run()

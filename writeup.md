# Week 5 Writeup — Data Explorer MCP Server

**Name:** Barış Yıldız
**Server:** `server.py` (FastMCP, `mcp<2`, STDIO transport)
**MCP client used:** `agent_client.py` — the official MCP Python SDK client
(`mcp.client.stdio.stdio_client` + `ClientSession`) driving a local Ollama model
(`qwen3:8b`) in a tool-calling loop. The same server can be registered in Claude Code or
Claude Desktop with the config in `README.md`.

Full, unedited transcripts: [`transcripts/01-happy-path.txt`](transcripts/01-happy-path.txt)
and [`transcripts/02-error-cases.txt`](transcripts/02-error-cases.txt).

## 1. Transcript: the agent calling both tools

The client connects over STDIO, calls `list_tools`, and passes both tool schemas to the
model. In this session ("Tell me about Guinea.") the model used **both tools in sequence**:
it searched first, saw several matches, then asked for details on the exact one.

```text
[mcp] connected to server 'data-explorer' over STDIO
[mcp] tools: ['search_countries', 'get_country_details']

USER: Tell me about Guinea.

TOOL CALL  -> search_countries({"query": "Guinea"})
TOOL RESULT <- {"name": "Guinea", "capital": "Conakry", "region": "Africa", "subregion": "Western Africa"}
               {"name": "Guinea-Bissau", ...} {"name": "Equatorial Guinea", ...} {"name": "Papua New Guinea", ...}

TOOL CALL  -> get_country_details({"name": "Guinea"})
TOOL RESULT <- {"name": "Guinea", "official_name": "Republic of Guinea", "cca3": "GIN",
                "currencies": [{"code": "GNF", "name": "Guinean franc", "symbol": "Fr"}],
                "languages": ["French"],
                "borders": [{"cca3": "CIV", "name": "Ivory Coast"}, {"cca3": "GNB", "name": "Guinea-Bissau"}, ...],
                "flag_url": "https://raw.githubusercontent.com/mledoze/countries/master/data/gin.svg"}

ASSISTANT: Guinea is a country located in West Africa ... Official Name: Republic of Guinea,
Capital: Conakry ... Guinean franc (GNF) ... French ... borders Ivory Coast, Guinea-Bissau,
Liberia, Mali, Senegal, Sierra Leone ... flag at this link.
```

"Guinea" is a good test because it is a substring of three other countries. The details
tool checks **exact name first**, so it returns Guinea rather than an ambiguity error.

## 2. Error handling

Every failure returns one structured shape, `{"error": ..., "error_type": ...}`, and
neither tool ever raises. A crash would kill the STDIO server for the whole client
session, and a raw stack trace is not something a model can act on.

| Case | How it's handled | `error_type` |
|---|---|---|
| Empty / whitespace / non-string / >100-char text | `_clean_text()` validates before any network call | `invalid_input` |
| `limit` ≤0, >50, a string, or `True` | explicit range + type check (`bool` is an `int` in Python, so it's excluded) | `invalid_input` |
| Timeout | `httpx.TimeoutException` caught separately, with a "try again" hint | `timeout` |
| 4xx/5xx from the dataset host | `raise_for_status()` → `HTTPStatusError` | `http_error` |
| DNS / connection failure | other `httpx.HTTPError` | `network_error` |
| HTML / non-JSON body, or JSON that isn't a list | `ValueError` from `.json()` + shape check | `bad_data` |
| No match | `not_found`, with a hint to use `search_countries` | `not_found` |
| Several matches | `ambiguous`, plus a `candidates` list the model can pick from | `ambiguous` |
| Missing fields on a record (no currencies, no borders) | `.get(...) or {}` → empty lists, not `KeyError` | — |

Two smaller design choices:
- **Failures are never cached.** `_countries` is only set after a good download, so one
  timeout doesn't poison the rest of the session (`test_recovers_after_failure`).
- **The original `search_countries` loses no behavior.** It still returns a list, and an
  empty list still means "no matches". I hardened it (limit validation, a shared error
  shape, type checks) instead of changing its contract.

**Validated with bad input.** `test_server.py` has 26 offline tests that inject a fake
dataset and monkeypatch `httpx.get` to raise timeouts and connection errors, and to return
503, HTML, or wrong-shaped JSON. All 26 pass. I also drove the real server through the
agent with failures forced by environment variables (`transcripts/02-error-cases.txt`):

```text
$ DATA_EXPLORER_TIMEOUT=0.001 python agent_client.py "What languages are spoken in Belgium?"
TOOL CALL  -> get_country_details({"name": "Belgium"})
TOOL RESULT <- {"error": "the country dataset did not respond within 0.001s; try again", "error_type": "timeout"}
ASSISTANT: The country dataset is temporarily unavailable. Please try again later.

$ DATA_EXPLORER_URL=.../missing.json python agent_client.py "Which countries border Spain?"
TOOL RESULT <- {"error": "the country dataset returned HTTP 404", "error_type": "http_error"}

USER: Give me details for the country Atlantis, and also for Korea.
TOOL RESULT <- {"error": "no country matches 'Atlantis'; try search_countries ...", "error_type": "not_found"}
TOOL RESULT <- {"error": "'Korea' matches 2 countries; ...", "error_type": "ambiguous",
                "candidates": ["South Korea", "North Korea"]}
ASSISTANT: ... "Atlantis" does not exist in the dataset ... For "Korea," there are two
possible countries: "South Korea" and "North Korea." Please specify which one ...
```

The server stayed up in every case, and the model explained each failure correctly instead
of inventing data. One weakness showed up in the HTTP 404 run: the model said it would "try
a different approach" but then stopped without making another call. The error message said
what failed but not whether retrying could help. An `http_error` for a 4xx (permanent) and
for a 5xx (transient) should probably carry a `retryable` flag.

**A bug I found in the starter.** The starter's comment builds the flag URL from the
uppercase `cca3` (`.../data/DEU.svg`), but that URL returns **404**. The files are
lowercase (`.../data/deu.svg` → 200, checked with `curl`). `get_country_details` lowercases
the code, and a test asserts the result ends in `/data/deu.svg`.

## 3. What I learned

An MCP server is a contract that decides exactly what context an agent can reach. The
model only ever saw the fields I chose to return, so the tool's return shape is effectively
part of the prompt. Error messages are context too. The `ambiguous` + `candidates` and
`not_found` + "use `search_countries`" responses steered the model to the right next step.
A bare exception would have left it guessing, or would have crashed the session. Keeping the
surface small (two read-only tools, validated inputs, a fixed error vocabulary) makes it
easy to reason about what the agent can and cannot do, which matters more as the data
behind a tool gets more sensitive than a public country list.

# Data Explorer — MCP Server (Week 5)

A [Model Context Protocol](https://modelcontextprotocol.io/) server, built with `FastMCP`,
that gives an agent two tools over the open
**[mledoze/countries](https://github.com/mledoze/countries)** dataset (the data REST
Countries was built on). No API key is needed. The dataset is one JSON file fetched over
HTTPS on the first call and cached in memory.

| File | What it is |
|---|---|
| `server.py` | The MCP server (two tools, STDIO transport) |
| `test_server.py` | 26 offline pytest tests: inputs, ambiguity, timeouts, HTTP errors, bad JSON |
| `agent_client.py` | A small MCP client + agent loop (local Ollama model) used to drive the server |
| `transcripts/` | Recorded agent sessions calling both tools |
| `writeup.md` | Transcript discussion, error handling, reflection |

## Install

Python 3.10+ (tested on 3.12).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # mcp<2, httpx
pip install pytest ollama                # only for the tests / the demo client
```

## Run

```bash
python server.py     # speaks MCP over STDIO; prints nothing and waits for a client
pytest -q            # 26 passed, no network needed
```

Optional environment variables (useful for testing failure modes):

| Variable | Default | Meaning |
|---|---|---|
| `DATA_EXPLORER_URL` | GitHub raw `countries.json` | Dataset URL |
| `DATA_EXPLORER_TIMEOUT` | `15` | HTTP timeout in seconds |

## Register in an MCP client

**Claude Code** (project scope, writes `.mcp.json`):
```bash
claude mcp add data-explorer -- /absolute/path/to/.venv/bin/python /absolute/path/to/server.py
```

**Claude Desktop** (`claude_desktop_config.json`), or any MCP-aware IDE with the same shape:
```json
{
  "mcpServers": {
    "data-explorer": {
      "command": "/absolute/path/to/.venv/bin/python",
      "args": ["/absolute/path/to/server.py"]
    }
  }
}
```
Use the venv's Python so the client launches the server with `mcp` and `httpx` installed.

**Included demo client** (no desktop app needed; uses a local Ollama model):
```bash
ollama pull qwen3:8b
python agent_client.py "What currencies and languages does Switzerland have?"
```
It starts `server.py` as a subprocess over STDIO using the official MCP Python SDK
client, lists the tools, and lets the model call them until it answers.

## Tool reference

All errors share one shape and **no tool ever raises**:
`{"error": "<human-readable message>", "error_type": "<code>"}`.

| `error_type` | When |
|---|---|
| `invalid_input` | empty / non-string / >100-char text, or `limit` outside 1–50 |
| `not_found` | no country matches (details tool) |
| `ambiguous` | several countries match; includes `candidates` (details tool) |
| `timeout` | dataset did not answer within `DATA_EXPLORER_TIMEOUT` |
| `http_error` | dataset returned a non-2xx status |
| `network_error` | DNS / connection failure |
| `bad_data` | response was not JSON, or not a list of countries |

Failures are never cached, so the next call retries the download.

### `search_countries(query: str, limit: int = 5) -> list[dict]`

Case-insensitive substring search over common and official names.

| Parameter | Type | Rules |
|---|---|---|
| `query` | string | required, non-empty, ≤100 chars |
| `limit` | int | 1–50, default 5 |

```json
// input
{"query": "island", "limit": 2}
// output
[
  {"name": "Åland Islands", "capital": "Mariehamn", "region": "Europe", "subregion": "Northern Europe"},
  {"name": "Bouvet Island", "capital": null, "region": "Antarctic", "subregion": ""}
]
// no match -> []        bad input -> [{"error": "query must not be empty", "error_type": "invalid_input"}]
```

### `get_country_details(name: str) -> dict`

Resolves `name` by exact common/official name, then ISO `cca2`/`cca3` code, then a
unique substring.

| Parameter | Type | Rules |
|---|---|---|
| `name` | string | required, non-empty, ≤100 chars; a name or ISO code (`"Germany"`, `"DE"`, `"DEU"`) |

```json
// input
{"name": "Switzerland"}
// output
{
  "name": "Switzerland",
  "official_name": "Swiss Confederation",
  "cca3": "CHE",
  "currencies": [{"code": "CHF", "name": "Swiss franc", "symbol": "Fr."}],
  "languages": ["French", "Italian", "Romansh", "Swiss German"],
  "borders": [{"cca3": "AUT", "name": "Austria"}, {"cca3": "FRA", "name": "France"},
              {"cca3": "ITA", "name": "Italy"}, {"cca3": "LIE", "name": "Liechtenstein"},
              {"cca3": "DEU", "name": "Germany"}],
  "flag_url": "https://raw.githubusercontent.com/mledoze/countries/master/data/che.svg"
}
```
```json
// ambiguous
{"name": "Korea"}
-> {"error": "'Korea' matches 2 countries; call again with one of the candidate names",
    "error_type": "ambiguous", "candidates": ["South Korea", "North Korea"]}
// not found
{"name": "Atlantis"}
-> {"error": "no country matches 'Atlantis'; try search_countries to find the right name",
    "error_type": "not_found"}
```

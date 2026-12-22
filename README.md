# CrowsGlass

Live visibility for deployed agent crews: topology of containers, jobs,
and roles reflecting actual instantiation, click any node for its
internal logging formatted for readability. Present tense: what the
agent *is doing*, not just what it did.

Config-defined (`config.toml`): nodes, roles, platform, poll interval,
edges, log patterns. Stdlib Python, asyncio event bus, SSE push,
vanilla frontend. Runs on viewer's machine with viewer's own cloud
login. No shipped credentials.

## Run

Prerequisites: Python 3.11+, Azure CLI (`az`) logged in to the
subscription holding your crew (`az login`).

```
git clone https://github.com/warni001/crowsglass.git
cd crowsglass
cp config.example.toml config.toml   # fill in your deployment
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

Open http://127.0.0.1:8765

Runtime is stdlib-only, so `requirements.txt` is intentionally empty;
it exists so the standard venv workflow applies unchanged. Tests:

```
.venv/bin/pip install -r requirements-test.txt
.venv/bin/pytest
```

Log Analytics lags minutes behind realtime; replica counts and
topology come from the control plane and are current. Lag is named
in the UI, never silently stale.

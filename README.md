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
subscription holding your crew (`az login`), with the `containerapp`
and `log-analytics` extensions installed
(`az extension add --name containerapp` and
`az extension add --name log-analytics` — one `--name` per command).
Without them `az` prompts to install and the poll stalls; CrowsGlass
closes stdin so that fails fast and named in the UI instead.

```
git clone https://github.com/warni001/crowsglass.git
cd crowsglass
cp config.example.toml config.toml   # fill in your deployment
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

Open http://127.0.0.1:8765

Runtime is stdlib-only, so `requirements.txt` carries no packages.
To work on it, install `requirements-dev.txt` instead (adds pytest),
then run `.venv/bin/pytest`.

Log Analytics lags minutes behind realtime; replica counts and
topology come from the control plane and are current. Lag is named
in the UI, never silently stale.

Source rule: while a job runs, the live log stream is the
present-tense source for the banner, timeline, cost, judge
verdicts, and role models. Log Analytics backfills history under
the live stream and becomes the record once the job completes.
Stage lines carry `stage=`/`role=` fields and charge lines carry
`role=`/`admission=`/`model=`; the model shown for each role is
observed from those charge lines, not declared in config. A role
that has not run yet shows as not observed.

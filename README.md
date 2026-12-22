# CrowsGlass

Live visibility for deployed agent crews: topology of containers, jobs,
and roles reflecting actual instantiation, click any node for its
internal logging formatted for readability. Present tense: what the
agent *is doing*, not just what it did.

Config-defined (`config.toml`): nodes, roles, platform, poll interval.
Stdlib Python, asyncio event bus, SSE push, vanilla frontend.
Runs on viewer's machine with viewer's own cloud login.

Copy `config.example.toml` to `config.toml`, fill in your deployment.
Run: `python3 app.py` then http://127.0.0.1:8765

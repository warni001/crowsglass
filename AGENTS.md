# AGENTS.md

Purpose: present-tense visibility — what the agent *is doing* right
now, not what it did. Every choice judged against live: newest data
wins, stale data dropped first, lag named, never silently stale.

Coding rules: `ponytail.md` in this directory. Read it in full before
writing, fixing, or reviewing code; reference it, never paraphrase.
Briefs to coding subagents carry ponytail verbatim from the file.

- Pythonic best practices and standard layout always: venv,
  `requirements.txt` to run, `requirements-dev.txt` to work on it,
  tests in `tests/`. Tooling and devs expect it.
- Stdlib first; dependency only when stdlib cannot do it.
- Config-defined everything: nodes, roles, platform, log formatting.
- Modular: poller, bus, parser, transport, frontend separate.
- Localhost viewer; no shipped credentials; viewer's own cloud login.

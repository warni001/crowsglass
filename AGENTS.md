# AGENTS.md

Purpose: present-tense visibility — what the agent *is doing* right
now, not what it did. Every choice judged against live: newest data
wins, stale data dropped first, lag named, never silently stale.
Source rule: live logs are the present-tense source while a job
runs (banner, timeline, cost, judge verdicts, observed role
models); Log Analytics is history/backfill under the live stream
and the completed-job record once the job settles. An event seen
in both renders once, at live timing. Real-time costing comes
from the live stream; Log Analytics is never the source for a
running job's banner.
Log contract: stage lines carry stage=/role= fields, charge lines
carry role=/admission=/model=. Role models are observed from
charge lines, never declared in config and never read from the
crew's environment; config defines which roles exist, and a role
that has not run shows as not observed. The judge sidecar renders
only when a judge event has been observed.

Coding rules: `ponytail.md` in this directory. Read it in full before
writing, fixing, or reviewing code; reference it, never paraphrase.
Briefs to coding subagents carry ponytail verbatim from the file.

- Pythonic best practices always — naming, layout, everything:
  venv, `requirements.txt` to run, `requirements-dev.txt` to work
  on it, tests in `tests/`. Tooling and devs expect it. Unsure of
  the practice? Check the PEPs; don't guess.
- Stdlib first; dependency only when stdlib cannot do it.
- Config-defined everything: nodes, roles, platform, log formatting.
- Modular: poller, bus, parser, transport, frontend separate.
- Localhost viewer; no shipped credentials; viewer's own cloud login.
- Web layout relative (%, fr, flex, viewBox scaling); fixed px only
  for borders/icons, never px-per-second or fixed-width timelines.
- Text contrast dark-on-bright / light-on-dark in every state.
- Nothing overflows its container at any duration or window size;
  test a long admission.
- UI ship claims need a screenshot check, or admit blind.

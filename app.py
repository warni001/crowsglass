#!/usr/bin/env python3
"""Crew visualizer: config-driven, asyncio bus, SSE push. Stdlib only.
Run on viewer's Mac: python3 app.py [port]  (needs az logged in)"""
import asyncio, json, os, re, shutil, subprocess, sys, tomllib, traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from bus import Bus

HERE = Path(__file__).parent
_cfg_path = HERE / "config.toml"
if not _cfg_path.exists():
    _cfg_path = HERE / "config.example.toml"
CFG = tomllib.loads(_cfg_path.read_text())
AZ = shutil.which("az") or "/home/hatch/.local/bin/az"
bus = Bus()
live_buffers = {}  # node id -> list[str], newest last, cap 500
live_tasks = {}
live_costs = {}  # admission -> USD summed from live stream cost lines
live_banner = {}  # stage/admission/issue from live stream; beats LA lag
live_admission_issues = {}  # admission -> issue, to scope live totals across requeues
_seen_cost_lines = set()  # dedupe tail replays on reconnect
az_errors = []  # az failures, surfaced in state; never silent
AZ_AUTH_EXPIRED = "az login expired — run az login"
AZ_AUTH_REQUIRED = "az login required — run az login"
AZ_AUTH_EXPIRED_CODE = "az_auth_expired"
AZ_AUTH_REQUIRED_CODE = "az_auth_required"
AZ_AUTH_EXPIRED_RE = re.compile(
    r"\b(?:AADSTS(?:700082|700084|70043|50173)|ExpiredAuthenticationToken)\b"
    r"|\b(?:refresh|access) token\b.{0,120}\bexpired\b",
    re.IGNORECASE)
AZ_AUTH_REQUIRED_RE = re.compile(
    r"\bPlease run ['\"]?az login['\"]? to setup account\b", re.IGNORECASE)
_ISSUE_REF_RE = re.compile(
    r"([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9.][A-Za-z0-9._-]*)#([0-9]+)")
_LIVE_LOG_TIME_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:[,.](\d+))?")


def _live_log_time(line):
    match = _LIVE_LOG_TIME_RE.match(line)
    if not match:
        return None
    date, clock, fraction = match.groups()
    return f"{date}T{clock}{'.' + fraction if fraction else ''}Z"


def _issue_repo(issue):
    match = _ISSUE_REF_RE.fullmatch(issue)
    return f"{match.group(1)}/{match.group(2)}" if match else None


def skeleton():
    """Config-defined topology, shown before the first poll lands."""
    return {"nodes": {n["id"]: {"kind": n["kind"], "ref": n["ref"], "replicas": None}
                      for n in CFG.get("nodes", [])},
            "roles": {r["id"]: r["model"] for r in CFG.get("roles", [])},
            "stage": None, "issue": None, "repo": None, "admission": None,
            "judge_verdict": None, "judge_verdict_t": None, "stage_t": None,
            "timeline": [], "admission_cost": 0.0, "admission_costs": {},
            "issue_cost": 0.0,
            "edges": CFG.get("edges", []), "logs": CFG.get("logs", {}),
            "status": "waiting for first poll…", "status_code": None}

latest_state = skeleton()

def az(*args):
    try:
        # stdin closed: an az prompt (e.g. extension install) must
        # fail fast and named, never hang the poll.
        r = subprocess.run([AZ, *args], capture_output=True, text=True,
                           timeout=60, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        az_errors.append(f"az {' '.join(args[:3])} timed out after 60s")
        return ""
    except OSError as e:
        az_errors.append(f"cannot run az ({AZ}): {e}")
        return ""
    if r.returncode != 0:
        error = r.stderr or r.stdout
        if AZ_AUTH_EXPIRED_RE.search(error):
            az_errors.append(AZ_AUTH_EXPIRED)
        elif AZ_AUTH_REQUIRED_RE.search(error):
            az_errors.append(AZ_AUTH_REQUIRED)
        else:
            lines = error.strip().splitlines()
            az_errors.append(lines[-1] if lines else f"az exit {r.returncode}")
        return ""
    return r.stdout

def fetch_node(p, n):
    if n["kind"] != "app":
        return n["id"], {"kind": n["kind"], "ref": n["ref"]}
    raw = az("containerapp", "show", "-g", p["resource_group"], "-n", n["ref"], "-o", "json")
    try:
        d = json.loads(raw)
        reps = az("containerapp", "replica", "list", "-g",
                  p["resource_group"], "-n", n["ref"], "-o", "json")
        try:
            nreps = len(json.loads(reps[reps.index("["):]))
        except Exception:
            nreps = -1
        return n["id"], {"kind": "app", "ref": n["ref"], "replicas": nreps,
                         "revision": d["properties"].get("latestRevisionName")}
    except Exception:
        return n["id"], {"kind": "app", "ref": n["ref"], "replicas": -1}

def fetch_state():
    # az calls are seconds each; run them concurrently or one poll
    # takes ~30s and the 15s cadence is fiction.
    az_errors.clear()
    p = CFG["platform"]; out = skeleton(); out["status"] = "live"
    lp = CFG.get("logs", {})
    with ThreadPoolExecutor(max_workers=8) as ex:
        node_futs = [ex.submit(fetch_node, p, n) for n in CFG.get("nodes", [])]
        timeline_fut = ex.submit(
            az, "monitor", "log-analytics", "query", "--workspace", p["log_workspace"],
            "--analytics-query",
            "ContainerAppConsoleLogs_CL | where TimeGenerated > ago(12h) "
            f"| where Log_s contains '{lp.get('stage_contains','stage')}' "
            "or Log_s contains 'cost_usd=' or Log_s contains 'trajectory judge verdict' "
            "| project TimeGenerated, Log_s | order by TimeGenerated desc | take 500",
            "-o", "json")
        for f in node_futs:
            nid, node = f.result()
            out["nodes"][nid] = node
        raw = timeline_fut.result()
    try:
        rows = json.loads(raw)
    except Exception:
        rows = []
    events = []
    for r in rows:
        log = r.get("Log_s", "")
        t = r.get("TimeGenerated", "")
        m = re.search(lp.get("stage_pattern", r"stage (\w+)"), log)
        if m and len(m.groups()) >= 3:
            events.append((t, 0, "stage", {
                "t": t, "lt": log[:23], "stage": m.group(1),
                "admission": m.group(2), "issue": m.group(3), "cost_usd": 0.0}))
        cm = re.search(r"admission=([0-9a-f]+).*?[^_]cost_usd=([0-9.]+)", log)
        if cm:
            events.append((t, 1, "cost", (cm.group(1), float(cm.group(2)))))
        jm = re.search(r"trajectory judge verdict (Steer|AllGood)", log)
        am = re.search(r"admission=([0-9a-f]+)", log)
        if jm and am:
            events.append((t, 2, "judge", (am.group(1), jm.group(1))))
    events.sort(key=lambda e: (e[0], e[1]))
    stages, costs, verdicts, active = [], {}, {}, {}
    for event_t, _, kind, value in events:
        if kind == "stage":
            stages.append(value)
            active[value["admission"]] = value
        elif kind == "cost":
            admission, amount = value
            costs[admission] = costs.get(admission, 0.0) + amount
            if admission in active:
                active[admission]["cost_usd"] += amount
        else:
            admission, verdict = value
            verdicts[admission] = (verdict, event_t)
    if stages:
        last = stages[-1]
        out["stage"], out["admission"], out["issue"] = last["stage"], last["admission"], last["issue"]
        out["repo"] = _issue_repo(last["issue"])
        out["stage_t"] = last["t"]
        out["timeline"] = [s for s in stages if s["issue"] == last["issue"]]
        admissions = {span["admission"] for span in out["timeline"]}
        out["admission_costs"] = {admission: costs.get(admission, 0.0)
                                  for admission in admissions}
        out["admission_cost"] = costs.get(last["admission"], 0.0)
        out["issue_cost"] = sum(out["admission_costs"].values())
        out["judge_verdict"], out["judge_verdict_t"] = verdicts.get(
            last["admission"], (None, None))
    if az_errors:
        if AZ_AUTH_EXPIRED in az_errors:
            out["status"], out["status_code"] = AZ_AUTH_EXPIRED, AZ_AUTH_EXPIRED_CODE
        elif AZ_AUTH_REQUIRED in az_errors:
            out["status"], out["status_code"] = AZ_AUTH_REQUIRED, AZ_AUTH_REQUIRED_CODE
        else:
            out["status"] = f"az error: {az_errors[0]}"
    return out

def _apply_live_issue_costs(state):
    issue = state.get("issue")
    if not issue:
        return
    costs = dict(state.get("admission_costs", {}))
    for admission, live_issue in live_admission_issues.items():
        if live_issue == issue:
            costs[admission] = max(costs.get(admission, 0.0),
                                   live_costs.get(admission, 0.0))
    state["admission_costs"] = costs
    state["issue_cost"] = sum(costs.values())
    state["admission_cost"] = costs.get(state.get("admission"), 0.0)

def fetch_logs(kind, name, minutes):
    p = CFG["platform"]
    name = name.replace("'", "''")
    where = (f"Log_s contains 'role={name}' or Log_s contains 'stage {name}'" if kind == "role"
             else f"ContainerAppName_s == '{name}'")
    q = (f"ContainerAppConsoleLogs_CL | where TimeGenerated > ago({minutes}m) "
         f"| where {where} | project TimeGenerated, ContainerAppName_s, Log_s "
         f"| order by TimeGenerated desc | take 200")
    raw = az("monitor", "log-analytics", "query", "--workspace", p["log_workspace"],
             "--analytics-query", q, "-o", "json")
    try:
        rows = json.loads(raw)
        out = []
        for r in rows:
            log = r["Log_s"]
            role = re.search(r"\brole=([^\s]+)", log)
            out.append({"t": r["TimeGenerated"], "app": r["ContainerAppName_s"],
                        "role": role.group(1) if role else None, "log": log})
        return out
    except Exception:
        return []



def parse_stream_line(line):
    """az logs show emits JSON {"TimeStamp": ..., "Log": "F <log line>"}.
    Unwrap to the log line; pass anything else through unchanged."""
    try:
        d = json.loads(line)
        log = d.get("Log", line)
    except Exception:
        return line
    return log[2:] if log.startswith("F ") else log

async def stream_node(node):
    """Tail one app's live log stream; publish lines to bus topic log:<id>.

    Viewer must not perturb the viewed: never attach to a node with
    zero replicas (no waking it, no holding it awake), and detach
    when it scales to zero. PYTHONUNBUFFERED or az buffers its
    stdout into the pipe and 'live' lines arrive in clumps or never.
    """
    p = CFG["platform"]; nid = node["id"]
    buf = live_buffers.setdefault(nid, [])
    poll = CFG["platform"].get("poll_seconds", 15)
    while True:
        if not (latest_state.get("nodes", {}).get(nid, {}).get("replicas") or 0) > 0:
            await asyncio.sleep(poll)
            continue
        try:
            proc = await asyncio.create_subprocess_exec(
                AZ, "containerapp", "logs", "show", "-g", p["resource_group"],
                "-n", node["ref"], "--follow", "--tail", "50",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                env={**os.environ, "PYTHONUNBUFFERED": "1"})
            while True:
                try:
                    raw = await asyncio.wait_for(proc.stdout.readline(), poll)
                except asyncio.TimeoutError:
                    if not (latest_state.get("nodes", {}).get(nid, {})
                            .get("replicas") or 0) > 0:
                        proc.kill()
                        break
                    continue
                if not raw:
                    break
                line = parse_stream_line(raw.decode(errors="ignore").rstrip("\n"))
                if not line or line.startswith("ERROR: Could not find a replica"):
                    continue
                buf.append(line); del buf[:-500]
                bus.publish(f"log:{nid}", {"node": nid, "line": line})
                note_live_line(line)
            await proc.wait()
        except Exception:
            pass
        await asyncio.sleep(poll)

def note_live_line(line):
    """Stage + cost from a live log line, pushed immediately so the
    banner moves in present tense, not Log Analytics lag. Settle
    total_cost_usd excluded (would double-count)."""
    changed = False
    lp = CFG.get("logs", {})
    m = re.search(lp.get("stage_pattern", r"stage (\w+)"), line)
    if m and len(m.groups()) >= 3:
        admission, issue = m.group(2), m.group(3)
        live_admission_issues[admission] = issue
        if live_banner.get("admission") != admission:
            live_banner.pop("judge_verdict", None)
            live_banner.pop("judge_verdict_t", None)
        live_banner.update(stage=m.group(1), admission=admission,
                           issue=issue, repo=_issue_repo(issue),
                           stage_t=_live_log_time(line), lt=line[:23])
        changed = True
    cm = re.search(r"admission=([0-9a-f]+).*?[^_]cost_usd=([0-9.]+)", line)
    if cm and line not in _seen_cost_lines:
        _seen_cost_lines.add(line)
        if len(_seen_cost_lines) > 5000:
            _seen_cost_lines.clear()
        adm = cm.group(1)
        live_costs[adm] = live_costs.get(adm, 0.0) + float(cm.group(2))
        issue = live_admission_issues.get(adm)
        if not issue and adm in latest_state.get("admission_costs", {}):
            issue = latest_state.get("issue")
            if issue:
                live_admission_issues[adm] = issue
        if not issue and live_banner.get("admission") == adm:
            issue = live_banner.get("issue")
            if issue:
                live_admission_issues[adm] = issue
        if live_banner.get("admission") != adm:
            live_banner.pop("judge_verdict", None)
            live_banner.pop("judge_verdict_t", None)
            live_banner.pop("stage_t", None)
            live_banner.update(admission=adm, lt=line[:23])
            if issue:
                live_banner.update(issue=issue, repo=_issue_repo(issue))
        changed = True
    jm = re.search(r"trajectory judge verdict (Steer|AllGood)", line)
    am = re.search(r"admission=([0-9a-f]+)", line)
    if jm and am and live_banner.get("admission") == am.group(1):
        live_banner["judge_verdict"] = jm.group(1)
        live_banner["judge_verdict_t"] = _live_log_time(line)
        changed = True
    if changed and live_banner.get("admission"):
        adm = live_banner["admission"]
        issue = live_banner.get("issue") or latest_state.get("issue")
        if issue and latest_state.get("issue") != issue:
            latest_state.update(timeline=[], admission_costs={},
                                admission_cost=0.0, issue_cost=0.0)
        latest_state.update(
            stage=live_banner.get("stage") or latest_state.get("stage"),
            admission=adm,
            issue=issue,
            repo=live_banner.get("repo", latest_state.get("repo")),
            stage_t=live_banner.get("stage_t"),
            judge_verdict=live_banner.get("judge_verdict"),
            judge_verdict_t=live_banner.get("judge_verdict_t"))
        _apply_live_issue_costs(latest_state)
        bus.publish("state", dict(latest_state))

async def poller():
    while True:
        try:
            state = await asyncio.to_thread(fetch_state)
        except Exception as e:  # named in UI, never a silent empty page
            traceback.print_exc()
            state = {**latest_state, "status": f"poll error: {type(e).__name__}: {e}",
                     "status_code": None}
        # Live-stream banner/cost win over lagged Log Analytics.
        if live_banner.get("admission"):
            adm = live_banner["admission"]
            issue = live_banner.get("issue") or state.get("issue")
            if issue and state.get("issue") != issue:
                if latest_state.get("issue") == issue:
                    state["timeline"] = latest_state.get("timeline", [])
                    state["admission_costs"] = latest_state.get("admission_costs", {})
                else:
                    state["timeline"] = []
                    state["admission_costs"] = {}
            verdict = live_banner.get("judge_verdict")
            verdict_t = live_banner.get("judge_verdict_t")
            if verdict is None and state.get("admission") == adm:
                verdict = state.get("judge_verdict")
                verdict_t = state.get("judge_verdict_t")
            state.update(stage=live_banner.get("stage") or state.get("stage"),
                         admission=adm, issue=issue,
                         repo=live_banner.get("repo", state.get("repo")),
                         stage_t=live_banner.get("stage_t") or state.get("stage_t"),
                         judge_verdict=verdict, judge_verdict_t=verdict_t)
            _apply_live_issue_costs(state)
        latest_state.update(state)
        bus.publish("state", state)
        await asyncio.sleep(CFG["platform"].get("poll_seconds", 15))

async def handle(reader, writer):
    try:
        line = await reader.readline()
        parts = line.decode(errors="ignore").split()
        if len(parts) < 2:
            writer.close(); return
        path = parts[1]
        while True:  # drain headers
            h = await reader.readline()
            if h in (b"\r\n", b"\n", b""):
                break
        def send(code, ctype, body):
            writer.write(f"HTTP/1.1 {code}\r\nContent-Type: {ctype}\r\n"
                         f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        if path == "/":
            send(200, "text/html", (HERE / "index.html").read_bytes())
        elif path == "/api/state":
            send(200, "application/json", json.dumps(latest_state).encode())
        elif path.startswith("/api/logs"):
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(path).query)
            rows = await asyncio.to_thread(fetch_logs, q.get("kind", ["app"])[0],
                                           q.get("name", [""])[0],
                                           int(q.get("minutes", ["30"])[0]))
            send(200, "application/json", json.dumps(rows).encode())
        elif path.startswith("/events/logs"):
            from urllib.parse import urlparse, parse_qs
            nid = parse_qs(urlparse(path).query).get("node", [""])[0]
            writer.write(b"HTTP/1.1 200\r\nContent-Type: text/event-stream\r\n"
                         b"Cache-Control: no-cache\r\n\r\n")
            for line in live_buffers.get(nid, []):
                writer.write(f"data: {json.dumps({'node': nid, 'line': line})}\n\n".encode())
            await writer.drain()
            q = bus.subscribe(f"log:{nid}")
            try:
                while True:
                    ev = await q.get()
                    writer.write(f"data: {json.dumps(ev)}\n\n".encode())
                    await writer.drain()
            finally:
                bus.unsubscribe(f"log:{nid}", q)
        elif path == "/events":
            writer.write(b"HTTP/1.1 200\r\nContent-Type: text/event-stream\r\n"
                         b"Cache-Control: no-cache\r\n\r\n")
            q = bus.subscribe("state")
            try:
                if latest_state:
                    writer.write(f"data: {json.dumps(latest_state)}\n\n".encode())
                    await writer.drain()
                while True:
                    ev = await q.get()
                    writer.write(f"data: {json.dumps(ev)}\n\n".encode())
                    await writer.drain()
            finally:
                bus.unsubscribe("state", q)
        else:
            send(404, "text/plain", b"not found")
        await writer.drain()
    except Exception:
        pass
    finally:
        try: writer.close()
        except Exception: pass

async def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    asyncio.create_task(poller())
    for n in CFG.get("nodes", []):
        if n["kind"] == "app":
            live_tasks[n["id"]] = asyncio.create_task(stream_node(n))
    server = await asyncio.start_server(handle, "127.0.0.1", port)
    print(f"CrowsGlass on http://127.0.0.1:{port}")
    async with server:
        await server.serve_forever()

if __name__ == "__main__":
    asyncio.run(main())

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import app


def render_banner(state):
    node = shutil.which("node")
    if not node:
        pytest.fail("Node.js is required to exercise the inline browser renderer")
    html = (Path(__file__).parents[1] / "index.html").read_text()
    script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    harness = """
      globalThis.window=globalThis;
      class Element {
        constructor(tag){this.tag=tag;this.children=[];this.classList={toggle(){}};}
        set textContent(value){this.text=String(value);this.children=[];}
        get textContent(){return (this.text||'')+this.children.map(c=>c.textContent||'').join('');}
        appendChild(child){this.children.push(child);return child;}
        setAttribute(){}
        getBoundingClientRect(){return {width:10,height:10,left:0,right:10,top:0};}
      }
      const elements={};
      globalThis.document={
        getElementById:id=>elements[id]||(elements[id]=new Element('div')),
        createElement:tag=>new Element(tag),
        createElementNS:(ns,tag)=>new Element(tag),
        createTextNode:text=>{const node=new Element('#text');node.textContent=text;return node;}
      };
      globalThis.fetch=()=>Promise.resolve({json:()=>({})});
      globalThis.EventSource=class {};
    """
    check = f"""
      render({json.dumps(state)});
      const stage=$('stage'), link=stage.children.find(child=>child.tag==='a');
      console.log(JSON.stringify({{text:stage.textContent,
        href:link&&link.href,issue:link&&link.textContent}}));
    """
    result = subprocess.run([node, "-e", harness + script + check],
                            capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def test_skeleton_shows_config_topology():
    s = app.skeleton()
    assert s["nodes"] and s["status"].startswith("waiting")


@pytest.mark.parametrize(
    ("issue", "repo", "href"),
    [
        ("warni001/crowsglass#6", "warni001/crowsglass",
         "https://github.com/warni001/crowsglass/issues/6"),
        ("octo-org/.github#6", "octo-org/.github",
         "https://github.com/octo-org/.github/issues/6"),
    ],
)
def test_fetch_state_keeps_repo_and_renders_issue_link(monkeypatch, issue, repo, href):
    monkeypatch.setitem(app.CFG, "nodes", [])
    rows = [{"TimeGenerated": "2026-12-26T10:00:00Z",
             "Log_s": "INFO varsity.pipeline stage plan admission=5f8e913c "
                     f"issue={issue} start"}]
    monkeypatch.setattr(app, "az", lambda *args: json.dumps(rows))

    state = app.fetch_state()
    assert state["issue"] == issue
    assert state["repo"] == repo
    rendered = render_banner(state)
    assert rendered["issue"] == issue
    assert rendered["href"] == href


def test_fetch_state_never_raises_without_az_or_roles(monkeypatch):
    monkeypatch.setattr(app, "AZ", "/nonexistent/az")
    monkeypatch.delitem(app.CFG, "roles", raising=False)
    s = app.fetch_state()  # empty page is a silent failure; state must render
    assert s["nodes"]
    assert "az error" in s["status"]


def test_az_timeout_is_named_not_raised(monkeypatch):
    import subprocess

    def hang(*a, **k):
        raise subprocess.TimeoutExpired(cmd="az", timeout=60)

    monkeypatch.setattr(app.subprocess, "run", hang)
    app.az_errors.clear()
    assert app.az("monitor", "log-analytics", "query") == ""
    assert "timed out" in app.az_errors[0]


def test_auth_expiry_is_named_and_cleared_by_successful_poll(monkeypatch):
    import subprocess

    monkeypatch.setitem(app.CFG, "nodes", [])
    results = iter([
        subprocess.CompletedProcess(["az"], 1, "", "ERROR: Resource group not found"),
        subprocess.CompletedProcess(
            ["az"], 1, "", "ERROR: AADSTS700082: The refresh token has expired due to inactivity."),
        subprocess.CompletedProcess(
            ["az"], 1, "", "Please run 'az login' to setup account"),
        subprocess.CompletedProcess(["az"], 0, "[]", ""),
    ])
    monkeypatch.setattr(app.subprocess, "run", lambda *a, **k: next(results))

    state = app.fetch_state()
    assert state["status"] == "az error: ERROR: Resource group not found"
    assert state["status_code"] is None

    state = app.fetch_state()
    assert state["status"] == "az login expired — run az login"
    assert state["status_code"] == "az_auth_expired"

    state = app.fetch_state()
    assert state["status"] == "az login required — run az login"
    assert state["status_code"] == "az_auth_required"

    state = app.fetch_state()
    assert state["status"] == "live"
    assert state["status_code"] is None


def test_skeleton_roles_not_observed_and_az_json_error_named(monkeypatch):
    import subprocess

    assert set(app.skeleton()["roles"].values()) == {"not observed"}
    error = ('{\n  "error": {\n    "message": "The resource group '
             'rg-varsity was not found."\n  }\n}')
    monkeypatch.setattr(
        app.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(["az"], 1, "", error))
    app.az_errors.clear()
    assert app.az("containerapp", "show") == ""
    assert app.az_errors == ["The resource group rg-varsity was not found."]

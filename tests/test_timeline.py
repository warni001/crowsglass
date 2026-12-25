# shortcut: parse logic inline in fetch_state; test regexes against real log shapes
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STAGE = r"stage (\w+).*admission=([0-9a-f]+).*issue=(\S+)"
COST = r"admission=([0-9a-f]+).*?[^_]cost_usd=([0-9.]+)"


def test_real_shapes():
    s = "INFO varsity.pipeline stage plan admission=5f8e913c issue=warni001/agent-crew-varsity#145 start"
    assert re.search(STAGE, s).groups() == ("plan", "5f8e913c", "warni001/agent-crew-varsity#145")
    c = "role=builder admission=5b51785b model=gpt-6-luna cost_usd=0.00176029 input_tokens=129836"
    assert re.search(COST, c).groups() == ("5b51785b", "0.00176029")
    settle = "stage settle admission=5b51785b status=merged total_cost_usd=0.226772580"
    assert re.search(COST, settle) is None  # total excluded, no double count


def test_fetch_logs_preserves_role_and_original_log(monkeypatch):
    import app

    log = "2026-12-26 10:00:00 INFO varsity.agent role=planner thinking: plan"
    rows = [{"TimeGenerated": "2026-12-26T10:00:00Z",
             "ContainerAppName_s": "crew", "Log_s": log}]
    monkeypatch.setattr(app, "az", lambda *args: json.dumps(rows))

    assert app.fetch_logs("app", "crew", 60) == [{
        "t": "2026-12-26T10:00:00Z", "app": "crew", "role": "planner", "log": log,
    }]


def test_role_view_stripping_and_container_role_blocks():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the inline browser renderer")
    html = (Path(__file__).parents[1] / "index.html").read_text()
    script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    harness = """
      globalThis.window=globalThis;
      class Element {
        constructor(tag){this.tag=tag;this.children=[];this.dataset={};}
        appendChild(child){this.children.push(child);return child;}
        get lastElementChild(){return this.children[this.children.length-1]||null;}
      }
      const elements={};
      globalThis.document={
        getElementById:id=>elements[id]||(elements[id]=new Element('div')),
        createElement:tag=>new Element(tag)
      };
      globalThis.fetch=()=>Promise.resolve({json:()=>({})});
      globalThis.EventSource=class {close(){}};
    """
    check = """
      logView='role';
      const roleView=[
        logItem('role=planner thinking: make a plan','planner'),
        logItem('role=planner narration: checking the issue')
      ].map(line=>({role:line.role,text:line.text,html:line.html}));
      logView='app';logGroup=null;
      const root=new Element('div');
      [
        logItem('role=planner thinking: first'),
        logItem('role=planner narration: second'),
        logItem('role=reviewer thinking: review'),
        logItem('role=planner narration: after switch')
      ].forEach(line=>appendLogLine(root,line));
      const blocks=root.children.map(block=>({
        role:block.dataset.role,className:block.className,
        label:block.children[0].textContent,count:block.children.length-1
      }));
      const repeats=[
        logItem('2026-12-26 10:00:00 INFO varsity.agent role=planner complete'),
        logItem('2026-12-26 10:01:00,123 INFO varsity.agent role=planner complete'),
        logItem('2026-12-26 10:02:00,123 INFO varsity.agent role=reviewer complete')
      ];
      const unsafe=logItem('role=<img src=x onerror=alert(1)> <script>alert(1)</script>');
      console.log(JSON.stringify({roleView,blocks,
        repeatKeys:[repeats[0].key===repeats[1].key,repeats[0].key!==repeats[2].key],
        groupFields:Object.keys(logGroup||{}).sort(),unsafeHtml:unsafe.html,
        unsafeRoleClass:roleClass(unsafe.role)}));
    """
    result = subprocess.run([node, "-e", harness + script + check],
                            capture_output=True, text=True, check=True)
    rendered = json.loads(result.stdout)

    assert [line["text"] for line in rendered["roleView"]] == [
        "make a plan", "checking the issue",
    ]
    assert all(line["role"] == "planner" for line in rendered["roleView"])
    assert all("role=" not in line["html"] and "thinking" not in line["html"]
               and "narration" not in line["html"] for line in rendered["roleView"])
    assert rendered["blocks"] == [
        {"role": "planner", "className": "role-block r-planner",
         "label": "planner", "count": 2},
        {"role": "reviewer", "className": "role-block r-reviewer",
         "label": "reviewer", "count": 1},
        {"role": "planner", "className": "role-block r-planner",
         "label": "planner", "count": 1},
    ]
    assert rendered["repeatKeys"] == [True, True]
    assert rendered["groupFields"] == ["className", "role"]
    assert "<script>" not in rendered["unsafeHtml"]
    assert "&lt;script&gt;" in rendered["unsafeHtml"]
    assert rendered["unsafeRoleClass"] == ""
    assert "label.textContent=group.role" in script

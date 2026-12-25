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


def test_fetch_state_attributes_cost_and_verdict_to_admission(monkeypatch):
    import app

    monkeypatch.setitem(app.CFG, "nodes", [])
    admission = "5f8e913c"
    rows = [
        {"TimeGenerated": "2026-12-26T10:00:30Z",
         "Log_s": f"trajectory judge verdict Steer admission={admission}"},
        {"TimeGenerated": "2026-12-26T10:00:20Z",
         "Log_s": f"role=builder admission={admission} cost_usd=0.020000"},
        {"TimeGenerated": "2026-12-26T10:00:10Z",
         "Log_s": f"stage build admission={admission} issue=octo-org/repo#8 start"},
        {"TimeGenerated": "2026-12-26T10:00:05Z",
         "Log_s": f"role=planner admission={admission} cost_usd=0.003000"},
        {"TimeGenerated": "2026-12-26T10:00:00Z",
         "Log_s": f"stage plan admission={admission} issue=octo-org/repo#8 start"},
    ]
    monkeypatch.setattr(app, "az", lambda *args: json.dumps(rows))

    state = app.fetch_state()
    assert [span["cost_usd"] for span in state["timeline"]] == [0.003, 0.02]
    assert state["admission_cost"] == pytest.approx(0.023)
    assert state["judge_verdict"] == "Steer"

    monkeypatch.setattr(app, "live_banner", {})
    monkeypatch.setattr(app, "latest_state", app.skeleton())
    app.note_live_line(
        f"2026-12-26 10:00:00 INFO varsity.pipeline stage plan admission={admission} issue=octo-org/repo#8")
    app.note_live_line(
        f"2026-12-26 10:00:30 INFO varsity.pipeline trajectory judge verdict AllGood admission={admission}")
    assert app.latest_state["judge_verdict"] == "AllGood"


def test_live_strip_width_states_judge_cycles_cost_and_legend():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the inline browser renderer")
    html = (Path(__file__).parents[1] / "index.html").read_text()
    script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    harness = """
      globalThis.window=globalThis;
      class Element {
        constructor(tag){this.tag=tag;this.children=[];this.attrs={};this.text='';
          this.scrollLeft=0;this.clientWidth=900;this.scrollWidth=0;
          this.classList={toggle(){},add(){},remove(){}};}
        set textContent(value){this.text=String(value);this.children=[];}
        get textContent(){return this.text+this.children.map(x=>x.textContent||'').join('');}
        appendChild(child){this.children.push(child);
          if(this.tag==='div'&&child.attrs&&child.attrs.width)
            this.scrollWidth=Math.max(this.scrollWidth,Number(child.attrs.width));
          return child;}
        setAttribute(name,value){this.attrs[name]=String(value);}
        getBoundingClientRect(){return {width:900,height:20,left:0,right:900,top:0};}
      }
      const elements={};
      globalThis.document={
        getElementById:id=>elements[id]||(elements[id]=new Element('div')),
        createElement:tag=>new Element(tag),
        createElementNS:(ns,tag)=>new Element(tag),
        createTextNode:text=>{const n=new Element('#text');n.textContent=text;return n;}
      };
      globalThis.fetch=()=>Promise.resolve({json:()=>({})});
      globalThis.EventSource=class {close(){}};
    """
    state = {
        "admission": "abc12345", "stage": "review", "repo": "octo-org/repo",
        "issue": "octo-org/repo#8", "admission_cost": 0.023,
        "judge_verdict": "Steer",
        "timeline": [
            {"stage": "plan", "t": "2026-12-26T10:00:00Z", "cost_usd": 0.002},
            {"stage": "build", "t": "2026-12-26T10:00:10Z", "cost_usd": 0.012},
            {"stage": "review", "t": "2026-12-26T10:00:30Z", "cost_usd": 0.002},
            {"stage": "build", "t": "2026-12-26T10:00:35Z", "cost_usd": 0.006},
            {"stage": "review", "t": "2026-12-26T10:00:45Z", "cost_usd": 0.001},
        ],
    }
    check = f"""
      const state={json.dumps(state)}, now=Date.parse('2026-12-26T10:00:50Z');
      const layout=renderTimeline(state,now);renderHeader(state,layout);
      const later=timelineLayout(state,now+10000,900);
      const all=[];function walk(n){{all.push(n);(n.children||[]).forEach(walk);}}
      walk($('timeline'));
      const blocks=layout.blocks.map(b=>({{stage:b.stage,state:b.state,width:b.width,
        cost:b.cost,rate:b.rate,shade:b.shade}}));
      const classes=all.map(n=>n.attrs&&n.attrs.class||'');
      const labels=all.map(n=>n.textContent||'');
      const marker=all.find(n=>(n.attrs&&n.attrs.class||'').includes('judge-sidecar'));
      const cycles=all.filter(n=>(n.attrs&&n.attrs.class||'')==='cycle-return');
      const link=$('stage').children.find(n=>n.tag==='a');
      console.log(JSON.stringify({{blocks,cycles:cycles.length,
        verdict:marker&&marker.attrs['data-label'],verdictText:marker&&marker.textContent,
        states:blocks.map(b=>b.state),labels,classes,linkHref:link&&link.href,
        linkText:link&&link.textContent,header:$('stage').textContent,
        laterReview:later.blocks.filter(b=>b.stage==='review'&&b.state==='current').slice(-1)[0].width,
        allGood:verdictFrom('trajectory judge verdict AllGood')}}));
    """
    result = subprocess.run([node, "-e", harness + script + check],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    rendered = json.loads(result.stdout)

    blocks = rendered["blocks"]
    assert blocks[1]["width"] == pytest.approx(2 * blocks[0]["width"])
    assert [block["state"] for block in blocks] == [
        "completed", "completed", "completed", "completed", "current", "ghost",
    ]
    assert blocks[1]["shade"] > blocks[0]["shade"]  # higher cost/second is darker
    assert rendered["laterReview"] > blocks[4]["width"]
    assert "animation:active-tick" in html
    assert rendered["verdict"] == "Steer" and "Steer" in rendered["verdictText"]
    assert rendered["allGood"] == "AllGood"
    assert "admission-strip" in rendered["classes"]
    assert any("$" in label for label in rendered["labels"])
    assert rendered["cycles"] == 2
    assert "planner" in rendered["labels"] and "reviewer" in rendered["labels"]
    assert "current / ticking" in rendered["labels"] and "unreached" in rendered["labels"]
    assert rendered["linkText"] == "octo-org/repo#8"
    assert rendered["linkHref"] == "https://github.com/octo-org/repo/issues/8"
    assert "$0.023000 total" in rendered["header"] and "elapsed 50s" in rendered["header"]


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

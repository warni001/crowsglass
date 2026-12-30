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
        {"TimeGenerated": "2026-12-26T10:00:40Z",
         "Log_s": f"trajectory judge verdict Steer admission={admission}"},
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
    assert state["stage_t"] == "2026-12-26T10:00:10Z"
    assert state["judge_verdict"] == "Steer"
    assert state["judge_verdict_t"] == "2026-12-26T10:00:40Z"

    monkeypatch.setattr(app, "live_banner", {})
    monkeypatch.setattr(app, "latest_state", app.skeleton())
    app.note_live_line(
        f"2026-12-26 10:00:00 INFO varsity.pipeline stage plan admission={admission} issue=octo-org/repo#8")
    app.note_live_line(
        f"2026-12-26 10:00:30 INFO varsity.pipeline trajectory judge verdict AllGood admission={admission}")
    assert app.latest_state["stage_t"] == "2026-12-26T10:00:00Z"
    assert app.latest_state["judge_verdict"] == "AllGood"
    assert app.latest_state["judge_verdict_t"] == "2026-12-26T10:00:30Z"


def test_issue_total_and_strip_include_requeued_admissions(monkeypatch):
    import app

    monkeypatch.setitem(app.CFG, "nodes", [])
    issue = "octo-org/repo#183"
    first_admission, second_admission = "a1111111", "b2222222"
    unrelated_admission = "c3333333"
    first_rows = [
        {"TimeGenerated": "2026-12-26T09:59:00Z",
         "Log_s": f"stage plan admission={unrelated_admission} "
                   "issue=octo-org/repo#184 start"},
        {"TimeGenerated": "2026-12-26T09:59:30Z",
         "Log_s": f"role=planner admission={unrelated_admission} cost_usd=0.500000"},
        {"TimeGenerated": "2026-12-26T10:00:00Z",
         "Log_s": f"stage plan admission={first_admission} issue={issue} start"},
        {"TimeGenerated": "2026-12-26T10:00:30Z",
         "Log_s": f"role=planner admission={first_admission} cost_usd=0.080000000"},
        {"TimeGenerated": "2026-12-26T10:01:00Z",
         "Log_s": f"stage build admission={first_admission} issue={issue} start"},
        {"TimeGenerated": "2026-12-26T10:04:30Z",
         "Log_s": f"role=builder admission={first_admission} cost_usd=0.098919885"},
        {"TimeGenerated": "2026-12-26T10:05:00Z",
         "Log_s": f"stage settle admission={first_admission} issue={issue} "
                   "status=stalled total_cost_usd=0.178919885"},
    ]
    started_rows = first_rows + [
        {"TimeGenerated": "2026-12-26T10:10:00Z",
         "Log_s": f"stage build admission={second_admission} issue={issue} start"},
    ]
    after_rows = started_rows + [
        {"TimeGenerated": "2026-12-26T10:10:30Z",
         "Log_s": f"role=builder admission={second_admission} cost_usd=0.024693"},
    ]
    snapshots = [first_rows, started_rows, after_rows]
    responses = iter(json.dumps(list(reversed(rows))) for rows in snapshots)
    monkeypatch.setattr(app, "az", lambda *args: next(responses))
    before, started, after = [app.fetch_state() for _ in snapshots]

    def ledger_total(rows):
        total = 0.0
        for row in rows:
            match = re.search(COST, row["Log_s"])
            if match and match.group(1) in {first_admission, second_admission}:
                total += float(match.group(2))
        return total

    totals = [ledger_total(rows) for rows in snapshots]
    assert totals == pytest.approx([0.178919885, 0.178919885, 0.203612885])
    for state, expected in zip((before, started, after), totals):
        assert state["issue_cost"] == pytest.approx(expected)
        assert sum(state["admission_costs"].values()) == pytest.approx(expected)
    assert before["admission"] == first_admission
    assert started["admission"] == second_admission
    assert started["admission_cost"] == 0
    assert after["admission_cost"] == pytest.approx(0.024693)
    assert {span["admission"] for span in before["timeline"]} == {first_admission}
    assert {span["admission"] for span in started["timeline"]} == {
        first_admission, second_admission}
    assert {span["admission"] for span in after["timeline"]} == {
        first_admission, second_admission}

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the inline browser renderer")
    html = (Path(__file__).parents[1] / "index.html").read_text()
    script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    harness = """
      globalThis.window=globalThis;globalThis.setInterval=()=>0;
      class Element {
        constructor(tag){this.tag=tag;this.children=[];this.attrs={};this.text='';
          this.classList={toggle(){},add(){},remove(){}};}
        set textContent(value){this.text=String(value);this.children=[];}
        get textContent(){return this.text+this.children.map(x=>x.textContent||'').join('');}
        appendChild(child){this.children.push(child);return child;}
        setAttribute(name,value){this.attrs[name]=String(value);}
        getBoundingClientRect(){return {width:900,height:20,left:0,right:900,top:0};}
      }
      const elements={};
      globalThis.document={
        getElementById:id=>elements[id]||(elements[id]=new Element('div')),
        createElement:tag=>new Element(tag),
        createElementNS:(ns,tag)=>new Element(tag),
        createTextNode:text=>{const node=new Element('#text');node.textContent=text;return node;}
      };
      globalThis.fetch=()=>Promise.resolve({json:()=>({})});
      globalThis.EventSource=class {addEventListener(){} close(){}};
    """
    check = """
      const states=__STATES__;
      const times=['2026-12-26T10:06:00Z','2026-12-26T10:10:30Z',
        '2026-12-26T10:12:00Z'].map(Date.parse);
      function view(state,now){
        const layout=renderTimeline(state,now);renderHeader(state,layout);
        const blocks=[];
        function walk(node){
          if((node.attrs.class||'').includes('stage-block')&&node.attrs['data-admission'])
            blocks.push({stage:node.attrs['data-stage'],admission:node.attrs['data-admission'],
              duration:Number(node.attrs['data-duration-ms']),rate:Number(node.attrs['data-rate'])});
          (node.children||[]).forEach(walk);
        }
        walk($('timeline'));
        return {total:layout.totalCost,header:$('stage').textContent,
          admissions:blocks.map(block=>block.admission),blocks};
      }
      console.log(JSON.stringify(states.map((state,i)=>view(state,times[i]))));
    """.replace("__STATES__", json.dumps([before, started, after]))
    rendered = subprocess.run([node, "-e", harness + script + check],
                              capture_output=True, text=True)
    assert rendered.returncode == 0, rendered.stderr
    views = json.loads(rendered.stdout)
    for view, expected in zip(views, totals):
        assert view["total"] == pytest.approx(expected)
        assert f"${expected:.6f} issue total" in view["header"]
    assert views[0]["admissions"] == [first_admission, first_admission]
    assert views[1]["admissions"] == [first_admission, first_admission, second_admission]
    assert views[2]["admissions"] == [first_admission, first_admission, second_admission]
    # The first admission's last stage ends at its own settle time, not at
    # the second admission's start after the five-minute requeue gap.
    assert [view["blocks"][1]["duration"] for view in views] == [240_000] * 3
    assert views[1]["blocks"][1]["rate"] == pytest.approx(0.098919885 / 240)
    assert views[2]["blocks"][1]["rate"] == pytest.approx(0.098919885 / 240)


def test_live_issue_cost_survives_new_admission(monkeypatch):
    import app

    monkeypatch.setattr(app, "live_banner", {})
    monkeypatch.setattr(app, "live_costs", {})
    monkeypatch.setattr(app, "live_admission_issues", {})
    monkeypatch.setattr(app, "_seen_cost_lines", set())
    monkeypatch.setattr(app, "latest_state", app.skeleton())
    issue = "octo-org/repo#183"
    first_admission, second_admission = "a1111111", "b2222222"

    app.note_live_line(
        f"2026-12-26 10:00:00 INFO varsity.pipeline stage plan "
        f"admission={first_admission} issue={issue}")
    app.note_live_line(
        f"2026-12-26 10:00:30 INFO varsity.gate role=planner "
        f"admission={first_admission} cost_usd=0.178919885")
    assert app.latest_state["issue_cost"] == pytest.approx(0.178919885)

    app.note_live_line(
        f"2026-12-26 10:10:00 INFO varsity.pipeline stage plan "
        f"admission={second_admission} issue={issue}")
    assert app.latest_state["issue_cost"] == pytest.approx(0.178919885)
    app.note_live_line(
        f"2026-12-26 10:10:30 INFO varsity.gate role=planner "
        f"admission={second_admission} cost_usd=0.024693")
    assert app.latest_state["issue_cost"] == pytest.approx(0.203612885)
    assert app.latest_state["admission_cost"] == pytest.approx(0.024693)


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
        "admission": "abc12345", "stage": "review", "stage_role": "reviewer", "repo": "octo-org/repo",
        "issue": "octo-org/repo#8", "issue_cost": 0.023,
        "judge_verdict": "Steer",
        "timeline": [
            {"stage": "plan", "t": "2026-12-26T10:00:00Z", "cost_usd": 0.002, "role": "planner"},
            {"stage": "build", "t": "2026-12-26T10:00:10Z", "cost_usd": 0.012, "role": "builder"},
            {"stage": "review", "t": "2026-12-26T10:00:30Z", "cost_usd": 0.002, "role": "reviewer"},
            {"stage": "build", "t": "2026-12-26T10:00:35Z", "cost_usd": 0.006, "role": "builder"},
            {"stage": "review", "t": "2026-12-26T10:00:45Z", "cost_usd": 0.001, "role": "reviewer"},
        ],
    }
    check = f"""
      const state={json.dumps(state)}, now=Date.parse('2026-12-26T10:00:50Z');
      const layout=renderTimeline(state,now);renderHeader(state,layout);
      const later=timelineLayout(state,now+10000,900);
      const all=[];function walk(n,target){{target=target||all;target.push(n);
        (n.children||[]).forEach(child=>walk(child,target));}}
      walk($('timeline'));
      const blocks=layout.blocks.map(b=>({{stage:b.stage,state:b.state,width:b.width,
        cost:b.cost,rate:b.rate,shade:b.shade}}));
      const classes=all.map(n=>n.attrs&&n.attrs.class||'');
      const labels=all.map(n=>n.textContent||'');
      const marker=all.find(n=>(n.attrs&&n.attrs.class||'').includes('judge-sidecar'));
      const cycles=all.filter(n=>(n.attrs&&n.attrs.class||'')==='cycle-return');
      const link=$('stage').children.find(n=>n.tag==='a');

      const finalState={{...state,judge_verdict:'AllGood',
        judge_verdict_t:'2026-12-26T10:00:55Z'}};
      const finalNow=Date.parse('2026-12-26T11:00:00Z');
      const final=timelineLayout(finalState,finalNow,900);
      const finalLater=timelineLayout(finalState,finalNow+10000,900);
      renderTimeline(finalState,finalNow);
      const finalNodes=[];walk($('timeline'),finalNodes);
      const finalMarker=finalNodes.find(n=>(n.attrs&&n.attrs.class||'').includes('judge-sidecar'));
      const firstSteer={{...finalState,judge_verdict:'Steer',
        judge_verdict_t:'2026-12-26T10:00:56Z'}};
      renderTimeline(firstSteer,finalNow);
      const firstNodes=[];walk($('timeline'),firstNodes);
      const firstFlash=firstNodes.find(n=>(n.attrs&&n.attrs.class||'').includes('judge-sidecar'));
      const secondSteer={{...firstSteer,judge_verdict_t:'2026-12-26T10:00:57Z'}};
      renderTimeline(secondSteer,finalNow+2000);
      const secondNodes=[];walk($('timeline'),secondNodes);
      const secondFlash=secondNodes.find(n=>(n.attrs&&n.attrs.class||'').includes('judge-sidecar'));

      const midBuild={{admission:'mid12345',stage:'build',stage_role:'builder',
        stage_t:'2026-12-26T10:00:10Z',issue_cost:0.012,
        judge_verdict:'AllGood',judge_verdict_t:'2026-12-26T10:01:00Z',
        timeline:[{{stage:'build',t:'2026-12-26T10:00:10Z',cost_usd:0.012,role:'builder'}}]}};
      const midNow=Date.parse('2026-12-26T10:02:00Z');
      const mid=timelineLayout(midBuild,midNow,900);
      const midLater=timelineLayout(midBuild,midNow+60000,900);
      const settled={{...midBuild,stage:'settle',
        stage_t:'2026-12-26T10:03:00Z',
        timeline:[...midBuild.timeline,
          {{stage:'settle',t:'2026-12-26T10:03:00Z'}}]}};
      const settledLayout=timelineLayout(settled,midNow+300000,900);
      const settledLater=timelineLayout(settled,midNow+600000,900);

      const shortState={{admission:'short123',stage:'build',stage_role:'builder',
        stage_t:'2026-12-26T10:00:00Z',issue_cost:0.002,
        timeline:[{{stage:'build',t:'2026-12-26T10:00:00Z',cost_usd:0.002,role:'builder'}}]}};
      const shortNow=Date.parse('2026-12-26T10:00:10Z');
      const short=timelineLayout(shortState,shortNow,900);
      renderTimeline(shortState,shortNow);
      const shortNodes=[];walk($('timeline'),shortNodes);
      const shortBlock=shortNodes.find(n=>n.attrs&&n.attrs['data-stage']==='build'&&
        (n.attrs.class||'').includes('stage-block'));
      const shortTexts=(shortBlock.children||[]).filter(n=>
        ['block-label','block-meta'].includes(n.attrs.class));
      const shortTitle=shortBlock.children.find(n=>n.tag==='title').textContent;
      const shortFits=shortTexts.every(n=>n.textContent.length*
        (n.attrs.class==='block-label'?7.2:6.6)<=short.actual[0].width-14);
      const longState={{admission:'long1234',stage:'build',stage_role:'builder',issue_cost:0.5,
        timeline:[{{stage:'workspace',t:'2026-12-26T09:00:00Z',cost_usd:0}},
          {{stage:'plan',t:'2026-12-26T09:30:00Z',cost_usd:0.001,role:'planner'}},
          {{stage:'build',t:'2026-12-26T09:30:01Z',cost_usd:0.4,role:'builder'}}]}};
      const long=timelineLayout(longState,Date.parse('2026-12-26T11:00:00Z'),900);
      renderTimeline(longState,Date.parse('2026-12-26T11:00:00Z'));
      const longNodes=[];walk($('timeline'),longNodes);
      const shipState={{admission:'ship1234',stage:'ship',stage_role:null,
        stage_t:'2026-12-26T10:05:00Z',issue_cost:0.02,
        timeline:[{{stage:'build',t:'2026-12-26T10:00:00Z',cost_usd:0.01,role:'builder'}},
          {{stage:'review',t:'2026-12-26T10:04:00Z',cost_usd:0.01,role:'reviewer'}},
          {{stage:'ship',t:'2026-12-26T10:05:00Z'}}]}};
      const ship=timelineLayout(shipState,Date.parse('2026-12-26T10:30:00Z'),900);
      const shipLater=timelineLayout(shipState,Date.parse('2026-12-26T11:30:00Z'),900);
      console.log(JSON.stringify({{blocks,cycles:cycles.length,
        shareSum:layout.blocks.reduce((a,b)=>a+b.share,0),
        canvas:layout.canvasWidth,longCanvas:long.canvasWidth,
        longShareSum:long.blocks.reduce((a,b)=>a+b.share,0),
        longRight:Math.max(...long.blocks.map(b=>b.x+b.width)),
        longStages:long.blocks.map(b=>b.stage),longStates:long.blocks.map(b=>b.state),
        workspaceShare:(long.blocks.find(b=>b.stage==='workspace')||{{}}).share,
        contrast:longNodes.some(n=>(n.attrs.class||'').includes('contrast-dark')),
        shipStages:ship.blocks.map(b=>b.stage),shipStates:ship.blocks.map(b=>b.state),
        shipWidth:ship.blocks[ship.blocks.length-1].width,
        shipLaterWidth:shipLater.blocks[shipLater.blocks.length-1].width,
        shipReviewDur:ship.actual[1].duration,
        verdict:marker&&marker.attrs['data-label'],verdictText:marker&&marker.textContent,
        states:blocks.map(b=>b.state),labels,classes,linkHref:link&&link.href,
        linkText:link&&link.textContent,header:$('stage').textContent,
        laterReview:later.blocks.filter(b=>b.stage==='review'&&b.state==='current').slice(-1)[0].width,
        allGood:verdictFrom('trajectory judge verdict AllGood'),
        finalLabel:finalMarker&&finalMarker.attrs['data-label'],
        finalText:finalMarker&&finalMarker.textContent,
        finalStates:final.actual.map(b=>b.state),
        finalCurrent:final.actual.some(b=>b.state==='current'),
        finalReview:final.actual[final.actual.length-1].width,
        finalLaterReview:finalLater.actual[finalLater.actual.length-1].width,
        firstSteerFlash:(firstFlash.attrs.class||'').includes('verdict-flash'),
        secondSteerFlash:(secondFlash.attrs.class||'').includes('verdict-flash'),
        shortTexts:shortTexts.map(n=>n.textContent),shortFits,shortTitle,
        shortWidth:short.actual[0].width,
        midState:mid.actual[0].state,midWidth:mid.actual[0].width,midDur:mid.actual[0].duration,midLaterDur:midLater.actual[0].duration,
        midLaterWidth:midLater.actual[0].width,
        settledStates:settledLayout.actual.map(b=>b.state),
        settledWidth:settledLayout.actual[0].width,
        settledLaterWidth:settledLater.actual[0].width,
        settledElapsed:settledLayout.elapsed}}));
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
    assert rendered["finalLabel"] == "AllGood" and "AllGood" in rendered["finalText"]
    # A verdict never closes a span: review stays current and growing.
    assert rendered["finalStates"] == ["completed"] * 4 + ["current"]
    assert rendered["finalCurrent"]
    assert rendered["finalLaterReview"] > rendered["finalReview"]
    # Mid-build AllGood: build stays current and keeps growing.
    assert rendered["midState"] == "current"
    assert rendered["midLaterDur"] > rendered["midDur"]  # relative width, duration ticks
    # Settle is the terminal signal that closes and freezes the span.
    assert rendered["settledStates"] == ["completed"]
    assert rendered["settledLaterWidth"] == pytest.approx(rendered["settledWidth"])
    assert rendered["settledElapsed"] == 170000
    assert rendered["firstSteerFlash"] and rendered["secondSteerFlash"]
    assert "admission-strip" in rendered["classes"]
    assert any("$" in label for label in rendered["labels"])
    assert rendered["cycles"] == 2
    assert "planner" in rendered["labels"] and "reviewer" in rendered["labels"]
    assert "current / ticking" in rendered["labels"] and "unreached" in rendered["labels"]
    assert rendered["shortWidth"] > 35  # relative share of container, not 3.5px/s
    assert rendered["shareSum"] == pytest.approx(1)
    assert rendered["canvas"] == 900
    # Long admission fits container; shares sum to 1; nothing off-edge.
    assert rendered["longCanvas"] == 900
    assert rendered["longShareSum"] == pytest.approx(1)
    assert rendered["longRight"] <= 900
    assert rendered["workspaceShare"] <= 0.15 + 1e-9
    # Sub-2s plan collapsed into one labeled marker.
    assert "marker" in rendered["longStates"]
    assert rendered["contrast"]  # dark-on-bright current label class
    # Ship is a terminal marker: no audit ghost, width does not grow.
    assert rendered["shipStages"] == ["build", "review", "ship"]
    assert rendered["shipStates"] == ["completed", "completed", "marker"]
    assert rendered["shipLaterWidth"] == pytest.approx(rendered["shipWidth"])
    assert rendered["shipReviewDur"] == 60000
    assert rendered["shortFits"] and "10s" in rendered["shortTitle"]
    assert "$0.0020" in rendered["shortTitle"]
    assert rendered["linkText"] == "octo-org/repo#8"
    assert rendered["linkHref"] == "https://github.com/octo-org/repo/issues/8"
    assert "$0.023000 issue total" in rendered["header"] and "elapsed 50s" in rendered["header"]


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
        logItem('role=planner narration: checking the issue'),
        logItem('thinking role=reviewer check the diff')
      ].map(line=>({role:line.role,text:line.text,html:line.html}));
      logView='app';logGroup=null;
      const rawThinking=[
        logItem('role=builder thinking: wire it up'),
        logItem('thinking role=reviewer WARN model=x-1 cost_usd=0.01 #8 <b>bold</b>'),
        logItem('role=planner narration: checking the issue')
      ].map(line=>line.html);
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
      console.log(JSON.stringify({roleView,rawThinking,blocks,
        repeatKeys:[repeats[0].key===repeats[1].key,repeats[0].key!==repeats[2].key],
        groupFields:Object.keys(logGroup||{}).sort(),unsafeHtml:unsafe.html,
        unsafeRoleClass:roleClass(unsafe.role)}));
    """
    result = subprocess.run([node, "-e", harness + script + check],
                            capture_output=True, text=True, check=True)
    rendered = json.loads(result.stdout)

    assert [line["text"] for line in rendered["roleView"]] == [
        "make a plan", "checking the issue", "check the diff",
    ]
    assert [line["role"] for line in rendered["roleView"]] == [
        "planner", "planner", "reviewer",
    ]
    assert all("role=" not in line["html"] and "thinking" not in line["html"]
               and "narration" not in line["html"] for line in rendered["roleView"])
    # Thinking content is tinted by role in role view (label stripped)
    # and in raw view (label kept); narration content is not tinted.
    assert rendered["roleView"][0]["html"] == \
        '<span class="r-planner">make a plan</span>'
    assert rendered["roleView"][2]["html"] == \
        '<span class="r-reviewer">check the diff</span>'
    assert "r-planner" not in rendered["roleView"][1]["html"]
    raw_builder, raw_reviewer, raw_narration = rendered["rawThinking"]
    assert raw_builder == '<span class="r-builder">thinking: wire it up</span>'
    assert raw_reviewer.startswith('<span class="r-reviewer">thinking ')
    assert '<span class="warn">WARN</span>' in raw_reviewer
    assert 'model=<span class="model-c">x-1</span>' in raw_reviewer
    assert '<span class="cost">cost_usd=0.01</span>' in raw_reviewer
    assert '<span class="ref-c">#8</span>' in raw_reviewer
    assert "&lt;b&gt;bold&lt;/b&gt;" in raw_reviewer
    assert "r-planner" not in raw_narration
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


def test_stage_fields_parse_and_legacy_shape_still_renders():
    import app

    new = app.parse_stage_line(
        "INFO varsity.pipeline stage=plan role=planner admission=5f8e913c "
        "issue=octo-org/repo#8 start cycle=1")
    assert new == {"stage": "plan", "role": "planner", "admission": "5f8e913c",
                   "issue": "octo-org/repo#8", "phase": "start", "cycle": 1}
    legacy = app.parse_stage_line(
        "INFO varsity.pipeline stage build admission=5f8e913c "
        "issue=octo-org/repo#8 start cycle=2")
    assert legacy["stage"] == "build" and legacy["role"] == "builder"
    assert legacy["cycle"] == 2
    settle = app.parse_stage_line(
        "stage=settle role=none admission=5f8e913c issue=octo-org/repo#8 "
        "status=stalled total_cost_usd=0.1 final_stage=audit")
    assert settle["stage"] == "settle" and settle["role"] is None
    assert app.parse_role_model(
        "role=builder admission=5f8e913c model=deepseek-v4.1-flash-1017 "
        "cost_usd=0.01") == ("builder", "5f8e913c", "deepseek-v4.1-flash-1017")


def test_live_timeline_and_observed_models_merge_over_la(monkeypatch):
    import app

    monkeypatch.setattr(app, "live_banner", {})
    monkeypatch.setattr(app, "live_timeline", [])
    monkeypatch.setattr(app, "live_role_models", {})
    monkeypatch.setattr(app, "live_costs", {})
    monkeypatch.setattr(app, "live_admission_issues", {})
    monkeypatch.setattr(app, "_seen_cost_lines", set())
    monkeypatch.setattr(app, "latest_state", app.skeleton())
    admission, issue = "5f8e913c", "octo-org/repo#8"
    # Log Analytics has only the plan event so far, at lagged timing.
    app.latest_state.update(
        issue=issue, admission=admission,
        timeline=[{"stage": "plan", "role": "planner", "admission": admission,
                   "issue": issue, "phase": "start", "cycle": 1,
                   "t": "2026-12-29T05:00:05Z", "cost_usd": 0.0}])
    app.note_live_line(
        f"2026-12-29 05:00:00 INFO varsity.pipeline stage=plan role=planner "
        f"admission={admission} issue={issue} start cycle=1")
    app.note_live_line(
        f"2026-12-29 05:01:00 INFO varsity.gate model request finish "
        f"role=planner admission={admission} model=deepseek-v4.1-flash-1017 "
        "cost_usd=0.003")
    app.note_live_line(
        f"2026-12-29 05:02:00 INFO varsity.pipeline stage=build role=builder "
        f"admission={admission} issue={issue} start cycle=1")

    timeline = app.latest_state["timeline"]
    # Plan renders once at live timing; build is present before LA sees it.
    assert [(e["stage"], e["t"]) for e in timeline] == [
        ("plan", "2026-12-29T05:00:00Z"), ("build", "2026-12-29T05:02:00Z")]
    assert app.latest_state["stage"] == "build"
    assert app.latest_state["stage_role"] == "builder"
    assert app.latest_state["roles"]["planner"] == "deepseek-v4.1-flash-1017"
    assert app.latest_state["roles"]["judge"] == "not observed"


def test_fetch_state_observed_roles_and_legacy_settle_closes(monkeypatch):
    import app

    monkeypatch.setitem(app.CFG, "nodes", [])
    admission, issue = "5f8e913c", "octo-org/repo#8"
    rows = [
        {"TimeGenerated": "2026-12-29T05:03:00Z",
         "Log_s": f"stage settle admission={admission} status=stalled "
                  "total_cost_usd=0.003"},
        {"TimeGenerated": "2026-12-29T05:01:00Z",
         "Log_s": f"role=planner admission={admission} "
                  "model=deepseek-v4.1-flash-1017 cost_usd=0.003"},
        {"TimeGenerated": "2026-12-29T05:00:00Z",
         "Log_s": f"stage plan admission={admission} issue={issue} start cycle=1"},
    ]
    monkeypatch.setattr(app, "az", lambda *args: json.dumps(rows))
    state = app.fetch_state()
    assert [e["stage"] for e in state["timeline"]] == ["plan", "settle"]
    assert state["roles"]["planner"] == "deepseek-v4.1-flash-1017"
    assert state["roles"]["builder"] == "not observed"
    assert state["judge_verdict"] is None


def test_judge_sidecar_hidden_until_observed():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the inline browser renderer")
    html = (Path(__file__).parents[1] / "index.html").read_text()
    script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    harness = """
      globalThis.window=globalThis;
      class Element {
        constructor(tag){this.tag=tag;this.children=[];this.attrs={};this.text='';
          this.classList={toggle(){},add(){},remove(){}};}
        set textContent(value){this.text=String(value);this.children=[];}
        get textContent(){return this.text+this.children.map(x=>x.textContent||'').join('');}
        appendChild(child){this.children.push(child);return child;}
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
    check = """
      const base={admission:'abc12345',stage:'build',stage_role:'builder',
        issue_cost:0.01,timeline:[
          {stage:'plan',role:'planner',t:'2026-12-29T05:00:00Z',cost_usd:0.003},
          {stage:'build',role:'builder',t:'2026-12-29T05:02:00Z',cost_usd:0.007}]};
      const now=Date.parse('2026-12-29T05:03:00Z');
      const off=timelineLayout(base,now,900);
      const on=timelineLayout({...base,judge_verdict:'AllGood',
        judge_verdict_t:'2026-12-29T05:02:30Z'},now,900);
      const audit=timelineLayout({...base,stage:'audit',stage_role:'auditor',
        timeline:[...base.timeline,
          {stage:'audit',role:'auditor',t:'2026-12-29T05:02:40Z',cost_usd:0}]},now,900);
      console.log(JSON.stringify({off:off.judge.visible,on:on.judge.visible,
        stages:off.actual.map(b=>b.stage),roles:off.actual.map(b=>b.role),
        auditStages:audit.actual.map(b=>b.stage),
        auditStates:audit.actual.map(b=>b.state)}));
    """
    result = subprocess.run([node, "-e", harness + script + check],
                            capture_output=True, text=True, check=True)
    rendered = json.loads(result.stdout)
    assert rendered["off"] is False and rendered["on"] is True
    assert rendered["stages"] == ["plan", "build"]
    assert rendered["roles"] == ["planner", "builder"]
    assert rendered["auditStages"] == ["plan", "build", "audit"]
    assert rendered["auditStates"][-1] == "current"

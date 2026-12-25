from app import parse_stream_line
def test_real_shape():
    raw = '{"TimeStamp": "2026-12-22T18:17:16.5264645+00:00", "Log": "F 2026-12-22 18:17:16,526 INFO varsity.sandbox.shell tool op=stat args=/workspace/infra/main.bicep result=ok duration_ms=67"}'
    assert parse_stream_line(raw) == "2026-12-22 18:17:16,526 INFO varsity.sandbox.shell tool op=stat args=/workspace/infra/main.bicep result=ok duration_ms=67"
    assert parse_stream_line("plain banner") == "plain banner"


def test_note_live_line_keeps_repo_and_renders_issue_link(monkeypatch):
    import app
    from test_state import render_banner

    monkeypatch.setattr(app, "live_banner", {})
    monkeypatch.setattr(app, "latest_state", app.skeleton())
    line = ("2026-12-26 10:00:00 INFO varsity.pipeline stage build "
            "admission=5f8e913c issue=warni001/crowsglass#6")
    app.note_live_line(line)

    assert app.live_banner["repo"] == "warni001/crowsglass"
    assert app.latest_state["repo"] == "warni001/crowsglass"
    rendered = render_banner(dict(app.latest_state))
    assert rendered["issue"] == "warni001/crowsglass#6"
    assert rendered["href"] == "https://github.com/warni001/crowsglass/issues/6"


def test_note_live_line_accumulates_and_dedupes():
    import app
    app.live_costs.clear(); app._seen_cost_lines.clear()
    line = ("2026-12-23 06:02:10 INFO varsity.gate model request finish "
            "role=builder admission=3f2f2b9f8d05496187d3c1a34a6e5073 "
            "model=gpt-6-luna cost_usd=0.00157567 input_tokens=29320")
    app.note_live_line(line)
    app.note_live_line(line)  # tail replay must not double-count
    assert app.live_costs["3f2f2b9f8d05496187d3c1a34a6e5073"] == 0.00157567
    # Settle total excluded.
    app.note_live_line("stage settle admission=3f2f2b9f8d05496187d3c1a34a6e5073 "
                       "total_cost_usd=0.5")
    assert app.live_costs["3f2f2b9f8d05496187d3c1a34a6e5073"] == 0.00157567

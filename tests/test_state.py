import app


def test_skeleton_shows_config_topology():
    s = app.skeleton()
    assert s["nodes"] and s["status"].startswith("waiting")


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

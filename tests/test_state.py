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

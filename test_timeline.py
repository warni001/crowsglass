# shortcut: parse logic inline in fetch_state; test regexes against real log shapes
import re
STAGE = r"stage (\w+).*admission=([0-9a-f]+).*issue=(\S+)"
COST = r"admission=([0-9a-f]+).*?[^_]cost_usd=([0-9.]+)"
def test_real_shapes():
    s = "INFO varsity.pipeline stage plan admission=5f8e913c issue=warni001/agent-crew-varsity#145 start"
    assert re.search(STAGE, s).groups() == ("plan", "5f8e913c", "warni001/agent-crew-varsity#145")
    c = "role=builder admission=5b51785b model=gpt-6-luna cost_usd=0.00176029 input_tokens=129836"
    assert re.search(COST, c).groups() == ("5b51785b", "0.00176029")
    settle = "stage settle admission=5b51785b status=merged total_cost_usd=0.226772580"
    assert re.search(COST, settle) is None  # total excluded, no double count

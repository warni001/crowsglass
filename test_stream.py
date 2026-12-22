from app import parse_stream_line
def test_real_shape():
    raw = '{"TimeStamp": "2026-12-22T18:17:16.5264645+00:00", "Log": "F 2026-12-22 18:17:16,526 INFO varsity.sandbox.shell tool op=stat args=/workspace/infra/main.bicep result=ok duration_ms=67"}'
    assert parse_stream_line(raw) == "2026-12-22 18:17:16,526 INFO varsity.sandbox.shell tool op=stat args=/workspace/infra/main.bicep result=ok duration_ms=67"
    assert parse_stream_line("plain banner") == "plain banner"

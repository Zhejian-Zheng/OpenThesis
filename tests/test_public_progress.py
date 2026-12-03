import json

from openthesis.progress import public_update


def test_updates_describe_operations_without_claiming_they_succeeded() -> None:
    assert "正在" in public_update("evidence", "读取证据 e1")
    assert "正在" in public_update("search", "secret query must not be copied")
    assert "secret" not in public_update("search", "secret query must not be copied")
    assert "引用" in public_update("report_validation", json.dumps({"valid": True}))
    assert "语义" in public_update("report_validation", json.dumps({"valid": True}))


def test_internal_events_and_invalid_payloads_are_not_public_thoughts() -> None:
    for kind in ("reasoning", "model_failure", "context_usage", "unknown", "report_delta"):
        assert public_update(kind, "private provider body") is None
    assert public_update("report_validation", "not-json") is None
    assert "修正" in public_update("report_phase", '{"phase":"repair"}')

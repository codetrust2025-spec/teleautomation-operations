"""Exercise real node selection and the gateway with isolated Ollama transports."""
import json

import pytest

from core import ai_gateway as gateway, ollama_nodes as nodes


@pytest.mark.parametrize("node, workload, checks", [
    ("jagadeesh", "interview_screenshot_vision", 1),
    ("rtx4060", "interview_screenshot_vision", 2),
    ("jagadeesh", "payment_screenshot_vision", 2),
])
def test_backup_invite_reuses_only_its_own_manifest(monkeypatch, node, workload, checks):
    model = "vision:latest"
    probes, messages, reports = [], [], []
    monkeypatch.setattr(nodes, "candidate_order", lambda model: [node])
    monkeypatch.setattr(nodes, "in_cooldown", lambda node: False)
    monkeypatch.setattr(nodes, "primary_node_id", lambda: "rtx4060")
    monkeypatch.setattr(nodes, "record_success", lambda *_: None)
    monkeypatch.setattr(gateway.ollama_status, "record_request_success", lambda *_: None)

    def report(**fields):
        reports.append(fields)
        return fields

    def manifest(node_id, path, **kwargs):
        assert node_id == node and path == "/api/tags"
        probes.append(node)
        return {"models": [{"name": "vision"}]}

    def request(path, **kwargs):
        assert kwargs["base_url"] == nodes.base_url_for(node)
        if path == "/api/tags":
            return manifest(node, path)
        assert path == "/api/chat"
        messages.append(json.loads(kwargs["body"]))
        return {"message": {"content": '{"ok":true}'}}

    monkeypatch.setattr(nodes, "_request", manifest)
    monkeypatch.setattr(gateway, "_request_json", request)
    monkeypatch.setattr(gateway.ollama_status, "record_health", report)
    for _ in range(2):
        result = gateway.chat(messages=[{"role": "user", "content": "read"}],
                              images=["YWJj"], model=model, workload=workload)
        assert result.node_id == node and result.content == '{"ok":true}'
    assert len(probes) == 2 * checks
    assert len(messages) == len(reports) == 2
    assert messages[0] == messages[1]
    assert all(r["model_available"] and r["installed_models"] == ["vision"] for r in reports)


def test_backup_disappearing_after_selection_still_fails_over(monkeypatch):
    order = ["jagadeesh", "rtx4060"]
    monkeypatch.setattr(nodes, "candidate_order", lambda model: order)
    monkeypatch.setattr(nodes, "primary_node_id", lambda: "rtx4060")
    monkeypatch.setattr(nodes, "in_cooldown", lambda node: False)
    monkeypatch.setattr(nodes, "record_failure", lambda *_: None)
    monkeypatch.setattr(nodes, "record_success", lambda *_: None)
    monkeypatch.setattr(gateway.ollama_status, "record_request_success", lambda *_: None)
    monkeypatch.setattr(gateway.ollama_status, "record_request_failure", lambda *_: None)
    monkeypatch.setattr(gateway.ollama_status, "record_health", lambda **fields: fields)
    tags = {"models": [{"name": "vision"}]}
    monkeypatch.setattr(nodes, "_request", lambda *args, **kwargs: tags)
    calls = []

    def request(path, base_url, **kwargs):
        calls.append((base_url, path))
        if base_url == nodes.base_url_for("jagadeesh"):
            raise gateway.AIGatewayError("lost tunnel", code="OLLAMA_CONNECTION_FAILED")
        return tags if path == "/api/tags" else {"message": {"content": "{}"}}

    monkeypatch.setattr(gateway, "_request_json", request)
    result = gateway.chat(messages=[{"role": "user", "content": "read"}],
                          images=["YWJj"], model="vision", workload="interview_screenshot_vision")
    assert result.node_id == "rtx4060"
    assert calls == [(nodes.base_url_for("jagadeesh"), "/api/chat"),
                     (nodes.base_url_for("rtx4060"), "/api/tags"),
                     (nodes.base_url_for("rtx4060"), "/api/chat")]

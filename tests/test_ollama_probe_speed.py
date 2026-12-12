"""The AI Controls panel probes every node in depth: tags, loaded models and
version. Each is a round trip over the node's tunnel, so they are asked at the
same time (Phase 4, 12 Dec 2026: 500-700 ms became about one round trip).
"""
import threading
import time

import pytest

from core import ollama_nodes

ROUND_TRIP = 0.2


@pytest.fixture
def node(monkeypatch):
    calls: list[str] = []
    lock = threading.Lock()

    def fake_request(node_id, path, timeout=5, **_kw):
        with lock:
            calls.append(path)
        time.sleep(ROUND_TRIP)
        if path == "/api/tags":
            return {"models": [{"name": "qwen2.5vl:7b"}]}
        if path == "/api/ps":
            return {"models": [{"name": "qwen2.5vl:7b", "size": 100, "size_vram": 100}]}
        if path == "/api/version":
            return {"version": "0.13.0"}
        raise AssertionError(path)

    monkeypatch.setattr(ollama_nodes, "node", lambda node_id: {"id": node_id, "label": "RTX 4060"})
    monkeypatch.setattr(ollama_nodes, "primary_node_id", lambda: "rtx4060")
    monkeypatch.setattr(ollama_nodes, "_request", fake_request)
    return calls


def test_a_deep_probe_costs_one_round_trip_not_three(node):
    started = time.monotonic()
    status = ollama_nodes.node_health("rtx4060", model="qwen2.5vl:7b")
    elapsed = time.monotonic() - started

    assert elapsed < ROUND_TRIP * 2, f"took {elapsed:.2f}s: the three requests ran one after another"
    assert sorted(node) == ["/api/ps", "/api/tags", "/api/version"]
    # Everything the panel shows is still there.
    assert status["status"] == "online" and status["endpoint_reachable"] is True
    assert status["model_loaded"] is True
    assert status["gpu"]["accelerated"] is True
    assert status["ollama_version"] == "0.13.0"


def test_a_shallow_probe_still_makes_exactly_one_request(node):
    status = ollama_nodes.node_health("rtx4060", model="qwen2.5vl:7b", deep=False)

    assert node == ["/api/tags"]
    assert status["status"] == "online"
    assert "ollama_version" not in status


def test_an_unreachable_node_is_offline_whatever_the_other_answers(monkeypatch, node):
    real = ollama_nodes._request

    def tags_down(node_id, path, timeout=5, **kw):
        if path == "/api/tags":
            raise ConnectionRefusedError("tunnel down")
        return real(node_id, path, timeout=timeout, **kw)

    monkeypatch.setattr(ollama_nodes, "_request", tags_down)
    status = ollama_nodes.node_health("rtx4060", model="qwen2.5vl:7b")

    assert status["status"] == "offline"
    assert status["endpoint_reachable"] is False
    assert status["error"] == "ConnectionRefusedError"
    assert "ollama_version" not in status and "gpu" not in status


def test_a_node_without_ps_is_still_online(monkeypatch, node):
    real = ollama_nodes._request

    def no_ps(node_id, path, timeout=5, **kw):
        if path == "/api/ps":
            raise RuntimeError("older Ollama")
        return real(node_id, path, timeout=timeout, **kw)

    monkeypatch.setattr(ollama_nodes, "_request", no_ps)
    status = ollama_nodes.node_health("rtx4060", model="qwen2.5vl:7b")

    assert status["status"] == "online"
    assert status["loaded_models"] == []

import importlib.util
from pathlib import Path
import threading
from unittest.mock import Mock

import pytest

from core import invite_gpu as gpu


@pytest.mark.parametrize("reading, vram, expected", [
    ("0", 256, 0), ("100", 1, 100), ("101", 100, None), ("3\n7", 100, None),
    ("[N/A]", 1, None), ("96", 0, None),
])
def test_laptop_reports_measured_usage_only(monkeypatch, reading, vram, expected):
    spec = importlib.util.spec_from_file_location("sampler", Path("scripts/ai-node/invite_gpu.py"))
    sampler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sampler)
    local = Mock()
    response = local.getresponse.return_value
    response.status = 200
    response.read.return_value = '{"models":[{"name":"vision","size_vram":%s}]}' % vram
    monkeypatch.setattr(sampler.http.client, "HTTPConnection", lambda *a, **k: local)
    monkeypatch.setattr(sampler.subprocess, "check_output", lambda *a, **k: reading)
    assert sampler.sample() == (None if expected is None else {"percent": expected, "models": ["vision"]})


@pytest.mark.parametrize("line, expected", [
    ("40, 5035, 8188", (5035, 8188)), ("0, 0, 8192", (0, 8192)),
    ("40, N/A, 8188", None), ("40, 8193, 8192", None), ("40, 0, 0", None),
])
def test_device_memory(monkeypatch, line, expected):
    spec = importlib.util.spec_from_file_location("sampler", Path("scripts/ai-node/invite_gpu.py"))
    sampler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sampler)
    local = Mock()
    response = local.getresponse.return_value
    response.status = 200
    response.read.return_value = '{"models":[{"name":"vision","size_vram":1}]}'
    monkeypatch.setattr(sampler.http.client, "HTTPConnection", lambda *a, **k: local)
    probe = Mock(return_value=line)
    monkeypatch.setattr(sampler.subprocess, "check_output", probe)
    result = sampler.sample()
    assert result["percent"] == int(line.split(",")[0])
    assert "memory.used,memory.total" in probe.call_args.args[0][1]
    if expected:
        assert (result["vram_used_mib"], result["vram_total_mib"]) == expected
    else:
        assert "vram_used_mib" not in result and "vram_total_mib" not in result


def test_sampler_shared_bounded_and_attempt_scoped(monkeypatch):
    monkeypatch.setenv("OLLAMA_NODE_TEST_GPU_PORT", "12345")
    monkeypatch.setenv("OLLAMA_NODE_TEST_GPU_TOKEN", "test")
    monkeypatch.setattr(gpu, "_samples", {})
    release = threading.Event()
    jobs = []

    def read(*args):
        release.wait(3)
        return {"percent": 48, "models": ["vision"], "vram_used_mib": 5010, "vram_total_mib": 8188}

    submit = gpu._pool.submit

    def track(*args):
        jobs.append(submit(*args))

    monkeypatch.setattr(gpu._pool, "submit", track)
    monkeypatch.setattr(gpu, "_read", read)
    for _ in range(10):
        assert gpu.latest("test", "vision", 0) is None
    assert len(jobs) == 1
    release.set()
    jobs[0].result(3)
    assert gpu.latest("test", "vision", 0) == {"gpu_percent": 48, "vram_used_mib": 5010, "vram_total_mib": 8188}
    assert gpu.latest("test", "cpu", 0) is None
    assert gpu.latest("test", "vision", gpu.time.monotonic() + 1) is None
    gpu._samples["test"].started -= 4
    gpu._samples["test"].measured -= 4
    monkeypatch.setattr(gpu, "_read", Mock(side_effect=TimeoutError))
    assert gpu.latest("test", "vision", 0) is None
    jobs[-1].result(3)
    assert gpu.latest("test", "vision", 0) is None


def test_private_transport_and_laptop_handler(monkeypatch):
    from http.server import HTTPServer

    spec = importlib.util.spec_from_file_location("sampler", Path("scripts/ai-node/invite_gpu.py"))
    sampler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sampler)
    result = {"models": ["vision"], "percent": 63}
    probe = Mock(return_value=result)
    monkeypatch.setattr(sampler, "sample", probe)
    with HTTPServer(("127.0.0.1", 0), sampler.Handler) as server:
        server.auth = b"Bearer test-token"
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            assert gpu._read(server.server_port, "wrong") is None
            probe.assert_not_called()
            assert gpu._read(server.server_port, "test-token") == result
        finally:
            server.shutdown()
            worker.join(2)


def test_relay_does_not_leak_names_or_keep_old_memory(monkeypatch):
    from core import ollama_nodes
    for key in ("TOKEN", "PORT"):
        monkeypatch.delenv("OLLAMA_NODE_RTX4060_GPU_" + key, raising=False)
    monkeypatch.setattr(gpu, "_samples", {})
    reply = {"percent": 0, "models": ["vision:latest"], "vram_used_mib": 1024, "vram_total_mib": 8188}
    read = Mock(return_value=reply)
    monkeypatch.setattr(ollama_nodes, "_request", read)
    jobs = []
    monkeypatch.setattr(gpu._pool, "submit", lambda fn, *args: jobs.append((fn, args)))
    assert gpu.latest("rtx4060", "vision", 0) is None
    fn, args = jobs.pop()
    fn(*args)
    read.assert_called_once_with("rtx4060", "/internal/invite-gpu", timeout=1.2)
    assert gpu.latest("rtx4060", "vision", 0) == {
        "gpu_percent": 0, "vram_used_mib": 1024, "vram_total_mib": 8188}
    for invalid in (True, -1, 8189, "1", None):
        reply["vram_used_mib"] = invalid
        fn(*args)
        assert gpu.latest("rtx4060", "vision", 0) == {"gpu_percent": 0}
    read.side_effect = RuntimeError("relay unavailable")
    fn(*args)
    assert gpu.latest("rtx4060", "vision", 0) is None

def test_invite_failover_and_recovery_use_only_serving_gpu(monkeypatch):
    from core import ollama_nodes as nodes

    order = ("rtx4060", "jagadeesh", "our_machine")
    for node in order:
        for key in ("TOKEN", "PORT"):
            monkeypatch.delenv(f"OLLAMA_NODE_{node.upper()}_GPU_{key}", raising=False)
    monkeypatch.setattr(gpu, "_samples", {})
    jobs = []
    monkeypatch.setattr(gpu._pool, "submit", lambda fn, *args: jobs.append((fn, args)))
    monkeypatch.setattr(nodes, "primary_node_id", lambda: order[0])
    monkeypatch.setattr(nodes, "_read_state", lambda: {})
    monkeypatch.setattr(nodes, "in_cooldown", lambda node: False)
    monkeypatch.setattr(nodes, "record_failure", Mock())
    monkeypatch.setattr(nodes, "record_success", Mock())
    offline = set()
    monkeypatch.setattr(nodes, "node_health", lambda node, **kw: {
        "endpoint_reachable": node not in offline, "model_available": True})
    totals = {"rtx4060": 8188, "jagadeesh": 6144}

    def read(node, path, **kw):
        assert path == "/internal/invite-gpu"
        return {"models": ["vision"], "percent": 75, "vram_used_mib": 4000,
                "vram_total_mib": totals[node]}

    monkeypatch.setattr(nodes, "_request", read)
    for expected in ("rtx4060", "jagadeesh", "our_machine", "rtx4060"):
        selected = nodes.select_available_node(model="vision")["node_id"]
        assert selected == expected
        metrics = gpu.latest(selected, "vision", 0)
        if expected == "our_machine":
            assert metrics is None and not jobs
            offline.clear()
            continue
        if not metrics:
            fn, args = jobs.pop()
            fn(*args)
        assert gpu.latest(selected, "vision", 0) == {
            "gpu_percent": 75, "vram_used_mib": 4000, "vram_total_mib": totals[selected]}
        offline.add(expected)

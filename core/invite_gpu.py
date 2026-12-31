"""Demand-driven private GPU telemetry. Never wait for a laptop in a request."""
import http.client
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="invite-gpu")
_lock = threading.Lock()


@dataclass
class _Sample:
    started: float = 0.0
    measured: float = 0.0
    models: tuple = ()
    metrics: dict[str, int] | None = None
    pending: bool = False


_samples: dict[str, _Sample] = {}


def _read(port, token):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=0.85)
    try:
        connection.request("GET", "/gpu", headers={"Authorization": "Bearer " + token})
        response = connection.getresponse()
        if response.status != 200:
            return None
        return json.loads(response.read(16384))
    finally:
        connection.close()


def _refresh(sample, port, token, node_id):
    reading = None
    try:
        if port:
            result = _read(port, token)
        else:
            # Both GPU laptops use a loopback relay. Probe through
            # the same trusted node URL and SSH tunnel as the active call.
            from core import ollama_nodes
            result = ollama_nodes._request(node_id, "/internal/invite-gpu", timeout=1.2)
        if not isinstance(result, dict):
            return
        percent, models = result.get("percent"), result.get("models")
        if type(percent) is not int or not 0 <= percent <= 100 or not isinstance(models, list):
            return
        metrics = {"gpu_percent": percent}
        used, total = result.get("vram_used_mib"), result.get("vram_total_mib")
        if type(used) is int and type(total) is int and 0 <= used <= total and 0 < total <= 1048576:
            metrics.update(vram_used_mib=used, vram_total_mib=total)
        reading = (metrics, tuple(models))
    except (OSError, http.client.HTTPException, ValueError, RuntimeError, KeyError):
        pass  # A missing tunnel or an unavailable sensor is not zero utilisation.
    finally:
        with _lock:
            sample.measured = sample.started
            sample.metrics, sample.models = reading or (None, ())
            sample.pending = False


def latest(node_id, model, since):
    """Only return a sample started during this attempt, with the model on GPU."""
    prefix = f"OLLAMA_NODE_{node_id.upper()}_GPU_"
    token = os.getenv(prefix + "TOKEN")
    port = os.getenv(prefix + "PORT", "")
    if not token and not port and node_id in ("rtx4060", "jagadeesh"):
        port = "0"
    elif not token or not port.isascii() or not port.isdecimal() or len(port) > 5 or not 1 <= int(port) <= 65535:
        return None
    now = time.monotonic()
    with _lock:
        sample = _samples.setdefault(node_id, _Sample())
        if not sample.pending and (not sample.started or now - sample.started >= 1):
            # Retain the last fresh measurement until the next probe completes.
            sample.started = now
            sample.pending = True
            try:
                _pool.submit(_refresh, sample, int(port), token, node_id)
            except RuntimeError:
                sample.pending = False
                return None
        if sample.measured < since or now - sample.measured > 2:
            return None
        if not model or not any(isinstance(name, str) and name.removesuffix(":latest") == model.removesuffix(":latest")
                                for name in sample.models):
            return None
        return sample.metrics

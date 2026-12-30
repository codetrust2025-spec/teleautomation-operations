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
    percent: int | None = None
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


def _refresh(sample, port, token):
    reading = None
    try:
        result = _read(port, token)
        if not isinstance(result, dict):
            return
        percent, models = result.get("percent"), result.get("models")
        if type(percent) is not int or not 0 <= percent <= 100 or not isinstance(models, list):
            return
        reading = (percent, tuple(models))
    except (OSError, http.client.HTTPException, ValueError):
        pass  # A missing tunnel or an unavailable sensor is not zero utilisation.
    finally:
        with _lock:
            sample.measured = sample.started
            sample.percent, sample.models = reading or (None, ())
            sample.pending = False


def latest(node_id, model, since):
    """Only return a sample started during this attempt, with the model on GPU."""
    prefix = f"OLLAMA_NODE_{node_id.upper()}_GPU_"
    token = os.getenv(prefix + "TOKEN")
    port = os.getenv(prefix + "PORT", "")
    if not token or not port.isascii() or not port.isdecimal() or len(port) > 5 or not 1 <= int(port) <= 65535:
        return None
    now = time.monotonic()
    with _lock:
        sample = _samples.setdefault(node_id, _Sample())
        if not sample.pending and (not sample.started or now - sample.started >= 1):
            # Retain the last fresh measurement until the next probe completes.
            sample.started = now
            sample.pending = True
            try:
                _pool.submit(_refresh, sample, int(port), token)
            except RuntimeError:
                sample.pending = False
                return None
        if sample.measured < since or now - sample.measured > 2 or model not in sample.models:
            return None
        return sample.percent

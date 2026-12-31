"""Loopback-only companion for a single NVIDIA GPU and local Ollama."""
import hmac
import http.client
import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer


def sample():
    local = http.client.HTTPConnection("127.0.0.1", int(os.getenv("LOCAL_OLLAMA_PORT", "11434")), timeout=.3)
    try:
        local.request("GET", "/api/ps")
        response = local.getresponse()
        if response.status != 200:
            return None
        loaded = json.loads(response.read(65536))["models"]
    finally:
        local.close()
    # Placement only gates eligibility. The percentage comes exclusively from NVSMI.
    models = [item["name"] for item in loaded if item.get("size_vram", 0) > 0]
    if not models:
        return None
    lines = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
        timeout=.5, stderr=subprocess.DEVNULL, text=True,
    ).splitlines()
    if len(lines) != 1:
        return None  # Don't guess the device on multi-GPU machines.
    values = [v.strip() for v in lines[0].split(",")]
    if not values[0].isdecimal() or int(values[0]) > 100:
        return None
    reading = {"percent": int(values[0]), "models": models}
    if len(values) == 3 and all(v.isdecimal() for v in values[1:]):
        used, total = map(int, values[1:])
        if 0 <= used <= total and total > 0:
            reading.update(vram_used_mib=used, vram_total_mib=total)
    return reading


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/gpu" or not hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), self.server.auth
        ):
            self.send_error(404)
            return
        try:
            data = sample()
        except (ValueError, TypeError, KeyError, OSError, http.client.HTTPException, subprocess.SubprocessError):
            data = None
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    token = os.environ["INVITE_GPU_TOKEN"]
    if len(token) < 32:
        raise SystemExit("Set a separate random token of at least 32 characters per laptop")
    with HTTPServer(("127.0.0.1", 11900), Handler) as server:
        server.auth = ("Bearer " + token).encode()
        server.serve_forever()

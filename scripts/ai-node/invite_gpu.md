# Optional invite GPU readings

The booking page works with no sampler installed. Only the GPU and VRAM display
depends on these steps. Roll out separately from the application change.

For the RTX 4060 using the existing private SSH Ollama context relay, copy
`invite_gpu_relay.mjs` beside the relay, import `inviteReading`, and before
forwarding any request add `if (inviteReading(req, res, UPSTREAM_PORT)) return;`.
Keep the listener bound to 127.0.0.1. Do not forward /internal/invite-gpu via
the public web proxy. The route takes no user inputs. No new port or tunnel
is needed. With neither GPU variable set, Operations probes this private
route on the serving RTX 4060 or RTX 3050. Older relays return no metrics. Remove the hook
and restart the idle relay to disable. Dedicated settings take precedence.

The two readings come from one driver query. Memory is device-wide used
and total MiB, displayed in GiB. Invalid memory does not hide valid GPU %.

### RTX 3050 backup

Run relay.mjs with invite_gpu_relay.mjs beside it as a limited user at boot.
Check /api/tags and /internal/invite-gpu on laptop loopback port 11438 before
pointing the existing private 11435 tunnel at 127.0.0.1:11438. Leave the server
and supervisor health probes on 11434. Keep the boot supervisor as the single
tunnel owner. Restore the original 11434 target before removing the relay.
The normal model health check still skips an unavailable primary and retries
the backup. No global primary override or public status fields are needed.

### Alternative dedicated sampler

1. On each single-NVIDIA-GPU laptop verify that the local Ollama instance uses
   that GPU. Set a distinct random secret of at least 32 characters in
   `INVITE_GPU_TOKEN` using the host's secret manager. Run
   `python invite_gpu.py` with Python 3.10+ and nvidia-smi on PATH.
   Set `LOCAL_OLLAMA_PORT` if Ollama is not on 11434.
2. Use a separate authenticated reverse SSH forward from that same laptop.
   Map a unique private port in the Operations process's loopback namespace
   to laptop 127.0.0.1:11900. For example, with an independently authorised
   tunnel account and a host-networked service:
   `ssh -NT -o ExitOnForwardFailure=yes -R 127.0.0.1:<private-port>:127.0.0.1:11900 <destination>`.
   Existing Ollama keys are port-restricted. Leave them and their tunnels
   unchanged. Never publish the sampler or route it through the public proxy.
3. In Operations set `OLLAMA_NODE_<ID>_GPU_PORT` and
   `OLLAMA_NODE_<ID>_GPU_TOKEN` for the matching uppercase registry ID
   (`RTX4060` or `JAGADEESH`). Match each token and port to that same laptop.
   Leave these unset on CPU hosts. Remove the settings to disable sampling.
4. Before rollout, check both paths with a synthetic invite in staging. Compare
   against `nvidia-smi --query-gpu=utilization.gpu --format=csv -l 1`
   during each call. Allow for sampling offsets. Disable the sampler and
   confirm the badge clears without interrupting extraction.

Readings are device-wide and can include other workloads. The helper checks
the active model's GPU residency via Ollama /api/ps, then reads utilisation
from the driver. Missing telemetry, ambiguous devices, model name mismatches
and CPU-only placement suppress the badge. No request is made when the
application has no active invite status readers.

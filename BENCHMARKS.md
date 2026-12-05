# ZBattle II benchmarks

Run from the checkout with Python 3.7 or newer. Use `python` in Windows PowerShell. Use `--iterations N` to change the number of requests per workload.

```sh
cargo build --release --locked
python3 -B benchmark_network.py --iterations 1000
```

The script starts ZBattle II on ephemeral loopback ports and registers one game server with 32 waiting games through the authenticated heartbeat endpoint. The client sends one request at a time. Native browsing reuses the emulator's TCP and reliable UDP sessions. HTTP uses a new connection per request. Each workload checks for the last fixture game. Server request logging is disabled for the benchmark.

## Historical Python baseline

Windows x64, Intel Core i3-1215U, Python 3.10.19.

| Workload | Requests | Wall s | CPU s | Peak MiB | Req/s | p50 ms | p95 ms | Rx KiB/s | Tx KiB/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| native TCP list | 1000 | 0.372 | 0.375 | 25.45 | 2688 | 0.297 | 0.609 | 26.25 | 3108.40 |
| native UDP list | 1000 | 0.480 | 0.469 | 25.45 | 2082 | 0.400 | 0.791 | 32.53 | 2419.49 |
| HTTP JSON games | 1000 | 4.166 | 2.125 | 25.45 | 240 | 2.795 | 14.826 | 16.88 | 2364.96 |
| HTTP HTML games | 1000 | 5.865 | 2.312 | 25.45 | 170 | 3.281 | 20.010 | 10.82 | 836.67 |

**CPU s** sums user and kernel CPU time across server threads during the timed requests. **Peak MiB** is the server's peak resident memory since startup, including the registered games. **p50** and **p95** time the full request and response on loopback. **Rx** and **Tx** are measured socket bytes per second from the server's perspective, in KiB, including HTTP headers and reliable UDP acknowledgments. Setup, heartbeat bytes and TCP/IP overhead are outside the network counters. The sample measures sequential directory traffic with this fixture size.

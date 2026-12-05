"""Benchmark the production ZBattle II directory on loopback."""

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import socket
import tempfile
import time
from urllib.request import Request, urlopen

from benchmark_metrics import ReliableUdp, Traffic, add_iterations, measure, print_header, server_process, startup_line
from test_support import directory_binary


GAME_COUNT = 32
HELLO = b"ID\xde138n\x01F"
WAITING = b"\x02>WAITING\0"
END = b"\x38E\0"


def benchmark(iterations, directory):
    with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
        config = Path(folder) / "zbattle.json"
        config.write_text(json.dumps({
            "netplay_port": 0,
            "logging": {"console": False},
        }), encoding="utf-8")
        token = os.urandom(32).hex().encode("ascii")
        registry = Path(folder) / "registry.json"
        registry.write_text(json.dumps({
            "BENCH SNES": {
                "host": "127.0.0.1",
                "port": 7845,
                "token_sha256": hashlib.sha256(token).hexdigest(),
            },
        }), encoding="utf-8")
        child = stack.enter_context(server_process(
            [str(directory.resolve()), str(registry), "--port", "0", "--config", str(config)],
            folder,
        ))
        url = startup_line(child, "ZBattle II listening").split()[-1]
        http = ("127.0.0.1", int(url.rsplit(":", 1)[1]))
        native = ("127.0.0.1", int(startup_line(child, "Netplay port").split()[-1]))
        games = "".join(f"{i}\t1\t5\t138n\tANY\tGAME{i:02d}\n" for i in range(GAME_COUNT))
        heartbeat = Request(url + "/heartbeat", data=token + b"\n32\n" + games.encode("ascii"))
        last_update = 0

        def refresh_listings():
            nonlocal last_update
            if time.monotonic() - last_update < 15 and last_update:
                return
            with urlopen(heartbeat, timeout=5) as response:
                if response.status != 204:
                    raise RuntimeError("Fixture heartbeat rejected")
            last_update = time.monotonic()

        refresh_listings()
        tcp = stack.enter_context(socket.create_connection(native, timeout=5))
        warmup = Traffic()
        warmup.send(tcp, HELLO)
        warmup.read_until(tcp, END)
        def tcp_list(traffic):
            refresh_listings()
            traffic.send(tcp, WAITING)
            if b"GAME31" not in traffic.read_until(tcp, END):
                raise RuntimeError("Incomplete TCP waiting-game list")

        def fetch(traffic, path):
            refresh_listings()
            if b"GAME31" not in traffic.http_get(http, path):
                raise RuntimeError("Incomplete HTTP waiting-game list")

        print_header()
        measure(child, "native TCP list", iterations, tcp_list)

        udp_peer = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        udp_peer.settimeout(5)
        udp_peer.connect(native)
        udp = ReliableUdp(udp_peer)
        udp.exchange(warmup, HELLO, END)

        def udp_list(traffic):
            refresh_listings()
            if b"GAME31" not in udp.exchange(traffic, WAITING, END):
                raise RuntimeError("Incomplete UDP waiting-game list")

        measure(child, "native UDP list", iterations, udp_list)
        measure(child, "HTTP JSON games", iterations, lambda traffic: fetch(traffic, "/api/v1/games"))
        measure(child, "HTTP HTML games", iterations, lambda traffic: fetch(traffic, "/games"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_iterations(parser)
    parser.add_argument("--directory", type=Path, default=directory_binary())
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error("--iterations must be positive")
    benchmark(args.iterations, args.directory)


if __name__ == "__main__":
    main()

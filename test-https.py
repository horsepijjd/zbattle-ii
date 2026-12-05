"""Verify HTTPS serving, certificate reload, and optional zlinker publication."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen
from test_support import directory_binary


@contextmanager
def publisher(exe, folder, url, settings, ca_bundle=None):
    folder.mkdir()
    config = folder / "zlinker.conf"
    config.write_text(f"master_url={url}/heartbeat\n" + settings, encoding="utf-8")
    stderr = folder / "publisher.log"
    env = dict(os.environ, PATH="")
    env.pop("SSL_CERT_FILE", None)
    if ca_bundle:
        env["SSL_CERT_FILE"] = str(ca_bundle)
    with stderr.open("wb") as log, subprocess.Popen(
        [str(exe), "--config", str(config), "--bind", "127.0.0.1:0"],
        cwd=folder, env=env, stdout=subprocess.PIPE, stderr=log,
    ) as server:
        try:
            banner = server.stdout.readline()
            assert banner.startswith(b"ZLinker listening"), stderr.read_text()
            port = int(banner.rsplit(b":", 1)[1].split()[0])
            yield port, stderr
        finally:
            server.terminate()


def check_publication(exe, folder, tls, token, context):
    url = f"https://localhost:{tls}"

    def listing():
        with urlopen(url + "/api/v1", context=context, timeout=3) as reply:
            return json.load(reply)

    # Check trust and hostname validation independently.
    for case, endpoint, trust in (
        ("untrusted-system", url, ""),
        ("untrusted", url, "master_ca_file=../previous-cert.pem\n"),
        ("wrong-host", f"https://127.0.0.1:{tls}", "master_ca_file=../cert1.pem\n"),
    ):
        with publisher(exe, folder / case, endpoint, trust + f"master_name={case}\n") as (_, log):
            deadline = time.monotonic() + 10
            while "directory certificate verification failed" not in log.read_text():
                assert time.monotonic() < deadline, (case, log.read_text())
                time.sleep(.1)
            assert listing() == {"servers": [], "games": []}

    for name, credential in (("AUTO TLS", ""), ("REGISTRY TLS", f"master_token={token}\n")):
        settings = f"master_name={name}\nmax_users=24\n" + credential
        if not credential:
            settings += "master_ca_file=../cert1.pem\n"
        ca_bundle = folder / "cert1.pem" if credential else None
        with publisher(exe, folder / name, url, settings, ca_bundle) as (port, log):
            with socket.create_connection(("127.0.0.1", port), 3) as client:
                client.sendall(b"ID\xde138n\x01FPLAYER\0\2>/CREATE TLS GAME\0")
                deadline = time.monotonic() + 12
                while True:
                    report = listing()
                    game = next((g for g in report["games"] if g["server"] == name), None)
                    if game:
                        break
                    assert time.monotonic() < deadline, (report, log.read_text())
                    time.sleep(.1)
                server = next(s for s in report["servers"] if s["name"] == name)
                assert server["host"] == "127.0.0.1"
                assert server["port"] == (7845 if credential else port)
                assert server["user_limit"] == 24 and server["waiting"] == 1
                assert game["name"] == "TLS GAME" and game["platform"] == "zsnes"
    print("Verified automatic and registry publication of servers and waiting games over HTTPS, and rejection of untrusted or mismatched certificates.")


def run(openssl, exe, directory_exe):
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        for serial in (1, 2):
            subprocess.run([openssl, "req", "-x509", "-nodes", "-days", "1", "-newkey", "rsa:2048",
                            "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                            "-addext", "basicConstraints=critical,CA:FALSE",
                            "-set_serial", str(serial), "-keyout", str(folder / f"key{serial}.pem"),
                            "-out", str(folder / f"cert{serial}.pem")], check=True, capture_output=True)
        with socket.socket() as spare:
            spare.bind(("127.0.0.1", 0))
            plain = spare.getsockname()[1]
        config = folder / "zbattle.json"
        config.write_text(json.dumps({"http": False, "netplay_port": 0, "web_split_games": True,
                                      "https": {"port": 0, "certificate": "cert1.pem", "key": "key1.pem"}}))
        command = [str(directory_exe.resolve()), "--port", str(plain), "--config", str(config)]
        if exe:
            token = secrets.token_hex(32)
            registry = folder / "registry.json"
            registry.write_text(json.dumps({"REGISTRY TLS": {"host": "127.0.0.1", "port": 7845,
                               "token_sha256": hashlib.sha256(token.encode()).hexdigest()}}))
            command.append(str(registry))
        with subprocess.Popen(command, stdout=subprocess.PIPE) as server:
            try:
                tls_url = server.stdout.readline().decode().split()[-1]
                tls = int(tls_url.rsplit(":", 1)[1])
                native = int(server.stdout.readline().split()[-1])
                for serial in (1, 2):
                    context = ssl.create_default_context(cafile=str(folder / f"cert{serial}.pem"))
                    if serial == 2:
                        if exe:
                            shutil.copyfile(folder / "cert1.pem", folder / "previous-cert.pem")
                        (folder / "cert2.pem").replace(folder / "cert1.pem")
                        (folder / "key2.pem").replace(folder / "key1.pem")
                    deadline = time.monotonic() + 20
                    while True:
                        try:
                            with socket.create_connection(("127.0.0.1", tls), 3) as conn:
                                with context.wrap_socket(conn, server_hostname="localhost") as secure:
                                    assert int(secure.getpeercert()["serialNumber"], 16) == serial
                            break
                        except ssl.SSLCertVerificationError:
                            if time.monotonic() >= deadline:
                                raise
                            time.sleep(.25)
                    with urlopen(f"https://localhost:{tls}/games", context=context, timeout=3) as page:
                        body = page.read().decode()
                        assert "ZSNES waiting games" in body and "VirtuaNES waiting games" in body
                        assert ">Refresh</a>" in body
                if exe:
                    check_publication(exe.resolve(), folder, tls, token, context)
                with socket.socket() as conn:
                    conn.settimeout(1)
                    assert conn.connect_ex(("127.0.0.1", plain)) != 0, "HTTP listener was enabled"
                with socket.create_connection(("127.0.0.1", native), 3) as conn:
                    conn.sendall(b"LIST3\n")
                    with conn.makefile("rb") as reply:
                        assert reply.readline() == b"END\n"
            finally:
                server.terminate()
    print("Verified direct HTTPS, external certificate reload, disabled HTTP, and the shared native listener.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openssl", default="openssl")
    parser.add_argument("--server", type=Path, help="test publication using this zlinker-rs executable")
    parser.add_argument("--directory", type=Path, default=directory_binary())
    args = parser.parse_args()
    run(args.openssl, args.server, args.directory)

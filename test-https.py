"""Verify HTTPS, native VirtuaNES, FCEUXK and Snes9x++ TLS, certificate reload, and optional zlinker publication."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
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


def check_virtuanes_tls(port, native, context):
    def browse(command, secure):
        with socket.create_connection(("127.0.0.1", port if secure else native), 3) as conn:
            if secure:
                with context.wrap_socket(conn, server_hostname="localhost") as tls:
                    tls.sendall(command)
                    with tls.makefile("rb") as reply:
                        return reply.read()
            conn.sendall(command)
            with conn.makefile("rb") as reply:
                return reply.read()

    assert browse(b"LIST6\n", True) == b"END\n"
    assert browse(b"LIST7\n", True) == b"END\n"
    assert browse(b"LIST7\n", False) == b"ERR\n"
    assert browse(b"LIST6\n", False) == b"ERR\n"
    assert browse(b"LIST5\n", True) == b"END\n"
    assert browse(b"LIST5\n", False) == b"ERR\n"
    assert browse(b"LIST4\n", False) == b"ERR\n"
    assert browse(b"HOST5\t10000\t4\t47414d45\t4e49434b\t1\n", False) == b"ERR\n"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.settimeout(3)
        listener.listen()
        game_port = listener.getsockname()[1]
        fingerprint = "0123456789abcdef" * 4
        assert browse(f"HOST6\t{game_port}\t4\t47414d45\t4e49434b\t2\t1\t{fingerprint}\n".encode(), False) == b"ERR\n"
        for mode, force, fp in ((1, 1, ""), (2, 1, ""), (3, 1, ""),
                                (0, 0, fingerprint), (1, 0, fingerprint), (2, 1, fingerprint)):
            with socket.create_connection(("127.0.0.1", port), 3) as conn:
                with context.wrap_socket(conn, server_hostname="localhost") as tls, tls.makefile("rb") as reply:
                    fields = f"\t{game_port}\t4\t47414d45\t4e49434b\t{mode}"
                    registration = "HOST6" + fields + f"\t{force}\t{fp}" if fp else "HOST5" + fields
                    tls.sendall((registration + "\n").encode())
                    verify = reply.readline().split()
                    assert verify[0] == b"VERIFY" and len(verify[1]) == 32
                    callback, _ = listener.accept()
                    with callback, callback.makefile("rb") as probe:
                        assert probe.readline() == b"VNPROBE\n"
                        callback.sendall(b"VNPROOF\t" + verify[1] + b"\n")
                    assert reply.readline() == b"OK\n"
                    tls.sendall(b"COUNT\t2\n")
                    assert reply.readline() == b"OK\n"
                    row = f"GAME\t127.0.0.1:{game_port}\t2\t4\t47414d45\t4e49434b"
                    legacy = (row + f"\t{mode}\nEND\n").encode() if not fp or mode == 0 else b"END\n"
                    assert browse(b"LIST5\n", True) == legacy
                    assert browse(b"LIST4\n", True) == (legacy if mode < 3 else b"END\n")
                    assert browse(b"LIST3\n", False) == ((row + "\nEND\n").encode() if mode == 0 else b"END\n")
                    modern = (row + f"\t{mode}\t{force}\t{fp}\nEND\n").encode() if fp else b"END\n"
                    assert browse(b"LIST6\n", True) == modern
            deadline = time.monotonic() + 3
            while browse(b"LIST5\n", True) != b"END\n" or browse(b"LIST6\n", True) != b"END\n":
                assert time.monotonic() < deadline, "disconnected game stayed listed"

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as game:
        game.bind(("127.0.0.1", 0))
        game.settimeout(3)
        game_port = game.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port), 3) as conn:
            with context.wrap_socket(conn, server_hostname="localhost") as tls, tls.makefile("rb") as reply:
                tls.sendall(f"HOST7\t{game_port}\t4\t47414d45\t4e49434b\t2\t1\t{fingerprint}\n".encode())
                verb, proof, cookie = reply.readline().split()
                assert verb == b"VERIFY" and proof != cookie
                request, callback = game.recvfrom(64)
                assert request == b"VNPROBE\t" + cookie + b"\n"
                game.sendto(b"VNPROOF\t" + proof + b"\n", callback)
                assert reply.readline() == b"OK\n"
                row = f"GAME\t127.0.0.1:{game_port}\t1\t4\t47414d45\t4e49434b\t2\t1\t{fingerprint}\tudp\nEND\n"
                assert browse(b"LIST7\n", True) == row.encode()
                assert browse(b"LIST6\n", True) == b"END\n"
                assert browse(b"LISTUDP\n", False) == b"END\n"
                assert browse(b"FKLIST1\n", True) == b"END\n"


def check_hosted_tls(port, native, context, prefix):
    """Hosted listings over TLS carry encryption and fingerprints; the plain list hides both."""
    def connect(secure):
        conn = socket.create_connection(("127.0.0.1", port if secure else native), 3)
        return context.wrap_socket(conn, server_hostname="localhost") if secure else conn

    def browse(command, secure):
        with connect(secure) as conn, conn.makefile("rb") as reply:
            conn.sendall(command)
            return reply.read()

    def host(game_port, transport, encryption, force, fingerprint):
        return (f"{prefix.decode()}HOST1\t{game_port}\t4\t{transport}\t{encryption}\t{force}\t{fingerprint}\t0.1\t"
                "47414d45\t4e49434b\n").encode()

    fingerprint = "89abcdef01234567" * 4
    assert browse(prefix + b"LIST1\n", True) == b"END\n"
    assert browse(host(10000, "tcp", 1, 0, "-"), True) == b"ERR\n"
    assert browse(host(10000, "tcp", 3, 0, fingerprint), True) == b"ERR\n"
    assert browse(host(10000, "tcp", 2, 1, fingerprint), False) == b"ERR\n"
    assert browse(host(10000, "tcp", 0, 0, fingerprint), False) == b"ERR\n"
    with socket.socket() as listener, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as game:
        listener.bind(("127.0.0.1", 0))
        listener.settimeout(3)
        listener.listen()
        tcp_port = listener.getsockname()[1]
        game.bind(("127.0.0.1", 0))
        game.settimeout(3)
        udp_port = game.getsockname()[1]
        with connect(True) as tcp_host, tcp_host.makefile("rb") as tcp_reply, \
                connect(True) as udp_host, udp_host.makefile("rb") as udp_reply:
            tcp_host.sendall(host(tcp_port, "tcp", 2, 1, fingerprint.upper()))
            verify = tcp_reply.readline().split()
            assert verify[0] == b"VERIFY" and len(verify) == 2
            callback, _ = listener.accept()
            with callback, callback.makefile("rb") as probe:
                assert probe.readline() == prefix + b"PROBE1\n"
                callback.sendall(prefix + b"PROOF1\t" + verify[1] + b"\n")
            assert tcp_reply.readline() == b"OK\n"
            tcp_host.sendall(b"COUNT\t3\n")
            assert tcp_reply.readline() == b"OK\n"

            udp_host.sendall(host(udp_port, "udp", 0, 0, fingerprint))
            verb, proof, cookie = udp_reply.readline().split()
            assert verb == b"VERIFY"
            request, callback = game.recvfrom(64)
            assert request == prefix + b"PROBE1\t" + cookie + b"\n"
            game.sendto(prefix + b"PROOF1\t" + proof + b"\n", callback)
            assert udp_reply.readline() == b"OK\n"

            rows = sorted([
                f"GAME\t127.0.0.1:{tcp_port}\t3\t4\ttcp\t2\t1\t{fingerprint}\t0.1\t47414d45\t4e49434b",
                f"GAME\t127.0.0.1:{udp_port}\t1\t4\tudp\t0\t0\t{fingerprint}\t0.1\t47414d45\t4e49434b",
            ])
            assert browse(prefix + b"LIST1\n", True).decode().splitlines() == rows + ["END"]
            plain = f"GAME\t127.0.0.1:{udp_port}\t1\t4\tudp\t0\t0\t-\t0.1\t47414d45\t4e49434b\nEND\n"
            assert browse(prefix + b"LIST1\n", False) == plain.encode()
            for verb in (b"LIST5\n", b"LIST6\n", b"LIST7\n"):
                assert browse(verb, True) == b"END\n", verb
            assert browse(b"LISTUDP\n", False) == b"END\n"
        deadline = time.monotonic() + 3
        while browse(prefix + b"LIST1\n", True) != b"END\n":
            assert time.monotonic() < deadline, "disconnected games stayed listed"


@contextmanager
def publisher(exe, folder, url, settings, ca_bundle=None, extra_args=()):
    folder.mkdir()
    config = folder / "zlinker.conf"
    config.write_text(f"master_url={url}/heartbeat\n" + settings, encoding="utf-8")
    stderr = folder / "publisher.log"
    env = dict(os.environ, PATH="")
    env.pop("SSL_CERT_FILE", None)
    if ca_bundle:
        env["SSL_CERT_FILE"] = str(ca_bundle)
    with stderr.open("wb") as log, subprocess.Popen(
        [str(exe), "--config", str(config), "--bind", "127.0.0.1:0", *extra_args],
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


def eventually(check, diagnosis, timeout=10):
    deadline = time.monotonic() + timeout
    while True:
        result = check()
        if result:
            return result
        assert time.monotonic() < deadline, diagnosis()
        time.sleep(.1)


@contextmanager
def certificate_directory(exe, folder, strict, registry):
    config = folder / ("strict.json" if strict else "permissive.json")
    config.write_text(json.dumps({
        "netplay_port": 0, "require_valid_zlinker_certificate": strict,
        "zlinker_ca_file": "ca.pem", "logging": {"console": False},
    }))
    command = [str(exe), "--port", "0", "--config", str(config), str(registry)]
    env = dict(os.environ, SSL_CERT_FILE=str(folder / "other-ca.pem"))
    with subprocess.Popen(command, env=env, stdout=subprocess.PIPE) as directory:
        try:
            banner = directory.stdout.readline()
            assert banner.startswith(b"ZBattle II listening"), banner
            url = banner.decode().split()[-1]
            native = int(directory.stdout.readline().split()[-1])
            yield url, native
        finally:
            directory.terminate()


def run_zlinker_certificates(openssl, exe, directory_exe):
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)

        def generate(*args):
            subprocess.run([openssl, *args], cwd=folder, check=True, capture_output=True, timeout=20)

        for ca in ("ca", "other-ca"):
            generate("req", "-x509", "-nodes", "-days", "2", "-newkey", "ec",
                     "-pkeyopt", "ec_paramgen_curve:P-256", "-subj", f"/CN={ca}",
                     "-addext", "basicConstraints=critical,CA:TRUE",
                     "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                     "-addext", "subjectKeyIdentifier=hash",
                     "-keyout", ca + ".key", "-out", ca + ".pem")
        for serial, (case, san, ca) in enumerate((
            ("valid", "DNS:localhost", "ca"),
            ("ip", "IP:127.0.0.1", "ca"),
            ("other-ip", "IP:127.0.0.2", "ca"),
            ("wrong-name", "DNS:wrong.invalid", "ca"),
            ("untrusted", "DNS:localhost", "other-ca"),
            ("expired", "DNS:localhost", "ca"),
        ), 1):
            generate("req", "-new", "-nodes", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                     "-subj", "/CN=localhost", "-keyout", case + ".key", "-out", case + ".csr")
            (folder / "extensions").write_text(
                f"subjectAltName={san}\nextendedKeyUsage=serverAuth\n"
                "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n")
            if case == "expired":
                (folder / "index").touch()
                (folder / "serial").write_text(f"{serial:02x}\n")
                (folder / "ca.cnf").write_text("[ca]\ndefault_ca=issuer\n[issuer]\n"
                                                "database=index\nserial=serial\nnew_certs_dir=.\n"
                                                "certificate=ca.pem\nprivate_key=ca.key\n"
                                                "default_md=sha256\npolicy=policy\n[policy]\ncommonName=supplied\n")
                now = datetime.now(timezone.utc)
                start = (now - timedelta(days=2)).strftime("%Y%m%d%H%M%SZ")
                end = (now - timedelta(days=1)).strftime("%Y%m%d%H%M%SZ")
                generate("ca", "-batch", "-config", "ca.cnf", "-startdate", start, "-enddate", end,
                         "-extfile", "extensions", "-in", "expired.csr", "-out", "expired.pem", "-notext")
            else:
                generate("x509", "-req", "-in", case + ".csr", "-CA", ca + ".pem", "-CAkey", ca + ".key",
                         "-set_serial", str(serial), "-days", "1", "-extfile", "extensions", "-out", case + ".pem")

        with socket.socket() as spare:
            spare.bind(("127.0.0.1", 0))
            registered_port = spare.getsockname()[1]
        token = secrets.token_hex(32)
        registry = folder / "registry.json"
        registry.write_text(json.dumps({"REGISTERED": {
            "host": "localhost", "port": registered_port,
            "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
        }}))
        trust = ssl.create_default_context(cafile=str(folder / "ca.pem"))

        def crypto_args(case, force=False):
            if not case:
                return []
            config = folder / (case + ".conf")
            config.write_text(f"mode=all\nforce={str(force).lower()}\n"
                              f"certificate={case}.pem\nprivate_key={case}.key\n")
            return ["--crypto-config", str(config)]

        def listing(url):
            with urlopen(url + "/api/v1", timeout=5) as reply:
                return json.load(reply)

        def find(url, collection, name):
            return next((row for row in listing(url)[collection] if row["name"] == name), None)

        with certificate_directory(directory_exe, folder, False, registry) as (url, _):
            for case, verified in (("", False), ("untrusted", False), ("valid", True)):
                name = "permissive-" + (case or "plain")
                with publisher(exe, folder / name, url, f"master_name={name}\nmaster_hostname=localhost\n",
                               extra_args=crypto_args(case)) as (port, log):
                    row = eventually(lambda: find(url, "servers", name), log.read_text)
                    assert row["certificate_verified"] is verified, row
                    assert row["address"] == f"{'localhost' if verified else '127.0.0.1'}:{port}", row

        with certificate_directory(directory_exe, folder, True, registry) as (url, native):
            for case, name, hostname, verified in (
                ("", "no-TLS", "", False),
                ("valid", "missing-IP-SAN", "", False),
                ("untrusted", "untrusted", "localhost", False),
                ("wrong-name", "wrong-name", "localhost", False),
                ("other-ip", "different-publisher-IP", "127.0.0.2", False),
                ("expired", "expired", "localhost", False),
                ("ip", "trusted-IP", "", True),
                ("valid", "trusted-DNS", "localhost", True),
            ):
                settings = f"master_name={name}\n"
                if hostname:
                    settings += f"master_hostname={hostname}\n"
                with publisher(exe, folder / ("strict-" + name), url, settings,
                               extra_args=crypto_args(case, force=True)) as (port, log):
                    if verified:
                        row = eventually(lambda: find(url, "servers", name), log.read_text)
                        assert row["certificate_verified"] and row["address"] == f"{hostname or '127.0.0.1'}:{port}", row
                    else:
                        eventually(lambda: "directory returned HTTP 403" in log.read_text(), log.read_text)
                        assert not find(url, "servers", name)

            # The token authenticates publication. The directory chooses the TLS name from its registry.
            args = crypto_args("valid", force=True) + ["--bind", f"127.0.0.1:{registered_port}"]
            settings = f"master_token={token}\nmaster_hostname=wrong.invalid\n"
            with publisher(exe, folder / "registered", url, settings, extra_args=args) as (port, log):
                assert port == registered_port
                with socket.create_connection(("127.0.0.1", port), 3) as conn:
                    with trust.wrap_socket(conn, server_hostname="localhost") as tls:
                        assert tls.version() == "TLSv1.3"
                        tls.sendall(b"ID\xde138n\x01FPLAYER\0\2>/CREATE VERIFIED ROOM\0")
                        game = eventually(lambda: find(url, "games", "VERIFIED ROOM"), log.read_text)
                        assert game["certificate_verified"] and game["server"] == "REGISTERED", game
                        assert game["url"].startswith(f"zsnes://localhost:{port}/game/"), game
                        with socket.create_connection(("127.0.0.1", native), 3) as client:
                            client.sendall(b"ID\xde138n\x01F")
                            page = b""
                            while b"\x38E\0" not in page:
                                part = client.recv(4096)
                                assert part, page
                                page += part
                            assert b"REGISTERED" in page and b"untrusted" not in page, page

                        # Keep the room alive while replacing the server identity.
                        shutil.copyfile(folder / "wrong-name.pem", folder / "pending.pem")
                        shutil.copyfile(folder / "wrong-name.key", folder / "pending.key")
                        (folder / "pending.key").replace(folder / "valid.key")
                        (folder / "pending.pem").replace(folder / "valid.pem")
                        eventually(lambda: "directory returned HTTP 403" in log.read_text(),
                                   log.read_text, timeout=30)
                        assert not find(url, "servers", "REGISTERED")
                        assert not find(url, "games", "VERIFIED ROOM")

        bad_config = folder / "missing-ca.json"
        bad_config.write_text(json.dumps({"require_valid_zlinker_certificate": True,
                                          "zlinker_ca_file": "missing.pem"}))
        failure = subprocess.run([str(directory_exe), "--config", str(bad_config)], capture_output=True, timeout=5)
        assert failure.returncode != 0 and b"ZLinker certificate trust" in failure.stderr, failure.stderr
    print("Verified strict and permissive ZLinker certificate policy, DNS and IP SANs, API and native listing, and certificate reload.")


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
                                      "https": {"port": 0, "certificate": "cert1.pem", "key": "key1.pem",
                                                "virtuanes_tls_port": 0}}))
        command = [str(directory_exe.resolve()), "--port", str(plain), "--config", str(config)]
        if exe:
            token = secrets.token_hex(32)
            registry = folder / "registry.json"
            registry.write_text(json.dumps({"REGISTRY TLS": {"host": "127.0.0.1", "port": 7845,
                               "token_sha256": hashlib.sha256(token.encode()).hexdigest()}}))
            command.append(str(registry))
        with subprocess.Popen(command, stdout=subprocess.PIPE) as server:
            try:
                virtuanes_tls = int(server.stdout.readline().split()[-1])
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
                        assert "FCEUXK waiting games" in body
                        assert ">Refresh</a>" in body
                    check_virtuanes_tls(virtuanes_tls, native, context)
                    for prefix in (b"FK", b"S9"):
                        check_hosted_tls(virtuanes_tls, native, context, prefix)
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
    print("Verified HTTPS, native VirtuaNES, FCEUXK and Snes9x++ TLS, certificate reload, disabled HTTP, and the shared native listener.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openssl", default="openssl")
    parser.add_argument("--server", type=Path, help="test publication using this zlinker-rs executable")
    parser.add_argument("--directory", type=Path, default=directory_binary())
    parser.add_argument("--zlinker-certificates", action="store_true",
                        help="test strict and permissive verification of the ZLinker netplay listener")
    args = parser.parse_args()
    if args.zlinker_certificates:
        if not args.server:
            parser.error("--zlinker-certificates requires --server")
        run_zlinker_certificates(args.openssl, args.server.resolve(), args.directory.resolve())
    else:
        run(args.openssl, args.server, args.directory)
